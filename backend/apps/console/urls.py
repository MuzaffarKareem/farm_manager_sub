from django.urls import path

from apps.accounts.api.support import support_token

from . import api

urlpatterns = [
    path("csrf/", api.csrf),
    path("login/", api.sign_in),
    path("logout/", api.sign_out),
    path("me/", api.me),
    path("two-step/", api.two_step_status),
    path("two-step/setup/", api.two_step_setup),
    path("two-step/confirm/", api.two_step_confirm),
    path("two-step/disable/", api.two_step_disable),
    path("farms/", api.farms),
    path("farms/<int:pk>/<str:action>/", api.farm_action),
    path("settings/", api.platform_setting),
    path("plans/", api.plans),
    path("plans/<int:pk>/", api.plan_detail),
    path("invoices/", api.invoices),
    path("invoices/<int:pk>/credit/", api.invoice_credit),
    path("invoices/<int:pk>/payments/", api.invoice_pay),
    path("payments/", api.payments),
    path("payments/<int:pk>/reverse/", api.payment_reverse),
    path("support/", api.support),
    path("support-token/", support_token, name="support-token"),
    path("domains/", api.domain_requests),
    path("domains/<int:pk>/<str:action>/", api.domain_decide),
    path("announcements/", api.announcements),
    path("announcements/<int:pk>/end/", api.announcement_end),
    path("audit/", api.audit),
    path("health/", api.health),
]
