from django.urls import path

from . import api

urlpatterns = [
    path("", api.subscription, name="subscription"),
    path("cancel/", api.cancel, name="subscription-cancel"),
    path("keep/", api.keep, name="subscription-keep"),
    path("plan/", api.plan, name="subscription-plan"),
]
