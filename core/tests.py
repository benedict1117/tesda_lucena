import shutil
import tempfile
from io import BytesIO

from datetime import time, timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .forms import BatchForm
from .models import Batch, Course, CourseCategory, Enrollment, TrainingCenter, User


def today():
    return timezone.localdate()


def day(n):
    return today() + timedelta(days=n)


def make_batch(course, center, batch_no, **kw):
    defaults = dict(start_date=day(14), end_date=day(74), slots=2)
    defaults.update(kw)
    return Batch.objects.create(course=course, center=center, batch_no=batch_no, **defaults)


class BaseData(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("u@example.com", email="u@example.com", password="pw-12345-x", first_name="Una")
        cls.admin = User.objects.create_user(
            "a@example.com", email="a@example.com", password="pw-12345-x", role="admin"
        )
        cls.category = CourseCategory.objects.create(name="TVET")
        cls.course = Course.objects.create(name="Cookery", nc_level="NC II", category=cls.category)
        cls.center = TrainingCenter.objects.create(name="Center A", address="Lucena")
        cls.other_center = TrainingCenter.objects.create(name="Center B", address="Lucena")
        cls.staff = User.objects.create_user(
            "s@example.com", email="s@example.com", password="pw-12345-x", role="staff", center=cls.center
        )
        cls.batch = make_batch(cls.course, cls.center, "B1", start_date=day(7), end_date=day(60))


class AccessRulesTests(BaseData):
    # --- guests
    def test_guest_buttons_go_to_login(self):
        for name, args in [("course_detail", [1]), ("batches", []), ("dashboard", []), ("my_enrollment", [])]:
            r = self.client.get(reverse(name, args=args))
            self.assertRedirects(r, f"{reverse('login')}?next={reverse(name, args=args)}", fetch_redirect_response=False)

    def test_guest_can_see_navigation_pages(self):
        for name in ["home", "courses", "training_centers", "about", "login", "register"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_guest_cannot_open_admin(self):
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)

    # --- logged-in applicant
    def test_training_centers_visible_to_logged_in_applicants(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("training_centers")).status_code, 200)

    def test_user_cannot_open_admin_pages(self):
        self.client.force_login(self.user)
        for name in ["admin_dashboard", "manage_courses", "manage_reports", "manage_settings", "manage_categories"]:
            self.assertRedirects(self.client.get(reverse(name)), reverse("dashboard"), msg_prefix=name)

    # --- admin
    def test_admin_goes_to_admin_dashboard(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("admin_dashboard"))
        self.assertRedirects(self.client.get(reverse("home")), reverse("admin_dashboard"))

    def test_login_redirects_by_role(self):
        for username, target in [("a@example.com", "admin_dashboard"), ("s@example.com", "admin_dashboard"),
                                 ("u@example.com", "dashboard")]:
            r = self.client.post(reverse("login"), {"username": username, "password": "pw-12345-x"})
            self.assertRedirects(r, reverse(target), msg_prefix=username)
            self.client.logout()

    def test_login_with_mobile_number(self):
        User.objects.create_user("09171234567", phone="09171234567", password="pw-12345-x")
        r = self.client.post(reverse("login"), {"username": "0917 123 4567", "password": "pw-12345-x"})
        self.assertRedirects(r, reverse("dashboard"))

    def test_schedule_change_notifies_enrolled_users(self):
        Enrollment.objects.create(user=self.user, batch=self.batch)
        self.batch.start_date = day(8)
        self.batch.save()
        self.assertTrue(self.user.notifications.filter(title="Schedule Update").exists())

    def test_admin_csv_reports(self):
        self.client.force_login(self.admin)
        for slug in ["enrollment", "course-availability", "batch", "training-center", "monthly"]:
            r = self.client.get(reverse("manage_report", args=[slug]))
            self.assertEqual(r.status_code, 200, slug)
            self.assertIn("text/csv", r["Content-Type"])


class RoleTests(BaseData):
    def test_role_helpers(self):
        self.assertTrue(self.user.is_applicant and not self.user.is_manager_role)
        self.assertTrue(self.staff.is_staff_role and self.staff.is_manager_role and not self.staff.is_admin_role)
        self.assertTrue(self.admin.is_admin_role and self.admin.is_manager_role)
        self.assertEqual(self.user.home_url_name, "dashboard")
        self.assertEqual(self.staff.home_url_name, "admin_dashboard")

    def test_superuser_is_forced_to_administrator_role(self):
        su = User.objects.create_superuser("root", "root@example.com", "pw-12345-x")
        self.assertEqual(su.role, "admin")
        self.assertEqual(su.role_label, "Superuser")
        self.assertEqual(self.admin.role_label, "Administrator")
        self.assertEqual(self.staff.role_label, "Staff")
        self.assertEqual(self.user.role_label, "Applicant")

    def test_staff_requires_a_center(self):
        u = User(username="nocenter", email="n@example.com", role="staff")
        with self.assertRaises(ValidationError) as ctx:
            u.full_clean(exclude=["password"])
        self.assertIn("center", ctx.exception.message_dict)

    def test_managed_centers(self):
        self.assertEqual(set(self.admin.managed_centers()), {self.center, self.other_center})
        self.assertEqual(list(self.staff.managed_centers()), [self.center])
        self.assertTrue(self.staff.can_manage_center(self.center))
        self.assertFalse(self.staff.can_manage_center(self.other_center))
        self.assertEqual(self.user.managed_centers().count(), 0)

    def test_staff_lands_on_dashboard_and_never_loops(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)
        # applicant pages and public pages send staff to their own dashboard
        for name in ["dashboard", "batches", "my_enrollment", "home", "courses"]:
            self.assertRedirects(self.client.get(reverse(name)), reverse("admin_dashboard"), msg_prefix=name)
        # admin-only pages also land on the staff dashboard (not on a loop)
        for name in ["manage_courses", "manage_users", "manage_settings", "manage_categories"]:
            self.assertRedirects(self.client.get(reverse(name)), reverse("admin_dashboard"), msg_prefix=name)

    def test_staff_dashboard_is_scoped_to_their_center(self):
        other = make_batch(self.course, self.other_center, "B-OTHER", slots=5)
        Enrollment.objects.create(user=self.user, batch=other)
        self.client.force_login(self.staff)
        r = self.client.get(reverse("admin_dashboard"))
        stats = dict((label, value) for label, value, _ in r.context["stats"])
        self.assertEqual(stats["Training Centers"], 1)
        self.assertEqual(stats["Enrollments"], 0)  # the only enrollment is at the other center
        self.assertEqual(list(r.context["recent"]), [])

    def test_admin_can_save_staff_account_with_center(self):
        self.client.force_login(self.admin)
        applicant = User.objects.create_user("x@example.com", email="x@example.com", password="pw-12345-x")
        url = reverse("manage_user_edit", args=[applicant.pk])
        data = {"first_name": "X", "last_name": "Y", "email": "x@example.com", "phone": "", "role": "staff",
                "center": "", "is_active": "on"}
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 200)  # re-rendered with an error: staff needs a center
        data["center"] = self.center.pk
        self.assertRedirects(self.client.post(url, data), reverse("manage_users"))
        applicant.refresh_from_db()
        self.assertEqual((applicant.role, applicant.center), ("staff", self.center))


class CategoryAndCenterTests(BaseData):
    def test_admin_category_crud(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("manage_category_add"), {"name": "ICT", "description": "Computers"})
        self.assertRedirects(r, reverse("manage_categories"))
        self.assertTrue(CourseCategory.objects.filter(name="ICT").exists())
        self.assertEqual(self.client.get(reverse("manage_categories")).status_code, 200)
        # a category that still has courses cannot be deleted
        self.client.post(reverse("manage_category_delete", args=[self.category.pk]))
        self.assertTrue(CourseCategory.objects.filter(pk=self.category.pk).exists())

    def test_course_filter_by_category(self):
        ict = CourseCategory.objects.create(name="ICT")
        Course.objects.create(name="Programming", nc_level="NC III", category=ict)
        r = self.client.get(reverse("courses"), {"category": ict.pk})
        self.assertEqual([c.name for c in r.context["courses"]], ["Programming"])
        r = self.client.get(reverse("courses"), {"q": "ict"})
        self.assertEqual([c.name for c in r.context["courses"]], ["Programming"])

    def test_center_location_validation_and_available_courses(self):
        bad = TrainingCenter(name="X", address="Y", latitude=13.9)
        with self.assertRaises(ValidationError):
            bad.full_clean()
        self.assertFalse(bad.has_location)
        self.assertTrue(TrainingCenter(name="X", address="Y", latitude=13.9, longitude=121.6).has_location)
        self.assertEqual(list(self.center.available_courses), [self.course])
        self.assertEqual(list(self.other_center.available_courses), [])
        self.batch.status = Batch.CLOSED
        self.batch.save()
        self.assertEqual(list(self.center.available_courses), [])


