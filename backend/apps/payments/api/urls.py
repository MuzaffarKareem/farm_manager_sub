from django.urls import path

from . import views

urlpatterns = [
    path("", views.payments),
    path("preview/", views.preview),
    path("refunds/", views.refunds),
    path("refunds/<int:pk>/", views.refund_detail),
    path("<int:pk>/", views.payment_detail),
]
