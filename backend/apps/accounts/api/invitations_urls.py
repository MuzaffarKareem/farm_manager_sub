from django.urls import path

from . import invitations

urlpatterns = [
    path("", invitations.invitations, name="invitations"),
    path("<int:pk>/revoke/", invitations.invitation_revoke, name="invitation-revoke"),
]
