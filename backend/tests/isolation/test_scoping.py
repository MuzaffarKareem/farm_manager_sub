"""Layer 1 (code), per-farm uniqueness (T6) and per-farm counters (T7)."""

from __future__ import annotations

import datetime
import threading

import pytest
from django.db import IntegrityError, connection, transaction

from apps.accounts.models import Membership, Person
from apps.core.idempotency import claim
from apps.core.numbering import next_document_number
from apps.farms.context import NoFarmSet, farm_context
from apps.farms.models import Farm
from tests.conftest import make_member
from tests.probe_app.models import Probe

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("restricted_login"),
]

DAY = datetime.date(2026, 11, 5)


def test_scoped_manager_raises_with_no_farm(farm_a: Farm) -> None:
    with pytest.raises(NoFarmSet):
        list(Probe.objects.all())


def test_scoped_manager_returns_only_the_current_farm(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_a):
        Probe.objects.create(name="one")
    with farm_context(farm_b):
        Probe.objects.create(name="two")
        assert list(Probe.objects.values_list("name", flat=True)) == ["two"]
    # Even the unfiltered manager sees nothing with no farm set: RLS fails closed.
    assert Probe.all_farms.count() == 0


def test_saving_for_another_farm_is_refused(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_a), pytest.raises(NoFarmSet):
        Probe(name="x", farm_id=farm_b.pk).save()


def test_t6_same_names_allowed_in_two_farms_but_not_twice_in_one(
    farm_a: Farm, farm_b: Farm
) -> None:
    with farm_context(farm_a):
        Probe.objects.create(name="Feed")
    with farm_context(farm_b):
        Probe.objects.create(name="Feed")  # same name, other farm: allowed
    with farm_context(farm_a), pytest.raises(IntegrityError), transaction.atomic():
        Probe.objects.create(name="Feed")


def test_t6_same_username_in_two_farms_but_not_twice_in_one(farm_a: Farm, farm_b: Farm) -> None:
    make_member(farm_a, "bilal")
    make_member(farm_b, "bilal")  # allowed: usernames are unique per farm only
    with pytest.raises(IntegrityError), transaction.atomic():
        make_member(farm_a, "BILAL")  # stored lowercased: duplicate inside one farm


def test_exactly_one_owner_per_farm(farm_a: Farm, farm_b: Farm) -> None:
    make_member(farm_a, "boss", role="owner")
    make_member(farm_b, "boss", role="owner")  # one Owner in EACH farm is fine
    with pytest.raises(IntegrityError), transaction.atomic():
        make_member(farm_a, "second-boss", role="owner")


def test_t6_same_document_number_in_two_farms(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_a):
        first_a = next_document_number("INV", DAY)
    with farm_context(farm_b):
        first_b = next_document_number("INV", DAY)
    assert first_a == first_b == "INV-20261105-001"


def test_t7_counters_are_independent_per_farm_type_and_day(farm_a: Farm, farm_b: Farm) -> None:
    with farm_context(farm_a):
        assert next_document_number("INV", DAY).endswith("-001")
        assert next_document_number("INV", DAY).endswith("-002")
        assert next_document_number("PAY", DAY).endswith("-001")
        assert next_document_number("INV", DAY + datetime.timedelta(days=1)).endswith("-001")
    with farm_context(farm_b):
        assert next_document_number("INV", DAY).endswith("-001")


def test_t7_a_rolled_back_document_gives_its_number_back(farm_a: Farm) -> None:
    with farm_context(farm_a):
        with pytest.raises(RuntimeError), transaction.atomic():
            next_document_number("INV", DAY)
            raise RuntimeError("document failed")
        assert next_document_number("INV", DAY).endswith("-001")


def test_t7_numbers_stay_gap_free_under_concurrency(farm_a: Farm) -> None:
    results: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            for _ in range(5):
                with farm_context(farm_a):
                    results.append(next_document_number("INV", DAY))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert sorted(int(r[-3:]) for r in results) == list(range(1, 21))


def test_idempotency_key_is_unique_per_farm_and_user(farm_a: Farm, farm_b: Farm) -> None:
    person = Person.objects.create_person(password="correct-horse-1")
    with farm_context(farm_a):
        _, created = claim(person, "key-1", "h")
        assert created
        _, created_again = claim(person, "key-1", "h")
        assert not created_again  # a retry in the same farm replays
    with farm_context(farm_b):
        _, created_b = claim(person, "key-1", "h")
        assert created_b  # the same key in another farm does not collide


def test_membership_is_scoped_to_its_farm(farm_a: Farm, farm_b: Farm) -> None:
    make_member(farm_a, "only-in-a")
    with farm_context(farm_b):
        assert not Membership.objects.filter(farm_username="only-in-a").exists()
