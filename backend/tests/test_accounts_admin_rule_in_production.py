"""The server-admin rule as production runs it (review I1 of PR #145).

The suite switches `BRIEVIE_ADMINS_NEED_SECOND_FACTOR` off for the tests that are not
about it (conftest). Here: the settings module itself has it on, the everyday admin flows
work with it on for an admin who has a settled factor and signed in with the code, and an
admin's paired phone stops once the grace period is over."""

import importlib
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone
from pytest_django import Settings

from apps.accounts.models import AdminFactorRuleStart, User
from apps.devices.services import create_pairing_code, pair_device
from apps.workspaces.models import Workspace
from apps.workspaces.services import create_workspace
from tests.factories import UserFactory
from tests.helpers import post_json
from tests.second_factor_support import give_settled_factor, password_step, signed_in_with_code


def test_the_settings_module_has_the_rule_on() -> None:
    # The module, not `django.conf.settings`: the conftest switch changes only the latter.
    module = importlib.import_module("brievie.settings")

    assert module.BRIEVIE_ADMINS_NEED_SECOND_FACTOR is True
    assert module.BRIEVIE_ADMIN_SECOND_FACTOR_GRACE_DAYS == 14


@pytest.fixture(autouse=True)
def production_rule(settings: Settings) -> None:
    settings.BRIEVIE_ADMINS_NEED_SECOND_FACTOR = True
    settings.BRIEVIE_REQUIRE_SECOND_FACTOR = "none"
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def rule_started(days_ago: int) -> None:
    AdminFactorRuleStart.objects.update_or_create(
        singleton=True, defaults={"started_at": timezone.now() - timedelta(days=days_ago)}
    )


def admin_with_workspace() -> tuple[User, Workspace]:
    user = UserFactory.create(name="Beheer", is_server_admin=True)
    workspace = create_workspace(name="Thuis", kind="home", admin=user)
    return user, workspace


def bearer(user: User) -> dict[str, str]:
    _, code = create_pairing_code(user)
    _, token = pair_device(code=code, device_name="iPhone")
    return {"Authorization": f"Bearer {token}"}


# --- The everyday admin flows, with the rule on -----------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/workspaces",
        "/api/v1/workspaces/{ws}/members",
        "/api/v1/workspaces/{ws}/invitations",
        "/api/v1/workspaces/{ws}/ai",
        "/api/v1/workspaces/{ws}/ai/autopilot",
        "/api/v1/server/audit-events",
        "/api/v1/server/backup-status",
    ],
)
def test_an_admin_with_a_settled_factor_reads_as_before(path: str) -> None:
    rule_started(60)
    user, workspace = admin_with_workspace()
    client = signed_in_with_code(user, give_settled_factor(user))

    r = client.get(path.format(ws=workspace.id))

    assert r.status_code == 200, r.json()


def test_an_admin_with_a_settled_factor_pairs_a_phone_and_makes_a_reset_link() -> None:
    rule_started(60)
    user, _workspace = admin_with_workspace()
    member = UserFactory.create()
    client = signed_in_with_code(user, give_settled_factor(user))

    assert post_json(client, "/devices/pairing-codes").status_code == 201
    r = post_json(client, f"/users/{member.id}/password-reset")
    assert r.status_code == 201, r.json()


def test_an_admin_in_the_grace_gets_no_pairing_code() -> None:
    rule_started(1)
    user, _workspace = admin_with_workspace()
    client = Client()
    assert password_step(client, user) == 200

    r = post_json(client, "/devices/pairing-codes")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_setup_required")


# --- An admin's paired phone (review I1; I2 accepts it during the grace) ----------------


def test_during_the_grace_an_admins_phone_keeps_working() -> None:
    rule_started(1)
    user, workspace = admin_with_workspace()
    headers = bearer(user)

    assert Client().get("/api/v1/me", headers=headers).status_code == 200
    r = Client().get(f"/api/v1/workspaces/{workspace.id}/members", headers=headers)
    assert r.status_code == 200


def test_after_the_grace_an_admins_phone_gets_401_second_factor_required() -> None:
    rule_started(1)
    user, _workspace = admin_with_workspace()
    headers = bearer(user)
    rule_started(15)

    r = Client().get("/api/v1/me", headers=headers)

    assert (r.status_code, r.json()["code"]) == (401, "second_factor_required")


def test_with_a_factor_the_admins_phone_works_after_the_grace() -> None:
    rule_started(15)
    user, _workspace = admin_with_workspace()
    give_settled_factor(user)

    assert Client().get("/api/v1/me", headers=bearer(user)).status_code == 200
