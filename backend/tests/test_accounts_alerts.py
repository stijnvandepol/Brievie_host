"""The heads-up setting of an account (spec "From letter to done" S 5.1, plan Task 2):
`getMe` carries it, `updateMyAlerts` changes it, the database has a default and a check."""

import uuid
from typing import TYPE_CHECKING

import pytest
from django.db import IntegrityError, connection, transaction
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from tests.factories import UserFactory
from tests.members_support import as_user, bearer, paired

if TYPE_CHECKING:
    from tests.helpers import Response


def _put(client: Client, days: object, headers: dict[str, str] | None = None) -> "Response":
    return client.put(
        "/api/v1/me/alerts",
        {"alert_days": days},
        content_type="application/json",
        headers=headers or {},
    )


def test_a_new_account_has_one_week_two_days_and_the_day_itself() -> None:
    user = UserFactory.create()

    assert User.objects.get(id=user.id).alert_days == [7, 2, 0]
    body = as_user(user).get("/api/v1/me").json()
    assert body["alert_days"] == [7, 2, 0]
    assert body["has_alert_setting"] is True


def test_a_raw_user_insert_without_alert_days_gets_the_default() -> None:
    user_id = uuid.uuid4()
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO accounts_user (id, password, is_superuser, created_at, updated_at,"
            " email, name, explanation_language, is_active, is_server_admin)"
            " VALUES (%s, '!', false, %s, %s, 'rauw-seintje@example.test', 'Rauw', 'nl', true,"
            " false)",
            [user_id, now, now],
        )

    assert User.objects.get(id=user_id).alert_days == [7, 2, 0]


@pytest.mark.parametrize("days", [[5], [-1], [15], [0, 1, 2, 3, 7], [4, 2]])
def test_the_database_refuses_a_day_outside_the_list_or_more_than_four(days: list[int]) -> None:
    user = UserFactory.create()

    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(id=user.id).update(alert_days=days)

    assert User.objects.get(id=user.id).alert_days == [7, 2, 0]


def test_the_account_stores_its_days_longest_first_without_repeats() -> None:
    user = UserFactory.create()
    client = as_user(user)

    r = _put(client, [0, 3, 14, 3])

    assert r.status_code == 200
    assert r.json()["alert_days"] == [14, 3, 0]
    assert r.json()["has_alert_setting"] is True
    assert User.objects.get(id=user.id).alert_days == [14, 3, 0]
    assert client.get("/api/v1/me").json()["alert_days"] == [14, 3, 0]


def test_an_empty_set_switches_the_heads_up_off_and_the_server_says_so() -> None:
    user = UserFactory.create()
    client = as_user(user)

    r = _put(client, [])

    assert r.status_code == 200
    body = client.get("/api/v1/me").json()
    assert body["alert_days"] == []
    assert body["has_alert_setting"] is True
    assert User.objects.get(id=user.id).alert_days == []


@pytest.mark.parametrize("days", [[4], [30], [-1], [0, 1, 2, 3, 7], [1, 2, 3, 7, 14, 0]])
def test_a_day_outside_the_list_or_more_than_four_is_refused_and_nothing_changes(
    days: list[int],
) -> None:
    user = UserFactory.create()

    r = _put(as_user(user), days)

    assert r.status_code == 422
    assert r.json() == {
        "code": "alert_days_invalid",
        "message": "Kies hoogstens vier momenten uit de lijst.",
    }
    assert User.objects.get(id=user.id).alert_days == [7, 2, 0]


def test_the_refusal_speaks_english_to_an_english_account() -> None:
    user = UserFactory.create(language="en")

    r = _put(as_user(user), [4])

    assert r.status_code == 422
    assert r.json()["code"] == "alert_days_invalid"
    assert r.json()["message"] == "Choose at most four moments from the list."


def test_a_body_that_is_not_a_list_of_numbers_is_a_validation_error() -> None:
    user = UserFactory.create()

    r = _put(as_user(user), ["zeven"])

    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"
    assert User.objects.get(id=user.id).alert_days == [7, 2, 0]


def test_a_device_may_store_the_days_too() -> None:
    user = UserFactory.create()
    _, token = paired(user)

    r = _put(Client(), [1], bearer(token))

    assert r.status_code == 200
    assert User.objects.get(id=user.id).alert_days == [1]


def test_nobody_signed_out_may_store_days() -> None:
    r = _put(Client(), [1])

    assert r.status_code == 401


def test_one_account_never_changes_another() -> None:
    mine, other = UserFactory.create(), UserFactory.create()

    _put(as_user(mine), [14])

    assert User.objects.get(id=other.id).alert_days == [7, 2, 0]
