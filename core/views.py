"""Public pages and the trainee ("user") area."""

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView as DjangoLoginView
from django.contrib.auth.views import LogoutView as DjangoLogoutView
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import enrollment as rules
from .decorators import public_page, user_required
from .forms import ApplicantCenterForm, CommentForm, LoginForm, RegisterForm
from .models import (
    Announcement,
    AnnouncementComment,
    Batch,
    Course,
    CourseCategory,
    Enrollment,
    Notification,
    SiteSetting,
    TrainingCenter,
)


# ---------------------------------------------------------------- public pages


@public_page
def home(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    featured = Course.objects.filter(is_active=True).select_related("category")[:6]
    return render(request, "home.html", {"featured": featured})


def _center_payload(center):
    """What the Leaflet map needs to know about one training center."""
    return {
        "id": center.pk,
        "name": center.name,
        "address": center.address,
        "contact": center.contact,
        "website": center.website_url,
        "image": center.image.url if center.image else "",
        "url": reverse("center_detail", args=[center.pk]),
        "lat": center.latitude,
        "lng": center.longitude,
        "courses": [c.name for c in center.available_courses[:6]],
    }


@public_page
def courses(request):
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    center = request.GET.get("center", "").strip()
    batch_status = request.GET.get("batch_status", "").strip()
    qs = Course.objects.filter(is_active=True).select_related("category")
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(category__name__icontains=q) | Q(nc_level__icontains=q))
    if category.isdigit():
        qs = qs.filter(category_id=category)
    # center + batch status are applied to the *same* batch, so "Open at Center A" means exactly that
    batch_filter = {}
    if center.isdigit():
        batch_filter["batches__center_id"] = center
    if batch_status in dict(Batch.STATUS_CHOICES):
        batch_filter["batches__status"] = batch_status
    if batch_filter:
        qs = qs.filter(**batch_filter).distinct()
    return render(
        request,
        "courses.html",
        {
            "courses": qs,
            "q": q,
            "category": category,
            "center": center,
            "batch_status": batch_status,
            "categories": CourseCategory.objects.filter(courses__is_active=True).distinct(),
            "centers": TrainingCenter.objects.filter(status="active"),
            "status_choices": Batch.STATUS_CHOICES,
        },
    )


@public_page
def training_centers(request):
    centers = list(TrainingCenter.objects.filter(status="active"))
    return render(
        request,
        "centers.html",
        {"centers": centers, "map_data": [_center_payload(c) for c in centers if c.has_location]},
    )


@public_page
def center_detail(request, pk):
    center = get_object_or_404(TrainingCenter, pk=pk, status="active")
    batches = [
        b
        for b in center.batches.filter(status__in=Batch.ENROLLABLE).select_related("course").order_by("start_date")
        if not b.has_ended
    ]
    return render(
        request,
        "center_detail.html",
        {
            "center": center,
            "courses": center.available_courses.select_related("category"),
            "batches": batches,
            "map_data": [_center_payload(center)] if center.has_location else [],
        },
    )


@public_page
def about(request):
    return render(request, "about.html")


@public_page
def calendar_page(request):
    return render(
        request,
        "calendar.html",
        {
            "centers": TrainingCenter.objects.filter(status="active"),
            "categories": CourseCategory.objects.filter(courses__is_active=True).distinct(),
        },
    )


# ----------------------------------------------------------------------- auth


class LoginView(DjangoLoginView):
    template_name = "auth/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def get_success_url(self):
        user = self.request.user
        nxt = self.get_redirect_url()
        # Only honour `next` when it belongs to the user's own area.
        if nxt and nxt.startswith("/manage/") == user.is_manager_role:
            return nxt
        return reverse(user.home_url_name)

    def form_valid(self, form):
        response = super().form_valid(form)
        self.request.session["notify_popup"] = True
        return response


@require_POST
def logout_view(request):
    return DjangoLogoutView.as_view()(request)


def register(request):
    if request.user.is_authenticated:
        return redirect(request.user.home_url_name)
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="core.backends.EmailOrPhoneBackend")
        request.session["notify_popup"] = True
        messages.success(request, f"Your account has been created. Welcome to the {SiteSetting.load().system_name}!")
        if (
            nxt
            and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()})
            and not nxt.startswith("/manage/")
        ):
            return redirect(nxt)
        return redirect("dashboard")
    return render(request, "auth/register.html", {"form": form, "next": nxt})


