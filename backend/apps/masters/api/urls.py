from django.urls import path

from . import views

urlpatterns = [
    path("units/", views.units),
    path("customers/", views.customers),
    path("customers/<int:pk>/", views.customer_detail),
    path("customers/<int:pk>/statement/", views.statement),
    path("customers/<int:pk>/<str:action>/", views.customer_set_active),
    path("categories/", views.categories),
    path("items/", views.items),
    path("items/<int:pk>/", views.item_detail),
    path("items/<int:pk>/<str:action>/", views.item_set_active),
]
