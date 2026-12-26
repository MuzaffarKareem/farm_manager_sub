"""Counts server errors (5xx) for the console's health page: time, route, status. No bodies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.http import HttpRequest, HttpResponse


class ServerErrorLogMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        if response.status_code >= 500:
            self._note(request.path, response.status_code)
        return response

    def process_exception(self, request: HttpRequest, exception: Exception) -> Any:
        self._note(request.path, 500)
        return None

    @staticmethod
    def _note(path: str, code: int) -> None:
        from .models import ServerError

        try:
            ServerError.objects.create(route=path[:120], status=code)
        except Exception:  # noqa: BLE001 - counting must never turn a 500 into something worse
            pass
