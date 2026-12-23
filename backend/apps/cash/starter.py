from __future__ import annotations

from .models import FinancialAccount


def apply_starter() -> None:
    """Every farm has exactly one Farm Cash account."""
    if not FinancialAccount.objects.filter(kind=FinancialAccount.Kind.FARM_CASH).exists():
        FinancialAccount.objects.create(name="Farm Cash", kind=FinancialAccount.Kind.FARM_CASH)
