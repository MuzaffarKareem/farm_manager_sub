"""The operator's console API (SRS 19.1). Platform address only; operators only.

FR-PL1: nothing here reads a farm's business tables. A farm appears as its name, address, plan,
state, dates and head counts, all kept in platform tables."""

from __future__ import annotations

import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from django.contrib.auth import login, logout
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.request import Request
from rest_framework.response import Response

from apps.accounts import twostep
from apps.accounts.models import Person, SupportAccessGrant
from apps.core.api import body
from apps.farms.models import Farm
from apps.onboarding.provisioning import ProvisionError, provision_farm
from apps.subscriptions import billing, cycle
from apps.subscriptions import services as s
from apps.subscriptions.models import (
    Plan,
    PlanFeature,
    PlatformAuditEvent,
    Subscription,
    SubscriptionInvoice,
    SubscriptionPayment,
)

from . import domains, lockout
from .models import Announcement, BackupRun, DomainRequest, ServerError

BAD_LOGIN = {"detail": "Wrong login name or password."}
CODE_NEEDED = {"detail": "Enter the code from your authenticator app.", "code_required": True}
CODE_WRONG = {"detail": "That code is not right.", "code_required": True}
_DUMMY = Person()
_DUMMY.set_password("not-a-real-password")  # checked for unknown names so timing tells nothing
OPERATOR_SESSION_HOURS = 8


class IsOperator(BasePermission):
    def has_permission(self, request: Request, view: Any) -> bool:
        u = request.user
        return bool(u and u.is_authenticated and getattr(u, "is_platform", False))


OPERATOR = [IsOperator]
ERRORS = (s.SubscriptionError, ProvisionError, domains.DomainError)


def _address(request: Any) -> str:
    from apps.accounts.api.views import _address as address

    return address(request)


def operate(view: Any) -> Any:
    """A console write: a refused rule is a 400 with its message."""
    from functools import wraps

    @wraps(view)
    def inner(*a: Any, **k: Any) -> Response:
        try:
            return view(*a, **k)  # type: ignore[no-any-return]
        except ERRORS as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    return inner


# --- sign-in ------------------------------------------------------------------------------------


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
@ensure_csrf_cookie
def csrf(request: Request) -> Response:
    return Response({"detail": "ok"})


@api_view(["POST"])
@authentication_classes([])
@permission_classes([AllowAny])
@csrf_protect
def sign_in(request: Request) -> Response:
    data = body(request)
    name = str(data.get("login_name", "")).strip()[:64]
    address = _address(request._request)
    if lockout.is_locked(name, address):  # the same answer as a wrong password
        return Response(BAD_LOGIN, status=status.HTTP_400_BAD_REQUEST)
    person = Person.objects.filter(login_name=name, is_platform=True, is_active=True).first()
    password = str(data.get("password", ""))
    if person is None:
        _DUMMY.check_password(password)
    if person is None or not person.check_password(password):
        lockout.record_failure(name, address)
        return Response(BAD_LOGIN, status=status.HTTP_400_BAD_REQUEST)
    if twostep.is_enabled(person):
        code = str(data.get("code", "")).strip()
        if not code:
            return Response(CODE_NEEDED, status=status.HTTP_400_BAD_REQUEST)
        if not twostep.verify(person, code):
            lockout.record_failure(name, address)
            return Response(CODE_WRONG, status=status.HTTP_400_BAD_REQUEST)
    lockout.clear(name)
    login(request._request, person, backend="apps.accounts.backends.MembershipBackend")
    request._request.session.set_expiry(OPERATOR_SESSION_HOURS * 3600)
    s.platform_audit(person, "operator.login", None)
    return Response({"detail": "ok"})


@api_view(["POST"])
@permission_classes(OPERATOR)
def sign_out(request: Request) -> Response:
    s.platform_audit(request.user, "operator.logout", None)
    logout(request._request)
    return Response({"detail": "ok"})


@api_view(["GET"])
@permission_classes(OPERATOR)
def me(request: Request) -> Response:
    u: Any = request.user
    return Response({"login_name": u.login_name, "display_name": u.display_name})


