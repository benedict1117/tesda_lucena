"""Enrollment rules in one place.

Every way of enrolling or withdrawing (applicant buttons, auto-batch, the admin
form) goes through the functions here so the rules cannot drift apart:

* a batch must be open, have a free slot, be before its deadline and not be over
* an applicant cannot join the same batch twice
* an applicant can join several courses, but never two whose schedules overlap
* slots are held by Awaiting/Enrolled enrollments and returned on withdrawal
"""

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Batch, Enrollment, SiteSetting


class EnrollmentError(Exception):
    """A rule was broken; the message is safe to show to the applicant."""


def _describe(batch: Batch) -> str:
    return f"{batch.course.name} (batch {batch.batch_no}, {batch.days_label}, {batch.schedule_time})"


def blocking_reason(batch: Batch, active_batches) -> str:
    """Why an applicant who already holds `active_batches` cannot join `batch` ('' = allowed)."""
    for other in active_batches:
        if other.pk == batch.pk:
            return "You are already enrolled in this batch."
    reason = batch.unavailable_reason
    if reason:
        return reason
    for other in active_batches:
        if batch.overlaps(other):
            return f"This schedule overlaps with your enrollment in {_describe(other)}."
    return ""


def active_batches_of(user, exclude_enrollment_id=None):
    qs = user.enrollments.filter(status__in=Enrollment.ACTIVE).select_related("batch__course")
    if exclude_enrollment_id:
        qs = qs.exclude(pk=exclude_enrollment_id)
    return [e.batch for e in qs]


def check_can_enroll(user, batch: Batch, exclude_enrollment_id=None) -> None:
    reason = blocking_reason(batch, active_batches_of(user, exclude_enrollment_id))
    if reason:
        raise EnrollmentError(reason)


def annotate_for_user(batches, user):
    """Attach `block_reason` (and `is_mine`) to each batch so templates can disable the button."""
    batches = list(batches)
    mine = active_batches_of(user)
    my_ids = {b.pk for b in mine}
    for b in batches:
        b.is_mine = b.pk in my_ids
        b.block_reason = blocking_reason(b, mine)
    return batches


def _lock(user, batch):
    """Serialise concurrent enrollments: lock the applicant and the batch row (no-op on SQLite,
    where the IMMEDIATE transaction mode in settings gives the same guarantee)."""
    get_user_model().objects.select_for_update().get(pk=user.pk)
    return Batch.objects.select_for_update().select_related("course", "center").get(pk=batch.pk)


def enroll(user, batch: Batch) -> Enrollment:
    """Enroll `user` in `batch` (status Awaiting) or raise EnrollmentError."""
    try:
        with transaction.atomic():
            batch = _lock(user, batch)
            check_can_enroll(user, batch)
            enrollment = Enrollment.objects.filter(user=user, batch=batch).first()
            if enrollment is None:
                enrollment = Enrollment.objects.create(user=user, batch=batch, status=Enrollment.PENDING)
            else:  # earlier withdrawal: reuse the row (user+batch is unique)
                enrollment.status = Enrollment.PENDING
                enrollment.enrolled_on = timezone.localdate()
                enrollment.save()
            return enrollment
    except IntegrityError:
        raise EnrollmentError("You are already enrolled in this batch.")


def auto_enroll(user, course, center=None) -> Enrollment:
    """Auto-Batch: put the applicant in the earliest batch of `course` that has room and no clash."""
    if not SiteSetting.load().auto_batch_enabled:
        raise EnrollmentError("Automatic batch assignment is not turned on. Please choose a batch yourself.")
    candidates = Batch.objects.filter(course=course, status__in=Batch.ENROLLABLE).select_related("course", "center")
    if center is not None:
        candidates = candidates.filter(center=center)
    candidates = list(candidates.order_by("start_date", "batch_no"))
    mine = active_batches_of(user)
    last_reason = ""
    for batch in candidates:
        reason = blocking_reason(batch, mine)
        if reason:
            last_reason = last_reason or reason
            continue
        try:
            return enroll(user, batch)  # re-checks inside a locked transaction
        except EnrollmentError as exc:
            last_reason = last_reason or str(exc)
    if candidates and last_reason:
        raise EnrollmentError(f"No batch of this course fits right now. {last_reason}")
    raise EnrollmentError("There is no open batch for this course right now.")


def withdraw(enrollment: Enrollment) -> Enrollment:
    """Withdraw: mark the enrollment Withdrawn; its slot goes back to the batch automatically."""
    with transaction.atomic():
        enrollment = (
            Enrollment.objects.select_for_update().select_related("batch__course").get(pk=enrollment.pk)
        )
        if enrollment.status == Enrollment.WITHDRAWN:
            raise EnrollmentError("You have already withdrawn from this batch.")
        enrollment.status = Enrollment.WITHDRAWN
        enrollment.save()  # Enrollment.save() refreshes the batch's slots/status and notifies the applicant
        return enrollment
