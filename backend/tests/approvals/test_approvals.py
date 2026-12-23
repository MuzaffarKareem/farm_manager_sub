"""Approvals (SRS 7, rules 4-6): only the Owner decides, approval posts, everything audited."""

from __future__ import annotations

import datetime
import threading
from decimal import Decimal

import pytest
from django.db import connection

from apps.accounts.models import Membership, Person
from apps.approvals import services
from apps.approvals.models import Status
from apps.approvals.services import ApprovalError, InvalidState, NotOwner
from apps.audit.models import AuditEvent
from apps.farms.context import farm_context
from apps.farms.models import Farm
from apps.ledger import selectors
from apps.ledger.models import JournalEntry
from apps.ledger.starter import apply_starter_chart
from tests.conftest import make_member
from tests.probe_app.models import ProbeDocument

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

DAY = datetime.date(2026, 11, 5)


@pytest.fixture
def farm(farm_a: Farm) -> Farm:
    with farm_context(farm_a):
        apply_starter_chart()
    return farm_a


@pytest.fixture
def owner(farm: Farm) -> Person:
    return make_member(farm, "owner", role="owner")


@pytest.fixture
def admin(farm: Farm) -> Person:
    return make_member(farm, "admin1", role="admin")


def new_doc(actor: Person, amount: str = "100.00", **kw: object) -> ProbeDocument:
    return services.create_document(  # type: ignore[return-value]
        ProbeDocument, actor=actor, doc_date=DAY, amount=Decimal(amount), memo="m", **kw
    )


def entries() -> int:
    return JournalEntry.objects.count()


def test_a_new_document_is_pending_numbered_per_farm_and_posts_nothing(
    farm: Farm, farm_b: Farm, admin: Person
) -> None:
    other_admin = make_member(farm_b, "admin1", role="admin")
    with farm_context(farm_b):
        apply_starter_chart()
    with farm_context(farm):
        doc = new_doc(admin)
        assert doc.status == Status.PENDING and doc.number == "TST-20261105-001"
        assert doc.journal_entry_id is None and entries() == 0
    with farm_context(farm_b):
        assert new_doc(other_admin).number == "TST-20261105-001"  # same number, other farm


