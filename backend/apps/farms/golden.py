"""The template, written down (FR-L1). ``golden_template.json`` is what a new farm must contain,
exactly. Every later change to the starter data changes that file AND ships a data migration, so
a test (and ``manage.py check_template``) can hold every farm to it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

GOLDEN_PATH = Path(__file__).with_name("golden_template.json")


def describe_current_farm() -> dict[str, Any]:
    """What the CURRENT farm (inside farm_context) holds of the starter kinds, in a fixed order."""
    from apps.cash.models import FinancialAccount
    from apps.expenses.models import ExpenseHead
    from apps.ledger.models import Account
    from apps.masters.models import Customer, Item, ItemCategory, Unit

    return {
        "accounts": [[a.code, a.name] for a in Account.objects.order_by("code")],
        "financial_accounts": [
            [f.name, f.kind] for f in FinancialAccount.objects.order_by("name", "kind")
        ],
        "expense_heads": [
            [h.name, h.account.code]
            for h in ExpenseHead.objects.select_related("account").order_by("name")
        ],
        "units": [[u.code, u.name, u.eggs] for u in Unit.objects.order_by("code")],
        "categories": [c.name for c in ItemCategory.objects.order_by("name")],
        "items": [
            [i.name, i.category.name, i.kind]
            for i in Item.objects.select_related("category").order_by("name")
        ],
        "walk_in_customers": [c.name for c in Customer.objects.filter(is_walk_in=True)],
    }


def load_golden() -> dict[str, Any]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def template_problems(*, exact: bool) -> list[str]:
    """Differences between the current farm and the golden file. ``exact`` is for a new farm
    (nothing else may be there); an older farm may hold more, but never less."""
    have, want = describe_current_farm(), load_golden()
    problems: list[str] = []
    for kind, expected in want.items():
        got = have[kind]
        missing = [row for row in expected if row not in got]
        extra = [row for row in got if row not in expected]
        if missing:
            problems.append(f"{kind}: missing {missing}")
        if exact and extra:
            problems.append(f"{kind}: unexpected {extra}")
    return problems
