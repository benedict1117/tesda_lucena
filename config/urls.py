from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    # Django's built-in admin is kept for developers only; the TESDA admin UI lives at /manage/
    path("django-admin/", admin.site.urls),
    path("", include("core.urls")),
]

# Uploaded files (training center photos). In production serve MEDIA_ROOT from the web server.
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
