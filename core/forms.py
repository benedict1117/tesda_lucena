from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from . import enrollment as rules
from .models import Announcement, AnnouncementComment, Batch, Course, CourseCategory, Enrollment, SiteSetting, TrainingCenter
from .utils import NAME_RE, PH_MOBILE_RE, PHONE_RE, canonical_phone, normalize_phone

User = get_user_model()


class StyledMixin:
    """Adds the CSS classes used by static/css/app.css to every widget."""

    def _style(self):
        for field in self.fields.values():
            w = field.widget
            if isinstance(w, (forms.CheckboxInput, forms.CheckboxSelectMultiple)):
                w.attrs.setdefault("class", "check")
            elif isinstance(w, forms.ClearableFileInput):
                w.attrs.setdefault("class", "input")
            elif isinstance(w, forms.Select):
                w.attrs.setdefault("class", "input select")
            else:
                w.attrs.setdefault("class", "input")


# ----------------------------------------------------------------- auth forms


LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60


class LoginForm(StyledMixin, AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()

    username = forms.CharField(
        error_messages={"required": "Enter your email or mobile number."},
        widget=forms.TextInput(
            attrs={"placeholder": "Email or mobile number", "autocomplete": "username", "autofocus": True}
        ),
    )
    password = forms.CharField(
        strip=False,
        error_messages={"required": "Enter your password."},
        widget=forms.PasswordInput(attrs={"placeholder": "Password", "autocomplete": "current-password"}),
    )
    error_messages = {
        "invalid_login": "Incorrect email/mobile number or password.",
        "inactive": "This account is inactive. Please contact your TESDA office.",
    }

    @staticmethod
    def _key(username):
        return "loginfail:" + canonical_phone(username or "").lower().strip()

    def clean(self):
        key = self._key(self.cleaned_data.get("username"))
        if cache.get(key, 0) >= LOGIN_MAX_FAILURES:
            raise ValidationError(
                "Too many failed attempts. Please wait 15 minutes or reset your password.", code="locked"
            )
        try:
            data = super().clean()
        except ValidationError as exc:
            if exc.code == "invalid_login":
                cache.set(key, cache.get(key, 0) + 1, LOGIN_LOCK_SECONDS)
            raise
        cache.delete(key)
        return data


class RegisterForm(StyledMixin, forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._style()

    first_name =forms.CharField(max_length=60, widget=forms.TextInput(attrs={"placeholder": "First name"}))
    last_name = forms.CharField(max_length=60, widget=forms.TextInput(attrs={"placeholder": "Last name"}))
    identifier = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={"placeholder": "Email or mobile number", "autocomplete": "username"}),
    )
    password1 = forms.CharField(
        strip=False, widget=forms.PasswordInput(attrs={"placeholder": "Password", "autocomplete": "new-password"})
    )
    password2 = forms.CharField(
        strip=False,
        widget=forms.PasswordInput(attrs={"placeholder": "Confirm password", "autocomplete": "new-password"}),
    )

    def clean_first_name(self):
        return self._clean_name("first_name")

    def clean_last_name(self):
        return self._clean_name("last_name")

    def _clean_name(self, field):
        value = " ".join(self.cleaned_data[field].split())
        if len(value) < 2 or not NAME_RE.match(value):
            raise ValidationError("Use at least 2 letters. Only letters, spaces, hyphens and apostrophes are allowed.")
        return value

    def clean_identifier(self):
        ident = self.cleaned_data["identifier"].strip()
        if "@" in ident:
            try:
                validate_email(ident)
            except ValidationError:
                raise ValidationError("Enter a valid email address.")
            if User.objects.filter(email__iexact=ident).exists():
                raise ValidationError("An account with this email already exists.")
            self.kind, self.value = "email", ident.lower()
        else:
            phone = canonical_phone(ident)
            if not PH_MOBILE_RE.match(phone):
                raise ValidationError("Enter a valid email address or a Philippine mobile number (09XX XXX XXXX).")
            if User.objects.filter(phone=phone).exists():
                raise ValidationError("An account with this mobile number already exists.")
            self.kind, self.value = "phone", phone
        return ident

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        elif p1:
            candidate = User(
                first_name=data.get("first_name", ""),
                last_name=data.get("last_name", ""),
                email=getattr(self, "value", "") if getattr(self, "kind", "") == "email" else "",
            )
            try:
                validate_password(p1, user=candidate)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return data

    def save(self):
        d = self.cleaned_data
        return User.objects.create_user(
            username=self.value,
            email=self.value if self.kind == "email" else None,
            phone=self.value if self.kind == "phone" else None,
            password=d["password1"],
            first_name=d["first_name"].strip(),
            last_name=d["last_name"].strip(),
            role=User.ROLE_USER,
        )


