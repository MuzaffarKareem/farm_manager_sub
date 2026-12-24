from django.apps import AppConfig


class SubscriptionsConfig(AppConfig):
    name = "apps.subscriptions"
    label = "subscriptions"

    def ready(self) -> None:
        from . import signals  # noqa: F401  (connects the "every farm starts a trial" receiver)
