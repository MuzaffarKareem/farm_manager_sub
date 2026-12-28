from django.urls import path

from apps.core import legal
from apps.farms import branding_api

from . import support, views

urlpatterns = [
    path("csrf/", views.csrf, name="auth-csrf"),
    path("login/", views.login_view, name="auth-login"),
    path("logout/", views.logout_view, name="auth-logout"),
    path("farm/", views.farm_info, name="auth-farm"),
    path("logo/", branding_api.logo, name="auth-logo"),
    path("legal/", legal.legal, name="auth-legal"),
    path("me/", views.me, name="auth-me"),
    path("join/", views.join, name="auth-join"),
    path("accept-invitation/", views.accept_invitation_view, name="auth-accept-invitation"),
    path("support-enter/", support.support_enter, name="auth-support-enter"),
    path("farms/", views.my_farms, name="auth-farms"),
    path("change-password/", views.change_password, name="auth-change-password"),
]
