"""CSV import for customers, vendors and purchase items (FR-O3).

Two steps: ``check`` saves nothing and lists every problem row; ``run`` imports every row or none,
in one transaction, through the same services the screens use, so each rule and audit line applies.
UTF-8, at most 1 MB and 2,000 rows. Text cells lose leading formula characters (= + - @ tab CR)
so a spreadsheet opening an export of this data cannot run them. An opening balance is an ordinary
pending opening-balance document: the Owner still approves it."""

from __future__ import annotations

import csv
import datetime
import io
from collections.abc import Callable
from typing import Any

from django.db import transaction

from apps.expenses.models import ExpenseHead
from apps.masters import services as masters
from apps.masters.models import Customer
from apps.purchases import services as purchases
from apps.purchases.models import PurchaseItem, Vendor
from apps.sales import services as sales

MAX_BYTES = 1_000_000
MAX_ROWS = 2000
MAX_PROBLEMS = 100
_FORMULA = "=+-@\t\r"


class ImportRefused(ValueError):
    """The file cannot even be read (size, encoding, header); nothing was looked at further."""


class _Rollback(Exception):
    pass


_NUMERIC = {"credit_limit", "opening_balance", "default_rate"}


def clean_cell(value: Any, column: str = "") -> str:
    """Text cells lose leading formula characters. Number columns keep theirs: a "-5" there is
    refused as a number, never turned into 5, and a number is never stored as text."""
    text = str(value or "").strip()
    if column in _NUMERIC:
        return text
    while text and text[0] in _FORMULA:
        text = text[1:].lstrip()
    return text


# kind -> (required columns, allowed columns)
KINDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "customers": (
        ("name",),
        ("name", "phone", "address", "notes", "credit_limit", "opening_balance"),
    ),
    "vendors": (("name",), ("name", "phone", "address", "notes", "opening_balance")),
    "purchase_items": (("name", "unit", "head"), ("name", "unit", "head", "default_rate")),
}
SAMPLES = {
    "customers": "name,phone,address,credit_limit,opening_balance\n",
    "vendors": "name,phone,address,opening_balance\n",
    "purchase_items": "name,unit,head,default_rate\n",
}


def _read(text: str, kind: str) -> list[dict[str, str]]:
    if kind not in KINDS:
        raise ImportRefused("Choose what to import: customers, vendors or purchase items")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ImportRefused("The file is larger than 1 MB")
    text = text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(text))
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise ImportRefused("The file is empty") from None
    required, allowed = KINDS[kind]
    unknown = [h for h in header if h not in allowed]
    if unknown:
        raise ImportRefused(
            f"Unknown column(s): {', '.join(unknown)}. Allowed: {', '.join(allowed)}"
        )
    missing = [c for c in required if c not in header]
    if missing:
        raise ImportRefused(f"Missing column(s): {', '.join(missing)}")
    if len(set(header)) != len(header):
        raise ImportRefused("A column name is repeated")
    rows: list[dict[str, str]] = []
    for raw in reader:
        if not any(c.strip() for c in raw):
            continue  # blank line
        rows.append(
            {h: clean_cell(raw[i], h) if i < len(raw) else "" for i, h in enumerate(header)}
        )
        if len(rows) > MAX_ROWS:
            raise ImportRefused(f"More than {MAX_ROWS} rows; split the file")
    if not rows:
        raise ImportRefused("The file has a header but no rows")
    return rows


def _customer(actor: Any, row: dict[str, str], opening: datetime.date) -> None:
    made = masters.create_customer(
        actor=actor,
        name=row["name"],
        phone=row.get("phone", ""),
        address=row.get("address", ""),
        notes=row.get("notes", ""),
        credit_limit=row.get("credit_limit") or None,
    )
    if row.get("opening_balance"):
        sales.create_opening_balance(
            actor=actor, customer_id=made.pk, doc_date=opening, amount=row["opening_balance"]
        )


def _vendor(actor: Any, row: dict[str, str], opening: datetime.date) -> None:
    purchases.create_vendor(
        actor=actor,
        name=row["name"],
        phone=row.get("phone", ""),
        address=row.get("address", ""),
        notes=row.get("notes", ""),
        opening_balance=row.get("opening_balance") or None,
        opening_date=opening,
    )


def _purchase_item(actor: Any, row: dict[str, str], opening: datetime.date) -> None:
    head = ExpenseHead.objects.filter(name__iexact=row["head"], is_active=True).first()
    if head is None:
        raise purchases.PurchaseError(f"There is no expense head called {row['head']}")
    purchases.create_item(
        actor=actor,
        name=row["name"],
        unit_label=row["unit"],
        head_id=head.pk,
        default_rate=row.get("default_rate") or None,
    )


_MAKERS: dict[str, Callable[[Any, dict[str, str], datetime.date], None]] = {
    "customers": _customer,
    "vendors": _vendor,
    "purchase_items": _purchase_item,
}
_EXISTING = {
    "customers": lambda: {n.lower() for n in Customer.objects.values_list("name", flat=True)},
    "vendors": lambda: {n.lower() for n in Vendor.objects.values_list("name", flat=True)},
    "purchase_items": lambda: {
        n.lower() for n in PurchaseItem.objects.values_list("name", flat=True)
    },
}
_ERRORS = (masters.MasterError, purchases.PurchaseError, sales.SalesError)


def _process(
    kind: str, rows: list[dict[str, str]], actor: Any, opening: datetime.date, *, save: bool
) -> dict[str, Any]:
    existing = _EXISTING[kind]()
    seen: set[str] = set()
    problems: list[dict[str, Any]] = []
    skipped: list[str] = []
    made = 0

    def problem(n: int, field: str, message: str) -> None:
        if len(problems) < MAX_PROBLEMS:
            problems.append({"row": n, "field": field, "message": message})

    try:
        with transaction.atomic():
            for n, row in enumerate(rows, start=2):  # row 1 is the header
                key = row["name"].lower()
                if not key:
                    problem(n, "name", "The name is empty")
                    continue
                if key in seen:
                    problem(n, "name", f"{row['name']} appears twice in the file")
                    continue
                seen.add(key)
                if key in existing:
                    skipped.append(row["name"])  # reported, never duplicated
                    continue
                try:
                    with transaction.atomic():
                        _MAKERS[kind](actor, row, opening)
                    made += 1
                except _ERRORS as exc:
                    problem(n, "", str(exc))
            if problems or not save:
                raise _Rollback
    except _Rollback:
        pass
    return {
        "kind": kind,
        "rows": len(rows),
        "new": made,
        "skipped_existing": skipped,
        "problems": problems,
        "ok": not problems,
        "saved": bool(save and not problems),
    }


def check(kind: str, text: str, actor: Any, opening: datetime.date) -> dict[str, Any]:
    return _process(kind, _read(text, kind), actor, opening, save=False)


def run(kind: str, text: str, actor: Any, opening: datetime.date) -> dict[str, Any]:
    return _process(kind, _read(text, kind), actor, opening, save=True)
