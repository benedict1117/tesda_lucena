from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    Announcement,
    Batch,
    Course,
    CourseCategory,
    Enrollment,
    Notification,
    SiteSetting,
    TrainingCenter,
    User,
)


@admin.register(User)
class CoreUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("TESDA", {"fields": ("role", "phone", "center")}),)
    list_display = ("username", "email", "phone", "role", "center", "is_active")
    list_filter = ("role", "center", "is_active")


for model in (Course, CourseCategory, TrainingCenter, Batch, Enrollment, Announcement, Notification, SiteSetting):
    admin.site.register(model)
