from django.urls import path

from . import views

urlpatterns = [
    path("vendors/", views.vendors),
    path("vendors/<int:pk>/", views.vendor_detail),
    path("vendors/<int:pk>/statement/", views.statement),
    path("vendors/<int:pk>/<str:action>/", views.vendor_active),
    path("items/", views.items),
    path("items/<int:pk>/", views.item_detail),
    path("items/<int:pk>/<str:action>/", views.item_active),
    path("opening-balances/", views.opening_balances),
    path("opening-balances/<int:pk>/", views.opening_balance_detail),
    path("bills/", views.bills),
    path("bills/<int:pk>/", views.bill_detail),
    path("credit-notes/", views.credit_notes),
    path("credit-notes/<int:pk>/", views.credit_note_detail),
    path("payments/", views.payments),
    path("payments/<int:pk>/", views.payment_detail),
]
