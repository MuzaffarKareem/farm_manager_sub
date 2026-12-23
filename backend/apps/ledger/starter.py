"""The starter chart of accounts: the single source for every new farm (SRS 6.1, FR-L1).

Every later change to the starter data must (1) change this list and (2) ship a data migration
that applies it to every existing farm. Expense-head accounts (5010, 5020, ...) are created
when a head is created, so they are not here.
"""

from __future__ import annotations

from .models import Account

STARTER_ACCOUNTS: list[tuple[str, str]] = [
    ("1010", "Farm Cash"),
    ("1020", "Bank"),
    ("1200", "Accounts Receivable"),
    ("1300", "Partner Custody"),
    ("2100", "Accounts Payable"),
    ("2200", "Partner Payable"),
    ("3100", "Partner Profit / Drawings"),
    ("3200", "Profit Allocation (clearing)"),
    ("3900", "Opening Balance Equity"),
    ("4000", "Sales"),
    ("4010", "Feed Sales"),
    ("4100", "Sales Returns"),
    ("4200", "Sales Discounts"),
    ("4900", "Other Income"),
    ("5000", "Expenses (general)"),
    ("5800", "Purchase Discounts"),
    ("5900", "Cash Short / Over"),
]


def apply_starter_chart() -> int:
    """Add any missing starter account to the current farm. Idempotent. Returns how many."""
    created = 0
    for code, name in STARTER_ACCOUNTS:
        _, was_created = Account.objects.get_or_create(code=code, defaults={"name": name})
        created += was_created
    return created