# --------------------------------------------------------------- admin forms


class CourseCategoryForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = CourseCategory
        fields = ["name", "description"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class CourseForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Course
        fields = ["name", "nc_level", "category", "duration_hours", "provider", "description", "image", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["category"].empty_label = "Select a category"
        self._style()


class TrainingCenterForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = TrainingCenter
        fields = [
            "name", "address", "contact", "website_url", "description", "image",
            "programs_offered", "status", "latitude", "longitude",
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}
        help_texts = {
            "latitude": "Needed to show the center on the map (e.g. 13.9372).",
            "longitude": "Needed to show the center on the map (e.g. 121.6170).",
        }

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class BatchForm(StyledMixin, forms.ModelForm):
    days = forms.MultipleChoiceField(
        label="Training days",
        choices=Batch.DAY_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        initial=Batch.DEFAULT_DAYS.split(","),
        help_text="Days of the week the class meets.",
    )

    class Meta:
        model = Batch
        fields = [
            "course", "center", "batch_no", "start_date", "end_date", "days",
            "start_time", "end_time", "enrollment_deadline", "slots", "status",
        ]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "enrollment_deadline": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "end_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.fields["course"].queryset = Course.objects.filter(is_active=True)
        centers = TrainingCenter.objects.filter(status="active")
        if user is not None:
            centers = centers.filter(pk__in=user.managed_centers().values("pk"))
        self.fields["center"].queryset = centers
        if user is not None and user.is_staff_role and not self.instance.pk and centers.count() == 1:
            self.initial.setdefault("center", centers.first().pk)
        if self.instance.pk:
            self.initial["days"] = self.instance.day_list
        self._style()

    def clean_days(self):
        chosen = set(self.cleaned_data["days"])
        if not chosen:
            raise ValidationError("Choose at least one training day.")
        return ",".join(d for d in Batch.DAY_ORDER if d in chosen)

    def clean(self):
        data = super().clean()
        s, e = data.get("start_date"), data.get("end_date")
        if s and e and e < s:
            self.add_error("end_date", "End date cannot be before the start date.")
        st, et = data.get("start_time"), data.get("end_time")
        if st and et and et <= st:
            self.add_error("end_time", "End time must be later than the start time.")
        deadline = data.get("enrollment_deadline")
        if deadline and s and deadline > s:
            self.add_error("enrollment_deadline", "The enrollment deadline cannot be after the start date.")
        slots = data.get("slots")
        if slots is not None and self.instance.pk and slots < self.instance.taken_slots:
            self.add_error(
                "slots",
                f"{self.instance.taken_slots} applicants are already enrolled; slots cannot go below that.",
            )
        return data


class EnrollmentForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Enrollment
        fields = ["user", "batch", "status", "enrolled_on"]
        widgets = {"enrolled_on": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.fields["user"].queryset = User.objects.filter(role=User.ROLE_USER)
        if user is not None:  # staff can only place applicants in batches of their own center
            self.fields["batch"].queryset = Batch.objects.filter(
                center__in=user.managed_centers()
            ).select_related("course", "center")
        self.fields["user"].label_from_instance = lambda u: f"{u.full_display_name} ({u.email or u.phone})"
        self._style()

    def clean(self):
        data = super().clean()
        user, batch, status = data.get("user"), data.get("batch"), data.get("status")
        if not (user and batch and status in Enrollment.ACTIVE):
            return data
        old = self.instance if self.instance.pk else None
        # Only re-check when this edit takes a (new) slot: a new record, a batch change,
        # or bringing a withdrawn enrollment back.
        takes_slot = old is None or old.batch_id != batch.pk or old.status == Enrollment.WITHDRAWN
        if takes_slot:
            try:
                rules.check_can_enroll(user, batch, exclude_enrollment_id=old.pk if old else None)
            except rules.EnrollmentError as exc:
                raise ValidationError(str(exc))
        return data


def _assignable_roles(acting_user):
    """Superusers may hand out every role; administrators only Applicant and Staff."""
    if acting_user is not None and acting_user.is_superuser:
        return User.ROLE_CHOICES
    return [c for c in User.ROLE_CHOICES if c[0] != User.ROLE_ADMIN]


class UserCreateForm(StyledMixin, forms.ModelForm):
    """Admin creates an account (typically a Staff member)."""

    password1 = forms.CharField(label="Password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label="Confirm password", strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone", "role", "center", "is_active"]

    def __init__(self, *a, acting_user=None, **kw):
        super().__init__(*a, **kw)
        self.fields["role"].choices = _assignable_roles(acting_user)
        self.fields["role"].initial = User.ROLE_STAFF
        self.fields["first_name"].required = True
        self.fields["last_name"].required = True
        self.fields["center"].queryset = TrainingCenter.objects.filter(status="active")
        self.fields["center"].empty_label = "— none —"
        self.fields["is_active"].initial = True
        self._style()

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if email and User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email already exists.")
        return email or None

    def clean_phone(self):
        phone = canonical_phone(self.cleaned_data.get("phone") or "")
        if phone and not PH_MOBILE_RE.match(phone):
            raise ValidationError("Enter a valid Philippine mobile number (09XX XXX XXXX).")
        if phone and User.objects.filter(phone=phone).exists():
            raise ValidationError("An account with this mobile number already exists.")
        return phone or None

    def clean(self):
        data = super().clean()
        if not data.get("email") and not data.get("phone"):
            raise ValidationError("Enter an email address or a mobile number (they are used to log in).")
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        elif p1:
            try:
                validate_password(p1)
            except ValidationError as exc:
                self.add_error("password1", exc)
        if data.get("role") != User.ROLE_STAFF:
            data["center"] = None  # a training center only applies to Staff accounts
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.username = self.cleaned_data.get("email") or self.cleaned_data.get("phone")
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user


class UserEditForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "phone", "role", "center", "is_active"]

    def __init__(self, *a, acting_user=None, **kw):
        super().__init__(*a, **kw)
        self.fields["role"].choices = _assignable_roles(acting_user)
        if self.instance.role == User.ROLE_ADMIN and not self.instance.is_superuser:
            self.fields["role"].choices = User.ROLE_CHOICES  # keep the current value selectable
        self.fields["center"].queryset = TrainingCenter.objects.filter(status="active")
        self.fields["center"].empty_label = "— none —"
        if acting_user is not None and self.instance.pk == acting_user.pk:
            # You cannot demote, re-assign or deactivate yourself from here.
            for name in ("role", "center", "is_active"):
                self.fields[name].disabled = True
        self._style()

    def clean(self):
        data = super().clean()
        if data.get("role") and data["role"] != User.ROLE_STAFF:
            data["center"] = None
        return data


class AnnouncementForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Announcement
        fields = ["kind", "title", "body", "event_date", "center", "comments_enabled"]
        widgets = {
            "body": forms.Textarea(attrs={"rows": 5}),
            "event_date": forms.DateInput(attrs={"type": "date"}),
        }
        labels = {"center": "Audience (training center)", "event_date": "Event date (shows on the calendar)"}

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.user = user
        centers = TrainingCenter.objects.filter(status="active")
        if user is not None and not user.is_admin_role:
            # Staff post for their own center only; they cannot send to everyone.
            centers = centers.filter(pk__in=user.managed_centers().values("pk"))
            self.fields["center"].required = True
            self.fields["center"].empty_label = None
            if not self.instance.pk and centers.count() == 1:
                self.initial.setdefault("center", centers.first().pk)
        else:
            self.fields["center"].empty_label = "All training centers"
        self.fields["center"].queryset = centers
        self._style()

    def clean_title(self):
        title = " ".join(self.cleaned_data["title"].split())
        if len(title) < 3:
            raise ValidationError("Enter a title of at least 3 characters.")
        return title


class CommentForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = AnnouncementComment
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 3, "placeholder": "Write a comment...", "maxlength": 1000})}
        labels = {"body": ""}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fields["body"].error_messages["required"] = "Write something before posting."
        self._style()

    def clean_body(self):
        body = self.cleaned_data["body"].strip()
        if not body:
            raise ValidationError("Write something before posting.")
        return body


