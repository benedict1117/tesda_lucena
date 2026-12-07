"""Forgot Password with a one-time code (OTP) sent by e-mail or SMS.

Flow:  forgot_password  ->  verify_otp  ->  reset_password  ->  login

* The page never says whether an account exists: an unknown e-mail/number gets the same
  "we sent a code" screen (the code simply never arrives).
* Codes are 6 digits, valid for 10 minutes, burnt after 5 wrong guesses, and a new code can be
  requested after 60 seconds (max 5 per hour). Only a keyed hash of the code is stored.
* Choosing the new password needs a verified code; the code can be used once.
"""

import logging

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.core.mail import send_mail
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import ForgotPasswordForm, OTPForm, SetPasswordForm
from .models import Notification, PasswordResetOTP, SiteSetting, User
from .sms import send_sms
from .utils import mask_target

logger = logging.getLogger(__name__)

SESSION_KEY = "pwreset"
RESET_WINDOW_MINUTES = 15  # time allowed to type the new password after the code was verified


def _find_user(kind, value):
    if kind == "email":
        return User.objects.filter(email__iexact=value, is_active=True).first()
    return User.objects.filter(phone=value, is_active=True).first()


def _throttled(kind, value):
    """Per e-mail/number limit, the same for real and unknown accounts (so it leaks nothing)."""
    key = f"pwreset-sent:{kind}:{value}"
    if cache.get(key):
        return True
    cache.set(key, 1, int(PasswordResetOTP.RESEND_AFTER.total_seconds()))
    hourly = f"pwreset-hour:{kind}:{value}"
    count = cache.get(hourly, 0) + 1
    cache.set(hourly, count, 3600)
    return count > PasswordResetOTP.MAX_PER_HOUR


def _deliver(user, channel, code):
    """Send the code. Returns True when the message was handed over."""
    minutes = int(PasswordResetOTP.TTL.total_seconds() // 60)
    name = SiteSetting.load().system_name
    try:
        if channel == PasswordResetOTP.EMAIL:
            send_mail(
                f"{name}: your password reset code",
                f"Hello {user.display_name},\n\nYour password reset code is {code}.\n"
                f"It is valid for {minutes} minutes. Do not share it with anyone.\n\n"
                "If you did not ask to reset your password, you can ignore this message.",
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
                fail_silently=False,
            )
            return True
        return send_sms(
            user.phone, f"{name}: your password reset code is {code}. Valid for {minutes} minutes. Do not share it."
        )
    except Exception:  # SMTP down, bad credentials, ...: never show a stack trace to the visitor
        logger.exception("Could not deliver password reset code")
        return False


def _send_code(kind, value):
    """Issue + deliver a code if the account exists. Returns False only on a delivery failure."""
    user = _find_user(kind, value)
    if user is None:
        return True  # pretend: no difference for the visitor
    channel = PasswordResetOTP.EMAIL if kind == "email" else PasswordResetOTP.SMS
    _, code = PasswordResetOTP.issue(user, channel)
    return _deliver(user, channel, code)


def forgot_password(request):
    if request.user.is_authenticated:
        return redirect(request.user.home_url_name)
    form = ForgotPasswordForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        kind, value = form.kind, form.value
        if _throttled(kind, value):
            form.add_error("identifier", "Please wait a minute before asking for another code.")
        elif not _send_code(kind, value):
            form.add_error(None, "We could not send the code right now. Please try again in a few minutes.")
        else:
            request.session[SESSION_KEY] = {"kind": kind, "value": value, "hint": mask_target(value)}
            via = "email" if kind == "email" else "text message"
            messages.success(request, f"If an account matches, we sent a 6-digit code by {via}.")
            return redirect("verify_otp")
    return render(request, "auth/forgot_password.html", {"form": form})


def _pending(request):
    return request.session.get(SESSION_KEY)


def verify_otp(request):
    pending = _pending(request)
    if request.user.is_authenticated or not pending or "kind" not in pending:
        return redirect("forgot_password")
    form = OTPForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = _find_user(pending["kind"], pending["value"])
        otp = user.reset_codes.filter(used_at__isnull=True).first() if user else None
        if otp and otp.verify(form.cleaned_data["code"]):
            request.session[SESSION_KEY] = {"otp": otp.pk, "at": timezone.now().timestamp(), "hint": pending["hint"]}
            return redirect("reset_password")
        left = (PasswordResetOTP.MAX_ATTEMPTS - otp.attempts) if otp else 0
        if otp and not otp.is_usable:
            form.add_error("code", "Too many wrong attempts or the code expired. Request a new code.")
        elif otp:
            form.add_error("code", f"That code is not correct. {left} attempt{'s' if left != 1 else ''} left.")
        else:
            form.add_error("code", "That code is not correct or has expired. Request a new code.")
    return render(request, "auth/verify_otp.html", {"form": form, "hint": pending["hint"]})


@require_POST
def resend_otp(request):
    pending = _pending(request)
    if request.user.is_authenticated or not pending or "kind" not in pending:
        return redirect("forgot_password")
    if _throttled(pending["kind"], pending["value"]):
        messages.error(request, "Please wait a minute before asking for another code.")
    elif _send_code(pending["kind"], pending["value"]):
        messages.success(request, "A new code was sent. The earlier code no longer works.")
    else:
        messages.error(request, "We could not send the code right now. Please try again in a few minutes.")
    return redirect("verify_otp")


def reset_password(request):
    state = _pending(request)
    otp = None
    if state and "otp" in state:
        age = timezone.now().timestamp() - state.get("at", 0)
        otp = PasswordResetOTP.objects.select_related("user").filter(
            pk=state["otp"], verified_at__isnull=False, used_at__isnull=True
        ).first()
        if age > RESET_WINDOW_MINUTES * 60:
            otp = None
    if request.user.is_authenticated or otp is None:
        request.session.pop(SESSION_KEY, None)
        if not request.user.is_authenticated:
            messages.error(request, "Your reset session expired. Please start again.")
        return redirect("forgot_password" if not request.user.is_authenticated else request.user.home_url_name)
    form = SetPasswordForm(request.POST or None, user=otp.user)
    if request.method == "POST" and form.is_valid():
        user = otp.user
        user.set_password(form.cleaned_data["password1"])
        user.save(update_fields=["password"])  # changing the password also signs out every other session
        otp.used_at = timezone.now()
        otp.save(update_fields=["used_at"])
        PasswordResetOTP.objects.filter(user=user, used_at__isnull=True).update(used_at=timezone.now())
        for ident in filter(None, [user.email, user.phone]):
            cache.delete("loginfail:" + ident.lower())  # a reset also lifts a login lock
        if user.is_applicant:
            Notification.objects.create(
                user=user,
                kind=Notification.REMINDER,
                title="Password changed",
                message="Your password was changed. If this was not you, contact your TESDA office right away.",
            )
        request.session.pop(SESSION_KEY, None)
        messages.success(request, "Your password was changed. You can now log in with the new password.")
        return redirect("login")
    return render(request, "auth/reset_password.html", {"form": form, "hint": state.get("hint", "")})
