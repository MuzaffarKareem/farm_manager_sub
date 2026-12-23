from django.urls import path

from . import documents, views

urlpatterns = [
    path("opening-balances/", documents.opening_balances),
    path("opening-balances/<int:pk>/", documents.opening_balance_detail),
    path("transfers/", documents.transfers),
    path("transfers/<int:pk>/", documents.transfer_detail),
    path("adjustments/", documents.adjustments),
    path("adjustments/<int:pk>/", documents.adjustment_detail),
    path("counts/", documents.counts),
    path("counts/<int:pk>/", documents.count_detail),
    path("accounts/", views.accounts),
    path("accounts/<int:pk>/statement/", views.statement),
    path("accounts/<int:pk>/<str:action>/", views.set_active),
]
