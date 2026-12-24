from django.urls import path

from . import users

urlpatterns = [
    path("", users.users, name="users"),
    path("ownership/", users.ownership, name="users-ownership"),
    path("<int:pk>/", users.user_detail, name="user-detail"),
    path("<int:pk>/reset-password/", users.user_reset_password, name="user-reset-password"),
    path("<int:pk>/partner/", users.user_partner, name="user-partner"),
    path("<int:pk>/<str:action>/", users.user_set_active, name="user-active"),
]