# --- farms --------------------------------------------------------------------------------------


def _day(value: datetime.datetime | None) -> str | None:
    return value.isoformat() if value else None


def _farm_row(farm: Farm, now: datetime.datetime) -> dict[str, Any]:
    sub: Subscription | None = getattr(farm, "subscription", None)
    usage = getattr(farm, "usage", None)
    domains = sorted(d.host for d in farm.domains.all())
    return {
        "id": farm.pk,
        "name": farm.name,
        "address": domains[0] if domains else "",
        "plan": sub.plan.name if sub else None,
        "plan_code": sub.plan.code if sub else None,
        "state": s.effective_state(sub, now) if sub else None,
        "on_hold": bool(sub and sub.on_hold),
        "trial_ends_at": _day(sub.trial_ends_at) if sub and sub.period_end is None else None,
        "paid_until": _day(sub.period_end) if sub else None,
        "cancel_pending": bool(sub and sub.cancel_at_period_end),
        "created_at": farm.created_at.isoformat(),
        "last_activity": _day(usage.last_activity) if usage else None,
        "people": usage.people if usage else 0,
        "people_limit": sub.plan.max_people if sub else 0,
    }


def _farms() -> Any:
    return Farm.objects.select_related("subscription__plan", "usage").prefetch_related("domains")


@api_view(["GET", "POST"])
@permission_classes(OPERATOR)
@operate
def farms(request: Request) -> Response:
    if request.method == "POST":
        d = body(request)
        made = provision_farm(
            name=d.get("name"),
            address=d.get("address"),
            owner_username=d.get("owner_username"),
            owner_password=d.get("owner_password"),
            owner_display_name=d.get("owner_display_name", ""),
            time_zone=d.get("time_zone") or "UTC",
            currency_label=d.get("currency_label", ""),
            phone=d.get("phone", ""),
            street=d.get("street", ""),
            operator=request.user,
        )
        return Response(
            {
                "id": made.farm.pk,
                "address": made.host,
                "owner_username": made.owner_username,
                "password": made.password,  # shown this once; None when the operator typed it
            },
            status=status.HTTP_201_CREATED,
        )
    now = timezone.now()
    rows = [_farm_row(f, now) for f in _farms().order_by("-created_at", "-pk")]
    q = request.query_params.get("q", "").strip().lower()
    if q:
        rows = [r for r in rows if q in r["name"].lower() or q in r["address"]]
    return Response(rows)


ACTIONS = {"extend-trial", "suspend", "reactivate", "cancel", "evaluate"}


@api_view(["POST"])
@permission_classes(OPERATOR)
@operate
def farm_action(request: Request, pk: int, action: str) -> Response:
    farm = Farm.objects.filter(pk=pk).first()
    if farm is None or action not in ACTIONS:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    op = request.user
    if action == "extend-trial":
        try:
            days = int(str(body(request).get("days")))
        except (TypeError, ValueError) as exc:
            raise s.SubscriptionError("Days must be a whole number") from exc
        s.extend_trial(farm, days=days, actor=op)
    elif action == "suspend":
        s.operator_suspend(farm, actor=op)
    elif action == "reactivate":
        s.operator_reactivate(farm, actor=op)
    elif action == "cancel":
        s.cancel(farm, actor=op)
    else:
        s.evaluate(farm)
    return Response(_farm_row(_farms().get(pk=pk), timezone.now()))


# --- plans --------------------------------------------------------------------------------------

FEATURE_VALUES: dict[str, set[str]] = {
    "purchases": {"on", "off"},
    "custom_roles": {"on", "off"},
    "own_domain": {"on", "off"},
    "export": {"on", "off"},
    "two_step": {"off", "optional", "required_owner"},
}


def _plan(p: Plan) -> dict[str, Any]:
    return {
        "id": p.pk,
        "code": p.code,
        "name": p.name,
        "period_days": p.period_days,
        "grace_days": p.grace_days,
        "max_people": p.max_people,
        "price": None if p.price is None else f"{p.price:.2f}",
        "is_active": p.is_active,
        "features": {f.key: f.value for f in p.features.all()},
    }