def test_only_the_owner_approves_even_when_the_caller_is_an_admin(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        doc = new_doc(admin)
        with pytest.raises(NotOwner):
            services.approve(doc, actor=admin)
        assert entries() == 0 and ProbeDocument.objects.get(pk=doc.pk).status == Status.PENDING
        stranger = Person.objects.create_person(password="correct-horse-1")
        with pytest.raises(NotOwner):
            services.approve(doc, actor=stranger)
        with pytest.raises(NotOwner):
            services.approve(doc, actor=None)


def test_a_deactivated_owner_cannot_approve(farm: Farm, owner: Person, admin: Person) -> None:
    with farm_context(farm):
        doc = new_doc(admin)
        Membership.objects.filter(person=owner).update(is_active=False)
        with pytest.raises(NotOwner):
            services.approve(doc, actor=owner)


def test_owner_approval_posts_one_balanced_entry_and_audits(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        doc = new_doc(admin, "250.00")
        approved = services.approve(doc, actor=owner)
        assert approved.status == Status.APPROVED and approved.decided_by_id == owner.pk
        entry = approved.journal_entry
        assert entry is not None and entry.date == DAY and entry.source_type == "TST"
        assert entry.source_id == doc.pk
        rows = dict(selectors.trial_balance(DAY))
        assert rows["5000"] == Decimal("250.00") and rows["4000"] == Decimal("-250.00")
        actions = list(AuditEvent.objects.order_by("id").values_list("action", flat=True))
        assert actions == ["document.created", "document.approved"]


def test_a_document_cannot_be_approved_twice(farm: Farm, owner: Person, admin: Person) -> None:
    with farm_context(farm):
        doc = new_doc(admin)
        services.approve(doc, actor=owner)
        with pytest.raises(InvalidState):
            services.approve(doc, actor=owner)
        assert entries() == 1


def test_reject_and_cancel_need_a_reason_and_never_post(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        d1, d2 = new_doc(admin), new_doc(admin)
        with pytest.raises(ApprovalError):
            services.reject(d1, actor=owner, reason=" ")
        assert services.reject(d1, actor=owner, reason="wrong customer").status == Status.REJECTED
        assert services.cancel(d2, actor=owner, reason="duplicate").status == Status.CANCELLED
        for d in (d1, d2):
            with pytest.raises(InvalidState):
                services.approve(d, actor=owner)
        with pytest.raises(NotOwner):
            services.reject(new_doc(admin), actor=admin, reason="x")
        assert entries() == 0


def test_pending_edit_is_audited_with_before_and_after(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        doc = new_doc(admin, "100.00")
        services.edit_pending(doc, actor=admin, amount=Decimal("120.00"), memo="fixed")
        event = AuditEvent.objects.get(action="document.edited")
        assert event.before == {"amount": "100.00", "memo": "m"}
        assert event.after == {"amount": "120.00", "memo": "fixed"}
        approved = services.approve(doc, actor=owner)
        assert dict(selectors.trial_balance(DAY))["5000"] == Decimal("120.00")
        with pytest.raises(InvalidState):  # approved documents are never edited
            services.edit_pending(approved, actor=admin, amount=Decimal("1.00"))
        with pytest.raises(ApprovalError):  # only the listed fields can change
            services.edit_pending(new_doc(admin), actor=admin, status="approved")


def test_reversal_is_owner_only_needs_a_reason_and_happens_once(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        pending = new_doc(admin)
        with pytest.raises(InvalidState):
            services.reverse(pending, actor=owner, reason="no")  # not posted yet
        doc = services.approve(new_doc(admin, "80.00"), actor=owner)
        with pytest.raises(NotOwner):
            services.reverse(doc, actor=admin, reason="x")
        with pytest.raises(ApprovalError):
            services.reverse(doc, actor=owner, reason="")
        reversed_doc = services.reverse(doc, actor=owner, reason="entered twice")
        assert reversed_doc.status == Status.REVERSED and reversed_doc.reversal_entry is not None
        assert dict(selectors.trial_balance(DAY))["5000"] == Decimal("0.00")
        with pytest.raises(InvalidState):
            services.reverse(reversed_doc, actor=owner, reason="again")


def test_owners_own_entry_is_created_and_approved_in_one_step(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        doc = services.create_and_approve(
            ProbeDocument, actor=owner, doc_date=DAY, amount=Decimal("5.00"), memo="own"
        )
        assert doc.status == Status.APPROVED and entries() == 1
        with pytest.raises(NotOwner):  # an Admin cannot use the shortcut
            services.create_and_approve(
                ProbeDocument, actor=admin, doc_date=DAY, amount=Decimal("5.00"), memo="x"
            )
        assert ProbeDocument.objects.count() == 1  # and nothing was left behind


def test_a_failed_posting_rolls_back_and_gives_the_numbers_back(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        bad = new_doc(admin, fail_on_post=True)
    with pytest.raises(RuntimeError):
        with farm_context(farm):
            services.approve(ProbeDocument.objects.get(pk=bad.pk), actor=owner)
    with farm_context(farm):
        assert ProbeDocument.objects.get(pk=bad.pk).status == Status.PENDING
        assert entries() == 0
        good = services.approve(new_doc(admin), actor=owner)
        assert good.journal_entry is not None and good.journal_entry.number == "JE-20261105-001"


def test_two_simultaneous_approvals_post_exactly_once(
    farm: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        doc = new_doc(admin)
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def worker() -> None:
        try:
            with farm_context(farm):
                barrier.wait(timeout=10)
                services.approve(ProbeDocument.objects.get(pk=doc.pk), actor=owner)
            outcomes.append("approved")
        except InvalidState:
            outcomes.append("refused")
        except BaseException as exc:  # noqa: BLE001
            outcomes.append(f"error: {exc!r}")
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["approved", "refused"]
    with farm_context(farm):
        assert entries() == 1


def test_other_farms_documents_are_invisible(
    farm: Farm, farm_b: Farm, owner: Person, admin: Person
) -> None:
    with farm_context(farm):
        doc = new_doc(admin)
    owner_b = make_member(farm_b, "owner", role="owner")
    with farm_context(farm_b):
        assert not ProbeDocument.objects.filter(pk=doc.pk).exists()
        with pytest.raises(ProbeDocument.DoesNotExist):
            services.approve(ProbeDocument.objects.get(pk=doc.pk), actor=owner_b)


# --- Rule 6: one global lock order (customer/vendor first, then the document) ---------------


def test_party_is_locked_before_the_document(farm: Farm, owner: Person, admin: Person) -> None:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from tests.probe_app.models import ProbeParty

    with farm_context(farm):
        party = ProbeParty.objects.create(name="customer")
        doc = new_doc(admin, party=party)
        with CaptureQueriesContext(connection) as ctx:
            services.approve(doc, actor=owner)
    locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
    tables = [("probeparty" if "probe_app_probeparty" in q else "probedocument") for q in locks]
    assert tables.index("probeparty") < tables.index("probedocument")


def test_reverse_takes_the_same_locks_in_the_same_order(
    farm: Farm, owner: Person, admin: Person
) -> None:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from tests.probe_app.models import ProbeParty

    with farm_context(farm):
        party = ProbeParty.objects.create(name="customer")
        doc = services.approve(new_doc(admin, party=party), actor=owner)
        with CaptureQueriesContext(connection) as ctx:
            services.reverse(doc, actor=owner, reason="x")
    locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
    assert "probe_app_probeparty" in locks[0] and "probe_app_probedocument" in locks[1]


def test_an_edit_that_changes_the_party_locks_both_parties_first(
    farm: Farm, owner: Person, admin: Person
) -> None:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    from tests.probe_app.models import ProbeParty

    with farm_context(farm):
        p1 = ProbeParty.objects.create(name="one")
        p2 = ProbeParty.objects.create(name="two")
        doc = new_doc(admin, party=p1)
        with CaptureQueriesContext(connection) as ctx:
            services.edit_pending(doc, actor=admin, party=p2)
        locks = [q["sql"] for q in ctx.captured_queries if "FOR UPDATE" in q["sql"]]
        assert "probe_app_probeparty" in locks[0]
        assert str(p1.pk) in locks[0] and str(p2.pk) in locks[0]  # BOTH parties, one statement
        assert "probe_app_probedocument" in locks[1]


def test_simultaneous_approvals_on_one_party_do_not_deadlock(
    farm: Farm, owner: Person, admin: Person
) -> None:
    from tests.probe_app.models import ProbeParty

    with farm_context(farm):
        party = ProbeParty.objects.create(name="customer")
        docs = [new_doc(admin, party=party).pk for _ in range(6)]
    outcomes: list[str] = []

    def worker(pk: int) -> None:
        try:
            with farm_context(farm):
                services.approve(ProbeDocument.objects.get(pk=pk), actor=owner)
            outcomes.append("ok")
        except BaseException as exc:  # noqa: BLE001
            outcomes.append(repr(exc))
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(pk,)) for pk in docs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes == ["ok"] * 6
    with farm_context(farm):
        assert entries() == 6


def test_creating_or_editing_needs_an_active_member_of_this_farm(
    farm: Farm, farm_b: Farm, owner: Person, admin: Person
) -> None:
    outsider = make_member(farm_b, "adm-b", role="admin")  # a member of ANOTHER farm only
    with farm_context(farm):
        with pytest.raises(ApprovalError):
            new_doc(outsider)
        with pytest.raises(ApprovalError):
            services.create_document(
                ProbeDocument, actor=None, doc_date=DAY, amount=Decimal("1"), memo=""
            )
        doc = new_doc(admin)
        with pytest.raises(ApprovalError):
            services.edit_pending(doc, actor=outsider, memo="hijack")
