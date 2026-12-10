import hashlib
import hmac
import secrets
from datetime import time, timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Case, IntegerField, Q, When
from django.utils import timezone


class User(AbstractUser):
    """Single user table. `role` separates applicants, staff and administrators.

    The *Superuser* is not a separate role value: it is any account with
    ``is_superuser=True`` (created with ``createsuperuser``). Superusers are
    always stored with the Administrator role and can reach everything.

    The stored value ``"user"`` is kept for applicants so existing accounts and
    code keep working; only its label changed to "Applicant".
    """

    ROLE_USER = "user"
    ROLE_STAFF = "staff"
    ROLE_ADMIN = "admin"
    ROLE_CHOICES = [
        (ROLE_USER, "Applicant"),
        (ROLE_STAFF, "Staff"),
        (ROLE_ADMIN, "Administrator"),
    ]

    email = models.EmailField("email address", unique=True, null=True, blank=True)
    phone = models.CharField("mobile number", max_length=20, unique=True, null=True, blank=True)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_USER)
    center = models.ForeignKey(
        "TrainingCenter",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="staff_members",
        verbose_name="assigned training center",
        help_text="Required for Staff accounts: the only center whose batches and announcements they manage.",
    )

    preferred_center = models.ForeignKey(
        "TrainingCenter",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="preferred_by",
        verbose_name="my training center",
        help_text="Applicants: the center whose announcements you want to receive.",
    )

    def clean(self):
        super().clean()
        if self.role == self.ROLE_STAFF and not self.center_id:
            raise ValidationError({"center": "Staff accounts must be assigned to a training center."})

    def save(self, *args, **kwargs):
        if self.is_superuser:
            self.role = self.ROLE_ADMIN
        # Unique + nullable columns must store NULL, never "".
        self.email = self.email or None
        self.phone = self.phone or None
        super().save(*args, **kwargs)

    # ---- role helpers -----------------------------------------------------

    @property
    def is_admin_role(self) -> bool:
        """Administrator or Superuser."""
        return self.role == self.ROLE_ADMIN

    @property
    def is_staff_role(self) -> bool:
        return self.role == self.ROLE_STAFF

    @property
    def is_applicant(self) -> bool:
        return self.role == self.ROLE_USER

    @property
    def is_manager_role(self) -> bool:
        """Anyone who works in the /manage/ area (Administrator, Superuser or Staff)."""
        return self.role in (self.ROLE_ADMIN, self.ROLE_STAFF)

    @property
    def role_label(self) -> str:
        return "Superuser" if self.is_superuser else self.get_role_display()

    @property
    def home_url_name(self) -> str:
        return "admin_dashboard" if self.is_manager_role else "dashboard"

    def managed_centers(self):
        """Training centers this user may manage: all for admins/superusers, one for staff."""
        if self.is_admin_role:
            return TrainingCenter.objects.all()
        if self.is_staff_role and self.center_id:
            return TrainingCenter.objects.filter(pk=self.center_id)
        return TrainingCenter.objects.none()

    def relevant_center_ids(self) -> set:
        """Centers an applicant hears from: the one they selected plus every center they are enrolled at."""
        ids = set(
            self.enrollments.filter(status__in=Enrollment.ACTIVE).values_list("batch__center_id", flat=True)
        )
        if self.preferred_center_id:
            ids.add(self.preferred_center_id)
        return ids

    def can_manage_account(self, other) -> bool:
        """May this user open/edit/deactivate `other` in Users?

        Superusers: everyone. Administrators: applicants and staff, plus their own profile.
        Everyone else: nobody.
        """
        if not self.is_admin_role:
            return False
        if self.is_superuser or other.pk == self.pk:
            return True
        return other.role != self.ROLE_ADMIN and not other.is_superuser

    def can_manage_center(self, center) -> bool:
        center_id = getattr(center, "pk", center)
        return self.managed_centers().filter(pk=center_id).exists()

    # ---- display ----------------------------------------------------------

    @property
    def display_name(self) -> str:
        return self.first_name or self.email or self.phone or self.username

    @property
    def full_display_name(self) -> str:
        full = self.get_full_name().strip()
        return full or self.display_name


class CourseCategory(models.Model):
    name = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "course categories"

    def __str__(self):
        return self.name


