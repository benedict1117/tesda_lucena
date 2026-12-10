"""Phase 1 – data foundation.

* roles (Applicant / Staff / Administrator) + staff -> training center assignment
* CourseCategory model; Course.category text column becomes a foreign key (data preserved)
* TrainingCenter: description, image, official website
* Batch: Open / Full / Closed / Upcoming status, structured days + start/end time,
  enrollment deadline (existing data converted: available -> open, ongoing -> closed)
* Enrollment: "Awaiting" label/order, withdrawn_at
* SiteSetting: auto-batch switch
"""

import datetime
import re

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

TIME_RE = re.compile(
    r"(\d{1,2}):(\d{2})\s*([AaPp][Mm])\s*[–—-]\s*(\d{1,2}):(\d{2})\s*([AaPp][Mm])"
)


def _to_time(hour, minute, meridiem):
    hour = int(hour) % 12
    if meridiem.lower() == "pm":
        hour += 12
    return datetime.time(hour, int(minute))


def categories_to_fk(apps, schema_editor):
    Course = apps.get_model("core", "Course")
    CourseCategory = apps.get_model("core", "CourseCategory")
    for course in Course.objects.all():
        name = (course.category or "").strip() or "General"
        category, _ = CourseCategory.objects.get_or_create(name=name)
        course.category_fk_id = category.pk
        course.save(update_fields=["category_fk"])


def categories_to_text(apps, schema_editor):
    Course = apps.get_model("core", "Course")
    for course in Course.objects.select_related("category_fk"):
        course.category = course.category_fk.name if course.category_fk_id else ""
        course.save(update_fields=["category"])


def _fmt(t):
    return t.strftime("%I:%M %p").lstrip("0")


def convert_batches(apps, schema_editor):
    Batch = apps.get_model("core", "Batch")
    Enrollment = apps.get_model("core", "Enrollment")
    for batch in Batch.objects.all():
        match = TIME_RE.search(batch.schedule_time or "")
        if match:
            h1, m1, p1, h2, m2, p2 = match.groups()
            batch.start_time = _to_time(h1, m1, p1)
            batch.end_time = _to_time(h2, m2, p2)
        else:
            batch.start_time, batch.end_time = datetime.time(8, 0), datetime.time(17, 0)
        batch.schedule_time = f"{_fmt(batch.start_time)} – {_fmt(batch.end_time)}"
        # old statuses: available -> open; ongoing (already started) -> closed to new enrollment
        batch.status = {"available": "open", "ongoing": "closed"}.get(batch.status, batch.status)
        taken = Enrollment.objects.filter(batch=batch).exclude(status="withdrawn").count()
        if batch.status in ("open", "upcoming") and taken >= batch.slots:
            batch.status = "full"
        batch.save(update_fields=["start_time", "end_time", "schedule_time", "status"])


def revert_batches(apps, schema_editor):
    Batch = apps.get_model("core", "Batch")
    for batch in Batch.objects.all():
        batch.status = {"open": "available", "full": "available"}.get(batch.status, batch.status)
        batch.save(update_fields=["status"])


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        # ---- course categories ------------------------------------------
        migrations.CreateModel(
            name="CourseCategory",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=80, unique=True)),
                ("description", models.CharField(blank=True, max_length=255)),
            ],
            options={"verbose_name_plural": "course categories", "ordering": ["name"]},
        ),
        migrations.AddField(
            model_name="course",
            name="category_fk",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.PROTECT, related_name="courses", to="core.coursecategory"
            ),
        ),
        migrations.RunPython(categories_to_fk, categories_to_text),
        migrations.RemoveField(model_name="course", name="category"),
        migrations.RenameField(model_name="course", old_name="category_fk", new_name="category"),
        migrations.AlterField(
            model_name="course",
            name="category",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="courses", to="core.coursecategory"
            ),
        ),
        # ---- training centers -------------------------------------------
        migrations.AddField(
            model_name="trainingcenter",
            name="description",
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name="trainingcenter",
            name="image",
            field=models.ImageField(blank=True, upload_to="centers/"),
        ),
        migrations.AddField(
            model_name="trainingcenter",
            name="website_url",
            field=models.URLField(blank=True, verbose_name="official website"),
        ),
        # ---- users / roles ----------------------------------------------
        migrations.AddField(
            model_name="user",
            name="center",
            field=models.ForeignKey(
                blank=True,
                help_text="Required for Staff accounts: the only center whose batches and announcements they manage.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="staff_members",
                to="core.trainingcenter",
                verbose_name="assigned training center",
            ),
        ),
        migrations.AlterField(
            model_name="user",
            name="role",
            field=models.CharField(
                choices=[("user", "Applicant"), ("staff", "Staff"), ("admin", "Administrator")],
                default="user",
                max_length=10,
            ),
        ),
        # ---- batches ----------------------------------------------------
        migrations.AddField(
            model_name="batch",
            name="days",
            field=models.CharField(
                default="Mon,Tue,Wed,Thu,Fri",
                help_text="Days of the week the class meets.",
                max_length=30,
                verbose_name="training days",
            ),
        ),
        migrations.AddField(
            model_name="batch",
            name="start_time",
            field=models.TimeField(default=datetime.time(8, 0)),
        ),
        migrations.AddField(
            model_name="batch",
            name="end_time",
            field=models.TimeField(default=datetime.time(17, 0)),
        ),
        migrations.AddField(
            model_name="batch",
            name="enrollment_deadline",
            field=models.DateField(
                blank=True,
                help_text="Last day applicants can enroll. Leave empty for no deadline.",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="batch",
            name="schedule_time",
            field=models.CharField(blank=True, editable=False, max_length=60),
        ),
        migrations.AlterField(
            model_name="batch",
            name="status",
            field=models.CharField(
                choices=[("open", "Open"), ("full", "Full"), ("closed", "Closed"), ("upcoming", "Upcoming")],
                default="open",
                help_text="'Full' is set automatically when no slots are left; choose 'Closed' to stop enrollment manually.",
                max_length=10,
            ),
        ),
        migrations.RunPython(convert_batches, revert_batches),
        # ---- enrollments ------------------------------------------------
        migrations.AddField(
            model_name="enrollment",
            name="withdrawn_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="enrollment",
            name="status",
            field=models.CharField(
                choices=[("enrolled", "Enrolled"), ("withdrawn", "Withdrawn"), ("pending", "Awaiting")],
                default="pending",
                max_length=10,
            ),
        ),
        # ---- site settings ----------------------------------------------
        migrations.AddField(
            model_name="sitesetting",
            name="auto_batch_enabled",
            field=models.BooleanField(
                default=False,
                help_text="When on, applicants who enroll in a course are placed in the earliest suitable open batch automatically.",
                verbose_name="automatic batch assignment",
            ),
        ),
    ]
