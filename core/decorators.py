from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect


def role_required(*roles):
    """Guests -> login page. Wrong role -> that role's own home page.

    Home pages are `dashboard` (applicants) and `admin_dashboard` (staff and
    administrators); each home page accepts its own roles, so this never loops.
    """

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if request.user.role not in roles:
                if request.user.is_staff_role:
                    messages.error(request, "You do not have permission to open that page.")
                return redirect(request.user.home_url_name)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


user_required = role_required("user")  # applicants
manage_required = role_required("admin", "staff")  # anyone who works in /manage/
admin_required = role_required("admin")  # administrators and superusers only


def public_page(view):
    """Public pages are for guests and applicants; staff and admins are sent to their own area."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if request.user.is_authenticated and request.user.is_manager_role:
            return redirect("admin_dashboard")
        return view(request, *args, **kwargs)

    return wrapper
