"""Billing records (SRS 18.3): the platform's own bill to a farm, entered by the operator.

Nothing here touches a farm's ledger or any farm table. Invoices and payments are append-only; a
mistake is a credit note or a reversal. What a farm has PAID is always added up from the rows.
"""

from __future__ import annotations

import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from django.db import connection, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.farms.models import Farm

from . import services as s
from .models import Plan, PlatformAuditEvent, SubscriptionInvoice, SubscriptionPayment

ZERO = Decimal("0.00")
_LOCK_KEY = 8201  # advisory lock that serialises invoice numbering
_INVOICE_LOCK, _PAYMENT_LOCK = 8202, 8203


class BillingError(s.SubscriptionError):
    """A refused billing entry; the message says what to fix."""


def _money(value: Any, what: str = "Amount") -> Decimal:
    try:
        amount = Decimal(str(value).strip()).quantize(Decimal("0.01"), ROUND_HALF_UP)
    except (InvalidOperation, AttributeError, ValueError) as exc:
        raise BillingError(f"{what} must be a number") from exc
    if amount <= 0:
        raise BillingError(f"{what} must be more than zero")
    return amount


def _sum(qs: Any) -> Decimal:
    return qs.aggregate(t=Sum("amount"))["t"] or ZERO


def credited(invoice: SubscriptionInvoice) -> Decimal:
    return _sum(invoice.credits.all())


def paid(invoice: SubscriptionInvoice) -> Decimal:
    """Payments less reversals, added up from the rows (never stored)."""
    got = _sum(invoice.payments.filter(kind=SubscriptionPayment.PAYMENT))
    back = _sum(invoice.payments.filter(kind=SubscriptionPayment.REVERSAL))
    return got - back


def outstanding(invoice: SubscriptionInvoice) -> Decimal:
    if invoice.kind != SubscriptionInvoice.INVOICE:
        raise BillingError("A credit note has no balance.")
    return invoice.amount - credited(invoice) - paid(invoice)


def _next_seq() -> int:
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s)", [_LOCK_KEY])
    last = SubscriptionInvoice.objects.order_by("-seq").values_list("seq", flat=True).first()
    return (last or 0) + 1


def _lock_row(kind: int, pk: int) -> None:
    """Billing rows are append-only, so they cannot be ``SELECT ... FOR UPDATE``d (that needs the
    UPDATE right the app does not have). An advisory lock on the row's id does the same job."""
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(%s, %s)", [kind, pk])


def _farm(value: Farm | int) -> Farm:
    try:
        return value if isinstance(value, Farm) else Farm.objects.get(pk=value)
    except Farm.DoesNotExist as exc:
        raise BillingError("Unknown farm") from exc


