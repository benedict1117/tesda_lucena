"""Management area (/manage/...).

Administrators and the superuser can use every view. Staff can only use the views that set
``staff_allowed = True`` (batches and applicants), and only see/change rows that belong to the
training center they are assigned to (``center_lookup``).
"""

import csv
from collections import Counter
from io import StringIO

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.contrib.auth.views import redirect_to_login
from django.core.management import call_command
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import slugify
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import CreateView, ListView, UpdateView

from .decorators import admin_required, manage_required
from .forms import (
    AnnouncementForm,
    BatchForm,
    CommentForm,
    CourseCategoryForm,
    CourseForm,
    EnrollmentForm,
    GeneralSettingsForm,
    NotificationSettingsForm,
    TrainingCenterForm,
    UserCreateForm,
    UserEditForm,
)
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

User = get_user_model()


def fmt_date(d):
    return d.strftime("%b %d, %Y") if d else ""


def resolve(obj, path):
    if callable(path):
        return path(obj)
    for part in path.split("."):
        obj = getattr(obj, part)
        if callable(obj):
            obj = obj()
    return obj


# ----------------------------------------------------------------- base mixins


class AdminOnlyMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Access control for every /manage/ view.

    staff_allowed  – staff (with an assigned center) may open this view
    center_lookup  – ORM path to the training center, used to limit staff to their own rows
    """

    staff_allowed = False
    center_lookup = None

    def test_func(self):
        user = self.request.user
        if not user.is_authenticated:
            return False
        if user.is_admin_role:
            return True
        return self.staff_allowed and user.is_staff_role and bool(user.center_id)

    def handle_no_permission(self):
        if not self.request.user.is_authenticated:
            return redirect_to_login(self.request.get_full_path())
        if self.request.user.is_staff_role:
            if self.staff_allowed:
                messages.error(self.request, "Your account is not assigned to a training center yet. Please ask an administrator.")
            else:
                messages.error(self.request, "You do not have permission to open that page.")
        return redirect(self.request.user.home_url_name)  # applicant/staff tried to open a page they may not use

    def scoped(self, qs):
        """Administrators see everything; staff only rows of their own training center."""
        user = self.request.user
        if user.is_admin_role or not self.center_lookup:
            return qs
        return qs.filter(**{f"{self.center_lookup}__in": user.managed_centers()})


class ManageList(AdminOnlyMixin, ListView):
    template_name = "manage/list.html"
    paginate_by = 5
    active = ""
    prefix = ""  # url prefix: manage_<prefix>_add / _edit / _delete
    list_url_name = ""
    title = subtitle = add_label = ""
    columns = []  # (header, attribute-path-or-callable, mode)  mode: None | "status" | "nc"
    search_fields = []
    can_add = can_edit = can_delete = True
    staff_can_delete = False  # may staff delete rows here?
    export_url_name = None

    def row_actions(self, obj):
        """Extra buttons for a row: [{"url", "label", "icon", "confirm"}]."""
        return []

    def get_queryset(self):
        qs = self.scoped(super().get_queryset())
        q = self.request.GET.get("q", "").strip()
        if q and self.search_fields:
            cond = Q()
            for field in self.search_fields:
                cond |= Q(**{f"{field}__icontains": q})
            qs = qs.filter(cond)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        page = ctx["page_obj"]
        rows = []
        is_admin = self.request.user.is_admin_role
        may_delete = self.can_delete and (is_admin or self.staff_can_delete)
        for number, obj in enumerate(page.object_list, start=page.start_index()):
            cells = []
            for _header, path, mode in self.columns:
                value = resolve(obj, path)
                badge = slugify(str(value)) if mode == "status" else ("nc" if mode == "nc" else None)
                cells.append({"value": value, "badge": badge})
            rows.append(
                {
                    "number": number,
                    "cells": cells,
                    "edit_url": reverse(f"manage_{self.prefix}_edit", args=[obj.pk]) if self.can_edit else None,
                    "delete_url": reverse(f"manage_{self.prefix}_delete", args=[obj.pk]) if may_delete else None,
                    "actions": self.row_actions(obj),
                }
            )
        ctx.update(
            active=self.active,
            title=self.title,
            subtitle=self.subtitle,
            add_label=self.add_label,
            add_url=reverse(f"manage_{self.prefix}_add") if self.can_add else None,
            export_url=reverse(self.export_url_name) if (self.export_url_name and is_admin) else None,
            headers=[c[0] for c in self.columns],
            rows=rows,
            q=self.request.GET.get("q", ""),
            search_action=reverse(self.list_url_name),
        )
        return ctx


class ManageFormMixin(AdminOnlyMixin):
    template_name = "manage/form.html"
    active = ""
    list_url_name = ""
    noun = ""
    pass_user = False  # give the form the logged-in user (so it can limit its choices)

    def get_queryset(self):
        return self.scoped(super().get_queryset())

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        if self.pass_user:
            kwargs["user"] = self.request.user
        return kwargs

    def get_success_url(self):
        return reverse(self.list_url_name)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        creating = getattr(self, "object", None) is None or self.object.pk is None
        ctx.update(
            active=self.active,
            title=f"{'Add' if creating else 'Edit'} {self.noun}",
            back_url=reverse(self.list_url_name),
            search_action=reverse(self.list_url_name),
        )
        return ctx

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"{self.noun} saved successfully.")
        return response


class ManageCreate(ManageFormMixin, CreateView):
    pass


class ManageUpdate(ManageFormMixin, UpdateView):
    pass


class ManageDelete(AdminOnlyMixin, View):
    model = None
    list_url_name = ""
    noun = ""

    def get(self, request, pk):
        return redirect(self.list_url_name)

    def guard(self, request, obj):
        return None  # return an error string to block deletion

    def post(self, request, pk):
        obj = get_object_or_404(self.scoped(self.model.objects.all()), pk=pk)
        problem = self.guard(request, obj)
        if problem:
            messages.error(request, problem)
            return redirect(self.list_url_name)
        try:
            obj.delete()
            messages.success(request, f"{self.noun} deleted.")
        except ProtectedError:
            messages.error(request, f"This {self.noun.lower()} is still in use and cannot be deleted.")
        return redirect(self.list_url_name)


# --------------------------------------------------------------------- courses


class CourseList(ManageList):
    model = Course
    queryset = Course.objects.select_related("category")
    active, prefix, list_url_name = "courses", "course", "manage_courses"
    title, subtitle, add_label = "Course Management", "Manage TESDA courses and qualifications", "Add Course"
    columns = [("Course Name", "name", None), ("NC Level", "nc_level", "nc"), ("Category", "category", None)]
    search_fields = ["name", "category__name", "nc_level"]


class CourseCreate(ManageCreate):
    model, form_class = Course, CourseForm
    active, list_url_name, noun = "courses", "manage_courses", "Course"


class CourseUpdate(ManageUpdate):
    model, form_class = Course, CourseForm
    active, list_url_name, noun = "courses", "manage_courses", "Course"


class CourseDelete(ManageDelete):
    model, list_url_name, noun = Course, "manage_courses", "Course"


# ------------------------------------------------------------------ categories


class CategoryList(ManageList):
    model = CourseCategory
    active, prefix, list_url_name = "categories", "category", "manage_categories"
    title, subtitle, add_label = "Course Categories", "Group TESDA courses into categories", "Add Category"
    columns = [
        ("Category", "name", None),
        ("Description", lambda o: o.description or "—", None),
        ("Courses", lambda o: o.courses.count(), None),
    ]
    search_fields = ["name", "description"]


class CategoryCreate(ManageCreate):
    model, form_class = CourseCategory, CourseCategoryForm
    active, list_url_name, noun = "categories", "manage_categories", "Category"


class CategoryUpdate(ManageUpdate):
    model, form_class = CourseCategory, CourseCategoryForm
    active, list_url_name, noun = "categories", "manage_categories", "Category"


class CategoryDelete(ManageDelete):
    model, list_url_name, noun = CourseCategory, "manage_categories", "Category"


# --------------------------------------------------------------------- batches


class BatchList(ManageList):
    model = Batch
    staff_allowed = staff_can_delete = True
    center_lookup = "center"
    active, prefix, list_url_name = "batches", "batch", "manage_batches"
    title, subtitle, add_label = "Batch Availability", "Manage training batches and availability", "Add Batch"
    queryset = Batch.objects.select_related("course", "center")
    columns = [
        ("Course", "course.name", None),
        ("Training Center", "center.name", None),
        ("Batch No.", "batch_no", None),
        ("Start Date", lambda o: fmt_date(o.start_date), None),
        ("End Date", lambda o: fmt_date(o.end_date), None),
        ("Schedule", lambda o: f"{o.days_label}, {o.schedule_time}", None),
        ("Slots left", lambda o: f"{o.slots_left} / {o.slots}", None),
        ("Status", "get_status_display", "status"),
    ]
    search_fields = ["course__name", "center__name", "batch_no"]

    def row_actions(self, obj):
        if obj.status == Batch.CLOSED:
            return [{"url": reverse("manage_batch_toggle", args=[obj.pk]), "label": "Reopen enrollment",
                     "icon": "bi-unlock", "confirm": f"Reopen enrollment for batch {obj.batch_no}?"}]
        return [{"url": reverse("manage_batch_toggle", args=[obj.pk]), "label": "Close enrollment",
                 "icon": "bi-lock", "confirm": f"Close batch {obj.batch_no}? Applicants will no longer be able to enroll."}]


class BatchCreate(ManageCreate):
    model, form_class = Batch, BatchForm
    staff_allowed = True
    center_lookup, pass_user = "center", True
    active, list_url_name, noun = "batches", "manage_batches", "Batch"


class BatchUpdate(ManageUpdate):
    model, form_class = Batch, BatchForm
    staff_allowed = True
    center_lookup, pass_user = "center", True
    active, list_url_name, noun = "batches", "manage_batches", "Batch"


class BatchDelete(ManageDelete):
    model, list_url_name, noun = Batch, "manage_batches", "Batch"
    staff_allowed = True
    center_lookup = "center"


class BatchToggle(AdminOnlyMixin, View):
    """Close a batch to new enrollments, or reopen it."""

    staff_allowed = True
    center_lookup = "center"

    def get(self, request, pk):
        return redirect("manage_batches")

    def post(self, request, pk):
        batch = get_object_or_404(self.scoped(Batch.objects.all()), pk=pk)
        if batch.status == Batch.CLOSED:
            batch.status = Batch.UPCOMING if batch.start_date > timezone.localdate() else Batch.OPEN
            batch.save()  # save() re-checks the slots, so a batch without free slots becomes Full
            messages.success(request, f"Batch {batch.batch_no} was reopened ({batch.get_status_display()}).")
        else:
            batch.status = Batch.CLOSED
            batch.save()
            messages.success(request, f"Batch {batch.batch_no} is now closed for enrollment.")
        return redirect("manage_batches")


# ------------------------------------------------------------ training centers


class CenterList(ManageList):
    model = TrainingCenter
    active, prefix, list_url_name = "centers", "center", "manage_centers"
    title, subtitle, add_label = "Training Centers", "Manage TESDA training centers in Lucena City", "Add Center"
    columns = [
        ("Center Name", "name", None),
        ("Address", "address", None),
        ("Contact", "contact", None),
        ("Programs Offered", "programs_offered", None),
        ("Status", "get_status_display", "status"),
    ]
    search_fields = ["name", "address", "programs_offered"]


class CenterCreate(ManageCreate):
    model, form_class = TrainingCenter, TrainingCenterForm
    active, list_url_name, noun = "centers", "manage_centers", "Training center"


class CenterUpdate(ManageUpdate):
    model, form_class = TrainingCenter, TrainingCenterForm
    active, list_url_name, noun = "centers", "manage_centers", "Training center"


class CenterDelete(ManageDelete):
    model, list_url_name, noun = TrainingCenter, "manage_centers", "Training center"


# ----------------------------------------------------------------- enrollments


class EnrollmentList(ManageList):
    model = Enrollment
    staff_allowed = True
    center_lookup = "batch__center"
    active, prefix, list_url_name = "enrollments", "enrollment", "manage_enrollments"
    title, subtitle, add_label = "Enrollment Records", "View and manage student enrollments", "Add Enrollment"
    queryset = Enrollment.objects.select_related("user", "batch__course", "batch__center").by_status_priority()
    export_url_name = "manage_report_enrollment"
    columns = [
        ("Student Name", lambda o: o.user.full_display_name, None),
        ("Course", "batch.course.name", None),
        ("Training Center", "batch.center.name", None),
        ("Batch", "batch.batch_no", None),
        ("Enrollment Date", lambda o: fmt_date(o.enrolled_on), None),
        ("Status", "get_status_display", "status"),
    ]
    search_fields = ["user__first_name", "user__last_name", "batch__course__name", "batch__batch_no"]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        if self.request.user.is_staff_role:
            center = self.request.user.center
            ctx["title"] = "Applicants"
            ctx["subtitle"] = f"Applicants of {center.name}" if center else "Applicants of your training center"
        return ctx

    def row_actions(self, obj):
        if obj.status == Enrollment.PENDING:
            return [{"url": reverse("manage_enrollment_confirm", args=[obj.pk]), "label": "Confirm enrollment",
                     "icon": "bi-check-circle",
                     "confirm": f"Confirm {obj.user.full_display_name}'s enrollment in {obj.batch.course.name}?"}]
        return []


class EnrollmentCreate(ManageCreate):
    model, form_class = Enrollment, EnrollmentForm
    staff_allowed = True
    center_lookup, pass_user = "batch__center", True
    active, list_url_name, noun = "enrollments", "manage_enrollments", "Enrollment"


class EnrollmentUpdate(ManageUpdate):
    model, form_class = Enrollment, EnrollmentForm
    staff_allowed = True
    center_lookup, pass_user = "batch__center", True
    active, list_url_name, noun = "enrollments", "manage_enrollments", "Enrollment"


class EnrollmentDelete(ManageDelete):
    model, list_url_name, noun = Enrollment, "manage_enrollments", "Enrollment"
    center_lookup = "batch__center"


class EnrollmentConfirm(AdminOnlyMixin, View):
    """Awaiting -> Enrolled (the applicant is notified by Enrollment.save)."""

    staff_allowed = True
    center_lookup = "batch__center"

    def get(self, request, pk):
        return redirect("manage_enrollments")

    def post(self, request, pk):
        enrollment = get_object_or_404(self.scoped(Enrollment.objects.select_related("user", "batch__course")), pk=pk)
        if enrollment.status == Enrollment.PENDING:
            enrollment.status = Enrollment.ENROLLED
            enrollment.save()
            messages.success(request, f"{enrollment.user.full_display_name}'s enrollment was confirmed.")
        else:
            messages.error(request, "Only awaiting enrollments can be confirmed.")
        return redirect("manage_enrollments")


# ----------------------------------------------------------------------- users


class UserList(ManageList):
    model = User
    active, prefix, list_url_name = "users", "user", "manage_users"
    title, subtitle, add_label = "Users", "Manage applicant, staff and administrator accounts", "Add User"
    columns = [
        ("Name", lambda o: o.full_display_name, None),
        ("Email", lambda o: o.email or "—", None),
        ("Mobile", lambda o: o.phone or "—", None),
        ("Role", lambda o: o.role_label, "status"),
        ("Training Center", lambda o: o.center.name if o.center else "—", None),
        ("Status", lambda o: "Active" if o.is_active else "Inactive", "status"),
    ]
    search_fields = ["first_name", "last_name", "email", "phone"]

    def get_queryset(self):
        qs = super().get_queryset().select_related("center")
        role = self.request.GET.get("role", "").strip()
        if role in dict(User.ROLE_CHOICES):
            qs = qs.filter(role=role)
        return qs.order_by("role", "first_name", "username")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["role_filter"] = self.request.GET.get("role", "")
        ctx["role_choices"] = User.ROLE_CHOICES
        # hide edit/delete/deactivate for accounts this administrator may not manage
        me = self.request.user
        for row, obj in zip(ctx["rows"], ctx["page_obj"].object_list):
            if not me.can_manage_account(obj):
                row["edit_url"] = row["delete_url"] = None
            elif obj.pk == me.pk:
                row["delete_url"] = None
        return ctx

    def row_actions(self, obj):
        me = self.request.user
        if obj.pk == me.pk or not me.can_manage_account(obj):
            return []
        if obj.is_active:
            return [{"url": reverse("manage_user_toggle", args=[obj.pk]), "label": "Deactivate", "icon": "bi-person-dash",
                     "confirm": f"Deactivate {obj.full_display_name}? They will no longer be able to log in."}]
        return [{"url": reverse("manage_user_toggle", args=[obj.pk]), "label": "Activate", "icon": "bi-person-check",
                 "confirm": f"Activate {obj.full_display_name}?"}]


class UserCreate(ManageCreate):
    model, form_class = User, UserCreateForm
    active, list_url_name, noun = "users", "manage_users", "User"

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["acting_user"] = self.request.user
        return kwargs


class UserUpdate(ManageUpdate):
    model, form_class = User, UserEditForm
    active, list_url_name, noun = "users", "manage_users", "User"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.is_admin_role:
            target = get_object_or_404(User, pk=kwargs["pk"])
            if not request.user.can_manage_account(target):
                messages.error(request, "Only a superuser can edit administrator accounts.")
                return redirect("manage_users")
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["acting_user"] = self.request.user
        return kwargs


class UserDelete(ManageDelete):
    model, list_url_name, noun = User, "manage_users", "User"

    def guard(self, request, obj):
        if obj.pk == request.user.pk:
            return "You cannot delete your own account."
        if not request.user.can_manage_account(obj):
            return "Only a superuser can delete administrator accounts."
        if Enrollment.objects.filter(user=obj).exists():
            return "This user has enrollment records. Deactivate the account instead."
        return None


class UserToggleActive(AdminOnlyMixin, View):
    """Deactivate / reactivate an account (deactivated users cannot log in)."""

    def get(self, request, pk):
        return redirect("manage_users")

    def post(self, request, pk):
        target = get_object_or_404(User, pk=pk)
        if target.pk == request.user.pk:
            messages.error(request, "You cannot deactivate your own account.")
        elif not request.user.can_manage_account(target):
            messages.error(request, "Only a superuser can change administrator accounts.")
        else:
            target.is_active = not target.is_active
            target.save(update_fields=["is_active"])
            state = "activated" if target.is_active else "deactivated"
            messages.success(request, f"{target.full_display_name}'s account was {state}.")
        return redirect("manage_users")


# --------------------------------------------------------------- announcements


class AnnouncementList(ManageList):
    model = Announcement
    staff_allowed = staff_can_delete = True
    center_lookup = "center"
    active, prefix, list_url_name = "notifications", "announcement", "manage_announcements"
    title, subtitle, add_label = "Announcements", "Post announcements and greetings for a training center (or everyone)", "New Post"
    queryset = Announcement.objects.select_related("center", "author").annotate(comment_total=Count("comments"))
    columns = [
        ("Title", "title", None),
        ("Type", "get_kind_display", None),
        ("Audience", lambda o: o.audience, None),
        ("Author", lambda o: o.author.full_display_name if o.author else "—", None),
        ("Comments", lambda o: o.comment_total if o.comments_enabled else "Off", None),
        ("Event Date", lambda o: fmt_date(o.event_date) or "—", None),
        ("Posted", lambda o: fmt_date(o.created_at), None),
    ]
    search_fields = ["title", "body"]

    def row_actions(self, obj):
        return [{"url": reverse("manage_announcement_comments", args=[obj.pk]), "label": "Comments", "icon": "bi-chat-dots", "link": True}]


class AnnouncementCreate(ManageCreate):
    model, form_class = Announcement, AnnouncementForm
    staff_allowed = True
    center_lookup, pass_user = "center", True
    active, list_url_name, noun = "notifications", "manage_announcements", "Announcement"

    def form_valid(self, form):
        form.instance.author = self.request.user
        response = super().form_valid(form)
        post = self.object
        recipients = list(post.recipients())
        Notification.objects.bulk_create(
            [
                Notification(
                    user=u,
                    kind=Notification.ANNOUNCEMENT,
                    title=post.title,
                    message=post.body[:300],
                    announcement=post,
                )
                for u in recipients
            ]
        )
        messages.info(self.request, f"{len(recipients)} applicant{'s' if len(recipients) != 1 else ''} were notified.")
        return response


class AnnouncementUpdate(ManageUpdate):
    model, form_class = Announcement, AnnouncementForm
    staff_allowed = True
    center_lookup, pass_user = "center", True
    active, list_url_name, noun = "notifications", "manage_announcements", "Announcement"


class AnnouncementDelete(ManageDelete):
    model, list_url_name, noun = Announcement, "manage_announcements", "Announcement"
    staff_allowed = True
    center_lookup = "center"


class AnnouncementComments(AdminOnlyMixin, View):
    """Read, answer and moderate the comments under one post."""

    staff_allowed = True
    center_lookup = "center"

    def _post(self, pk):
        return get_object_or_404(self.scoped(Announcement.objects.select_related("center", "author")), pk=pk)

    def _render(self, request, post, form, status=200):
        return render(
            request,
            "manage/comments.html",
            {"active": "notifications", "post": post, "comments": post.comments.select_related("user"), "form": form},
            status=status,
        )

    def get(self, request, pk):
        return self._render(request, self._post(pk), CommentForm())

    def post(self, request, pk):
        post = self._post(pk)
        form = CommentForm(request.POST)
        if not form.is_valid():
            return self._render(request, post, form, 400)
        AnnouncementComment.objects.create(announcement=post, user=request.user, body=form.cleaned_data["body"])
        messages.success(request, "Your reply was posted.")
        return redirect("manage_announcement_comments", pk=pk)


class CommentDelete(AdminOnlyMixin, View):
    staff_allowed = True
    center_lookup = "announcement__center"

    def get(self, request, pk):
        return redirect("manage_announcements")

    def post(self, request, pk):
        comment = get_object_or_404(self.scoped(AnnouncementComment.objects.all()), pk=pk)
        post_id = comment.announcement_id
        comment.delete()
        messages.success(request, "Comment removed.")
        return redirect("manage_announcement_comments", pk=post_id)


@manage_required
def calendar_view(request):
    return render(
        request,
        "manage/calendar.html",
        {
            "active": "calendar",
            "centers": request.user.managed_centers().filter(status="active"),
            "categories": CourseCategory.objects.all(),
        },
    )


# ------------------------------------------------------------------- dashboard


@manage_required
def dashboard(request):
    user = request.user
    notice = ""
    if user.is_staff_role:
        if not user.center_id:
            notice = "Your account is not assigned to a training center yet. Please ask an administrator."
        # Staff only see numbers for the training center they are assigned to.
        batches = Batch.objects.filter(center__in=user.managed_centers())
        enrollments = Enrollment.objects.filter(batch__center__in=user.managed_centers())
        stats = [
            ("Courses", Course.objects.filter(pk__in=batches.values("course")).count(), "bi-book"),
            ("Open Batches", batches.filter(status__in=Batch.ENROLLABLE).count(), "bi-calendar3"),
            ("Training Centers", user.managed_centers().count(), "bi-bank"),
            ("Enrollments", enrollments.exclude(status="withdrawn").count(), "bi-people"),
            ("Awaiting Approval", enrollments.filter(status="pending").count(), "bi-hourglass-split"),
            ("Applicants", enrollments.values("user").distinct().count(), "bi-person-check"),
        ]
    else:
        enrollments = Enrollment.objects.all()
        stats = [
            ("Courses", Course.objects.count(), "bi-book"),
            ("Open Batches", Batch.objects.filter(status__in=Batch.ENROLLABLE).count(), "bi-calendar3"),
            ("Training Centers", TrainingCenter.objects.count(), "bi-bank"),
            ("Enrollments", enrollments.exclude(status="withdrawn").count(), "bi-people"),
            ("Awaiting Approval", enrollments.filter(status="pending").count(), "bi-hourglass-split"),
            ("Applicant Accounts", User.objects.filter(role=User.ROLE_USER).count(), "bi-person-check"),
        ]
    recent = enrollments.select_related("user", "batch__course", "batch__center")[:5]
    return render(
        request,
        "manage/dashboard.html",
        {
            "active": "dashboard",
            "stats": stats,
            "recent": recent,
            "notice": notice,
            "search_action": reverse("manage_batches" if user.is_staff_role else "manage_courses"),
        },
    )


# --------------------------------------------------------------------- reports

REPORTS = [
    ("enrollment", "Enrollment Report", "View total enrollments by course and period", "bi-graph-up"),
    ("course-availability", "Course Availability Report", "Check available courses and batches", "bi-calendar3"),
    ("batch", "Batch Report", "View batch details and status", "bi-file-earmark-text"),
    ("training-center", "Training Center Report", "View center statistics", "bi-bank"),
    ("monthly", "Monthly Summary", "Enrollment summary per month", "bi-pie-chart"),
]


@admin_required
def reports(request):
    return render(
        request,
        "manage/reports.html",
        {
            "active": "reports",
            "reports": REPORTS,
            "search_action": reverse("manage_courses"),
        },
    )


def _report_rows(slug):
    if slug == "enrollment":
        header = ["Student", "Course", "Training Center", "Batch", "Enrollment Date", "Status"]
        qs = Enrollment.objects.select_related("user", "batch__course", "batch__center")
        rows = [
            [e.user.full_display_name, e.batch.course.full_name, e.batch.center.name, e.batch.batch_no,
             e.enrolled_on.isoformat(), e.get_status_display()]
            for e in qs
        ]
    elif slug == "course-availability":
        header = ["Course", "NC Level", "Category", "Open Batches", "Slots Left"]
        rows = []
        for c in Course.objects.filter(is_active=True).select_related("category"):
            open_batches = [b for b in c.batches.all() if b.is_open]
            rows.append([c.name, c.nc_level, c.category.name, len(open_batches), sum(b.slots_left for b in open_batches)])
    elif slug == "batch":
        header = ["Batch No.", "Course", "Training Center", "Start", "End", "Slots", "Enrolled", "Status"]
        rows = [
            [b.batch_no, b.course.full_name, b.center.name, b.start_date.isoformat(), b.end_date.isoformat(),
             b.slots, b.taken_slots, b.get_status_display()]
            for b in Batch.objects.select_related("course", "center")
        ]
    elif slug == "training-center":
        header = ["Center", "Address", "Status", "Batches", "Active Enrollments"]
        rows = [
            [c.name, c.address, c.get_status_display(), c.batches.count(),
             Enrollment.objects.filter(batch__center=c).exclude(status="withdrawn").count()]
            for c in TrainingCenter.objects.all()
        ]
    elif slug == "monthly":
        header = ["Month", "Enrollments"]
        counts = Counter(e.enrolled_on.strftime("%Y-%m") for e in Enrollment.objects.exclude(status="withdrawn"))
        rows = [[m, counts[m]] for m in sorted(counts)]
    else:
        raise Http404
    return header, rows


@admin_required
def report_csv(request, slug):
    header, rows = _report_rows(slug)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="tesda-{slug}-{timezone.localdate()}.csv"'
    response.write("﻿")  # BOM so Excel opens UTF-8 correctly
    writer = csv.writer(response)
    writer.writerow(header)
    writer.writerows(rows)
    return response


# -------------------------------------------------------------------- settings


@admin_required
def settings_view(request):
    tab = request.GET.get("tab", "general")
    setting = SiteSetting.load()
    form_classes = {"general": GeneralSettingsForm, "notifications": NotificationSettingsForm}
    form = None
    if tab in form_classes:
        form = form_classes[tab](request.POST or None, instance=setting)
        if request.method == "POST" and form.is_valid():
            form.save()
            messages.success(request, "Settings saved successfully.")
            return redirect(f"{reverse('manage_settings')}?tab={tab}")
    return render(
        request,
        "manage/settings.html",
        {"active": "settings", "tab": tab, "form": form, "search_action": reverse("manage_courses")},
    )


@admin_required
def backup(request):
    buffer = StringIO()
    call_command("dumpdata", "core", indent=2, natural_foreign=True, stdout=buffer)
    response = HttpResponse(buffer.getvalue(), content_type="application/json")
    response["Content-Disposition"] = f'attachment; filename="tesda-backup-{timezone.localdate()}.json"'
    return response
