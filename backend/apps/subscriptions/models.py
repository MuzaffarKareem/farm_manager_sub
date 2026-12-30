"""Platform tables of the subscription (SRS 18). None of them is a farm's business data: they
sit on the explicit platform list in ``db_constraints`` and never touch a farm's ledger."""

from __future__ import annotations

from django.conf import settings
from django.db import models


class Plan(models.Model):
    """A plan is a row, not code (SRS 18.1): the operator edits limits and features."""

    code = models.SlugField(max_length=30, unique=True)
    name = models.CharField(max_length=60)
    period_days = models.PositiveIntegerField(
        default=30, help_text="Trial length, or billing period"
    )
    grace_days = models.PositiveIntegerField(default=14)
    max_people = models.PositiveIntegerField()
    price = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Per period; empty means the daily job never bills this plan",
    )
    is_active = models.BooleanField(default=True)
    sort = models.PositiveIntegerField(default=0)

    def __str__(self) -> str:
        return self.name


class PlanFeature(models.Model):
    """One feature of one plan: ``on``, ``off``, ``optional`` or ``required_owner``."""

    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="features")
    key = models.CharField(max_length=40)
    value = models.CharField(max_length=20)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["plan", "key"], name="planfeature_uniq")]

    def __str__(self) -> str:
        return f"{self.plan.code}.{self.key}={self.value}"


class Subscription(models.Model):
    """One per farm. ``state`` is what was last written; the guard uses ``effective_state``."""

    TRIAL, ACTIVE, PAST_DUE, SUSPENDED, CANCELLED = (
        "trial",
        "active",
        "past_due",
        "suspended",
        "cancelled",
    )
    STATES = [
        (TRIAL, "Trial"),
        (ACTIVE, "Active"),
        (PAST_DUE, "Past due"),
        (SUSPENDED, "Suspended"),
        (CANCELLED, "Cancelled"),
    ]

    farm = models.OneToOneField("farms.Farm", on_delete=models.PROTECT, related_name="subscription")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="+")
    next_plan = models.ForeignKey(
        Plan, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    state = models.CharField(max_length=12, choices=STATES)
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    period_start = models.DateTimeField(null=True, blank=True)
    period_end = models.DateTimeField(null=True, blank=True, help_text="Paid until")
    cancel_at_period_end = models.BooleanField(default=False)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    on_hold = models.BooleanField(default=False, help_text="Suspended by hand by the operator")
    state_changed_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    state__in=["trial", "active", "past_due", "suspended", "cancelled"]
                ),
                name="subscription_state_valid",
            )
        ]

    def __str__(self) -> str:
        return f"{self.farm_id}: {self.state}"


class FarmUsage(models.Model):
    """Counters kept by the farm's own transactions, so the platform never reads farm tables."""

    farm = models.OneToOneField("farms.Farm", on_delete=models.PROTECT, related_name="usage")
    people = models.PositiveIntegerField(default=0)
    last_activity = models.DateTimeField(null=True, blank=True)

    def __str__(self) -> str:
        return f"{self.farm_id}: {self.people} people"


class PlatformAuditEvent(models.Model):
    """Append-only: every platform action, apart from the farm logs (SRS 19.1)."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    farm = models.ForeignKey("farms.Farm", null=True, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=60)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["-created_at"], name="platformaudit_created_idx")]

    def __str__(self) -> str:
        return f"{self.action} ({self.farm_id})"


class SubscriptionInvoice(models.Model):
    """What the platform bills a farm (SRS 18.3). Never a sales ``Invoice``; never touches a
    farm's ledger. Append-only: a mistake is fixed with a credit note (``kind`` credit_note)."""

    INVOICE, CREDIT_NOTE = "invoice", "credit_note"
    KINDS = [(INVOICE, "Invoice"), (CREDIT_NOTE, "Credit note")]

    seq = models.PositiveIntegerField(unique=True)
    farm = models.ForeignKey("farms.Farm", on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=12, choices=KINDS)
    credit_for = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="credits"
    )
    plan = models.ForeignKey(
        Plan, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    periods = models.PositiveIntegerField(default=1)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    due_date = models.DateField(null=True, blank=True)
    period_start = models.DateTimeField(
        null=True, blank=True, help_text="The period a renewal bill is for"
    )
    memo = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="subinvoice_amount_pos"),
            models.CheckConstraint(
                condition=(models.Q(kind="invoice", credit_for__isnull=True, plan__isnull=False))
                | (models.Q(kind="credit_note", credit_for__isnull=False)),
                name="subinvoice_kind_shape",
            ),
        ]
        indexes = [models.Index(fields=["farm", "-id"], name="subinvoice_farm_idx")]

    def __str__(self) -> str:
        return self.number

    @property
    def number(self) -> str:
        return f"{'SINV' if self.kind == self.INVOICE else 'SCN'}-{self.seq:06d}"


class SubscriptionPayment(models.Model):
    """Money the operator received for an invoice, entered by hand (FR-B6). Append-only: a wrong
    entry is undone by a reversal row, never edited."""

    PAYMENT, REVERSAL = "payment", "reversal"
    KINDS = [(PAYMENT, "Payment"), (REVERSAL, "Reversal")]
    METHODS = [
        ("bank_transfer", "Bank transfer"),
        ("mobile_wallet", "Mobile wallet"),
        ("cash", "Cash"),
        ("other", "Other"),
    ]

    farm = models.ForeignKey("farms.Farm", on_delete=models.PROTECT, related_name="+")
    invoice = models.ForeignKey(
        SubscriptionInvoice, on_delete=models.PROTECT, related_name="payments"
    )
    kind = models.CharField(max_length=10, choices=KINDS)
    reverses = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    paid_on = models.DateField()
    method = models.CharField(max_length=20, choices=METHODS, default="bank_transfer")
    reference = models.CharField(max_length=120, blank=True)
    memo = models.CharField(max_length=255, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="subpayment_amount_pos"),
            models.CheckConstraint(
                condition=(models.Q(kind="payment", reverses__isnull=True))
                | (models.Q(kind="reversal", reverses__isnull=False)),
                name="subpayment_kind_shape",
            ),
        ]
        indexes = [models.Index(fields=["farm", "-id"], name="subpayment_farm_idx")]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount} for {self.invoice_id}"


class PlatformSetting(models.Model):
    """One row (pk 1): what the operator decides for every farm's bill. Data, never code."""

    invoice_lead_days = models.PositiveIntegerField(default=7)
    currency = models.CharField(max_length=12, blank=True)
    pay_instructions = models.TextField(blank=True, max_length=2000)
    seller_name = models.CharField(max_length=120, blank=True)
    seller_details = models.TextField(blank=True, max_length=1000)

    def __str__(self) -> str:
        return "platform settings"
