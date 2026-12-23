from django.urls import path

from . import views

urlpatterns = [
    path("", views.returns),
    path("returnable/", views.returnable),
    path("<int:pk>/", views.return_detail),
]
