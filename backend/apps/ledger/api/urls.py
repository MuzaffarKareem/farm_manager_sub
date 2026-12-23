from django.urls import path

from . import views

urlpatterns = [
    path("accounts/", views.accounts, name="ledger-accounts"),
    path("trial-balance/", views.trial_balance, name="ledger-trial-balance"),
]
