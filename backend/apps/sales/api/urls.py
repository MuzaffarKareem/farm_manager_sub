from django.urls import path

from . import views

urlpatterns = [
    path("invoices/", views.invoices),
    path("invoices/<int:pk>/", views.invoice_detail),
    path("last-rates/", views.last_rates),
    path("opening-balances/", views.opening_balances),
]
