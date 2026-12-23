"""Shared builders for report tests: a small hand-countable farm."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from django.test import Client

from apps.approvals import services as approvals
from apps.cash.models import FinancialAccount
from apps.masters.models import Item
from apps.payments import services as payments
from apps.returns import services as returns
from apps.sales import services as sales

D = Decimal
D1 = datetime.date(2026, 11, 5)
D2 = datetime.date(2026, 11, 6)
A, B = "farm-a.localhost", "farm-b.localhost"


def cash() -> FinancialAccount:
    return FinancialAccount.objects.get(kind="farm_cash")


def egg(name: str = "L1", rate: str = "4000.00", **parts: int) -> dict[str, Any]:
    return {"item_id": Item.objects.get(name=name).pk, "rate": rate, "parts": parts or {"box": 1}}


def feed(rate: str = "1850.00", bags: int = 3) -> dict[str, Any]:
    return {"item_id": Item.objects.get(name="Feed Bags").pk, "rate": rate, "parts": {"bag": bags}}


def invoice(admin, owner, customer, lines, day, discount=None, approve=True):  # type: ignore[no-untyped-def]
    doc = sales.create_invoice(
        actor=admin, customer_id=customer.pk, doc_date=day, lines=lines, discount=discount
    )
    return approvals.approve(doc, actor=owner) if approve else doc


def pay(admin, owner, customer, amount, day):  # type: ignore[no-untyped-def]
    doc = payments.create_payment(
        actor=admin,
        customer_id=customer.pk,
        financial_account_id=cash().pk,
        amount=amount,
        doc_date=day,
    )
    return approvals.approve(doc, actor=owner)


def ret(admin, owner, inv, lines, day):  # type: ignore[no-untyped-def]
    doc = returns.create_return(actor=admin, invoice_id=inv.pk, doc_date=day, lines=lines)
    return approvals.approve(doc, actor=owner)


def login(host: str, user: str) -> Client:
    c = Client()
    r = c.post(
        "/api/auth/login/",
        {"username": user, "password": "correct-horse-1"},
        content_type="application/json",
        HTTP_HOST=host,
    )
    assert r.status_code == 200
    return c


def get(c: Client, path: str, host: str = A):  # type: ignore[no-untyped-def]
    return c.get(path, HTTP_HOST=host)
