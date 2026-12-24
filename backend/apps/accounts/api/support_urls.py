from django.urls import path

from . import support

urlpatterns = [
    path("", support.support_status, name="support"),
    path("allow/", support.support_allow, name="support-allow"),
    path("end/", support.support_end, name="support-end"),
]
