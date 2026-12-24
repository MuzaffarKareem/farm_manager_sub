"""All state changes of financial documents (rules 4-7). The only place status changes."""

from __future__ import annotations

from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.accounts.models import Membership
from apps.audit import services as audit
from apps.core.numbering import next_document_number
from apps.ledger import services as ledger
from apps.subscriptions.guards import require_writable

from .locking import LockTargets, lock_rows
from .models import FinancialDocument, Status


class ApprovalError(Exception):
    """A rule of approval was broken (bad input)."""


class NotOwner(ApprovalError):
    """Only the farm's Owner may do this."""


class Overdraft(ApprovalError):
    """Farm Cash or a bank account would go below zero (rule 11)."""


class InvalidState(ApprovalError):
    """The document is not in a state that allows this."""


def require_owner(actor: Any, *, when_read_only: bool = False) -> None:
    """Checked in the service, whatever the screen allowed (FR-A3)."""
    if not when_read_only:
        require_writable()  # first line of every write (SRS 18.4)
    if actor is None or not getattr(actor, "pk", None):
        raise NotOwner("Only the Owner can do this")
    if not Membership.objects.filter(
        person=actor, role=Membership.Role.OWNER, is_active=True
    ).exists():
        raise NotOwner("Only the Owner can do this")


def _lock[D: FinancialDocument](doc: D, extra: LockTargets | None = None) -> D:
    """Take every lock in the global order of rule 6, then re-read the document.

    A second simultaneous decision waits here, then sees the first one's result.
    """
    targets = doc.lock_targets()
    if extra is not None:
        targets = targets.merged(extra)
    lock_rows(targets.parties)  # 1. customers / vendors
    invoices = targets.invoices
    if doc.is_invoice:  # 2. invoices, including this one
        invoices = (
            LockTargets(invoices=invoices)
            .merged(LockTargets(invoices=[(type(doc), [doc.pk])]))
            .invoices
        )
    lock_rows(invoices)
    locked = type(doc).objects.select_for_update().get(pk=doc.pk)  # 3. the document itself
    lock_rows(targets.financial_accounts)  # 4. financial accounts
    return locked  # type: ignore[no-any-return]


def require_member(actor: Any) -> None:
    """Whoever creates or edits must be an active member of this farm (M7 refines by role)."""
    require_writable()  # first line of every write (SRS 18.4)
    if actor is None or not getattr(actor, "pk", None):
        raise ApprovalError("Sign in as a member of this farm")
    if not Membership.objects.filter(person=actor, is_active=True).exists():
        raise ApprovalError("Sign in as a member of this farm")


def _need_reason(reason: str) -> str:
    if not reason or not reason.strip():
        raise ApprovalError("A reason is required")
    return reason.strip()


def create_document[D: FinancialDocument](model: type[D], *, actor: Any, **fields: Any) -> D:
    """Create a document Pending Approval with its gap-free number (FR-A1)."""
    require_member(actor)
    if model.owner_only:
        require_owner(actor)
    if "status" in fields or "journal_entry" in fields:
        raise ApprovalError("Status and posting are set by the approval service only")
    with transaction.atomic():
        doc = model.objects.create(
            number=next_document_number(model.doc_type, fields["doc_date"]),
            status=Status.PENDING,
            created_by=actor,
            **fields,
        )
        audit.record(
            actor, "document.created", model.doc_type, doc.pk, after={"number": doc.number}
        )
    return doc


def create_and_approve[D: FinancialDocument](model: type[D], *, actor: Any, **fields: Any) -> D:
    """The Owner's own entry: created and approved in one step (FR-A6)."""
    require_owner(actor)
    with transaction.atomic():
        return approve(create_document(model, actor=actor, **fields), actor=actor)


