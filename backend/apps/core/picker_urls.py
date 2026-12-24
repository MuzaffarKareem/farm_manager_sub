from django.urls import path

from .pickers import VIEWS

urlpatterns = [path(f"{kind}/", view, name=f"picker-{kind}") for kind, view in VIEWS.items()]
