"""Calendar data: one JSON feed used by the applicant calendar and the staff/admin calendar.

Everything is read straight from the database on every request, so a changed batch, schedule,
deadline or announcement shows up on the calendar immediately.
"""

from datetime import date, timedelta

from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET

from . import enrollment as rules
from .models import Announcement, Batch, Enrollment

MAX_SPAN_DAYS = 62  # one month grid is at most 42 days; refuse silly ranges


def _parse(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _iso(d):
    return d.isoformat()


def _scope(user):
    """(batches, announcements, managing?) that this viewer may see on the calendar."""
    batches = Batch.objects.select_related("course__category", "center")
    if user.is_authenticated and user.is_manager_role:
        centers = user.managed_centers()
        if user.is_admin_role:
            return batches, Announcement.objects.all(), True
        return batches.filter(center__in=centers), Announcement.objects.filter(center__in=centers), True
    batches = batches.exclude(status=Batch.CLOSED).filter(center__status="active", course__is_active=True)
    if user.is_authenticated:
        return batches, Announcement.objects.for_user(user), False
    return batches, Announcement.objects.filter(center__isnull=True), False


@require_GET
def calendar_events(request):
    start, end = _parse(request.GET.get("start")), _parse(request.GET.get("end"))
    if not start or not end or end < start or (end - start).days > MAX_SPAN_DAYS:
        return JsonResponse({"error": "Give a valid start and end date (at most two months apart)."}, status=400)

    user = request.user
    batches, announcements, managing = _scope(user)

    center = request.GET.get("center", "")
    category = request.GET.get("category", "")
    if center.isdigit():
        batches = batches.filter(center_id=center)
    if category.isdigit():
        batches = batches.filter(course__category_id=category)

    mine = []
    if user.is_authenticated and user.is_applicant:
        mine = rules.active_batches_of(user)
    mine_ids = {b.pk for b in mine}
    only_mine = request.GET.get("mine") == "1"
    if only_mine:
        batches = batches.filter(pk__in=mine_ids)

    # Batches that have something happening inside the visible range
    batches = batches.filter(
        start_date__lte=end, end_date__gte=start
    ) | batches.filter(enrollment_deadline__range=(start, end))
    batches = batches.distinct()

    events = []
    for b in batches:
        is_mine = b.pk in mine_ids
        reason = ""
        if user.is_authenticated and user.is_applicant and not is_mine:
            reason = rules.blocking_reason(b, mine)
        info = {
            "batch_id": b.pk,
            "batch_no": b.batch_no,
            "course": b.course.full_name,
            "category": str(b.course.category),
            "center": b.center.name,
            "status": b.status,
            "status_label": b.get_status_display(),
            "time": b.schedule_time,
            "days": b.days_label,
            "dates": f"{b.start_date:%b %d, %Y} – {b.end_date:%b %d, %Y}",
            "slots_left": b.slots_left,
            "slots": b.slots,
            "deadline": f"{b.enrollment_deadline:%b %d, %Y}" if b.enrollment_deadline else "",
            "mine": is_mine,
            "can_enroll": bool(user.is_authenticated and user.is_applicant and not is_mine and not reason),
            "note": reason,
            "url": reverse("course_detail", args=[b.course_id]),
            "edit_url": reverse("manage_batch_edit", args=[b.pk]) if managing else "",
        }
        def add(kind, when, title):
            if start <= when <= end:
                events.append({**info, "id": f"b{b.pk}-{kind}-{when}", "type": kind, "date": _iso(when), "title": title})

        add("start", b.start_date, f"{b.course.name} starts")
        if b.end_date != b.start_date:
            add("end", b.end_date, f"{b.course.name} ends")
        if b.enrollment_deadline:
            add("deadline", b.enrollment_deadline, f"Enrollment deadline: {b.course.name}")
        if is_mine:  # the applicant's own class days
            day = max(start, b.start_date)
            last = min(end, b.end_date)
            wanted = set(b.day_list)
            while day <= last:
                if day.strftime("%a") in wanted and day not in (b.start_date, b.end_date):
                    events.append({**info, "id": f"b{b.pk}-s-{day}", "type": "session", "date": _iso(day),
                                   "title": f"{b.course.name} class"})
                day += timedelta(days=1)

    if not only_mine:
        for a in announcements.filter(event_date__range=(start, end)).select_related("center"):
            events.append({
                "id": f"a{a.pk}", "type": "announcement", "date": _iso(a.event_date), "title": a.title,
                "course": "", "center": a.audience, "note": a.body[:160], "mine": False, "can_enroll": False,
                "url": reverse("announcement_detail", args=[a.pk]) if user.is_authenticated and user.is_applicant else "",
                "edit_url": reverse("manage_announcement_edit", args=[a.pk]) if managing else "",
            })
    events.sort(key=lambda e: (e["date"], e["type"] != "session", e["title"]))
    return JsonResponse({"events": events})
