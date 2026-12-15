"""A rule that sends letters away is made, changed and run only from a web session (review of
PR #129, I2; export-integration spec S 12): a device token gets 401, and on the public route a
web session counts only after the second step. A rule without `send_to` keeps the device token.
"""

import uuid

import pytest
from django.test import Client
from procrastinate.contrib.django.models import ProcrastinateJob
from pytest_django import Settings

from apps.accounts.models import UserSession
from apps.integrations.models import Integration
from apps.rules.models import Rule
from apps.workspaces.context import SYSTEM, workspace_context
from tests.documents_support import bearer_for
from tests.integrations_support import make_integration
from tests.members_support import as_user
from tests.rules_support import make_rule, text_word
from tests.visibility_support import Home, home

pytestmark = pytest.mark.usefixtures("without_preset_rules")

PUBLIC = {"X-Brievie-Route": "public"}
JSON = "application/json"


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def hook(world: Home) -> Integration:
    return make_integration(world.workspace, world.anne)


def rules_url(world: Home, rest: str = "") -> str:
    return f"/api/v1/workspaces/{world.workspace.id}/rules{rest}"


def body(hook: Integration | None) -> dict[str, object]:
    action: dict[str, object] = (
        {"type": "send_to", "integration_id": str(hook.id)}
        if hook is not None
        else {"type": "make_private"}
    )
    return {
        "name": "Facturen",
        "mode": "auto",
        "conditions": [{"field": "text", "op": "contains_word", "value": "factuur"}],
        "actions": [action],
    }


def sending_rule(world: Home, hook: Integration) -> Rule:
    return make_rule(
        world.workspace,
        text_word("factuur"),
        actions=[("send_to", None, None, hook.id)],
        mode="auto",
    )


def refused(response: object) -> None:
    assert response.status_code == 401  # type: ignore[attr-defined]
    assert response.json()["code"] == "web_session_required"  # type: ignore[attr-defined]


# --- a device token -----------------------------------------------------------------------------


def test_a_device_token_cannot_make_a_rule_that_sends(
    client: Client, world: Home, hook: Integration
) -> None:
    headers = bearer_for(world.anne)
    refused(client.post(rules_url(world), body(hook), content_type=JSON, headers=headers))
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert not Rule.objects.filter(workspace=world.workspace, name="Facturen").exists()
    # A rule that does not send keeps working from the app.
    made = client.post(rules_url(world), body(None), content_type=JSON, headers=headers)
    assert made.status_code == 201


def test_a_device_token_cannot_change_or_run_a_rule_that_sends(
    client: Client, world: Home, hook: Integration
) -> None:
    rule = sending_rule(world, hook)
    headers = bearer_for(world.anne)
    # Also not to take the send out: changing a sending rule is the web's.
    refused(
        client.put(rules_url(world, f"/{rule.id}"), body(None), content_type=JSON, headers=headers)
    )
    refused(client.post(rules_url(world, f"/{rule.id}/run"), content_type=JSON, headers=headers))
    # Nor to add a send to a rule that had none.
    plain = make_rule(
        world.workspace, text_word("brief"), actions=[("make_private", None, None)], mode="auto"
    )
    refused(
        client.put(rules_url(world, f"/{plain.id}"), body(hook), content_type=JSON, headers=headers)
    )
    assert (
        client.post(
            rules_url(world, f"/{plain.id}/run"), content_type=JSON, headers=headers
        ).status_code
        == 202
    )


def test_a_device_token_cannot_run_a_rule_that_sends_on_chosen_letters(
    client: Client, world: Home, hook: Integration
) -> None:
    """Security review of 0.9.0, B2: as `runRule`, so a phone's token never sends 500 chosen
    letters away; a rule that does not send still runs from the app."""
    rule = sending_rule(world, hook)
    headers = bearer_for(world.anne)
    chosen = {"document_ids": [str(uuid.uuid4())]}
    refused(
        client.post(
            rules_url(world, f"/{rule.id}/run-on-documents"),
            chosen,
            content_type=JSON,
            headers=headers,
        )
    )
    assert not ProcrastinateJob.objects.filter(task_name="apply_rule_to_documents").exists()
    plain = make_rule(
        world.workspace, text_word("brief"), actions=[("make_private", None, None)], mode="auto"
    )
    ran = client.post(
        rules_url(world, f"/{plain.id}/run-on-documents"),
        chosen,
        content_type=JSON,
        headers=headers,
    )
    assert ran.status_code == 202
    session = as_user(world.anne).post(
        rules_url(world, f"/{rule.id}/run-on-documents"), chosen, content_type=JSON
    )
    assert session.status_code == 202


def test_run_on_chosen_letters_stops_after_thirty_an_hour(world: Home) -> None:
    """Security review of 0.9.0, K10: one admin cannot queue job after job of 500 letters."""
    plain = make_rule(
        world.workspace, text_word("brief"), actions=[("make_private", None, None)], mode="auto"
    )
    client = as_user(world.anne)
    url = rules_url(world, f"/{plain.id}/run-on-documents")
    chosen = {"document_ids": [str(uuid.uuid4())]}
    codes = [client.post(url, chosen, content_type=JSON).status_code for _ in range(31)]
    assert codes == [202] * 30 + [429]


# --- a web session ------------------------------------------------------------------------------


def test_a_web_session_at_home_makes_changes_and_runs_a_rule_that_sends(
    world: Home, hook: Integration
) -> None:
    client = as_user(world.anne)
    made = client.post(rules_url(world), body(hook), content_type=JSON)
    assert made.status_code == 201
    rule_id = made.json()["id"]
    changed = client.put(rules_url(world, f"/{rule_id}"), body(hook), content_type=JSON)
    assert changed.status_code == 200
    assert client.post(rules_url(world, f"/{rule_id}/run"), content_type=JSON).status_code == 202


@pytest.fixture
def outside(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind Caddy, with the web on at the public address (S 7.6)."""
    from apps.common import net

    monkeypatch.setattr(net, "caddy_addresses", lambda **_kwargs: frozenset({"127.0.0.1"}))
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_PUBLIC_WEB = True


@pytest.mark.usefixtures("outside")
def test_on_the_public_route_only_a_session_that_passed_the_second_step(
    world: Home, hook: Integration
) -> None:
    client = as_user(world.anne)
    response = client.post(rules_url(world), body(hook), content_type=JSON, headers=PUBLIC)
    assert response.status_code == 401
    UserSession.objects.filter(user=world.anne).update(second_factor=True)
    response = client.post(rules_url(world), body(hook), content_type=JSON, headers=PUBLIC)
    assert response.status_code == 201
    rule_id = response.json()["id"]
    assert (
        client.post(
            rules_url(world, f"/{rule_id}/run"), content_type=JSON, headers=PUBLIC
        ).status_code
        == 202
    )


@pytest.mark.usefixtures("outside")
def test_on_the_public_route_a_device_token_still_cannot(
    client: Client, world: Home, hook: Integration
) -> None:
    rule = sending_rule(world, hook)
    headers = {**bearer_for(world.anne), **PUBLIC}
    refused(client.post(rules_url(world), body(hook), content_type=JSON, headers=headers))
    refused(client.post(rules_url(world, f"/{rule.id}/run"), content_type=JSON, headers=headers))
