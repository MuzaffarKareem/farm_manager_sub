"""The operator's pages for subscriptions and billing, on the platform address (SRS 19.1).

Every change goes through a service, so the state machine, the append-only billing rows and the
platform audit log stay the only way in. The pages never show a farm's records or amounts."""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest

from . import billing
from . import services as s
from .models import (
    FarmUsage,
    Plan,
    PlanFeature,
    PlatformAuditEvent,
    Subscription,
    SubscriptionInvoice,
    SubscriptionPayment,
)


class ReadOnly(admin.ModelAdmin):  # type: ignore[type-arg]
    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


class FeatureInline(admin.TabularInline):  # type: ignore[type-arg]
    model = PlanFeature
    extra = 0


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Limits and features are rows the operator edits (SRS 18.1); no price is stored."""

    list_display = ("name", "code", "max_people", "period_days", "grace_days", "is_active")
    inlines = [FeatureInline]

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


def _each(request: HttpRequest, queryset: QuerySet[Subscription], what: str, call: Any) -> None:
    done = 0
    for sub in queryset.select_related("farm"):
        try:
            call(sub.farm)
            done += 1
        except s.SubscriptionError as exc:
            messages.error(request, f"{sub.farm.name}: {exc}")
    if done:
        messages.success(request, f"{what}: {done} farm(s).")


@admin.register(Subscription)
class SubscriptionAdmin(ReadOnly):
    list_display = ("farm", "plan", "state", "trial_ends_at", "period_end", "on_hold")
    list_filter = ("state", "plan", "on_hold")
    actions = ["extend_14", "extend_30", "suspend", "reactivate", "cancel_now", "evaluate_now"]

    @admin.action(description="Extend trial by 14 days")
    def extend_14(self, request: HttpRequest, qs: QuerySet[Subscription]) -> None:
        _each(
            request, qs, "Trial extended", lambda f: s.extend_trial(f, days=14, actor=request.user)
        )

    @admin.action(description="Extend trial by 30 days")
    def extend_30(self, request: HttpRequest, qs: QuerySet[Subscription]) -> None:
        _each(
            request, qs, "Trial extended", lambda f: s.extend_trial(f, days=30, actor=request.user)
        )

    @admin.action(description="Suspend (hold)")
    def suspend(self, request: HttpRequest, qs: QuerySet[Subscription]) -> None:
        _each(request, qs, "Suspended", lambda f: s.operator_suspend(f, actor=request.user))

    @admin.action(description="Lift a hold (reactivate)")
    def reactivate(self, request: HttpRequest, qs: QuerySet[Subscription]) -> None:
        _each(request, qs, "Reactivated", lambda f: s.operator_reactivate(f, actor=request.user))

    @admin.action(description="Cancel")
    def cancel_now(self, request: HttpRequest, qs: QuerySet[Subscription]) -> None:
        _each(request, qs, "Cancelled", lambda f: s.cancel(f, actor=request.user))

    @admin.action(description="Bring the state up to date with the calendar")
    def evaluate_now(self, request: HttpRequest, qs: QuerySet[Subscription]) -> None:
        _each(request, qs, "Evaluated", lambda f: s.evaluate(f))


@admin.register(FarmUsage)
class FarmUsageAdmin(ReadOnly):
    list_display = ("farm", "people", "last_activity")


class InvoiceForm(forms.ModelForm):  # type: ignore[type-arg]
    plan = forms.ModelChoiceField(Plan.objects.filter(is_active=True).exclude(code="trial"))

    class Meta:
        model = SubscriptionInvoice
        fields = ("farm", "plan", "periods", "amount", "due_date", "memo")


@admin.register(SubscriptionInvoice)
class SubscriptionInvoiceAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Add only. Rows are never edited; a mistake is a credit note (action below)."""

    list_display = ("number", "farm", "kind", "plan", "amount", "due_date", "created_at")
    list_filter = ("kind", "plan")
    form = InvoiceForm
    actions = ["credit_in_full"]

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return obj is None  # the list opens; no row opens for editing

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        data = form.cleaned_data
        made = billing.create_invoice(
            data["farm"],
            actor=request.user,
            plan_code=data["plan"].code,
            amount=data["amount"],
            periods=data["periods"],
            due_date=data["due_date"],
            memo=data["memo"] or "",
        )
        obj.pk, obj.seq, obj.kind = made.pk, made.seq, made.kind
        obj._state.adding = False

    @admin.action(description="Credit the open balance (credit note)")
    def credit_in_full(self, request: HttpRequest, qs: QuerySet[SubscriptionInvoice]) -> None:
        for inv in qs:
            try:
                room = billing.outstanding(inv)
                billing.create_credit_note(inv, actor=request.user, amount=room, memo="Credited")
            except s.SubscriptionError as exc:
                messages.error(request, f"{inv.number}: {exc}")


class PaymentForm(forms.ModelForm):  # type: ignore[type-arg]
    class Meta:
        model = SubscriptionPayment
        fields = ("invoice", "amount", "paid_on", "method", "reference", "memo")


@admin.register(SubscriptionPayment)
class SubscriptionPaymentAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    list_display = ("invoice", "kind", "amount", "paid_on", "method", "reference")
    list_filter = ("kind", "method")
    form = PaymentForm
    actions = ["reverse"]

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return obj is None

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def save_model(self, request: HttpRequest, obj: Any, form: Any, change: bool) -> None:
        data = form.cleaned_data
        made = billing.record_payment(
            data["invoice"],
            actor=request.user,
            amount=data["amount"],
            paid_on=data["paid_on"],
            method=data["method"],
            reference=data["reference"] or "",
            memo=data["memo"] or "",
        )
        obj.pk, obj.farm_id, obj.kind = made.pk, made.farm_id, made.kind
        obj._state.adding = False

    @admin.action(description="Reverse the selected payments")
    def reverse(self, request: HttpRequest, qs: QuerySet[SubscriptionPayment]) -> None:
        for pay in qs:
            try:
                billing.reverse_payment(pay, actor=request.user, memo="Reversed")
            except s.SubscriptionError as exc:
                messages.error(request, f"Payment {pay.pk}: {exc}")


@admin.register(PlatformAuditEvent)
class PlatformAuditAdmin(ReadOnly):
    list_display = ("created_at", "action", "farm", "actor")
    list_filter = ("action",)