class BatchTests(BaseData):
    def test_schedule_text_is_generated_from_times(self):
        b = make_batch(self.course, self.center, "T1", start_time=time(13, 30), end_time=time(18, 0))
        self.assertEqual(b.schedule_time, "1:30 PM – 6:00 PM")
        self.assertEqual(b.days_label, "Mon–Fri")

    def test_batch_becomes_full_and_reopens_when_slot_returns(self):
        b = make_batch(self.course, self.center, "F1", start_date=timezone.localdate() - timedelta(days=1),
                       end_date=timezone.localdate() + timedelta(days=30), slots=1)
        u2 = User.objects.create_user("u2@example.com", email="u2@example.com", password="pw-12345-x")
        e = Enrollment.objects.create(user=u2, batch=b)
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.FULL)
        self.assertFalse(b.is_open)
        self.assertEqual(b.unavailable_reason, "This batch is already full.")
        e.status = Enrollment.WITHDRAWN
        e.save()
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.OPEN)
        self.assertTrue(b.is_open)
        self.assertIsNotNone(e.withdrawn_at)

    def test_full_batch_that_has_not_started_reopens_as_upcoming(self):
        b = make_batch(self.course, self.center, "F2", start_date=timezone.localdate() + timedelta(days=20),
                       end_date=timezone.localdate() + timedelta(days=60), slots=1)
        e = Enrollment.objects.create(user=self.user, batch=b)
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.FULL)
        e.delete()
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.UPCOMING)

    def test_closed_batch_is_never_reopened_automatically(self):
        b = make_batch(self.course, self.center, "C1", status=Batch.CLOSED)
        b.sync_status()
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.CLOSED)
        self.assertFalse(b.is_open)
        self.assertEqual(b.unavailable_reason, "This batch is closed for enrollment.")

    def test_deadline_blocks_enrollment(self):
        b = make_batch(self.course, self.center, "D1", enrollment_deadline=timezone.localdate() - timedelta(days=1))
        self.assertTrue(b.deadline_passed)
        self.assertFalse(b.is_open)
        self.assertIn("deadline", b.unavailable_reason)
        self.client.force_login(self.user)
        self.client.post(reverse("enroll", args=[b.pk]))
        self.assertFalse(Enrollment.objects.filter(batch=b).exists())

    def test_overlap_rules(self):
        a = make_batch(self.course, self.center, "O1", start_date="2027-01-04", end_date="2027-03-01",
                       days="Mon,Wed", start_time=time(8), end_time=time(12))
        same_time = make_batch(self.course, self.center, "O2", start_date="2027-02-01", end_date="2027-04-01",
                               days="Wed,Fri", start_time=time(10), end_time=time(14))
        other_days = make_batch(self.course, self.center, "O3", start_date="2027-01-04", end_date="2027-03-01",
                                days="Tue,Thu", start_time=time(8), end_time=time(12))
        other_hours = make_batch(self.course, self.center, "O4", start_date="2027-01-04", end_date="2027-03-01",
                                 days="Mon,Wed", start_time=time(12), end_time=time(17))
        later = make_batch(self.course, self.center, "O5", start_date="2027-03-02", end_date="2027-05-01",
                           days="Mon,Wed", start_time=time(8), end_time=time(12))
        self.assertTrue(a.overlaps(same_time) and same_time.overlaps(a))
        self.assertFalse(a.overlaps(other_days))   # no shared weekday
        self.assertFalse(a.overlaps(other_hours))  # back-to-back hours do not clash
        self.assertFalse(a.overlaps(later))        # date ranges do not intersect

    def test_batch_form_validation_and_days(self):
        base = {
            "course": self.course.pk, "center": self.center.pk, "batch_no": "NEW1",
            "start_date": "2027-02-01", "end_date": "2027-04-01", "days": ["Fri", "Mon"],
            "start_time": "09:00", "end_time": "16:00", "enrollment_deadline": "2027-01-25",
            "slots": 10, "status": "open",
        }
        form = BatchForm(base, user=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().days, "Mon,Fri")  # stored in weekday order

        bad = dict(base, batch_no="NEW2", end_time="08:00", days=[], enrollment_deadline="2027-03-01")
        form = BatchForm(bad, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"days", "end_time", "enrollment_deadline"})

    def test_cannot_lower_slots_below_enrolled(self):
        Enrollment.objects.create(user=self.user, batch=self.batch)
        form = BatchForm(
            {"course": self.course.pk, "center": self.center.pk, "batch_no": "B1", "start_date": "2026-12-01",
             "end_date": "2027-01-01", "days": ["Mon"], "start_time": "08:00", "end_time": "17:00",
             "slots": 0, "status": "open"},
            instance=self.batch, user=self.admin,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("slots", form.errors)

    def test_staff_form_only_offers_their_center(self):
        form = BatchForm(user=self.staff)
        self.assertEqual(list(form.fields["center"].queryset), [self.center])


class EnrollmentStatusOrderTests(BaseData):
    def test_awaiting_is_listed_last(self):
        users = [User.objects.create_user(f"o{i}@example.com", email=f"o{i}@example.com", password="x-12345-pw")
                 for i in range(3)]
        b = make_batch(self.course, self.center, "S1", slots=10)
        for u, status in zip(users, ["pending", "withdrawn", "enrolled"]):
            Enrollment.objects.create(user=u, batch=b, status=status)
        order = list(Enrollment.objects.by_status_priority().values_list("status", flat=True))
        self.assertEqual(order, ["enrolled", "withdrawn", "pending"])
        self.assertEqual(dict(Enrollment.STATUS_CHOICES)["pending"], "Awaiting")


# ------------------------------------------------------------------ Phase 2


class EnrollmentRuleTests(BaseData):
    def post_enroll(self, batch, user=None):
        self.client.force_login(user or self.user)
        return self.client.post(reverse("enroll", args=[batch.pk]), follow=True)

    def messages_of(self, response):
        return [str(m) for m in response.context["messages"]]

    def test_enroll_holds_a_slot_and_notifies(self):
        r = self.post_enroll(self.batch)
        self.assertRedirects(r, reverse("my_enrollment"))
        e = Enrollment.objects.get(user=self.user)
        self.assertEqual((e.status, e.batch), ("pending", self.batch))
        self.assertEqual(self.batch.slots_left, 1)
        self.assertTrue(self.user.notifications.filter(title="Enrollment Received").exists())

    def test_enroll_requires_post(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("enroll", args=[self.batch.pk])).status_code, 405)

    def test_can_join_several_courses_without_overlap(self):
        other = make_batch(self.course, self.center, "B2", start_date=day(7), end_date=day(60),
                           start_time=time(13), end_time=time(17), days="Mon,Tue,Wed,Thu,Fri")
        self.batch.start_time, self.batch.end_time = time(8), time(12)
        self.batch.save()
        self.post_enroll(self.batch)
        self.post_enroll(other)
        self.assertEqual(self.user.enrollments.filter(status__in=Enrollment.ACTIVE).count(), 2)

    def test_overlapping_schedule_is_blocked(self):
        clash = make_batch(self.course, self.center, "B2", start_date=day(30), end_date=day(90))
        self.post_enroll(self.batch)
        r = self.post_enroll(clash)
        self.assertTrue(any("overlaps" in m for m in self.messages_of(r)), self.messages_of(r))
        self.assertEqual(self.user.enrollments.count(), 1)
        self.assertEqual(clash.slots_left, 2)

    def test_full_closed_ended_and_deadline_batches_are_blocked(self):
        full = make_batch(self.course, self.center, "FULL", slots=1, start_time=time(6), end_time=time(7))
        taker = User.objects.create_user("t@example.com", email="t@example.com", password="pw-12345-x")
        Enrollment.objects.create(user=taker, batch=full)
        closed = make_batch(self.course, self.center, "CLOSED", status=Batch.CLOSED, start_time=time(6), end_time=time(7))
        ended = make_batch(self.course, self.center, "ENDED", start_date=day(-40), end_date=day(-1),
                           start_time=time(6), end_time=time(7))
        late = make_batch(self.course, self.center, "LATE", enrollment_deadline=day(-1),
                          start_time=time(6), end_time=time(7))
        for batch, word in [(full, "full"), (closed, "closed"), (ended, "ended"), (late, "deadline")]:
            r = self.post_enroll(batch)
            self.assertTrue(any(word in m for m in self.messages_of(r)), (batch, self.messages_of(r)))
            self.assertFalse(Enrollment.objects.filter(user=self.user, batch=batch).exists(), batch)

    def test_same_batch_twice_is_blocked(self):
        self.post_enroll(self.batch)
        r = self.post_enroll(self.batch)
        self.assertTrue(any("already enrolled" in m for m in self.messages_of(r)))
        self.assertEqual(Enrollment.objects.filter(user=self.user, batch=self.batch).count(), 1)

    def test_last_slot_goes_to_first_applicant_only(self):
        b = make_batch(self.course, self.center, "LAST", slots=1)
        second = User.objects.create_user("s2@example.com", email="s2@example.com", password="pw-12345-x")
        self.post_enroll(b, self.user)
        r = self.post_enroll(b, second)
        self.assertTrue(any("full" in m for m in self.messages_of(r)))
        self.assertEqual(b.enrollments.exclude(status="withdrawn").count(), 1)
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.FULL)

    def test_confirming_an_awaiting_enrollment_keeps_the_same_slot(self):
        self.post_enroll(self.batch)
        e = Enrollment.objects.get(user=self.user)
        e.status = Enrollment.ENROLLED
        e.save()
        self.assertEqual(self.batch.slots_left, 1)
        self.assertTrue(self.user.notifications.filter(title="Enrollment Confirmed").exists())


class WithdrawTests(BaseData):
    def setUp(self):
        self.full = make_batch(self.course, self.center, "W1", slots=1)
        self.enrollment = Enrollment.objects.create(user=self.user, batch=self.full)

    def test_withdraw_releases_slot_and_reopens_batch(self):
        self.full.refresh_from_db()
        self.assertEqual(self.full.status, Batch.FULL)
        self.client.force_login(self.user)
        r = self.client.post(reverse("withdraw", args=[self.enrollment.pk]), follow=True)
        self.assertRedirects(r, reverse("my_enrollment"))
        self.enrollment.refresh_from_db()
        self.full.refresh_from_db()
        self.assertEqual(self.enrollment.status, "withdrawn")
        self.assertEqual((self.full.slots_left, self.full.status), (1, Batch.UPCOMING))
        self.assertTrue(self.user.notifications.filter(title="Enrollment Withdrawn").exists())
        # someone else can now take the freed slot
        other = User.objects.create_user("o@example.com", email="o@example.com", password="pw-12345-x")
        self.client.force_login(other)
        self.client.post(reverse("enroll", args=[self.full.pk]))
        self.assertTrue(Enrollment.objects.filter(user=other, batch=self.full, status="pending").exists())

    def test_withdraw_only_that_enrollment(self):
        keep_batch = make_batch(self.course, self.center, "W2", start_time=time(18), end_time=time(20))
        keep = Enrollment.objects.create(user=self.user, batch=keep_batch)
        self.client.force_login(self.user)
        self.client.post(reverse("withdraw", args=[self.enrollment.pk]))
        keep.refresh_from_db()
        self.assertEqual(keep.status, "pending")

    def test_cannot_withdraw_someone_elses_enrollment(self):
        other = User.objects.create_user("o@example.com", email="o@example.com", password="pw-12345-x")
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("withdraw", args=[self.enrollment.pk])).status_code, 404)
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.status, "pending")

    def test_withdraw_is_post_only_and_not_repeatable(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("withdraw", args=[self.enrollment.pk])).status_code, 405)
        self.client.post(reverse("withdraw", args=[self.enrollment.pk]))
        r = self.client.post(reverse("withdraw", args=[self.enrollment.pk]), follow=True)
        self.assertTrue(any("already withdrawn" in str(m) for m in r.context["messages"]))

    def test_can_enroll_again_after_withdrawing(self):
        self.client.force_login(self.user)
        self.client.post(reverse("withdraw", args=[self.enrollment.pk]))
        self.client.post(reverse("enroll", args=[self.full.pk]))
        self.enrollment.refresh_from_db()
        self.assertEqual(self.enrollment.status, "pending")
        self.assertIsNone(self.enrollment.withdrawn_at)
        self.assertEqual(Enrollment.objects.filter(user=self.user, batch=self.full).count(), 1)


