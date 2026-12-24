import pytest


@pytest.fixture(autouse=True)
def generous_plans() -> None:
    """Override of tests/conftest.py: these tests use the plans exactly as the SRS gives them."""