class Course(models.Model):
    NC_CHOICES = [(c, c) for c in ("NC I", "NC II", "NC III", "NC IV")]

    name = models.CharField(max_length=150)
    nc_level = models.CharField(max_length=10, choices=NC_CHOICES, default="NC II")
    category = models.ForeignKey(CourseCategory, on_delete=models.PROTECT, related_name="courses")
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="courses/", blank=True)
    duration_hours = models.PositiveIntegerField(default=0)
    provider = models.CharField(
        max_length=150, default="Technical Education and Skills Development Authority (TESDA)"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} {self.nc_level}"

    @property
    def full_name(self):
        return f"{self.name} {self.nc_level}"

    ICONS = [
        (("cook", "bake", "bread", "pastry", "food", "kitchen"), "bi-egg-fried"),
        (("weld", "fabricat", "metal"), "bi-fire"),
        (("electr", "wiring"), "bi-lightning-charge-fill"),
        (("computer", "ict", "program", "software", "web", "network", "it "), "bi-laptop"),
        (("auto", "motor", "engine", "mechanic", "vehicle"), "bi-car-front-fill"),
        (("care", "health", "nurs", "massage", "wellness"), "bi-heart-pulse-fill"),
        (("plumb", "pipe"), "bi-droplet-fill"),
        (("carpent", "wood", "construct", "mason", "tile"), "bi-hammer"),
        (("beauty", "hair", "salon", "nail", "make"), "bi-scissors"),
        (("tourism", "hotel", "travel", "housekeep", "bartend"), "bi-airplane-fill"),
        (("agri", "farm", "crop", "fish", "livestock"), "bi-flower2"),
        (("sew", "garment", "dress", "tailor", "fashion"), "bi-bag-fill"),
    ]

    @property
    def icon(self) -> str:
        """Bootstrap icon that matches the course name/category (used when there is no photo)."""
        text = f"{self.name} {self.category.name if self.category_id else ''}".lower()
        for words, icon in self.ICONS:
            if any(w in text for w in words):
                return icon
        return "bi-tools"

    @property
    def hue(self) -> int:
        """Stable banner colour per category (0-360) for the no-photo banner."""
        return (self.category_id or 0) * 47 % 40 + 205  # a family of blues/indigos


class TrainingCenter(models.Model):
    STATUS_CHOICES = [("active", "Active"), ("inactive", "Inactive")]

    name = models.CharField(max_length=150)
    address = models.CharField(max_length=255)
    contact = models.CharField(max_length=60, blank=True)
    programs_offered = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    image = models.ImageField(upload_to="centers/", blank=True)
    website_url = models.URLField("official website", blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="active")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if (self.latitude is None) != (self.longitude is None):
            raise ValidationError("Enter both latitude and longitude, or leave both empty.")
        if self.latitude is not None and not (-90 <= self.latitude <= 90):
            raise ValidationError({"latitude": "Latitude must be between -90 and 90."})
        if self.longitude is not None and not (-180 <= self.longitude <= 180):
            raise ValidationError({"longitude": "Longitude must be between -180 and 180."})

    @property
    def has_location(self) -> bool:
        return self.latitude is not None and self.longitude is not None

    @property
    def available_courses(self):
        """Active courses that currently have a batch you can still enroll in here."""
        return Course.objects.filter(
            is_active=True,
            batches__center=self,
            batches__status__in=Batch.ENROLLABLE,
        ).distinct()

    @property
    def map_bbox(self):
        if not self.has_location:
            return ""
        d_lng, d_lat = 0.01, 0.006
        return f"{self.longitude - d_lng},{self.latitude - d_lat},{self.longitude + d_lng},{self.latitude + d_lat}"


