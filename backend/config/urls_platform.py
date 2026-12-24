"""URLs served on the platform operator's address only."""

from django.contrib import admin
from django.urls import path

from apps.accounts.api.support import support_token
from apps.operator.views import health

urlpatterns = [
    path("health/", health),
    path("admin/", admin.site.urls),
    path("api/platform/support-token/", support_token, name="support-token"),
]
