from django.urls import path

from . import users

urlpatterns = [
    path("", users.roles, name="roles"),
    path("codes/", users.role_codes, name="role-codes"),
    path("<int:pk>/", users.role_detail, name="role-detail"),
]
