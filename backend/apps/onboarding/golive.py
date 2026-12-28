"""The go-live checklist (FR-O3), worked out from the farm's own data, never from a flag alone.

Four steps: (1) every cash and bank account has an approved opening balance, (2) partners exist,
(3) customers and vendors exist, (4) the trial balance says Balanced. The Owner may mark steps
1 to 3 "not needed here" (a farm with no bank, no partners, or starting from nothing); step 4 is
always a fact."""

from __future__ import annotations

import datetime
from typing import Any

from apps.approvals.models import Status
from apps.audit import services as audit
from apps.cash.models import CashOpeningBalance, FinancialAccount
from apps.farms.models import FarmProfile
from apps.ledger import selectors as ledger
from apps.masters.models import Customer
from apps.partners.models import Partner
from apps.purchases.models import Vendor

SKIPPABLE = ("money", "partners", "people")
KEYS = (*SKIPPABLE, "balanced")


class GoLiveError(ValueError):
    pass


def _skipped() -> list[str]:
    profile = FarmProfile.objects.defer("logo").first()
    return list(profile.golive_skipped) if profile else []


def _money() -> tuple[bool, str]:
    accounts = list(
        FinancialAccount.objects.filter(
            is_active=True, kind__in=[FinancialAccount.Kind.FARM_CASH, FinancialAccount.Kind.BANK]
        )
    )
    opened = set(
        CashOpeningBalance.objects.filter(status=Status.APPROVED, reversal_entry__isnull=True)
        .values_list("financial_account_id", flat=True)
        .distinct()
    )
    missing = [a.name for a in accounts if a.pk not in opened]
    if not accounts:
        return False, "No cash or bank account yet."
    if missing:
        return False, "No approved opening balance for: " + ", ".join(missing) + "."
    return True, f"{len(accounts)} account(s) have an approved opening balance."


def _partners() -> tuple[bool, str]:
    n = Partner.objects.filter(is_active=True).count()
    return (n > 0, f"{n} partner(s)." if n else "No partners yet.")


def _people() -> tuple[bool, str]:
    customers = Customer.objects.filter(is_walk_in=False, is_active=True).count()
    vendors = Vendor.objects.filter(is_active=True).count()
    if customers and vendors:
        return True, f"{customers} customer(s) and {vendors} vendor(s)."
    need = [w for w, n in (("customers", customers), ("vendors", vendors)) if not n]
    return False, "No " + " and no ".join(need) + " yet."


def checklist(as_of: datetime.date | None = None) -> dict[str, Any]:
    from datetime import date

    balances = ledger.trial_balance(as_of or date.max)
    debit = sum((b for _c, b in balances if b > 0), start=0)
    credit = sum((-b for _c, b in balances if b < 0), start=0)
    posted = any(b != 0 for _c, b in balances)
    skipped = _skipped()
    spec: list[tuple[str, str, tuple[bool, str], str]] = [
        ("money", "Cash and bank accounts with their opening balances", _money(), "/cash"),
        ("partners", "Partners", _partners(), "/partners"),
        ("people", "Customers and vendors", _people(), "/customers"),
    ]
    items: list[dict[str, Any]] = []
    for key, title, (ok, detail), link in spec:
        items.append(
            {
                "key": key,
                "title": title,
                "done": ok or key in skipped,
                "skipped": key in skipped and not ok,
                "detail": detail,
                "link": link,
                "can_skip": True,
            }
        )
    balanced = debit == credit
    items.append(
        {
            "key": "balanced",
            "title": "The trial balance says Balanced",
            "done": balanced,
            "skipped": False,
            "detail": ("Balanced." if posted else "Balanced (nothing posted yet).")
            if balanced
            else f"Out of balance by {abs(debit - credit):.2f}.",
            "link": "/reports/trial-balance",
            "can_skip": False,
        }
    )
    return {"items": items, "ready": all(i["done"] for i in items), "balanced": balanced}


def set_skipped(actor: Any, key: str, skipped: bool) -> dict[str, Any]:
    if key not in SKIPPABLE:
        raise GoLiveError("That step cannot be skipped")
    profile = FarmProfile.objects.select_for_update().get()
    before = list(profile.golive_skipped)
    now = [k for k in before if k != key] + ([key] if skipped else [])
    if sorted(now) != sorted(before):
        profile.golive_skipped = sorted(now)
        profile.save(update_fields=["golive_skipped"])
        audit.record(
            actor,
            "golive.skip" if skipped else "golive.unskip",
            "FarmProfile",
            profile.pk,
            {"skipped": before},
            {"skipped": sorted(now)},
        )
    return checklist()