def edit_pending[D: FinancialDocument](doc: D, *, actor: Any, **changes: Any) -> D:
    """Edit while pending; audited with before and after (FR-A2). Approved never edited."""
    require_member(actor)
    if doc.owner_only:
        require_owner(actor)
    unknown = set(changes) - set(doc.editable_fields)
    if unknown:
        raise ApprovalError(f"Cannot edit: {', '.join(sorted(unknown))}")
    with transaction.atomic():
        # An edit that changes a customer/vendor locks BOTH, in id order (rule 6).
        locked = _lock(doc, extra=doc.lock_targets_after(changes))
        if locked.status != Status.PENDING:
            raise InvalidState("Only pending documents can be edited")
        before = locked.snapshot()
        locked.apply_edit(changes)
        locked.save()
        after = locked.snapshot()
        changed = [k for k in after if before.get(k) != after[k]]
        audit.record(
            actor,
            "document.edited",
            locked.doc_type,
            locked.pk,
            {k: before.get(k) for k in changed},
            {k: after[k] for k in changed},
        )
    return locked


def approve[D: FinancialDocument](doc: D, *, actor: Any) -> D:
    """Owner only. Approval is what posts to the ledger (rule 5, FR-A4)."""
    require_owner(actor)
    with transaction.atomic():
        locked = _lock(doc)
        if locked.status != Status.PENDING:
            raise InvalidState(f"{locked.number} is {locked.status}, not pending")
        locked.lock_for_posting()
        entry = ledger.post_entry(
            date=locked.doc_date,
            memo=locked.number,
            lines=locked.build_lines(),
            source_type=locked.doc_type,
            source_id=locked.pk,
            created_by=actor,
        )
        locked.status = Status.APPROVED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.journal_entry = entry
        locked.save()
        audit.record(
            actor, "document.approved", locked.doc_type, locked.pk, after={"entry": entry.number}
        )
    return locked


def _close_pending[D: FinancialDocument](
    doc: D, *, actor: Any, reason: str, status: Status, action: str
) -> D:
    require_owner(actor)
    reason = _need_reason(reason)
    with transaction.atomic():
        locked = _lock(doc)
        if locked.status != Status.PENDING:
            raise InvalidState(f"{locked.number} is {locked.status}, not pending")
        locked.status = status
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.decision_reason = reason
        locked.save()
        audit.record(actor, action, locked.doc_type, locked.pk, after={"reason": reason})
    return locked


def cancel_by_creator[D: FinancialDocument](doc: D, *, actor: Any, reason: str) -> D:
    """The one cancel that is not Owner-only (FR-A8): removing a payment line while editing a
    pending invoice cancels that pending payment. Any member may do it, with a reason; the
    caller (the invoice-edit service) must have checked it belongs to the invoice."""
    require_member(actor)
    reason = _need_reason(reason)
    with transaction.atomic():
        locked = _lock(doc)
        if locked.status != Status.PENDING:
            raise InvalidState(f"{locked.number} is {locked.status}, not pending")
        locked.status = Status.CANCELLED
        locked.decided_by = actor
        locked.decided_at = timezone.now()
        locked.decision_reason = reason
        locked.save()
        audit.record(
            actor, "document.cancelled", locked.doc_type, locked.pk, after={"reason": reason}
        )
    return locked


def reject[D: FinancialDocument](doc: D, *, actor: Any, reason: str) -> D:
    return _close_pending(
        doc, actor=actor, reason=reason, status=Status.REJECTED, action="document.rejected"
    )


def cancel[D: FinancialDocument](doc: D, *, actor: Any, reason: str) -> D:
    return _close_pending(
        doc, actor=actor, reason=reason, status=Status.CANCELLED, action="document.cancelled"
    )


def reverse[D: FinancialDocument](doc: D, *, actor: Any, reason: str) -> D:
    """Owner only; posts the mirror entry; a document is reversed once (rule 4)."""
    require_owner(actor)
    reason = _need_reason(reason)
    with transaction.atomic():
        locked = _lock(doc)
        if locked.status != Status.APPROVED or locked.journal_entry is None:
            raise InvalidState(f"{locked.number} is {locked.status}, only approved can be reversed")
        locked.check_can_reverse()
        try:
            reversal = ledger.reverse_entry(locked.journal_entry, reason=reason, created_by=actor)
        except ledger.LedgerError as exc:
            raise InvalidState(str(exc)) from exc
        locked.status = Status.REVERSED
        locked.decision_reason = reason
        locked.reversal_entry = reversal
        locked.save()
        audit.record(
            actor,
            "document.reversed",
            locked.doc_type,
            locked.pk,
            after={"reason": reason, "entry": reversal.number},
        )
    return locked