class ApplicantCenterForm(StyledMixin, forms.Form):
    center = forms.ModelChoiceField(
        queryset=TrainingCenter.objects.filter(status="active"),
        required=False,
        empty_label="No preference (only announcements for everyone)",
        label="Show announcements from",
    )

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


# --------------------------------------------------------- forgot password forms


class ForgotPasswordForm(StyledMixin, forms.Form):
    identifier = forms.CharField(
        max_length=150,
        error_messages={"required": "Enter the email or mobile number of your account."},
        widget=forms.TextInput(attrs={"placeholder": "Email or mobile number", "autocomplete": "username", "autofocus": True}),
    )

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_identifier(self):
        ident = self.cleaned_data["identifier"].strip()
        if "@" in ident:
            try:
                validate_email(ident)
            except ValidationError:
                raise ValidationError("Enter a valid email address.")
            self.kind, self.value = "email", ident.lower()
        else:
            phone = canonical_phone(ident)
            if not PH_MOBILE_RE.match(phone):
                raise ValidationError("Enter a valid email address or a Philippine mobile number (09XX XXX XXXX).")
            self.kind, self.value = "sms", phone
        return ident


class OTPForm(StyledMixin, forms.Form):
    code = forms.CharField(
        label="6-digit code",
        max_length=6,
        min_length=6,
        error_messages={"required": "Enter the 6-digit code.", "min_length": "The code has 6 digits.", "max_length": "The code has 6 digits."},
        widget=forms.TextInput(
            attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "placeholder": "123456", "autofocus": True, "pattern": "[0-9]{6}"}
        ),
    )

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()

    def clean_code(self):
        code = self.cleaned_data["code"].strip()
        if not code.isdigit():
            raise ValidationError("The code is made of digits only.")
        return code


class SetPasswordForm(StyledMixin, forms.Form):
    password1 = forms.CharField(
        label="New password", strip=False,
        widget=forms.PasswordInput(attrs={"placeholder": "New password", "autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label="Confirm new password", strip=False,
        widget=forms.PasswordInput(attrs={"placeholder": "Confirm new password", "autocomplete": "new-password"}),
    )

    def __init__(self, *a, user=None, **kw):
        super().__init__(*a, **kw)
        self.user = user
        self._style()

    def clean(self):
        data = super().clean()
        p1, p2 = data.get("password1"), data.get("password2")
        if p1 and p2 and p1 != p2:
            self.add_error("password2", "Passwords do not match.")
        elif p1:
            try:
                validate_password(p1, user=self.user)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return data


class GeneralSettingsForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = SiteSetting
        fields = ["system_name", "contact_email", "default_center", "auto_batch_enabled"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()


class NotificationSettingsForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = SiteSetting
        fields = ["email_notifications"]
        labels = {"email_notifications": "Send email copies of announcements"}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._style()
