import pytest

from apps.subscriptions import services as s
from apps.subscriptions.models import PlanFeature


@pytest.fixture(autouse=True)
def generous_plans(transactional_db: None) -> None:
    """Override of tests/conftest.py: these tests use the plans as the SRS gives them, except
    that two-step sign-in is left optional (tests/twostep covers the requirement)."""
    s.ensure_default_plans()
    PlanFeature.objects.filter(key="two_step").update(value="optional")