# ------------------------------------------------------------- trainee screens


@user_required
def dashboard(request):
    user = request.user
    enrollments = (
        user.enrollments.filter(status__in=Enrollment.ACTIVE)
        .select_related("batch__course", "batch__center")
        .by_status_priority()
    )
    unread = user.notifications.filter(is_read=False).count()
    notify_count = unread if request.session.pop("notify_popup", False) else 0
    return render(
        request,
        "user/dashboard.html",
        {
            "enrollments": enrollments[:3],
            "enrollment_total": enrollments.count(),
            "notifications": user.notifications.all()[:3],
            "announcement": Announcement.objects.for_user(user).first(),
            "notify_count": notify_count,
        },
    )


@user_required
def course_detail(request, pk):
    course = get_object_or_404(Course, pk=pk, is_active=True)
    batches = course.batches.select_related("course", "center").exclude(status="closed")
    batches = rules.annotate_for_user(batches, request.user)
    return render(
        request,
        "user/course_detail.html",
        {
            "course": course,
            "batches": batches,
            "choices": [b for b in batches if not b.block_reason],  # the manual "choose a batch" dropdown
            "auto_batch": SiteSetting.load().auto_batch_enabled,
        },
    )


@user_required
def batches(request):
    qs = Batch.objects.select_related("course", "center").exclude(status="closed")
    center = request.GET.get("center", "").strip()
    category = request.GET.get("category", "").strip()
    status = request.GET.get("status", "").strip()
    q = request.GET.get("q", "").strip()
    if center.isdigit():
        qs = qs.filter(center_id=center)
    if category.isdigit():
        qs = qs.filter(course__category_id=category)
    if status in (Batch.OPEN, Batch.UPCOMING, Batch.FULL):
        qs = qs.filter(status=status)
    if q:
        qs = qs.filter(Q(course__name__icontains=q) | Q(batch_no__icontains=q))
    return render(
        request,
        "user/batches.html",
        {
            "batches": rules.annotate_for_user(qs, request.user),
            "centers": TrainingCenter.objects.filter(status="active"),
            "center": center,
            "category": category,
            "status": status,
            "categories": CourseCategory.objects.filter(courses__is_active=True).distinct(),
            "status_choices": [c for c in Batch.STATUS_CHOICES if c[0] != Batch.CLOSED],
            "q": q,
        },
    )


@require_POST
@user_required
def enroll(request, batch_id):
    batch = get_object_or_404(Batch.objects.select_related("course", "center"), pk=batch_id)
    try:
        rules.enroll(request.user, batch)
    except rules.EnrollmentError as exc:
        messages.error(request, str(exc))
        return redirect("course_detail", pk=batch.course_id)
    messages.success(request, f"Your enrollment in {batch.course.name} has been successfully submitted.")
    return redirect("my_enrollment")


@require_POST
@user_required
def enroll_choose(request, course_id):
    """Manual batch choice from the dropdown on the course page."""
    course = get_object_or_404(Course, pk=course_id, is_active=True)
    batch_id = request.POST.get("batch", "")
    if not batch_id.isdigit():
        messages.error(request, "Please choose a batch first.")
        return redirect("course_detail", pk=course.pk)
    batch = get_object_or_404(Batch.objects.select_related("course", "center"), pk=batch_id, course=course)
    try:
        rules.enroll(request.user, batch)
    except rules.EnrollmentError as exc:
        messages.error(request, str(exc))
        return redirect("course_detail", pk=course.pk)
    messages.success(request, f"Your enrollment in {course.name} (batch {batch.batch_no}) has been submitted.")
    return redirect("my_enrollment")


@require_POST
@user_required
def enroll_auto(request, course_id):
    """Auto-Batch: the system picks the earliest suitable batch (only when the admin enabled it)."""
    course = get_object_or_404(Course, pk=course_id, is_active=True)
    try:
        enrollment = rules.auto_enroll(request.user, course)
    except rules.EnrollmentError as exc:
        messages.error(request, str(exc))
        return redirect("course_detail", pk=course.pk)
    messages.success(
        request,
        f"You were placed in batch {enrollment.batch.batch_no} of {course.name} ({enrollment.batch.schedule_label}).",
    )
    return redirect("my_enrollment")