class Batch(models.Model):
    OPEN, FULL, CLOSED, UPCOMING = "open", "full", "closed", "upcoming"
    STATUS_CHOICES = [
        (OPEN, "Open"),
        (FULL, "Full"),
        (CLOSED, "Closed"),
        (UPCOMING, "Upcoming"),
    ]
    #: statuses in which an applicant may still enroll (when slots remain)
    ENROLLABLE = (OPEN, UPCOMING)

    DAY_CHOICES = [
        ("Mon", "Monday"),
        ("Tue", "Tuesday"),
        ("Wed", "Wednesday"),
        ("Thu", "Thursday"),
        ("Fri", "Friday"),
        ("Sat", "Saturday"),
        ("Sun", "Sunday"),
    ]
    DAY_ORDER = [d for d, _ in DAY_CHOICES]
    DEFAULT_DAYS = "Mon,Tue,Wed,Thu,Fri"

    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="batches")
    center = models.ForeignKey(TrainingCenter, on_delete=models.PROTECT, related_name="batches")
    batch_no = models.CharField(max_length=30, unique=True)
    start_date = models.DateField()
    end_date = models.DateField()
    days = models.CharField(
        "training days", max_length=30, default=DEFAULT_DAYS, help_text="Days of the week the class meets."
    )
    start_time = models.TimeField(default=time(8, 0))
    end_time = models.TimeField(default=time(17, 0))
    #: human-readable "8:00 AM – 5:00 PM"; always regenerated from start/end time on save
    schedule_time = models.CharField(max_length=60, blank=True, editable=False)
    enrollment_deadline = models.DateField(
        null=True, blank=True, help_text="Last day applicants can enroll. Leave empty for no deadline."
    )
    slots = models.PositiveIntegerField(default=25)
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default=OPEN,
        help_text="'Full' is set automatically when no slots are left; choose 'Closed' to stop enrollment manually.",
    )

    class Meta:
        ordering = ["start_date", "batch_no"]
        verbose_name_plural = "batches"

    def __str__(self):
        return f"{self.batch_no} – {self.course}"

    # ---- schedule ---------------------------------------------------------

    @staticmethod
    def _fmt_time(t: time) -> str:
        return t.strftime("%I:%M %p").lstrip("0")

    @property
    def day_list(self):
        chosen = {d.strip() for d in (self.days or "").split(",") if d.strip()}
        return [d for d in self.DAY_ORDER if d in chosen]

    @property
    def days_label(self) -> str:
        days = self.day_list
        if days == self.DAY_ORDER[:5]:
            return "Mon–Fri"
        return ", ".join(days)

    @property
    def schedule_label(self):
        return f"{self.start_date:%b %d} – {self.end_date:%b %d, %Y} • {self.schedule_time}"

    def overlaps(self, other: "Batch") -> bool:
        """True when two batches would clash for one person.

        They clash only if their date ranges intersect, they meet on at least one
        common weekday, and the daily time ranges intersect.
        """
        if other.pk is not None and other.pk == self.pk:
            return True
        if self.start_date > other.end_date or other.start_date > self.end_date:
            return False
        if not set(self.day_list) & set(other.day_list):
            return False
        return self.start_time < other.end_time and other.start_time < self.end_time

    # ---- slots & status ---------------------------------------------------

    @property
    def taken_slots(self):
        return self.enrollments.filter(status__in=Enrollment.ACTIVE).count()

    @property
    def slots_left(self):
        return max(self.slots - self.taken_slots, 0)

    @property
    def deadline_passed(self) -> bool:
        return bool(self.enrollment_deadline and self.enrollment_deadline < timezone.localdate())

    @property
    def has_ended(self) -> bool:
        return self.end_date < timezone.localdate()

    @property
    def unavailable_reason(self) -> str:
        """Why applicants cannot enroll right now ('' when they can)."""
        if self.status == self.CLOSED:
            return "This batch is closed for enrollment."
        if self.slots_left == 0:
            return "This batch is already full."
        if self.status not in self.ENROLLABLE:
            return "This batch is not open for enrollment."
        if self.deadline_passed:
            return "The enrollment deadline for this batch has passed."
        if self.has_ended:
            return "This batch has already ended."
        return ""

    @property
    def is_open(self):
        return not self.unavailable_reason

    def sync_status(self):
        """Keep Full/Open in step with the slot count. Never reopens a Closed batch."""
        if self.pk is None:
            return
        current = Batch.objects.filter(pk=self.pk).values_list("status", flat=True).first()
        if current is None:
            return
        self.status = current  # work from what is stored, not a possibly stale in-memory copy
        new = self.status
        left = self.slots_left
        if self.status in self.ENROLLABLE and left == 0:
            new = self.FULL
        elif self.status == self.FULL and left > 0:
            new = self.UPCOMING if self.start_date > timezone.localdate() else self.OPEN
        if new != self.status:
            self.status = new
            Batch.objects.filter(pk=self.pk).update(status=new)

    def save(self, *args, **kwargs):
        self.schedule_time = f"{self._fmt_time(self.start_time)} – {self._fmt_time(self.end_time)}"
        old = None
        if self.pk:
            old = Batch.objects.filter(pk=self.pk).values(
                "start_date", "end_date", "days", "start_time", "end_time", "center_id"
            ).first()
        super().save(*args, **kwargs)
        self.sync_status()
        changed = old and (
            old["start_date"] != self.start_date
            or old["end_date"] != self.end_date
            or old["days"] != self.days
            or old["start_time"] != self.start_time
            or old["end_time"] != self.end_time
            or old["center_id"] != self.center_id
        )
        if changed:
            user_ids = self.enrollments.filter(status__in=Enrollment.ACTIVE).values_list("user_id", flat=True)
            Notification.objects.bulk_create(
                [
                    Notification(
                        user_id=uid,
                        kind=Notification.SCHEDULE,
                        title="Schedule Update",
                        message=f"The schedule of {self.course.name} (batch {self.batch_no}) has changed: {self.schedule_label}.",
                        course=self.course,
                    )
                    for uid in user_ids
                ]
            )


