from django.urls import path

from . import views

urlpatterns = [
    path("", views.partners),
    path("shares/", views.shares),
    path("suggest-split/", views.suggest_split),
    path("allocations/", views.allocations),
    path("allocations/<int:pk>/", views.allocation_detail),
    path("withdrawals/", views.withdrawals),
    path("withdrawals/<int:pk>/", views.withdrawal_detail),
    path("<int:pk>/", views.partner_detail),
    path("<int:pk>/statement/", views.statement),
    path("<int:pk>/settle-custody/", views.settle_custody),
    path("<int:pk>/<str:action>/", views.partner_active),
]
