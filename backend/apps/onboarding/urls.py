from django.urls import path

from . import api

urlpatterns = [
    path("checklist/", api.go_live),
    path("checklist/skip/", api.go_live_skip),
    path("domain/", api.own_domain),
    path("import/check/", api.import_check),
    path("import/", api.import_run),
    path("import/samples/", api.import_samples),
]
