"""URLs served on a farm's own address. No /admin/, no whole-database tools (FR-T17)."""

from django.urls import include, path

from apps.audit.api import audit_log
from apps.farms import branding_api, export_api
from apps.operator.views import health

urlpatterns = [
    path("health/", health),
    path("api/auth/", include("apps.accounts.api.urls")),
    path("api/support/", include("apps.accounts.api.support_urls")),
    path("api/subscription/", include("apps.subscriptions.urls")),
    path("api/audit/", audit_log, name="audit-log"),
    path("api/onboarding/", include("apps.onboarding.urls")),
    path("api/export/", export_api.export_data, name="export"),
    path("api/branding/", branding_api.branding, name="branding"),
    path("api/users/", include("apps.accounts.api.users_urls")),
    path("api/invitations/", include("apps.accounts.api.invitations_urls")),
    path("api/roles/", include("apps.accounts.api.roles_urls")),
    path("api/pickers/", include("apps.core.picker_urls")),
    path("api/approvals/", include("apps.approvals.api.urls")),
    path("api/ledger/", include("apps.ledger.api.urls")),
    path("api/masters/", include("apps.masters.api.urls")),
    path("api/cash/", include("apps.cash.api.urls")),
    path("api/sales/", include("apps.sales.api.urls")),
    path("api/payments/", include("apps.payments.api.urls")),
    path("api/partners/", include("apps.partners.api.urls")),
    path("api/expenses/", include("apps.expenses.api.urls")),
    path("api/returns/", include("apps.returns.api.urls")),
    path("api/purchases/", include("apps.purchases.api.urls")),
    path("api/reports/", include("apps.reports.api.urls")),
]
