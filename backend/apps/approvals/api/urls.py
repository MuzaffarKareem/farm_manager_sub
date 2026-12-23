from django.urls import path

from . import views

urlpatterns = [
    path("queue/", views.queue, name="approvals-queue"),
    path("<str:doc_type>/<int:pk>/<str:action>/", views.decide, name="approvals-decide"),
]