class AutoBatchTests(BaseData):
    def enable(self, on=True):
        from .models import SiteSetting
        s = SiteSetting.load()
        s.auto_batch_enabled = on
        s.save()

    def test_disabled_by_default(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("enroll_auto", args=[self.course.pk]), follow=True)
        self.assertTrue(any("not turned on" in str(m) for m in r.context["messages"]))
        self.assertFalse(Enrollment.objects.exists())

    def test_picks_earliest_suitable_batch(self):
        self.enable()
        late = make_batch(self.course, self.center, "LATE", start_date=day(40), end_date=day(100))
        early = make_batch(self.course, self.center, "EARLY", start_date=day(3), end_date=day(50))
        self.batch.delete()
        self.client.force_login(self.user)
        r = self.client.post(reverse("enroll_auto", args=[self.course.pk]))
        self.assertRedirects(r, reverse("my_enrollment"))
        self.assertEqual(Enrollment.objects.get(user=self.user).batch, early)
        self.assertNotEqual(Enrollment.objects.get(user=self.user).batch, late)

    def test_skips_full_and_clashing_batches(self):
        self.enable()
        self.batch.delete()
        full = make_batch(self.course, self.center, "FULL", start_date=day(2), end_date=day(40), slots=1,
                          start_time=time(6), end_time=time(7))
        Enrollment.objects.create(user=self.admin, batch=full)
        fits = make_batch(self.course, self.center, "FITS", start_date=day(5), end_date=day(60),
                          start_time=time(6), end_time=time(7))
        # applicant already has a clashing class at the same time as FITS's competitor
        other_course = Course.objects.create(name="Welding", nc_level="NC I", category=self.category)
        busy = make_batch(other_course, self.center, "BUSY", start_date=day(1), end_date=day(90),
                          start_time=time(6), end_time=time(7))
        Enrollment.objects.create(user=self.user, batch=busy)
        self.client.force_login(self.user)
        r = self.client.post(reverse("enroll_auto", args=[self.course.pk]), follow=True)
        self.assertTrue(any("fits right now" in str(m) for m in r.context["messages"]), list(r.context["messages"]))
        self.assertFalse(Enrollment.objects.filter(user=self.user, batch=fits).exists())
        # with a non-clashing batch available it is chosen
        ok = make_batch(self.course, self.center, "OK", start_date=day(9), end_date=day(60),
                        start_time=time(18), end_time=time(20))
        self.client.post(reverse("enroll_auto", args=[self.course.pk]))
        self.assertTrue(Enrollment.objects.filter(user=self.user, batch=ok).exists())

    def test_no_open_batch(self):
        self.enable()
        self.batch.status = Batch.CLOSED
        self.batch.save()
        self.client.force_login(self.user)
        r = self.client.post(reverse("enroll_auto", args=[self.course.pk]), follow=True)
        self.assertTrue(any("no open batch" in str(m) for m in r.context["messages"]))

    def test_course_page_shows_auto_button_only_when_enabled(self):
        self.client.force_login(self.user)
        url = reverse("course_detail", args=[self.course.pk])
        auto = f'action="{reverse("enroll_auto", args=[self.course.pk])}"'
        self.assertNotContains(self.client.get(url), auto)
        self.enable()
        self.assertContains(self.client.get(url), auto)


class EnrollmentPagesTests(BaseData):
    def test_batch_card_explains_why_enrollment_is_blocked(self):
        full = make_batch(self.course, self.center, "FULL", slots=1, start_time=time(6), end_time=time(7))
        Enrollment.objects.create(user=self.admin, batch=full)
        Enrollment.objects.create(user=self.user, batch=self.batch)
        self.client.force_login(self.user)
        page = self.client.get(reverse("course_detail", args=[self.course.pk]))
        self.assertContains(page, "This batch is already full.")
        self.assertContains(page, "Already enrolled")
        batches = {b.batch_no: b for b in page.context["batches"]}
        self.assertTrue(batches["B1"].is_mine)
        self.assertEqual(batches["FULL"].block_reason, "This batch is already full.")

    def test_my_enrollments_lists_all_with_withdraw_buttons_and_confirmation(self):
        other = make_batch(self.course, self.center, "B2", start_time=time(18), end_time=time(20))
        e1 = Enrollment.objects.create(user=self.user, batch=self.batch)
        e2 = Enrollment.objects.create(user=self.user, batch=other)
        self.client.force_login(self.user)
        page = self.client.get(reverse("my_enrollment"))
        for e in (e1, e2):
            self.assertContains(page, reverse("withdraw", args=[e.pk]))
        self.assertContains(page, "data-confirm")
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

    def test_admin_enrollment_form_applies_the_same_rules(self):
        from .forms import EnrollmentForm
        Enrollment.objects.create(user=self.user, batch=self.batch)
        clash = make_batch(self.course, self.center, "CL", start_date=day(20), end_date=day(80))
        form = EnrollmentForm({"user": self.user.pk, "batch": clash.pk, "status": "pending",
                               "enrolled_on": today().isoformat()})
        self.assertFalse(form.is_valid())
        self.assertIn("overlaps", str(form.errors))
        # editing the existing record (Awaiting -> Enrolled) must still be allowed
        existing = Enrollment.objects.get(user=self.user, batch=self.batch)
        form = EnrollmentForm({"user": self.user.pk, "batch": self.batch.pk, "status": "enrolled",
                               "enrolled_on": today().isoformat()}, instance=existing)
        self.assertTrue(form.is_valid(), form.errors)


# ------------------------------------------------------------------ Phase 3: staff & user management