@user_required
def my_enrollment(request):
    enrollments = (
        request.user.enrollments.filter(status__in=Enrollment.ACTIVE)
        .select_related("batch__course", "batch__center")
        .by_status_priority()
    )
    history = request.user.enrollments.select_related("batch__course", "batch__center").by_status_priority()
    return render(request, "user/enrollment.html", {"enrollments": enrollments, "history": history})


@require_POST
@user_required
def withdraw(request, pk):
    enrollment = get_object_or_404(request.user.enrollments.select_related("batch__course"), pk=pk)
    try:
        rules.withdraw(enrollment)
    except rules.EnrollmentError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(
            request, f"You have been withdrawn from {enrollment.batch.course.name}. Your slot was released."
        )
    return redirect("my_enrollment")


def _wants_json(request):
    return request.headers.get("x-requested-with") == "XMLHttpRequest" or "application/json" in request.headers.get("accept", "")


@user_required
def notifications(request):
    page = Paginator(request.user.notifications.select_related("course", "announcement"), 10).get_page(
        request.GET.get("page")
    )
    return render(request, "user/notifications.html", {"page_obj": page})


@user_required
def notification_detail(request, pk):
    """Opening a notification shows all of it and marks it as read."""
    notification = get_object_or_404(
        request.user.notifications.select_related("course", "announcement__center", "announcement__author"), pk=pk
    )
    if not notification.is_read:
        notification.set_read(True)
    return render(request, "user/notification_detail.html", {"n": notification})


@require_POST
@user_required
def notification_toggle(request, pk):
    """Checkbox: flip read/unread. Answers JSON for the script, or redirects without JavaScript."""
    notification = get_object_or_404(request.user.notifications, pk=pk)
    wanted = request.POST.get("read")
    notification.set_read((wanted == "1") if wanted in ("0", "1") else not notification.is_read)
    unread = request.user.notifications.filter(is_read=False).count()
    if _wants_json(request):
        return JsonResponse({"id": notification.pk, "is_read": notification.is_read, "unread_count": unread})
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("notifications")


@require_POST
@user_required
def mark_all_read(request):
    request.user.notifications.filter(is_read=False).update(is_read=True, read_at=timezone.now())
    if _wants_json(request):
        return JsonResponse({"unread_count": 0})
    return redirect("notifications")


@user_required
def announcements(request):
    form = ApplicantCenterForm(request.POST or None, initial={"center": request.user.preferred_center_id})
    if request.method == "POST" and form.is_valid():
        request.user.preferred_center = form.cleaned_data["center"]
        request.user.save(update_fields=["preferred_center"])
        messages.success(request, "Your announcement preference was saved.")
        return redirect("announcements")
    qs = Announcement.objects.for_user(request.user).select_related("center", "author").annotate(
        comment_total=Count("comments")
    )
    page = Paginator(qs, 8).get_page(request.GET.get("page"))
    return render(request, "user/announcements.html", {"page_obj": page, "center_form": form})


def _visible_announcement(request, pk):
    return get_object_or_404(
        Announcement.objects.for_user(request.user).select_related("center", "author"), pk=pk
    )


@user_required
def announcement_detail(request, pk):
    announcement = _visible_announcement(request, pk)
    return render(
        request,
        "user/announcement_detail.html",
        {
            "a": announcement,
            "comments": announcement.comments.select_related("user"),
            "form": CommentForm(),
        },
    )


@require_POST
@user_required
def announcement_comment(request, pk):
    announcement = _visible_announcement(request, pk)
    if not announcement.comments_enabled:
        messages.error(request, "Comments are turned off for this post.")
        return redirect("announcement_detail", pk=pk)
    form = CommentForm(request.POST)
    if not form.is_valid():
        return render(
            request,
            "user/announcement_detail.html",
            {"a": announcement, "comments": announcement.comments.select_related("user"), "form": form},
            status=400,
        )
    AnnouncementComment.objects.create(announcement=announcement, user=request.user, body=form.cleaned_data["body"])
    messages.success(request, "Your comment was posted.")
    return redirect(f"{reverse('announcement_detail', args=[pk])}#comments")


@require_POST
@user_required
def comment_delete(request, pk):
    comment = get_object_or_404(request.user.comments, pk=pk)
    announcement_id = comment.announcement_id
    comment.delete()
    messages.success(request, "Your comment was deleted.")
    return redirect(f"{reverse('announcement_detail', args=[announcement_id])}#comments")