@api_view(["GET"])
@permission_classes(OPERATOR)
def plans(request: Request) -> Response:
    return Response([_plan(p) for p in Plan.objects.prefetch_related("features").order_by("sort")])


def _bounded(value: Any, low: int, high: int, what: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise s.SubscriptionError(f"{what} must be a whole number") from exc
    if not low <= number <= high:
        raise s.SubscriptionError(f"{what} must be from {low} to {high}")
    return number


def _price(value: Any) -> Decimal | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        price = Decimal(str(value).strip()).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise s.SubscriptionError("The price must be a number") from exc
    if not Decimal("0") < price <= Decimal("999999999"):
        raise s.SubscriptionError("The price must be more than zero")
    return price


SETTING_TEXT = {
    "currency": 12,
    "pay_instructions": 2000,
    "seller_name": 120,
    "seller_details": 1000,
}


def _setting(row: Any) -> dict[str, Any]:
    keys = ("invoice_lead_days", *SETTING_TEXT)
    return {k: getattr(row, k) for k in keys}


@api_view(["GET", "PUT"])
@permission_classes(OPERATOR)
@operate
def platform_setting(request: Request) -> Response:
    row = cycle.platform_settings()
    if request.method == "PUT":
        d = body(request)
        before = _setting(row)
        if "invoice_lead_days" in d:
            row.invoice_lead_days = _bounded(d["invoice_lead_days"], 0, 30, "Lead days")
        for key, size in SETTING_TEXT.items():
            if key in d:
                value = str(d[key]).strip()
                if len(value) > size:
                    raise s.SubscriptionError(f"{key} is at most {size} characters")
                setattr(row, key, value)
        row.save()
        s.platform_audit(request.user, "settings.edit", None, before=before, after=_setting(row))
    return Response(_setting(row))


@api_view(["PUT"])
@permission_classes(OPERATOR)
@operate
def plan_detail(request: Request, pk: int) -> Response:
    plan = Plan.objects.prefetch_related("features").filter(pk=pk).first()
    if plan is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    d = body(request)
    before = _plan(plan)
    if "name" in d:
        name = str(d["name"]).strip()
        if not 2 <= len(name) <= 60:
            raise s.SubscriptionError("The plan name is 2 to 60 characters")
        plan.name = name
    if "max_people" in d:
        plan.max_people = _bounded(d["max_people"], 1, 1000, "People")
    if "period_days" in d:
        plan.period_days = _bounded(d["period_days"], 1, 400, "Period days")
    if "grace_days" in d:
        plan.grace_days = _bounded(d["grace_days"], 0, 120, "Grace days")
    if "price" in d:
        plan.price = _price(d["price"])
    if "is_active" in d:
        if plan.code == "trial" and not d["is_active"]:
            raise s.SubscriptionError("The trial plan stays on")
        plan.is_active = bool(d["is_active"])
    features = d.get("features") or {}
    for key, value in features.items():
        if key not in FEATURE_VALUES or value not in FEATURE_VALUES[key]:
            raise s.SubscriptionError(f"Feature {key}: {value!r} is not allowed")
    plan.save()
    for key, value in features.items():
        PlanFeature.objects.update_or_create(plan=plan, key=key, defaults={"value": value})
    after = _plan(Plan.objects.prefetch_related("features").get(pk=pk))
    s.platform_audit(request.user, "plan.edit", None, before=before, after=after)
    return Response(after)


# --- billing ------------------------------------------------------------------------------------


def _invoice(i: SubscriptionInvoice) -> dict[str, Any]:
    return {
        "id": i.pk,
        "number": i.number,
        "farm_id": i.farm_id,
        "farm": i.farm.name,
        "kind": i.kind,
        "plan": i.plan.name if i.plan else "",
        "periods": i.periods,
        "amount": f"{i.amount:.2f}",
        "due_date": i.due_date.isoformat() if i.due_date else None,
        "for": i.credit_for.number if i.credit_for else None,
        "outstanding": f"{billing.outstanding(i):.2f}" if i.kind == "invoice" else None,
        "memo": i.memo,
        "created_at": i.created_at.isoformat(),
    }


def _payment(p: SubscriptionPayment) -> dict[str, Any]:
    return {
        "id": p.pk,
        "invoice": p.invoice.number,
        "invoice_id": p.invoice_id,
        "farm": p.farm.name,
        "kind": p.kind,
        "amount": f"{p.amount:.2f}",
        "paid_on": p.paid_on.isoformat(),
        "method": p.method,
        "reference": p.reference,
        "reversed": p.kind == "payment" and hasattr(p, "reversed_by"),
    }


@api_view(["GET", "POST"])
@permission_classes(OPERATOR)
@operate
def invoices(request: Request) -> Response:
    if request.method == "POST":
        d = body(request)
        farm = Farm.objects.filter(pk=d.get("farm_id") or 0).first()
        if farm is None:
            raise s.SubscriptionError("Choose a farm")
        due = parse_date(str(d["due_date"])) if d.get("due_date") else None
        made = billing.create_invoice(
            farm,
            actor=request.user,
            plan_code=str(d.get("plan_code", "")),
            amount=d.get("amount"),
            periods=d.get("periods", 1),
            due_date=due,
            memo=str(d.get("memo", "")),
        )
        return Response(_invoice(made), status=status.HTTP_201_CREATED)
    rows = SubscriptionInvoice.objects.select_related("farm", "plan", "credit_for")
    if request.query_params.get("farm"):
        rows = rows.filter(farm_id=request.query_params["farm"])
    if request.query_params.get("overdue") == "1":
        return Response([_invoice(i) for i in billing.overdue_invoices()])
    return Response([_invoice(i) for i in rows.order_by("-seq")[:300]])


@api_view(["POST"])
@permission_classes(OPERATOR)
@operate
def invoice_credit(request: Request, pk: int) -> Response:
    inv = SubscriptionInvoice.objects.filter(pk=pk).first()
    if inv is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    d = body(request)
    note = billing.create_credit_note(
        inv, actor=request.user, amount=d.get("amount"), memo=str(d.get("memo", ""))
    )
    return Response(_invoice(note), status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes(OPERATOR)
@operate
def invoice_pay(request: Request, pk: int) -> Response:
    inv = SubscriptionInvoice.objects.filter(pk=pk).first()
    if inv is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    d = body(request)
    paid_on = parse_date(str(d.get("paid_on", "")))
    if paid_on is None:
        raise s.SubscriptionError("Enter the date the money arrived (YYYY-MM-DD)")
    pay = billing.record_payment(
        inv,
        actor=request.user,
        amount=d.get("amount"),
        paid_on=paid_on,
        method=str(d.get("method", "bank_transfer")),
        reference=str(d.get("reference", "")),
        memo=str(d.get("memo", "")),
    )
    return Response(_payment(pay), status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes(OPERATOR)
def payments(request: Request) -> Response:
    rows = SubscriptionPayment.objects.select_related("farm", "invoice").order_by("-id")
    if request.query_params.get("farm"):
        rows = rows.filter(farm_id=request.query_params["farm"])
    return Response([_payment(p) for p in rows[:300]])


@api_view(["POST"])
@permission_classes(OPERATOR)
@operate
def payment_reverse(request: Request, pk: int) -> Response:
    pay = SubscriptionPayment.objects.filter(pk=pk).first()
    if pay is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    back = billing.reverse_payment(pay, actor=request.user, memo=str(body(request).get("memo", "")))
    return Response(_payment(back), status=status.HTTP_201_CREATED)


# --- support ------------------------------------------------------------------------------------


@api_view(["GET"])
@permission_classes(OPERATOR)
def support(request: Request) -> Response:
    """Which farms have allowed support, and for how long. Never what is inside them."""
    now = timezone.now()
    rows = SupportAccessGrant.objects.select_related("farm").order_by("-id")[:100]
    return Response(
        [
            {
                "id": g.pk,
                "farm_id": g.farm_id,
                "farm": g.farm.name,
                "starts_at": g.starts_at.isoformat(),
                "ends_at": g.ends_at.isoformat(),
                "ended_at": _day(g.ended_at),
                "active": g.ended_at is None and g.starts_at <= now < g.ends_at,
            }
            for g in rows
        ]
    )


# --- announcements ------------------------------------------------------------------------------


def _announcement(a: Announcement, now: datetime.datetime) -> dict[str, Any]:
    live = a.ended_at is None and a.starts_at <= now and (a.ends_at is None or now < a.ends_at)
    return {
        "id": a.pk,
        "text": a.text,
        "farm_id": a.farm_id,
        "farm": a.farm.name if a.farm else None,
        "starts_at": a.starts_at.isoformat(),
        "ends_at": _day(a.ends_at),
        "ended_at": _day(a.ended_at),
        "live": live,
    }


@api_view(["GET", "POST"])
@permission_classes(OPERATOR)
@operate
def announcements(request: Request) -> Response:
    now = timezone.now()
    if request.method == "POST":
        d = body(request)
        text = str(d.get("text", "")).strip()
        if not 3 <= len(text) <= 300:
            raise s.SubscriptionError("The announcement is 3 to 300 characters")
        farm = None
        if d.get("farm_id"):
            farm = Farm.objects.filter(pk=d["farm_id"]).first()
            if farm is None:
                raise s.SubscriptionError("Unknown farm")
        starts = parse_datetime(str(d["starts_at"])) if d.get("starts_at") else now
        ends = parse_datetime(str(d["ends_at"])) if d.get("ends_at") else None
        if starts is None or (d.get("ends_at") and ends is None):
            raise s.SubscriptionError("Dates look like 2026-12-31T09:00:00Z")
        if ends is not None and ends <= starts:
            raise s.SubscriptionError("It must end after it starts")
        made = Announcement.objects.create(
            text=text,
            farm=farm,
            starts_at=starts,
            ends_at=ends,
            created_by=cast(Person, request.user),
        )
        s.platform_audit(
            request.user, "announcement.create", farm, after={"id": made.pk, "text": text}
        )
        return Response(_announcement(made, now), status=status.HTTP_201_CREATED)
    rows = Announcement.objects.select_related("farm").order_by("-id")[:100]
    return Response([_announcement(a, now) for a in rows])


@api_view(["POST"])
@permission_classes(OPERATOR)
@operate
def announcement_end(request: Request, pk: int) -> Response:
    a = Announcement.objects.select_related("farm").filter(pk=pk).first()
    if a is None:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    if a.ended_at is not None:
        raise s.SubscriptionError("That announcement has already ended")
    a.ended_at = timezone.now()
    a.save(update_fields=["ended_at"])
    s.platform_audit(request.user, "announcement.end", a.farm, after={"id": a.pk})
    return Response(_announcement(a, timezone.now()))


# --- own domains --------------------------------------------------------------------------------


def _domain(r: DomainRequest) -> dict[str, Any]:
    return {
        "id": r.pk,
        "farm_id": r.farm_id,
        "farm": r.farm.name,
        "host": r.host,
        "status": r.status,
        "created_at": r.created_at.isoformat(),
        "decided_at": _day(r.decided_at),
    }


@api_view(["GET"])
@permission_classes(OPERATOR)
def domain_requests(request: Request) -> Response:
    rows = DomainRequest.objects.select_related("farm").order_by("-id")[:100]
    return Response([_domain(r) for r in rows])


@api_view(["POST"])
@permission_classes(OPERATOR)
@operate
def domain_decide(request: Request, pk: int, action: str) -> Response:
    req = DomainRequest.objects.select_related("farm").filter(pk=pk).first()
    if req is None or action not in {"approve", "reject"}:
        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
    return Response(_domain(domains.decide(req, request.user, approve=action == "approve")))


# --- platform audit log -------------------------------------------------------------------------


@api_view(["GET"])
@permission_classes(OPERATOR)
def audit(request: Request) -> Response:
    q = request.query_params
    rows = PlatformAuditEvent.objects.select_related("farm", "actor").order_by("-id")
    if q.get("action"):
        rows = rows.filter(action__startswith=q["action"])
    if q.get("farm"):
        rows = rows.filter(farm_id=q["farm"])
    if q.get("from") and (day := parse_date(q["from"])):
        rows = rows.filter(created_at__date__gte=day)
    if q.get("to") and (day := parse_date(q["to"])):
        rows = rows.filter(created_at__date__lte=day)
    try:
        size = max(1, min(int(q.get("page_size", 50)), 200))
        page = max(1, int(q.get("page", 1)))
    except ValueError:
        size, page = 50, 1
    total = rows.count()
    pages = max(1, -(-total // size))
    page = min(page, pages)
    chunk = rows[(page - 1) * size : page * size]
    return Response(
        {
            "rows": [
                {
                    "id": e.pk,
                    "at": e.created_at.isoformat(),
                    "actor": e.actor.login_name if e.actor else "system",
                    "action": e.action,
                    "farm": e.farm.name if e.farm else None,
                    "before": e.before,
                    "after": e.after,
                }
                for e in chunk
            ],
            "page": page,
            "pages": pages,
            "page_size": size,
            "total": total,
        }
    )


# --- health -------------------------------------------------------------------------------------


@api_view(["GET"])
@permission_classes(OPERATOR)
def health(request: Request) -> Response:
    now = timezone.now()
    last = MigrationRecorder.Migration.objects.order_by("-id").first()
    by_state: dict[str, int] = {}
    for sub in Subscription.objects.select_related("plan"):
        state = s.effective_state(sub, now)
        by_state[state] = by_state.get(state, 0) + 1
    with connection.cursor() as cur:
        cur.execute("SELECT 1")
    backup = BackupRun.objects.order_by("-at").first()
    day_ago = now - datetime.timedelta(hours=24)
    errors = ServerError.objects.filter(at__gte=day_ago).aggregate(
        total=Count("id"), recent=Count("id", filter=Q(at__gte=now - datetime.timedelta(hours=1)))
    )
    return Response(
        {
            "database": "ok",
            "last_migration": f"{last.app}.{last.name}" if last else None,
            "last_migration_at": _day(last.applied) if last else None,
            "farms": Farm.objects.count(),
            "farms_by_state": by_state,
            "open_support_grants": SupportAccessGrant.objects.filter(
                ended_at__isnull=True, starts_at__lte=now, ends_at__gt=now
            ).count(),
            "server_errors_24h": errors["total"],
            "server_errors_1h": errors["recent"],
            "last_backup": _day(backup.at) if backup else None,
            "last_backup_size": backup.size_bytes if backup else None,
            "backup_note": (
                "No backup recorded yet. Run record_backup after each backup (docs/DEPLOYMENT.md)."
                if backup is None
                else "A backup is older than 36 hours."
                if now - backup.at > datetime.timedelta(hours=36)
                else "Backup is recent."
            ),
        }
    )


# --- the operator's own two-step sign-in -------------------------------------------------------


@api_view(["GET"])
@permission_classes(OPERATOR)
def two_step_status(request: Request) -> Response:
    return Response(
        {
            "enabled": twostep.is_enabled(cast(Person, request.user)),
            "backup_codes_left": twostep.remaining_backup_codes(cast(Person, request.user)),
        }
    )


@api_view(["POST"])
@permission_classes(OPERATOR)
def two_step_setup(request: Request) -> Response:
    person = cast(Person, request.user)
    try:
        return Response(twostep.begin_setup(person, person.login_name, "Operator console"))
    except twostep.TwoStepError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@permission_classes(OPERATOR)
def two_step_confirm(request: Request) -> Response:
    person = cast(Person, request.user)
    try:
        codes = twostep.confirm_setup(person, body(request).get("code"))
    except twostep.TwoStepError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    s.platform_audit(person, "operator.two_step_on", None)
    return Response({"backup_codes": codes})


@api_view(["POST"])
@permission_classes(OPERATOR)
def two_step_disable(request: Request) -> Response:
    person = cast(Person, request.user)
    d = body(request)
    try:
        twostep.disable(person, d.get("password"), d.get("code"))
    except twostep.TwoStepError as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
    s.platform_audit(person, "operator.two_step_off", None)
    return Response({"detail": "Two-step sign-in is off."})