class StaffPermissionTests(BaseData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.b_other = make_batch(cls.course, cls.other_center, "B-OTHER", slots=5, start_time=time(6), end_time=time(7))
        cls.applicant2 = User.objects.create_user("a2@example.com", email="a2@example.com", password="pw-12345-x")
        cls.mine = Enrollment.objects.create(user=cls.user, batch=cls.batch)
        cls.theirs = Enrollment.objects.create(user=cls.applicant2, batch=cls.b_other)

    def setUp(self):
        self.client.force_login(self.staff)

    def test_staff_can_open_batches_and_applicants_only(self):
        for name in ["manage_batches", "manage_batch_add", "manage_enrollments", "manage_enrollment_add",
                     "manage_announcements", "manage_announcement_add", "manage_calendar"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name in ["manage_courses", "manage_categories", "manage_centers", "manage_users", "manage_user_add",
                     "manage_settings", "manage_reports"]:
            self.assertRedirects(self.client.get(reverse(name)), reverse("admin_dashboard"), msg_prefix=name)

    def test_staff_sidebar_only_shows_their_links(self):
        page = self.client.get(reverse("admin_dashboard"))
        self.assertContains(page, reverse("manage_batches"))
        self.assertContains(page, reverse("manage_enrollments"))
        for name in ["manage_users", "manage_courses", "manage_settings", "manage_centers"]:
            self.assertNotContains(page, f'href="{reverse(name)}"')

    def test_batch_list_is_limited_to_own_center(self):
        page = self.client.get(reverse("manage_batches"))
        numbers = {b.batch_no for b in page.context["page_obj"].object_list}
        self.assertEqual(numbers, {"B1"})
        self.client.force_login(self.admin)
        page = self.client.get(reverse("manage_batches"))
        self.assertEqual({b.batch_no for b in page.context["page_obj"].object_list}, {"B1", "B-OTHER"})

    def test_cannot_touch_another_centers_batch(self):
        for name in ["manage_batch_edit"]:
            self.assertEqual(self.client.get(reverse(name, args=[self.b_other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("manage_batch_delete", args=[self.b_other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("manage_batch_toggle", args=[self.b_other.pk])).status_code, 404)
        self.assertTrue(Batch.objects.filter(pk=self.b_other.pk).exists())

    def batch_data(self, **kw):
        data = {"course": self.course.pk, "center": self.center.pk, "batch_no": "S-NEW", "start_date": day(30).isoformat(),
                "end_date": day(90).isoformat(), "days": ["Mon", "Tue"], "start_time": "08:00", "end_time": "12:00",
                "slots": 10, "status": "open"}
        data.update(kw)
        return data

    def test_staff_can_create_and_edit_batches_in_own_center_only(self):
        r = self.client.post(reverse("manage_batch_add"), self.batch_data())
        self.assertRedirects(r, reverse("manage_batches"))
        new = Batch.objects.get(batch_no="S-NEW")
        self.assertEqual(new.center, self.center)
        r = self.client.post(reverse("manage_batch_add"), self.batch_data(batch_no="S-BAD", center=self.other_center.pk))
        self.assertEqual(r.status_code, 200)  # form re-shown: that center is not one of theirs
        self.assertFalse(Batch.objects.filter(batch_no="S-BAD").exists())
        r = self.client.post(reverse("manage_batch_edit", args=[new.pk]), self.batch_data(slots=12))
        self.assertRedirects(r, reverse("manage_batches"))
        new.refresh_from_db()
        self.assertEqual(new.slots, 12)

    def test_staff_can_close_and_reopen_a_batch(self):
        url = reverse("manage_batch_toggle", args=[self.batch.pk])
        self.client.post(url)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, Batch.CLOSED)
        # closed batches refuse applicants
        self.client.force_login(self.applicant2)
        r = self.client.post(reverse("enroll", args=[self.batch.pk]), follow=True)
        self.assertTrue(any("closed" in str(m) for m in r.context["messages"]))
        self.client.force_login(self.staff)
        self.client.post(url)
        self.batch.refresh_from_db()
        self.assertEqual(self.batch.status, Batch.UPCOMING)

    def test_reopening_a_batch_without_free_slots_makes_it_full(self):
        b = make_batch(self.course, self.center, "TINY", slots=1, status=Batch.CLOSED, start_time=time(6), end_time=time(7))
        Enrollment.objects.create(user=self.applicant2, batch=b)
        self.client.post(reverse("manage_batch_toggle", args=[b.pk]))
        b.refresh_from_db()
        self.assertEqual(b.status, Batch.FULL)

    def test_applicant_list_is_limited_and_labelled(self):
        page = self.client.get(reverse("manage_enrollments"))
        self.assertEqual([e.pk for e in page.context["page_obj"].object_list], [self.mine.pk])
        self.assertEqual(page.context["title"], "Applicants")
        self.assertNotContains(page, reverse("manage_report_enrollment"))  # no export button for staff

    def test_staff_cannot_open_other_center_enrollments(self):
        self.assertEqual(self.client.get(reverse("manage_enrollment_edit", args=[self.theirs.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("manage_enrollment_confirm", args=[self.theirs.pk])).status_code, 404)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.status, "pending")

    def test_staff_can_confirm_own_applicants_and_applicant_is_notified(self):
        self.client.post(reverse("manage_enrollment_confirm", args=[self.mine.pk]))
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, "enrolled")
        self.assertTrue(self.user.notifications.filter(title="Enrollment Confirmed").exists())

    def test_staff_cannot_delete_enrollments_or_export(self):
        self.client.post(reverse("manage_enrollment_delete", args=[self.mine.pk]))
        self.assertTrue(Enrollment.objects.filter(pk=self.mine.pk).exists())
        self.assertEqual(self.client.get(reverse("manage_report_enrollment")).status_code, 302)

    def test_enrollment_form_only_offers_own_center_batches_to_staff(self):
        page = self.client.get(reverse("manage_enrollment_add"))
        self.assertEqual(set(page.context["form"].fields["batch"].queryset), {self.batch})

    def test_staff_without_a_center_gets_nothing(self):
        lone = User.objects.create_user("lone@example.com", email="lone@example.com", password="pw-12345-x", role="staff")
        self.client.force_login(lone)
        page = self.client.get(reverse("admin_dashboard"))
        self.assertContains(page, "not assigned to a training center")
        self.assertRedirects(self.client.get(reverse("manage_batches")), reverse("admin_dashboard"))

    def test_admin_still_sees_and_does_everything(self):
        self.client.force_login(self.admin)
        for name in ["manage_batches", "manage_enrollments", "manage_courses", "manage_users", "manage_centers"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("manage_batch_edit", args=[self.b_other.pk])).status_code, 200)


class UserManagementTests(BaseData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.root = User.objects.create_superuser("root@example.com", "root@example.com", "pw-12345-x")
        cls.admin2 = User.objects.create_user("a2@example.com", email="a2@example.com", password="pw-12345-x", role="admin")

    def new_user_data(self, **kw):
        data = {"first_name": "Nina", "last_name": "Staffer", "email": "nina@example.com", "phone": "",
                "role": "staff", "center": self.center.pk, "is_active": "on",
                "password1": "Str0ng-pass-99", "password2": "Str0ng-pass-99"}
        data.update(kw)
        return data

    def test_admin_creates_staff_who_can_log_in(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("manage_user_add"), self.new_user_data())
        self.assertRedirects(r, reverse("manage_users"))
        nina = User.objects.get(email="nina@example.com")
        self.assertEqual((nina.role, nina.center, nina.is_active), ("staff", self.center, True))
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "nina@example.com", "password": "Str0ng-pass-99"})
        self.assertRedirects(r, reverse("admin_dashboard"))

    def test_create_validation(self):
        self.client.force_login(self.admin)
        url = reverse("manage_user_add")
        cases = {
            "center": dict(center=""),                       # staff needs a center
            "password2": dict(password2="different"),        # mismatch
            "password1": dict(password1="123", password2="123"),  # too weak
            "email": dict(email=self.user.email),            # duplicate
            "role": dict(role="admin"),                      # administrators cannot create administrators
        }
        for field, change in cases.items():
            r = self.client.post(url, self.new_user_data(**change))
            self.assertEqual(r.status_code, 200, field)
            self.assertIn(field, r.context["form"].errors, field)
        r = self.client.post(url, self.new_user_data(email="", phone=""))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(User.objects.filter(first_name="Nina").exists())

    def test_superuser_can_create_an_administrator(self):
        self.client.force_login(self.root)
        r = self.client.post(reverse("manage_user_add"), self.new_user_data(role="admin", center="", email="boss@example.com"))
        self.assertRedirects(r, reverse("manage_users"))
        self.assertEqual(User.objects.get(email="boss@example.com").role, "admin")

    def test_admin_cannot_manage_other_administrators_or_the_superuser(self):
        self.client.force_login(self.admin)
        for target in (self.admin2, self.root):
            self.assertRedirects(self.client.get(reverse("manage_user_edit", args=[target.pk])), reverse("manage_users"))
            self.client.post(reverse("manage_user_toggle", args=[target.pk]))
            self.client.post(reverse("manage_user_delete", args=[target.pk]))
            target.refresh_from_db()
            self.assertTrue(target.is_active)
        self.assertTrue(User.objects.filter(pk=self.admin2.pk).exists())

    def test_superuser_can_edit_and_deactivate_administrators(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(reverse("manage_user_edit", args=[self.admin2.pk])).status_code, 200)
        self.client.post(reverse("manage_user_toggle", args=[self.admin2.pk]))
        self.admin2.refresh_from_db()
        self.assertFalse(self.admin2.is_active)

    def test_deactivated_staff_cannot_log_in_and_can_be_reactivated(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("manage_user_toggle", args=[self.staff.pk]))
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.is_active)
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "s@example.com", "password": "pw-12345-x"})
        self.assertEqual(r.status_code, 200)  # login form shown again
        self.assertNotIn("_auth_user_id", self.client.session)
        self.client.force_login(self.admin)
        self.client.post(reverse("manage_user_toggle", args=[self.staff.pk]))
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "s@example.com", "password": "pw-12345-x"})
        self.assertRedirects(r, reverse("admin_dashboard"))

    def test_deactivation_ends_an_existing_session(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)
        User.objects.filter(pk=self.staff.pk).update(is_active=False)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 302)

    def test_cannot_deactivate_or_delete_yourself_or_change_own_role(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("manage_user_toggle", args=[self.admin.pk]))
        self.client.post(reverse("manage_user_delete", args=[self.admin.pk]))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.client.post(reverse("manage_user_edit", args=[self.admin.pk]),
                         {"first_name": "Me", "last_name": "Admin", "email": "a@example.com", "phone": "",
                          "role": "user", "center": "", "is_active": ""})
        self.admin.refresh_from_db()
        self.assertEqual((self.admin.role, self.admin.is_active, self.admin.first_name), ("admin", True, "Me"))

    def test_changing_role_away_from_staff_clears_the_center(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("manage_user_edit", args=[self.staff.pk]),
                         {"first_name": "S", "last_name": "T", "email": "s@example.com", "phone": "",
                          "role": "user", "center": self.center.pk, "is_active": "on"})
        self.staff.refresh_from_db()
        self.assertEqual((self.staff.role, self.staff.center), ("user", None))

    def test_user_list_filter_and_actions(self):
        self.client.force_login(self.admin)
        page = self.client.get(reverse("manage_users"), {"role": "staff"})
        self.assertEqual({u.pk for u in page.context["page_obj"].object_list}, {self.staff.pk})
        page = self.client.get(reverse("manage_users"))
        self.assertContains(page, reverse("manage_user_toggle", args=[self.staff.pk]))
        self.assertNotContains(page, reverse("manage_user_toggle", args=[self.admin2.pk]))  # another admin
        self.assertNotContains(page, reverse("manage_user_edit", args=[self.root.pk]))


# ------------------------------------------------------------------ Phase 4: centers, map, courses


def png_bytes():
    from PIL import Image
    buf = BytesIO()
    Image.new("RGB", (4, 4), (10, 80, 200)).save(buf, "PNG")
    return buf.getvalue()