@transaction.atomic
def create_invoice(
    farm: Farm | int,
    *,
    actor: Any,
    plan_code: str,
    amount: Any,
    periods: Any = 1,
    due_date: datetime.date | None = None,
    memo: str = "",
    period_start: datetime.datetime | None = None,
) -> SubscriptionInvoice:
    farm = _farm(farm)
    try:
        plan = Plan.objects.get(code=plan_code, is_active=True)
    except Plan.DoesNotExist as exc:
        raise BillingError(f"There is no active plan '{plan_code}'.") from exc
    if plan.code == "trial":
        raise BillingError("A bill needs a paid plan, not the trial.")
    try:
        count = int(periods)
    except (TypeError, ValueError) as exc:
        raise BillingError("Periods must be a whole number") from exc
    if not 1 <= count <= 24:
        raise BillingError("Periods must be from 1 to 24")
    invoice = SubscriptionInvoice.objects.create(
        seq=_next_seq(),
        farm=farm,
        kind=SubscriptionInvoice.INVOICE,
        plan=plan,
        periods=count,
        amount=_money(amount),
        due_date=due_date,
        period_start=period_start,
        memo=memo.strip()[:255],
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    s.platform_audit(
        actor,
        "billing.invoice_created",
        farm,
        after={"number": invoice.number, "plan": plan.code, "amount": str(invoice.amount)},
    )
    return invoice


@transaction.atomic
def create_credit_note(
    invoice: SubscriptionInvoice, *, actor: Any, amount: Any, memo: str = ""
) -> SubscriptionInvoice:
    """Fixes a wrong invoice. It may not take off more than what is still unpaid and uncredited."""
    _lock_row(_INVOICE_LOCK, invoice.pk)
    locked = SubscriptionInvoice.objects.get(pk=invoice.pk)
    if locked.kind != SubscriptionInvoice.INVOICE:
        raise BillingError("A credit note is made against an invoice.")
    value = _money(amount)
    room = outstanding(locked)
    if value > room:
        raise BillingError(
            f"Only {room} is still open on {locked.number}; it cannot be credited more."
        )
    note = SubscriptionInvoice.objects.create(
        seq=_next_seq(),
        farm=locked.farm,
        kind=SubscriptionInvoice.CREDIT_NOTE,
        credit_for=locked,
        amount=value,
        memo=memo.strip()[:255],
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    s.platform_audit(
        actor,
        "billing.credit_note_created",
        locked.farm,
        after={"number": note.number, "for": locked.number, "amount": str(value)},
    )
    return note


def _applied(invoice: SubscriptionInvoice) -> bool:
    return PlatformAuditEvent.objects.filter(
        action="billing.invoice_applied", after__invoice=invoice.number
    ).exists()


@transaction.atomic
def record_payment(
    invoice: SubscriptionInvoice,
    *,
    actor: Any,
    amount: Any,
    paid_on: datetime.date,
    method: str = "bank_transfer",
    reference: str = "",
    memo: str = "",
    now: datetime.datetime | None = None,
) -> SubscriptionPayment:
    """Enter money received. When the invoice is fully settled the farm's subscription moves
    (Past due or Suspended back to Active, period extended) once; part payments change nothing."""
    now = now or timezone.now()
    _lock_row(_INVOICE_LOCK, invoice.pk)
    locked = SubscriptionInvoice.objects.select_related("farm", "plan").get(pk=invoice.pk)
    if locked.kind != SubscriptionInvoice.INVOICE:
        raise BillingError("Payments are entered against an invoice.")
    if method not in dict(SubscriptionPayment.METHODS):
        raise BillingError("Choose a payment method from the list.")
    value = _money(amount)
    room = outstanding(locked)
    if value > room:
        raise BillingError(f"Only {room} is still open on {locked.number}.")
    payment = SubscriptionPayment.objects.create(
        farm=locked.farm,
        invoice=locked,
        kind=SubscriptionPayment.PAYMENT,
        amount=value,
        paid_on=paid_on,
        method=method,
        reference=reference.strip()[:120],
        memo=memo.strip()[:255],
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    s.platform_audit(
        actor,
        "billing.payment_recorded",
        locked.farm,
        after={"invoice": locked.number, "amount": str(value), "method": method},
    )
    if outstanding(locked) == ZERO and not _applied(locked):
        assert locked.plan is not None
        s.record_payment(
            locked.farm, plan_code=locked.plan.code, actor=actor, now=now, periods=locked.periods
        )
        s.platform_audit(
            actor, "billing.invoice_applied", locked.farm, after={"invoice": locked.number}
        )
    return payment


@transaction.atomic
def reverse_payment(
    payment: SubscriptionPayment, *, actor: Any, memo: str = ""
) -> SubscriptionPayment:
    """A payment entered by mistake, or one that bounced. The paid period is NOT taken back by
    itself (it was given in good faith): the operator suspends or edits the period by hand."""
    _lock_row(_PAYMENT_LOCK, payment.pk)
    locked = SubscriptionPayment.objects.select_related("invoice").get(pk=payment.pk)
    if locked.kind != SubscriptionPayment.PAYMENT:
        raise BillingError("Only a payment can be reversed.")
    if SubscriptionPayment.objects.filter(reverses=locked).exists():
        raise BillingError("That payment is already reversed.")
    back = SubscriptionPayment.objects.create(
        farm=locked.farm,
        invoice=locked.invoice,
        kind=SubscriptionPayment.REVERSAL,
        reverses=locked,
        amount=locked.amount,
        paid_on=timezone.localdate(),
        method=locked.method,
        reference=locked.reference,
        memo=memo.strip()[:255],
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    s.platform_audit(
        actor,
        "billing.payment_reversed",
        locked.farm,
        after={"invoice": locked.invoice.number, "amount": str(locked.amount)},
    )
    return back


def overdue_invoices(*, today: datetime.date | None = None) -> list[SubscriptionInvoice]:
    """The reminder list: invoices past their due date with money still open."""
    today = today or timezone.localdate()
    late = SubscriptionInvoice.objects.filter(
        kind=SubscriptionInvoice.INVOICE, due_date__lt=today
    ).select_related("farm")
    return [i for i in late if outstanding(i) > ZERO]
