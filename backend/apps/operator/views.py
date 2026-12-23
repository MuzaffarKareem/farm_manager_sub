from django.http import HttpRequest, JsonResponse


def health(request: HttpRequest) -> JsonResponse:
    """Health check. Runs without a farm; touches no farm data."""
    return JsonResponse({"status": "ok"})