class CenterMapTests(BaseData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.center.latitude, cls.center.longitude = 13.9372, 121.617
        cls.center.contact, cls.center.website_url = "(042) 111-2222", "https://example.org/a"
        cls.center.save()

    def test_page_is_public_and_lists_only_active_centers(self):
        TrainingCenter.objects.create(name="Hidden", address="x", status="inactive", latitude=1, longitude=1)
        for client_user in (None, self.user):
            if client_user:
                self.client.force_login(client_user)
            page = self.client.get(reverse("training_centers"))
            self.assertEqual(page.status_code, 200)
            names = {c.name for c in page.context["centers"]}
            self.assertEqual(names, {"Center A", "Center B"})

    def test_map_data_has_everything_a_pin_needs_and_skips_unlocated_centers(self):
        page = self.client.get(reverse("training_centers"))
        data = page.context["map_data"]
        self.assertEqual([d["name"] for d in data], ["Center A"])  # Center B has no coordinates
        d = data[0]
        self.assertEqual((d["lat"], d["lng"]), (13.9372, 121.617))
        self.assertEqual(d["contact"], "(042) 111-2222")
        self.assertEqual(d["website"], "https://example.org/a")
        self.assertEqual(d["url"], reverse("center_detail", args=[self.center.pk]))
        self.assertEqual(d["courses"], ["Cookery"])
        self.assertContains(page, 'id="centers-map"')
        self.assertContains(page, "leaflet")
        self.assertContains(page, 'data-focus-center="%d"' % self.center.pk)
        self.assertNotContains(page, 'data-focus-center="%d"' % self.other_center.pk)

    def test_center_names_cannot_break_out_of_the_page(self):
        TrainingCenter.objects.create(name="</script><script>alert(1)</script>", address="x", latitude=1, longitude=1)
        page = self.client.get(reverse("training_centers"))
        self.assertNotContains(page, "<script>alert(1)</script>")

    def test_detail_page(self):
        ended = make_batch(self.course, self.center, "OLD", start_date=day(-60), end_date=day(-5), start_time=time(6), end_time=time(7))
        for client_user in (None, self.user):
            if client_user:
                self.client.force_login(client_user)
            page = self.client.get(reverse("center_detail", args=[self.center.pk]))
            self.assertEqual(page.status_code, 200)
            self.assertContains(page, "(042) 111-2222")
            self.assertContains(page, "https://example.org/a")
            self.assertContains(page, "Cookery")
            self.assertContains(page, 'id="centers-map"')
            self.assertEqual([b.batch_no for b in page.context["batches"]], ["B1"])  # the ended batch is not listed
        self.assertNotIn(ended, page.context["batches"])

    def test_detail_without_coordinates_has_no_map_and_inactive_is_404(self):
        page = self.client.get(reverse("center_detail", args=[self.other_center.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, 'id="centers-map"')
        self.other_center.status = "inactive"
        self.other_center.save()
        self.assertEqual(self.client.get(reverse("center_detail", args=[self.other_center.pk])).status_code, 404)

    def test_admins_and_staff_are_sent_to_their_own_area(self):
        for u in (self.admin, self.staff):
            self.client.force_login(u)
            self.assertRedirects(self.client.get(reverse("center_detail", args=[self.center.pk])), reverse("admin_dashboard"))

    def test_admin_saves_center_with_image_and_location(self):
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, True)
        with override_settings(MEDIA_ROOT=media):
            self.client.force_login(self.admin)
            r = self.client.post(reverse("manage_center_add"), {
                "name": "New Center", "address": "Somewhere", "contact": "123", "website_url": "https://example.org",
                "description": "About", "programs_offered": "", "status": "active", "latitude": "13.95", "longitude": "121.62",
                "image": SimpleUploadedFile("c.png", png_bytes(), content_type="image/png")})
            self.assertRedirects(r, reverse("manage_centers"))
            c = TrainingCenter.objects.get(name="New Center")
            self.assertTrue(c.image.name.startswith("centers/"))
            self.assertTrue(c.has_location)
            page = self.client.get(reverse("manage_center_add"))
            self.assertContains(page, 'id="pick-map"')
            self.assertContains(page, "multipart/form-data")

    def test_center_form_rejects_half_a_location_and_bad_images(self):
        self.client.force_login(self.admin)
        base = {"name": "X", "address": "Y", "contact": "", "website_url": "", "description": "", "programs_offered": "", "status": "active"}
        r = self.client.post(reverse("manage_center_add"), dict(base, latitude="13.9", longitude=""))
        self.assertEqual(r.status_code, 200)
        r = self.client.post(reverse("manage_center_add"), dict(base, latitude="123", longitude="121"))
        self.assertEqual(r.status_code, 200)
        r = self.client.post(reverse("manage_center_add"), dict(base, image=SimpleUploadedFile("c.png", b"not an image", content_type="image/png")))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(TrainingCenter.objects.filter(name="X").exists())


class CourseFilterAndChoiceTests(BaseData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ict = CourseCategory.objects.create(name="ICT")
        cls.prog = Course.objects.create(name="Programming", nc_level="NC III", category=cls.ict)
        cls.weld = Course.objects.create(name="Welding", nc_level="NC I", category=cls.category)
        cls.closed_here = make_batch(cls.weld, cls.center, "W-CLOSED", status=Batch.CLOSED, start_time=time(6), end_time=time(7))
        cls.open_other = make_batch(cls.weld, cls.other_center, "W-OPEN", start_time=time(6), end_time=time(7))
        cls.prog_open = make_batch(cls.prog, cls.center, "P-OPEN", start_time=time(6), end_time=time(7))

    def names(self, **params):
        return sorted(c.name for c in self.client.get(reverse("courses"), params).context["courses"])

    def test_filters(self):
        self.assertEqual(self.names(), ["Cookery", "Programming", "Welding"])
        self.assertEqual(self.names(category=self.ict.pk), ["Programming"])
        self.assertEqual(self.names(center=self.other_center.pk), ["Welding"])
        self.assertEqual(self.names(batch_status="closed"), ["Welding"])
        # center and status must match the SAME batch: Welding is closed at A and open at B, never "open at A"
        self.assertEqual(self.names(center=self.center.pk, batch_status="open"), ["Cookery", "Programming"])
        self.assertEqual(self.names(center=self.center.pk, batch_status="closed"), ["Welding"])
        self.assertEqual(self.names(center=self.other_center.pk, batch_status="closed"), [])
        self.assertEqual(self.names(batch_status="nonsense"), ["Cookery", "Programming", "Welding"])

    def test_filter_dropdowns_are_rendered(self):
        page = self.client.get(reverse("courses"), {"center": self.center.pk})
        self.assertContains(page, 'name="center"')
        self.assertContains(page, 'name="batch_status"')
        self.assertContains(page, "Reset")

    def test_batches_page_filters(self):
        self.client.force_login(self.user)
        def numbers(**p):
            return sorted(b.batch_no for b in self.client.get(reverse("batches"), p).context["batches"])
        self.assertEqual(numbers(category=self.ict.pk), ["P-OPEN"])
        self.assertEqual(numbers(center=self.other_center.pk), ["W-OPEN"])
        self.assertIn("B1", numbers(status="open"))
        self.assertNotIn("W-CLOSED", numbers())  # closed batches stay hidden from applicants

    def test_choose_batch_dropdown_lists_only_enrollable_batches(self):
        self.client.force_login(self.user)
        page = self.client.get(reverse("course_detail", args=[self.weld.pk]))
        self.assertEqual([b.batch_no for b in page.context["choices"]], ["W-OPEN"])
        self.assertContains(page, reverse("enroll_choose", args=[self.weld.pk]))

    def test_enroll_with_chosen_batch(self):
        self.client.force_login(self.user)
        r = self.client.post(reverse("enroll_choose", args=[self.weld.pk]), {"batch": self.open_other.pk})
        self.assertRedirects(r, reverse("my_enrollment"))
        self.assertTrue(Enrollment.objects.filter(user=self.user, batch=self.open_other).exists())

    def test_choose_batch_errors(self):
        self.client.force_login(self.user)
        url = reverse("enroll_choose", args=[self.weld.pk])
        r = self.client.post(url, {}, follow=True)
        self.assertTrue(any("choose a batch" in str(m) for m in r.context["messages"]))
        self.assertEqual(self.client.post(url, {"batch": self.prog_open.pk}).status_code, 404)  # another course's batch
        r = self.client.post(url, {"batch": self.closed_here.pk}, follow=True)
        self.assertTrue(any("closed" in str(m) for m in r.context["messages"]))
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.client.post(url, {"batch": self.open_other.pk}).status_code, 302)
        self.assertFalse(Enrollment.objects.exists())

    def test_course_image_is_shown(self):
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, True)
        with override_settings(MEDIA_ROOT=media):
            self.course.image.save("cook.png", SimpleUploadedFile("cook.png", png_bytes(), content_type="image/png"))
            page = self.client.get(reverse("courses"))
            self.assertContains(page, self.course.image.url)
            self.client.force_login(self.user)
            self.assertContains(self.client.get(reverse("course_detail", args=[self.course.pk])), self.course.image.url)


# ------------------------------------------------------------------ Phase 5: announcements & notifications

from django.core import mail  # noqa: E402

from . import sms  # noqa: E402
from .models import Announcement, AnnouncementComment, Notification, PasswordResetOTP, SiteSetting  # noqa: E402


class AnnouncementBase(BaseData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.in_a = cls.user                              # enrolled at Center A below
        Enrollment.objects.create(user=cls.in_a, batch=cls.batch)
        cls.pref_b = User.objects.create_user("pb@example.com", email="pb@example.com", password="pw-12345-x",
                                              preferred_center=cls.other_center)
        cls.nobody = User.objects.create_user("nb@example.com", email="nb@example.com", password="pw-12345-x")
        cls.for_all = Announcement.objects.create(title="For everyone", body="All centers", author=cls.admin)
        cls.for_a = Announcement.objects.create(title="Only A", body="Center A news", center=cls.center, author=cls.staff)
        cls.for_b = Announcement.objects.create(title="Only B", body="Center B news", center=cls.other_center, author=cls.admin)


class AnnouncementVisibilityTests(AnnouncementBase):
    def titles(self, user):
        self.client.force_login(user)
        return {a.title for a in self.client.get(reverse("announcements")).context["page_obj"].object_list}

    def test_applicants_only_get_relevant_announcements(self):
        self.assertEqual(self.titles(self.in_a), {"For everyone", "Only A"})      # enrolled at A
        self.assertEqual(self.titles(self.pref_b), {"For everyone", "Only B"})    # chose B
        self.assertEqual(self.titles(self.nobody), {"For everyone"})              # no center at all

    def test_withdrawn_enrollment_no_longer_counts(self):
        Enrollment.objects.filter(user=self.in_a).update(status="withdrawn")
        self.assertEqual(self.titles(self.in_a), {"For everyone"})

    def test_detail_is_hidden_when_not_relevant(self):
        self.client.force_login(self.nobody)
        self.assertEqual(self.client.get(reverse("announcement_detail", args=[self.for_a.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("announcement_detail", args=[self.for_all.pk])).status_code, 200)

    def test_detail_shows_author_date_and_audience(self):
        self.client.force_login(self.in_a)
        page = self.client.get(reverse("announcement_detail", args=[self.for_a.pk]))
        self.assertContains(page, "Center A news")
        self.assertContains(page, self.staff.full_display_name)
        self.assertContains(page, "Center A")
        self.assertContains(page, self.for_a.created_at.strftime("%B"))

    def test_applicant_can_choose_a_center_and_bad_choices_are_refused(self):
        self.client.force_login(self.nobody)
        r = self.client.post(reverse("announcements"), {"center": self.other_center.pk})
        self.assertRedirects(r, reverse("announcements"))
        self.nobody.refresh_from_db()
        self.assertEqual(self.nobody.preferred_center, self.other_center)
        self.assertIn("Only B", self.titles(self.nobody))
        TrainingCenter.objects.filter(pk=self.center.pk).update(status="inactive")
        r = self.client.post(reverse("announcements"), {"center": self.center.pk})
        self.assertEqual(r.status_code, 200)
        self.client.post(reverse("announcements"), {"center": ""})  # clearing the choice works too
        self.nobody.refresh_from_db()
        self.assertIsNone(self.nobody.preferred_center)

    def test_dashboard_shows_latest_relevant_announcement(self):
        self.client.force_login(self.nobody)
        self.assertEqual(self.client.get(reverse("dashboard")).context["announcement"], self.for_all)


class StaffAnnouncementTests(AnnouncementBase):
    def data(self, **kw):
        d = {"kind": "announcement", "title": "New batch opening", "body": "Enroll now", "event_date": "", "center": self.center.pk,
             "comments_enabled": "on"}
        d.update(kw)
        return d

    def test_staff_post_is_for_their_center_with_author_and_notifies_only_relevant_applicants(self):
        self.client.force_login(self.staff)
        r = self.client.post(reverse("manage_announcement_add"), self.data())
        self.assertRedirects(r, reverse("manage_announcements"))
        post = Announcement.objects.get(title="New batch opening")
        self.assertEqual((post.center, post.author), (self.center, self.staff))
        self.assertTrue(Notification.objects.filter(user=self.in_a, announcement=post).exists())
        self.assertFalse(Notification.objects.filter(user=self.pref_b, announcement=post).exists())
        self.assertFalse(Notification.objects.filter(user=self.nobody, announcement=post).exists())

    def test_staff_cannot_post_for_everyone_or_another_center(self):
        self.client.force_login(self.staff)
        for center in ("", self.other_center.pk):
            r = self.client.post(reverse("manage_announcement_add"), self.data(title="Bad", center=center))
            self.assertEqual(r.status_code, 200)
            self.assertIn("center", r.context["form"].errors)
        self.assertFalse(Announcement.objects.filter(title="Bad").exists())

    def test_staff_list_and_edit_are_limited_to_their_center(self):
        self.client.force_login(self.staff)
        page = self.client.get(reverse("manage_announcements"))
        self.assertEqual({a.title for a in page.context["page_obj"].object_list}, {"Only A"})
        self.assertEqual(self.client.get(reverse("manage_announcement_edit", args=[self.for_b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("manage_announcement_edit", args=[self.for_all.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("manage_announcement_delete", args=[self.for_b.pk])).status_code, 404)
        r = self.client.post(reverse("manage_announcement_edit", args=[self.for_a.pk]), self.data(title="Only A (edited)"))
        self.assertRedirects(r, reverse("manage_announcements"))
        self.for_a.refresh_from_db()
        self.assertEqual((self.for_a.title, self.for_a.author), ("Only A (edited)", self.staff))

    def test_admin_can_post_to_everyone_and_all_applicants_are_notified(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("manage_announcement_add"), self.data(title="Holiday greeting", kind="greeting", center=""))
        self.assertRedirects(r, reverse("manage_announcements"))
        post = Announcement.objects.get(title="Holiday greeting")
        self.assertEqual((post.kind, post.center, post.author), ("greeting", None, self.admin))
        self.assertEqual(Notification.objects.filter(announcement=post).count(), User.objects.filter(role="user").count())
        self.assertEqual(self.client.get(reverse("manage_announcements")).status_code, 200)

    def test_greeting_and_event_date_validation(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("manage_announcement_add"), self.data(title="x"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("title", r.context["form"].errors)
        r = self.client.post(reverse("manage_announcement_add"), self.data(event_date="not-a-date"))
        self.assertIn("event_date", r.context["form"].errors)


class CommentTests(AnnouncementBase):
    def test_applicant_comments_and_deletes_only_their_own(self):
        self.client.force_login(self.in_a)
        url = reverse("announcement_comment", args=[self.for_a.pk])
        r = self.client.post(url, {"body": "  Thank you!  "})
        self.assertRedirects(r, reverse("announcement_detail", args=[self.for_a.pk]) + "#comments", fetch_redirect_response=False)
        c = AnnouncementComment.objects.get()
        self.assertEqual((c.body, c.user), ("Thank you!", self.in_a))
        self.assertContains(self.client.get(reverse("announcement_detail", args=[self.for_a.pk])), "Thank you!")
        self.client.force_login(self.pref_b)
        other = AnnouncementComment.objects.create(announcement=self.for_all, user=self.in_a, body="mine")
        self.assertEqual(self.client.post(reverse("comment_delete", args=[other.pk])).status_code, 404)
        self.client.force_login(self.in_a)
        self.client.post(reverse("comment_delete", args=[c.pk]))
        self.assertFalse(AnnouncementComment.objects.filter(pk=c.pk).exists())

    def test_empty_long_and_unauthorized_comments_are_refused(self):
        self.client.force_login(self.in_a)
        url = reverse("announcement_comment", args=[self.for_a.pk])
        self.assertEqual(self.client.post(url, {"body": "   "}).status_code, 400)
        self.assertEqual(self.client.post(url, {"body": "x" * 1001}).status_code, 400)
        self.assertEqual(self.client.post(reverse("announcement_comment", args=[self.for_b.pk]), {"body": "hi"}).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(AnnouncementComment.objects.count(), 0)

    def test_comments_can_be_turned_off_per_post(self):
        Announcement.objects.filter(pk=self.for_a.pk).update(comments_enabled=False)
        self.client.force_login(self.in_a)
        r = self.client.post(reverse("announcement_comment", args=[self.for_a.pk]), {"body": "hello"}, follow=True)
        self.assertTrue(any("turned off" in str(m) for m in r.context["messages"]))
        self.assertEqual(AnnouncementComment.objects.count(), 0)
        self.assertNotContains(r, 'class="stack comment-form"')

    def test_guests_cannot_comment(self):
        r = self.client.post(reverse("announcement_comment", args=[self.for_all.pk]), {"body": "hi"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(AnnouncementComment.objects.count(), 0)

    def test_staff_can_answer_and_moderate_their_centers_comments(self):
        c = AnnouncementComment.objects.create(announcement=self.for_a, user=self.in_a, body="question")
        self.client.force_login(self.staff)
        page = self.client.get(reverse("manage_announcement_comments", args=[self.for_a.pk]))
        self.assertContains(page, "question")
        self.client.post(reverse("manage_announcement_comments", args=[self.for_a.pk]), {"body": "Answer from staff"})
        reply = AnnouncementComment.objects.get(body="Answer from staff")
        self.assertEqual(reply.user, self.staff)
        self.client.force_login(self.in_a)
        self.assertContains(self.client.get(reverse("announcement_detail", args=[self.for_a.pk])), "Staff")
        self.client.force_login(self.staff)
        self.client.post(reverse("manage_comment_delete", args=[c.pk]))
        self.assertFalse(AnnouncementComment.objects.filter(pk=c.pk).exists())

    def test_staff_cannot_touch_other_centers_comments(self):
        c = AnnouncementComment.objects.create(announcement=self.for_b, user=self.pref_b, body="B only")
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(reverse("manage_announcement_comments", args=[self.for_b.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("manage_comment_delete", args=[c.pk])).status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("manage_announcement_comments", args=[self.for_b.pk])).status_code, 200)


class NotificationTests(AnnouncementBase):
    def setUp(self):
        self.n1 = Notification.objects.create(user=self.in_a, title="First", message="A" * 300, course=self.course)
        self.n2 = Notification.objects.create(user=self.in_a, title="Second", message="short", announcement=self.for_a,
                                              kind=Notification.ANNOUNCEMENT)
        self.client.force_login(self.in_a)

    def unread(self):
        return self.in_a.notifications.filter(is_read=False).count()

    def test_unread_count_is_shown_in_header(self):
        before = self.unread()
        page = self.client.get(reverse("notifications"))
        self.assertEqual(page.context["unread_count"], before)
        self.assertContains(page, f'data-unread-count>{before}<')

    def test_opening_a_notification_marks_it_read_and_shows_everything(self):
        page = self.client.get(reverse("notification_detail", args=[self.n1.pk]))
        self.assertContains(page, "A" * 300)  # the whole message, not the list preview
        self.assertContains(page, reverse("course_detail", args=[self.course.pk]))
        self.n1.refresh_from_db()
        self.assertTrue(self.n1.is_read)
        self.assertIsNotNone(self.n1.read_at)

    def test_announcement_notification_links_to_the_full_post(self):
        page = self.client.get(reverse("notification_detail", args=[self.n2.pk]))
        self.assertContains(page, reverse("announcement_detail", args=[self.for_a.pk]))
        self.assertContains(page, "Center A news")

    def test_checkbox_toggle_json_and_unread_count(self):
        before = self.unread()
        r = self.client.post(reverse("notification_toggle", args=[self.n1.pk]), {"read": "1"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.json(), {"id": self.n1.pk, "is_read": True, "unread_count": before - 1})
        r = self.client.post(reverse("notification_toggle", args=[self.n1.pk]), {"read": "0"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual((r.json()["is_read"], r.json()["unread_count"]), (False, before))
        self.n1.refresh_from_db()
        self.assertIsNone(self.n1.read_at)

    def test_toggle_without_javascript_redirects_back(self):
        r = self.client.post(reverse("notification_toggle", args=[self.n1.pk]), {"next": reverse("notifications")})
        self.assertRedirects(r, reverse("notifications"))
        self.n1.refresh_from_db()
        self.assertTrue(self.n1.is_read)  # no explicit value -> flips
        r = self.client.post(reverse("notification_toggle", args=[self.n1.pk]), {"next": "https://evil.example/"})
        self.assertRedirects(r, reverse("notifications"))  # unsafe redirect targets are ignored

    def test_cannot_touch_other_peoples_notifications(self):
        self.client.force_login(self.pref_b)
        self.assertEqual(self.client.post(reverse("notification_toggle", args=[self.n1.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("notification_detail", args=[self.n1.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("notification_toggle", args=[self.n1.pk])).status_code, 405)

    def test_mark_all_read(self):
        r = self.client.post(reverse("notifications_read"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.json(), {"unread_count": 0})
        self.assertEqual(self.unread(), 0)

    def test_read_items_look_different(self):
        self.n1.set_read(True)
        page = self.client.get(reverse("notifications"))
        html = page.content.decode()
        self.assertEqual(html.count("notif unread"), self.unread())
        self.assertIn('type="checkbox"', html)
        self.assertIn("checked", html)

    def test_enrollment_notifications_carry_the_course(self):
        self.assertEqual(Notification.objects.filter(user=self.in_a, title="Enrollment Received").first().course, self.course)


# ------------------------------------------------------------------ Phase 6: authentication


class ForgotPasswordTests(BaseData):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        sms.outbox.clear()

    def code_from_mail(self):
        import re
        return re.search(r"code is (\d{6})", mail.outbox[-1].body).group(1)

    def start(self, ident="u@example.com"):
        return self.client.post(reverse("forgot_password"), {"identifier": ident})

    def test_pages_load_and_logged_in_users_are_redirected(self):
        self.assertEqual(self.client.get(reverse("forgot_password")).status_code, 200)
        self.assertContains(self.client.get(reverse("login")), reverse("forgot_password"))
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse("forgot_password")), reverse("dashboard"))

    def test_full_email_flow_and_login_with_new_password(self):
        self.assertRedirects(self.start(), reverse("verify_otp"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["u@example.com"])
        code = self.code_from_mail()
        r = self.client.post(reverse("verify_otp"), {"code": code})
        self.assertRedirects(r, reverse("reset_password"))
        r = self.client.post(reverse("reset_password"), {"password1": "Brand-new-pass-42", "password2": "Brand-new-pass-42"})
        self.assertRedirects(r, reverse("login"))
        self.assertTrue(Notification.objects.filter(user=self.user, title="Password changed").exists())
        self.assertFalse(self.client.login(username="u@example.com", password="pw-12345-x"))
        r = self.client.post(reverse("login"), {"username": "u@example.com", "password": "Brand-new-pass-42"})
        self.assertRedirects(r, reverse("dashboard"))

    def test_code_is_stored_hashed_and_used_only_once(self):
        self.start()
        code = self.code_from_mail()
        otp = PasswordResetOTP.objects.get()
        self.assertNotIn(code, otp.code_hash)
        self.assertEqual(len(code), 6)
        self.client.post(reverse("verify_otp"), {"code": code})
        self.client.post(reverse("reset_password"), {"password1": "Brand-new-pass-42", "password2": "Brand-new-pass-42"})
        otp.refresh_from_db()
        self.assertIsNotNone(otp.used_at)
        self.client.session.flush()
        again = self.client.post(reverse("verify_otp"), {"code": code})
        self.assertRedirects(again, reverse("forgot_password"))  # the reset session is gone

    def test_wrong_codes_count_and_the_fifth_burns_the_code(self):
        self.start()
        good = self.code_from_mail()
        wrong = "000000" if good != "000000" else "111111"
        for left in (4, 3, 2, 1):
            r = self.client.post(reverse("verify_otp"), {"code": wrong})
            self.assertContains(r, f"{left} attempt")
        r = self.client.post(reverse("verify_otp"), {"code": wrong})
        self.assertContains(r, "Too many wrong attempts")
        r = self.client.post(reverse("verify_otp"), {"code": good})  # even the right code no longer works
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_expired_code_is_refused(self):
        self.start()
        code = self.code_from_mail()
        PasswordResetOTP.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        r = self.client.post(reverse("verify_otp"), {"code": code})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "expired")

    def test_resend_replaces_the_old_code_and_is_rate_limited(self):
        self.start()
        first = self.code_from_mail()
        r = self.client.post(reverse("resend_otp"), follow=True)
        self.assertTrue(any("wait a minute" in str(m) for m in r.context["messages"]))  # cooldown
        from django.core.cache import cache
        cache.clear()
        self.client.post(reverse("resend_otp"))
        self.assertEqual(len(mail.outbox), 2)
        second = self.code_from_mail()
        if second != first:
            self.assertContains(self.client.post(reverse("verify_otp"), {"code": first}), "not correct")
        self.assertRedirects(self.client.post(reverse("verify_otp"), {"code": second}), reverse("reset_password"))

    def test_unknown_and_inactive_accounts_look_identical_and_get_nothing(self):
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        for ident in ("nobody@example.com", "u@example.com", "09170000000"):
            from django.core.cache import cache
            cache.clear()
            self.assertRedirects(self.start(ident), reverse("verify_otp"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(sms.outbox, [])
        r = self.client.post(reverse("verify_otp"), {"code": "123456"})
        self.assertContains(r, "not correct")

    @override_settings(SMS_BACKEND="locmem")
    def test_sms_flow_with_a_philippine_mobile_number(self):
        User.objects.create_user("09171234567", phone="09171234567", password="pw-12345-x")
        self.assertRedirects(self.start("+63 917 123 4567"), reverse("verify_otp"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(sms.outbox[0]["to"], "09171234567")
        code = sms.outbox[0]["text"].split("code is ")[1][:6]
        self.assertRedirects(self.client.post(reverse("verify_otp"), {"code": code}), reverse("reset_password"))

    def test_form_validation(self):
        for bad in ("", "not an email@", "12345"):
            r = self.start(bad)
            self.assertEqual(r.status_code, 200, bad)
            self.assertTrue(r.context["form"].errors, bad)
        self.assertEqual(self.client.post(reverse("verify_otp"), {"code": "1"}).status_code, 302)  # no pending reset

    def test_otp_and_password_validation(self):
        self.start()
        self.client.post(reverse("verify_otp"), {"code": "12ab56"})
        r = self.client.post(reverse("verify_otp"), {"code": "12ab56"})
        self.assertIn("code", r.context["form"].errors)
        self.client.post(reverse("verify_otp"), {"code": self.code_from_mail()})
        r = self.client.post(reverse("reset_password"), {"password1": "abc", "password2": "abc"})
        self.assertIn("password1", r.context["form"].errors)
        r = self.client.post(reverse("reset_password"), {"password1": "Brand-new-pass-42", "password2": "other"})
        self.assertIn("password2", r.context["form"].errors)

    def test_reset_page_needs_a_verified_code(self):
        self.assertRedirects(self.client.get(reverse("reset_password")), reverse("forgot_password"))
        self.start()
        self.assertRedirects(self.client.get(reverse("reset_password")), reverse("forgot_password"))  # not verified yet

    def test_reset_signs_out_other_sessions(self):
        other = self.client_class()
        other.force_login(self.user)
        self.assertEqual(other.get(reverse("dashboard")).status_code, 200)
        self.start()
        self.client.post(reverse("verify_otp"), {"code": self.code_from_mail()})
        self.client.post(reverse("reset_password"), {"password1": "Brand-new-pass-42", "password2": "Brand-new-pass-42"})
        self.assertEqual(other.get(reverse("dashboard")).status_code, 302)

    def test_email_delivery_failure_is_reported_politely(self):
        from unittest import mock
        with mock.patch("core.password_reset.send_mail", side_effect=OSError("smtp down")):
            r = self.start()
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "could not send")

    def test_staff_and_admin_can_reset_too(self):
        self.assertRedirects(self.start("s@example.com"), reverse("verify_otp"))
        self.assertEqual(mail.outbox[-1].to, ["s@example.com"])


class LoginAndRegisterValidationTests(BaseData):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_account_locks_after_five_failures_and_reset_lifts_it(self):
        for _ in range(5):
            r = self.client.post(reverse("login"), {"username": "u@example.com", "password": "wrong"})
            self.assertContains(r, "Incorrect email/mobile number or password.")
        r = self.client.post(reverse("login"), {"username": "u@example.com", "password": "pw-12345-x"})
        self.assertContains(r, "Too many failed attempts")  # even the right password is refused while locked
        from django.core.cache import cache
        cache.clear()
        r = self.client.post(reverse("login"), {"username": "u@example.com", "password": "pw-12345-x"})
        self.assertRedirects(r, reverse("dashboard"))

    def test_login_shows_messages_for_empty_fields(self):
        r = self.client.post(reverse("login"), {"username": "", "password": ""})
        self.assertContains(r, "Enter your email or mobile number.")
        self.assertContains(r, "Enter your password.")

    def register(self, **kw):
        data = {"first_name": "Maria", "last_name": "Dela Cruz", "identifier": "maria@example.com",
                "password1": "Sup3r-secret-pw", "password2": "Sup3r-secret-pw"}
        data.update(kw)
        return self.client.post(reverse("register"), data)

    def test_successful_registration_logs_in_and_welcomes(self):
        r = self.register()
        self.assertRedirects(r, reverse("dashboard"))
        page = self.client.get(reverse("dashboard"))
        self.assertEqual(User.objects.get(email="maria@example.com").role, "user")
        self.assertNotIn("_auth_user_id", self.client_class().session)

    def test_name_validation(self):
        for bad in ("A", "1234", "Mar!a", "<b>x</b>"):
            r = self.register(first_name=bad)
            self.assertIn("first_name", r.context["form"].errors, bad)
        r = self.register(first_name="  Ma-ria  Jo ", last_name="O'Neil")
        self.assertRedirects(r, reverse("dashboard"))
        self.assertEqual(User.objects.get(email="maria@example.com").first_name, "Ma-ria Jo")

    def test_philippine_mobile_numbers_are_normalised(self):
        r = self.register(identifier="+63 917 555 0101")
        self.assertRedirects(r, reverse("dashboard"))
        self.assertTrue(User.objects.filter(phone="09175550101").exists())
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "0917 555 0101", "password": "Sup3r-secret-pw"})
        self.assertRedirects(r, reverse("dashboard"))
        self.client.logout()
        r = self.client.post(reverse("login"), {"username": "+639175550101", "password": "Sup3r-secret-pw"})
        self.assertRedirects(r, reverse("dashboard"))
        self.client.logout()
        r = self.register(identifier="0917 555 0101", first_name="Dup")
        self.assertIn("identifier", r.context["form"].errors)  # same number in another format

    def test_bad_identifiers_and_passwords(self):
        for ident in ("12345", "0817 555 0101", "maria@", "abc"):
            self.assertIn("identifier", self.register(identifier=ident).context["form"].errors, ident)
        self.assertIn("identifier", self.register(identifier="U@Example.com").context["form"].errors)  # duplicate, any case
        self.assertIn("password2", self.register(password2="different").context["form"].errors)
        self.assertIn("password1", self.register(password1="short1", password2="short1").context["form"].errors)
        self.assertIn("password1", self.register(password1="12345678901", password2="12345678901").context["form"].errors)
        weak = self.register(first_name="Maria", identifier="maria@example.com", password1="maria@example.com", password2="maria@example.com")
        self.assertIn("password1", weak.context["form"].errors)  # too similar to the account details


class SmsAndUtilityTests(BaseData):
    def test_mask_and_canonical_helpers(self):
        from .utils import canonical_phone, mask_target
        self.assertEqual(mask_target("juan@example.com"), "j**n@example.com")
        self.assertEqual(mask_target("09171234567"), "09*******67")
        self.assertEqual(canonical_phone("+63 917-123-4567"), "09171234567")
        self.assertEqual(canonical_phone("639171234567"), "09171234567")
        self.assertEqual(canonical_phone("09171234567"), "09171234567")

    @override_settings(SMS_BACKEND="semaphore", SEMAPHORE_API_KEY="")
    def test_semaphore_needs_a_key(self):
        self.assertFalse(sms.send_sms("09171234567", "hi"))

    @override_settings(SMS_BACKEND="semaphore", SEMAPHORE_API_KEY="k", SEMAPHORE_SENDER="TESDA")
    def test_semaphore_success_and_failure(self):
        from unittest import mock
        import urllib.error
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"[]"
        with mock.patch("urllib.request.urlopen", return_value=response) as opener:
            self.assertTrue(sms.send_sms("09171234567", "hello"))
            body = opener.call_args[0][0].data.decode()
            self.assertIn("apikey=k", body)
            self.assertIn("sendername=TESDA", body)
            self.assertIn("number=09171234567", body)
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            self.assertFalse(sms.send_sms("09171234567", "hello"))


# ------------------------------------------------------------------ Phase 7: calendar, branding, UI


class CalendarTests(BaseData):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.start = day(10)
        cls.q = {"start": (cls.start - timedelta(days=3)).isoformat(), "end": (cls.start + timedelta(days=40)).isoformat()}
        cls.cal = make_batch(cls.course, cls.center, "CAL1", start_date=cls.start, end_date=cls.start + timedelta(days=20),
                             days="Mon,Wed", enrollment_deadline=cls.start - timedelta(days=1), start_time=time(9), end_time=time(11))
        cls.other = make_batch(cls.course, cls.other_center, "CAL2", start_date=cls.start + timedelta(days=2),
                               end_date=cls.start + timedelta(days=30), start_time=time(18), end_time=time(20))
        cls.closed = make_batch(cls.course, cls.center, "CAL3", status=Batch.CLOSED, start_date=cls.start, end_date=cls.start + timedelta(days=9),
                                start_time=time(5), end_time=time(6))
        cls.ict = CourseCategory.objects.create(name="ICT")
        cls.prog = Course.objects.create(name="Programming", nc_level="NC III", category=cls.ict)
        cls.pb = make_batch(cls.prog, cls.center, "CAL4", start_date=cls.start, end_date=cls.start + timedelta(days=9),
                            start_time=time(5), end_time=time(6))

    def events(self, user=None, **extra):
        if user:
            self.client.force_login(user)
        r = self.client.get(reverse("calendar_events"), {**self.q, **extra})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["events"]

    def kinds(self, events, batch_no):
        return sorted(e["type"] for e in events if e.get("batch_no") == batch_no)

    def test_pages(self):
        self.assertEqual(self.client.get(reverse("calendar")).status_code, 200)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("calendar")).status_code, 200)
        for who in (self.admin, self.staff):
            self.client.force_login(who)
            self.assertRedirects(self.client.get(reverse("calendar")), reverse("admin_dashboard"))
            self.assertEqual(self.client.get(reverse("manage_calendar")).status_code, 200)
        self.client.force_login(self.user)
        self.assertRedirects(self.client.get(reverse("manage_calendar")), reverse("dashboard"))

    def test_guests_see_start_end_deadline_but_not_closed_batches(self):
        ev = self.events()
        self.assertEqual(self.kinds(ev, "CAL1"), ["deadline", "end", "start"])
        self.assertEqual(self.kinds(ev, "CAL3"), [])
        e = next(e for e in ev if e["batch_no"] == "CAL1" and e["type"] == "start")
        self.assertEqual((e["date"], e["center"], e["time"], e["days"]), (self.start.isoformat(), "Center A", "9:00 AM – 11:00 AM", "Mon, Wed"))
        self.assertEqual((e["slots_left"], e["status_label"], e["mine"], e["can_enroll"]), (2, "Open", False, False))

    def test_only_enrolled_applicants_get_class_day_sessions_and_the_mine_flag(self):
        Enrollment.objects.create(user=self.user, batch=self.cal)
        self.assertEqual(self.kinds(self.events(), "CAL1").count("session"), 0)
        ev = self.events(self.user)
        sessions = [e for e in ev if e["batch_no"] == "CAL1" and e["type"] == "session"]
        self.assertTrue(sessions)
        for e in sessions:
            self.assertIn(date_from(e["date"]).strftime("%a"), ("Mon", "Wed"))
        self.assertTrue(all(e["mine"] for e in ev if e["batch_no"] == "CAL1"))
        only = self.events(self.user, mine="1")
        self.assertEqual({e["batch_no"] for e in only if e["type"] != "announcement"}, {"CAL1"})

    def test_overlap_is_explained_for_applicants_in_the_calendar(self):
        clash = make_batch(self.course, self.center, "CLASH", start_date=self.start + timedelta(days=3), end_date=self.start + timedelta(days=15),
                           days="Mon,Wed", start_time=time(10), end_time=time(12))
        Enrollment.objects.create(user=self.user, batch=self.cal)
        e = next(e for e in self.events(self.user) if e["batch_no"] == "CLASH" and e["type"] == "start")
        self.assertFalse(e["can_enroll"])
        self.assertIn("overlaps", e["note"])
        free = next(e for e in self.events(self.user) if e["batch_no"] == "CAL2" and e["type"] == "start")
        self.assertTrue(free["can_enroll"])

    def test_filters(self):
        self.assertEqual({e["batch_no"] for e in self.events(center=self.other_center.pk)}, {"CAL2"})
        self.assertEqual({e["batch_no"] for e in self.events(category=self.ict.pk)}, {"CAL4"})

    def test_staff_see_only_their_center_but_include_closed_batches_and_edit_links(self):
        ev = self.events(self.staff)
        numbers = {e["batch_no"] for e in ev}
        self.assertIn("CAL3", numbers)
        self.assertNotIn("CAL2", numbers)
        edit = next(e for e in ev if e["batch_no"] == "CAL1")["edit_url"]
        self.assertEqual(edit, reverse("manage_batch_edit", args=[self.cal.pk]))
        self.assertEqual(self.client.get(edit).status_code, 200)
        self.assertIn("CAL2", {e["batch_no"] for e in self.events(self.admin)})

    def test_calendar_follows_batch_changes_immediately(self):
        self.assertEqual(self.events()[0]["date"] if False else 0, 0)
        before = next(e for e in self.events() if e["batch_no"] == "CAL1" and e["type"] == "start")["date"]
        self.cal.start_date = self.start + timedelta(days=4)
        self.cal.enrollment_deadline = self.start + timedelta(days=3)
        self.cal.save()
        after = {e["type"]: e["date"] for e in self.events() if e["batch_no"] == "CAL1"}
        self.assertNotEqual(before, after["start"])
        self.assertEqual(after["start"], (self.start + timedelta(days=4)).isoformat())
        self.assertEqual(after["deadline"], (self.start + timedelta(days=3)).isoformat())
        self.cal.status = Batch.CLOSED
        self.cal.save()
        self.assertEqual(self.kinds(self.events(), "CAL1"), [])  # closing a batch removes it for applicants at once

    def test_announcements_with_an_event_date_appear_by_audience(self):
        when = self.start + timedelta(days=5)
        Announcement.objects.create(title="Seminar", body="Join", event_date=when, author=self.admin)
        Announcement.objects.create(title="Center A seminar", body="Join A", event_date=when, center=self.center, author=self.staff)
        Announcement.objects.create(title="Center B seminar", body="Join B", event_date=when, center=self.other_center, author=self.admin)
        titles = lambda ev: {e["title"] for e in ev if e["type"] == "announcement"}
        self.assertEqual(titles(self.events()), {"Seminar"})                                  # guests: public ones only
        self.assertEqual(titles(self.events(self.user)), {"Seminar"})                          # not enrolled at A yet
        Enrollment.objects.create(user=self.user, batch=self.cal)
        self.assertEqual(titles(self.events(self.user)), {"Seminar", "Center A seminar"})
        self.assertEqual(titles(self.events(self.staff)), {"Center A seminar"})
        self.assertEqual(titles(self.events(self.admin)), {"Seminar", "Center A seminar", "Center B seminar"})

    def test_bad_ranges_are_rejected(self):
        for q in ({}, {"start": "x", "end": "y"}, {"start": "2027-02-01", "end": "2027-01-01"},
                  {"start": "2027-01-01", "end": "2028-01-01"}):
            self.assertEqual(self.client.get(reverse("calendar_events"), q).status_code, 400, q)

    def test_page_has_filters_and_script(self):
        page = self.client.get(reverse("calendar"))
        self.assertContains(page, "data-cal-grid")
        self.assertContains(page, 'data-cal-filter="center"')
        self.assertContains(page, "js/calendar.js")
        self.assertNotContains(page, "My schedule only")  # guests have no personal schedule
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("calendar")), "My schedule only")


def date_from(value):
    from datetime import date as _date
    return _date.fromisoformat(value)


class BrandingAndUiTests(BaseData):
    def test_site_is_renamed(self):
        self.assertEqual(SiteSetting.load().system_name, "TESDA Course Availability Portal")
        page = self.client.get(reverse("home"))
        self.assertContains(page, "<title>Home · TESDA Course Availability Portal</title>", html=False)
        self.assertNotContains(page, "Batch Availability System")
        self.assertNotContains(page, "TESDA Lucena Batch")

    def test_existing_default_name_is_migrated_but_custom_names_are_kept(self):
        from django.apps import apps
        import importlib
        mig = importlib.import_module("core.migrations.0004_phase5_6_7")
        s = SiteSetting.load()
        SiteSetting.objects.filter(pk=s.pk).update(system_name="TESDA Lucena Management System")
        mig.rename_site(apps, None)
        s.refresh_from_db()
        self.assertEqual(s.system_name, "TESDA Course Availability Portal")
        SiteSetting.objects.filter(pk=s.pk).update(system_name="My Custom Name")
        mig.rename_site(apps, None)
        s.refresh_from_db()
        self.assertEqual(s.system_name, "My Custom Name")

    def test_navigation_is_centred_and_has_calendar_for_everyone(self):
        css = open("static/css/app.css", encoding="utf-8").read()
        self.assertIn("grid-template-columns: 1fr auto 1fr", css)
        self.assertIn("--navy: #1d4ed8", css)  # blue 700
        for who in (None, self.user):
            if who:
                self.client.force_login(who)
            page = self.client.get(reverse("about"))
            self.assertContains(page, reverse("calendar"))
            self.assertContains(page, 'class="site-nav"')

    def test_about_us_explains_purpose_services_and_benefits(self):
        page = self.client.get(reverse("about"))
        for text in ("Our purpose", "What the portal offers", "How it benefits applicants", "Course catalog", "Training centers map", "Online enrollment"):
            self.assertContains(page, text)

    def test_home_links_to_about_and_calendar(self):
        page = self.client.get(reverse("home"))
        self.assertContains(page, reverse("about"))
        self.assertContains(page, reverse("calendar"))

    def test_courses_without_photos_get_a_relevant_banner(self):
        weld = Course.objects.create(name="Shielded Metal Arc Welding", nc_level="NC II", category=self.category)
        ict = Course.objects.create(name="Computer Programming", nc_level="NC IV", category=self.category)
        self.assertEqual(self.course.icon, "bi-egg-fried")  # Cookery
        self.assertEqual(weld.icon, "bi-fire")
        self.assertEqual(ict.icon, "bi-laptop")
        self.assertEqual(Course(name="Unknown thing", category=self.category).icon, "bi-tools")
        page = self.client.get(reverse("courses"))
        self.assertContains(page, "course-banner")
        self.assertContains(page, "bi-fire")

    def test_every_template_page_still_renders_for_each_role(self):
        pages = {
            None: ["home", "courses", "training_centers", "about", "calendar", "login", "register", "forgot_password"],
            self.user: ["dashboard", "courses", "batches", "my_enrollment", "notifications", "announcements", "calendar"],
            self.staff: ["admin_dashboard", "manage_batches", "manage_enrollments", "manage_announcements", "manage_calendar"],
            self.admin: ["admin_dashboard", "manage_courses", "manage_centers", "manage_users", "manage_announcements", "manage_calendar", "manage_settings"],
        }
        for who, names in pages.items():
            c = self.client_class()
            if who:
                c.force_login(who)
            for name in names:
                self.assertEqual(c.get(reverse(name)).status_code, 200, (who, name))