class EnrollmentQuerySet(models.QuerySet):
    def by_status_priority(self):
        """Enrolled first, then Withdrawn, with Awaiting last; newest first inside each group."""
        return self.annotate(
            _priority=Case(
                *[When(status=s, then=i) for i, s in enumerate(Enrollment.STATUS_ORDER)],
                default=len(Enrollment.STATUS_ORDER),
                output_field=IntegerField(),
            )
        ).order_by("_priority", "-created_at")


class Enrollment(models.Model):
    PENDING, ENROLLED, WITHDRAWN = "pending", "enrolled", "withdrawn"
    #: display order of statuses ("Awaiting" deliberately sits lowest)
    STATUS_ORDER = [ENROLLED, WITHDRAWN, PENDING]
    STATUS_CHOICES = [
        (ENROLLED, "Enrolled"),
        (WITHDRAWN, "Withdrawn"),
        (PENDING, "Awaiting"),
    ]
    #: statuses that hold a slot
    ACTIVE = (PENDING, ENROLLED)

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="enrollments")
    batch = models.ForeignKey(Batch, on_delete=models.PROTECT, related_name="enrollments")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=PENDING)
    enrolled_on = models.DateField(default=timezone.localdate)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = EnrollmentQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["user", "batch"], name="uniq_user_batch"),
        ]

    def __str__(self):
        return f"{self.user} → {self.batch}"

    def save(self, *args, **kwargs):
        previous = None
        previous_batch_id = None
        if self.pk:
            previous, previous_batch_id = (
                Enrollment.objects.filter(pk=self.pk).values_list("status", "batch_id").first() or (None, None)
            )
        if self.status == self.WITHDRAWN and not self.withdrawn_at:
            self.withdrawn_at = timezone.now()
        elif self.status != self.WITHDRAWN:
            self.withdrawn_at = None
        super().save(*args, **kwargs)
        # Slots follow enrollments: refresh Full/Open on the batch (and the old batch if it moved).
        self.batch.sync_status()
        if previous_batch_id and previous_batch_id != self.batch_id:
            Batch.objects.get(pk=previous_batch_id).sync_status()
        if previous == self.status:
            return
        course = self.batch.course.name
        texts = {
            self.PENDING: (
                "Enrollment Received",
                f"Your enrollment for {course} has been received and is awaiting confirmation.",
            ),
            self.ENROLLED: (
                "Enrollment Confirmed",
                f"Your enrollment for {course} has been confirmed.",
            ),
            self.WITHDRAWN: (
                "Enrollment Withdrawn",
                f"You have been withdrawn from {course}.",
            ),
        }
        title, message = texts[self.status]
        Notification.objects.create(
            user=self.user, kind=Notification.ENROLLMENT, title=title, message=message, course=self.batch.course
        )

    def delete(self, *args, **kwargs):
        batch = self.batch
        result = super().delete(*args, **kwargs)
        batch.sync_status()
        return result


class AnnouncementQuerySet(models.QuerySet):
    def for_user(self, user):
        """What this applicant should receive: everyone-announcements plus those of their centers."""
        return self.filter(Q(center__isnull=True) | Q(center_id__in=user.relevant_center_ids()))


class Announcement(models.Model):
    ANNOUNCEMENT, GREETING = "announcement", "greeting"
    KIND_CHOICES = [(ANNOUNCEMENT, "Announcement"), (GREETING, "Greeting")]

    title = models.CharField(max_length=150)
    body = models.TextField()
    kind = models.CharField(max_length=15, choices=KIND_CHOICES, default=ANNOUNCEMENT)
    event_date = models.DateField(null=True, blank=True)
    center = models.ForeignKey(
        TrainingCenter,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="announcements",
        help_text="Leave empty to send to every training center.",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="announcements"
    )
    comments_enabled = models.BooleanField(default=True, help_text="Let applicants comment on this post.")
    created_at = models.DateTimeField(auto_now_add=True)

    objects = AnnouncementQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.title

    @property
    def audience(self) -> str:
        return self.center.name if self.center_id else "All training centers"

    def recipients(self):
        """Active applicants who should be notified of this post."""
        users = User.objects.filter(role=User.ROLE_USER, is_active=True)
        if not self.center_id:
            return users
        return users.filter(
            Q(preferred_center_id=self.center_id)
            | Q(enrollments__batch__center_id=self.center_id, enrollments__status__in=Enrollment.ACTIVE)
        ).distinct()


