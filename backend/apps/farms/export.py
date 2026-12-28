"""One farm's data, handed to its Owner (SRS 19.5, FR-T18, G5): a zip with one CSV per table, a
JSON copy, the trial balance, balances, the logo and a note. It runs inside the farm's own request
(row-level security applied), reads through each model's scoped manager, and never includes a
password hash, a lock row, an idempotency key or an invitation code hash."""

from __future__ import annotations

import csv
import datetime
import io
import json
import zipfile
from decimal import Decimal
from typing import Any

from django.apps import apps as django_apps
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models

from .models import FarmOwned, FarmProfile

# Whole tables that are machinery, not the farm's records.
SKIP_MODELS = {"core.IdempotencyKey", "accounts.SignInFailure"}
SKIP_FIELD_WORDS = ("hash", "password", "secret")
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def farm_models() -> list[type[models.Model]]:
    found = [
        m
        for m in django_apps.get_models()
        if issubclass(m, FarmOwned) and not m._meta.abstract and m._meta.label not in SKIP_MODELS
    ]
    return sorted(found, key=lambda m: m._meta.db_table)


def _fields(model: type[models.Model]) -> list[models.Field[Any, Any]]:
    return [
        f
        for f in model._meta.concrete_fields
        if not isinstance(f, models.BinaryField) and not any(w in f.name for w in SKIP_FIELD_WORDS)
    ]


def csv_safe(value: Any) -> Any:
    """Text starting with a formula character is prefixed so a spreadsheet shows it as text.
    Numbers, dates and booleans are untouched (a negative amount stays a number)."""
    if isinstance(value, str) and value.startswith(_FORMULA):
        return "'" + value
    return value


def _table_csv(model: type[models.Model]) -> tuple[str, list[dict[str, Any]]]:
    fields = _fields(model)
    manager = model._default_manager  # the scoped manager: only the current farm
    rows = list(manager.order_by("pk").values(*[f.attname for f in fields]))
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([f.attname for f in fields])
    for row in rows:
        writer.writerow(
            [
                json.dumps(v, cls=DjangoJSONEncoder) if isinstance(v, (dict, list)) else csv_safe(v)
                for v in row.values()
            ]
        )
    return out.getvalue(), rows


def _trial_balance_csv(as_of: datetime.date) -> tuple[str, bool]:
    from apps.ledger import selectors
    from apps.ledger.models import Account

    names = {a.code: a.name for a in Account.objects.all()}
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["code", "account", "debit", "credit"])
    debit = credit = Decimal("0.00")
    for code, balance in selectors.trial_balance(as_of):
        if balance == 0:
            continue
        d, c = (balance, Decimal("0.00")) if balance > 0 else (Decimal("0.00"), -balance)
        debit, credit = debit + d, credit + c
        writer.writerow([code, csv_safe(names.get(code, "")), f"{d:.2f}", f"{c:.2f}"])
    writer.writerow(["", "Total", f"{debit:.2f}", f"{credit:.2f}"])
    return out.getvalue(), debit == credit


def _balances_csv() -> str:
    from apps.cash.models import FinancialAccount
    from apps.ledger import selectors as ledger
    from apps.masters.models import Customer
    from apps.purchases import selectors as purchases
    from apps.purchases.models import Vendor

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["kind", "name", "balance"])
    for a in FinancialAccount.objects.order_by("name"):
        writer.writerow(
            ["money held", csv_safe(a.name), f"{ledger.financial_account_balance(a.pk):.2f}"]
        )
    for c in Customer.objects.order_by("name"):
        writer.writerow(["customer owes", csv_safe(c.name), f"{ledger.customer_balance(c.pk):.2f}"])
    for v in Vendor.objects.order_by("name"):
        writer.writerow(
            ["we owe vendor", csv_safe(v.name), f"{purchases.vendor_balance(v.pk):.2f}"]
        )
    return out.getvalue()


def build_export(
    farm_name: str, *, today: datetime.date, now: datetime.datetime
) -> tuple[bytes, dict[str, Any]]:
    """The zip file and a small summary (table and row counts, whether the books balance)."""
    buffer = io.BytesIO()
    summary: dict[str, Any] = {"tables": {}}
    data: dict[str, list[dict[str, Any]]] = {}
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for model in farm_models():
            text, rows = _table_csv(model)
            name = model._meta.db_table
            z.writestr(f"tables/{name}.csv", text)
            data[name] = rows
            summary["tables"][name] = len(rows)
        z.writestr("data.json", json.dumps(data, cls=DjangoJSONEncoder, indent=1))
        tb, balanced = _trial_balance_csv(today)
        z.writestr("trial_balance.csv", tb)
        z.writestr("balances.csv", _balances_csv())
        profile = FarmProfile.objects.first()
        if profile and profile.logo and profile.logo_type:
            z.writestr(
                f"logo.{'jpg' if profile.logo_type == 'jpeg' else 'png'}", bytes(profile.logo)
            )
        z.writestr(
            "README.txt",
            f"Data of {farm_name}\nExported {now:%Y-%m-%d %H:%M} UTC.\n\n"
            "tables/      one CSV file per table (all your records, with their ids)\n"
            "data.json    the same records in one JSON file\n"
            "trial_balance.csv  the trial balance up to today\n"
            "balances.csv what each account holds, what customers owe, what you owe vendors\n"
            "Passwords, sign-in locks and internal keys are never included.\n",
        )
    summary["balanced"] = balanced
    return buffer.getvalue(), summary