class AnnouncementComment(models.Model):
    announcement = models.ForeignKey(Announcement, on_delete=models.CASCADE, related_name="comments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="comments")
    body = models.TextField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.user} on {self.announcement}"


class Notification(models.Model):
    ENROLLMENT, SCHEDULE, REMINDER, ANNOUNCEMENT = "enrollment", "schedule", "reminder", "announcement"
    KIND_CHOICES = [
        (ENROLLMENT, "Enrollment"),
        (SCHEDULE, "Schedule"),
        (REMINDER, "Reminder"),
        (ANNOUNCEMENT, "Announcement"),
    ]
    ICONS = {
        ENROLLMENT: "bi-megaphone-fill",
        SCHEDULE: "bi-calendar3",
        REMINDER: "bi-info-circle-fill",
        ANNOUNCEMENT: "bi-megaphone-fill",
    }

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=15, choices=KIND_CHOICES, default=ENROLLMENT)
    title = models.CharField(max_length=150)
    message = models.TextField()
    announcement = models.ForeignKey(
        "Announcement", null=True, blank=True, on_delete=models.CASCADE, related_name="notifications"
    )
    course = models.ForeignKey("Course", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_read = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.title} → {self.user}"

    def set_read(self, value: bool = True):
        self.is_read = value
        self.read_at = timezone.now() if value else None
        self.save(update_fields=["is_read", "read_at"])

    @property
    def icon(self):
        return self.ICONS.get(self.kind, "bi-bell-fill")


class SiteSetting(models.Model):
    """Singleton row (pk=1) editable from the admin Settings page."""

    system_name = models.CharField(max_length=150, default="TESDA Course Availability Portal")
    contact_email = models.EmailField(default="tesda.lucena@tesda.gov.ph")
    default_center = models.ForeignKey(
        TrainingCenter, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    email_notifications = models.BooleanField(default=True)
    auto_batch_enabled = models.BooleanField(
        "automatic batch assignment",
        default=False,
        help_text="When on, applicants who enroll in a course are placed in the earliest suitable open batch automatically.",
    )

    def __str__(self):
        return self.system_name

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class PasswordResetOTP(models.Model):
    """One-time code for the Forgot Password flow. Only a keyed hash of the code is stored."""

    EMAIL, SMS = "email", "sms"
    CHANNEL_CHOICES = [(EMAIL, "Email"), (SMS, "SMS")]
    TTL = timedelta(minutes=10)  # how long a code works
    MAX_ATTEMPTS = 5  # wrong guesses before the code is burnt
    RESEND_AFTER = timedelta(seconds=60)  # minimum wait between two codes
    MAX_PER_HOUR = 5  # codes one account can request per hour

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reset_codes")
    channel = models.CharField(max_length=5, choices=CHANNEL_CHOICES)
    code_hash = models.CharField(max_length=64)
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"OTP for {self.user} via {self.channel}"

    @staticmethod
    def _hash(code: str, salt: str) -> str:
        key = f"{settings.SECRET_KEY}:{salt}".encode()
        return hmac.new(key, code.encode(), hashlib.sha256).hexdigest()

    @classmethod
    def issue(cls, user, channel):
        """Create a fresh code (older unused ones stop working). Returns (otp, plain_code)."""
        code = f"{secrets.randbelow(10**6):06d}"
        cls.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        otp = cls(user=user, channel=channel, expires_at=timezone.now() + cls.TTL)
        otp.save()
        otp.code_hash = cls._hash(code, str(otp.pk))
        otp.save(update_fields=["code_hash"])
        return otp, code

    @property
    def is_usable(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now() and self.attempts < self.MAX_ATTEMPTS

    def verify(self, code: str) -> bool:
        """Compare a guess; every wrong guess counts and the fifth burns the code."""
        if not self.is_usable:
            return False
        if hmac.compare_digest(self.code_hash, self._hash((code or "").strip(), str(self.pk))):
            self.verified_at = timezone.now()
            self.save(update_fields=["verified_at"])
            return True
        self.attempts += 1
        self.save(update_fields=["attempts"])
        return False

    @classmethod
    def can_send(cls, user):
        """(ok, seconds_to_wait) for the resend cooldown and the hourly limit."""
        now = timezone.now()
        recent = cls.objects.filter(user=user, created_at__gte=now - timedelta(hours=1))
        last = recent.first()
        if last and now - last.created_at < cls.RESEND_AFTER:
            return False, int((cls.RESEND_AFTER - (now - last.created_at)).total_seconds()) + 1
        if recent.count() >= cls.MAX_PER_HOUR:
            return False, 3600
        return True, 0
