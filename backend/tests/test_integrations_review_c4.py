"""Fixes of the review of PR #129: a broken integration works again with a new secret (I1),
the notice follows the integration being changed (N1), no secret in a repr (N3), a rule sends
only a confirmed letter (N6), and a test never signs with an empty key (N8)."""

import uuid
from collections.abc import Callable

import pytest
from django.test import Client

from apps.audit.services import AuditActor
from apps.documents.models import Document
from apps.integrations import deliveries, jobs, services, settings_service
from apps.integrations.deliveries import CheckTarget, Outcome, Prepared, run_delivery
from apps.integrations.models import Integration, OutboundDelivery
from apps.rules.facts import sending_integration_ids
from apps.workspaces.context import SYSTEM, workspace_context
from tests.integrations_support import make_integration
from tests.visibility_support import Home, home, letter

JSON = "application/json"


class Recorder:
    def __init__(self) -> None:
        self.calls: list[Prepared] = []

    def __call__(self, prepared: Prepared) -> Outcome:
        self.calls.append(prepared)
        return Outcome("")


def senders(sender: Callable[[Prepared], Outcome]) -> dict[str, Callable[[Prepared], Outcome]]:
    return {"webhook": sender}


@pytest.fixture(autouse=True)
def _inside_the_tests_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deliveries, "check_no_transaction", lambda: None)


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def hook(world: Home) -> Integration:
    return make_integration(world.workspace, world.anne)


def row(world: Home, hook: Integration) -> Integration:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        return Integration.objects.get(id=hook.id)


def broken(world: Home, hook: Integration) -> None:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        locked = Integration.objects.select_for_update().get(id=hook.id)
        settings_service.mark_broken(locked, deliveries.SECRET_MISSING)


def queue(world: Home, hook: Integration, document: Document, *, origin: str) -> OutboundDelivery:
    by = None if origin == "rule" else world.anne.id
    with workspace_context(world.workspace.id, actor=world.anne.id):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=hook.kind,
            integration_id=hook.id,
            origin=origin,
            started_by=by,
        )
    assert queued is not None
    return queued


# --- I1 ------------------------------------------------------------------------------------------


def test_a_new_secret_makes_a_broken_webhook_work_again_with_its_consent(
    client: Client, world: Home, hook: Integration
) -> None:
    broken(world, hook)
    assert row(world, hook).state == "broken"
    client.force_login(world.anne)
    url = f"/api/v1/workspaces/{world.workspace.id}/integrations/{hook.id}/renew-secret"
    response = client.post(url, content_type=JSON)
    assert response.status_code == 200
    assert response.json()["integration"]["state"] == "active"
    again = row(world, hook)
    assert (again.state, again.failure_code, again.consent_id, again.owner_id) == (
        "active",
        "",
        hook.consent_id,
        hook.owner_id,
    )
    # A rule plans and sends to it again.
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert hook.id in sending_integration_ids(world.workspace.id)
    sender = Recorder()
    queued = queue(world, hook, letter(world.workspace), origin="rule")
    run_delivery(world.workspace.id, queued.id, senders=senders(sender))
    assert len(sender.calls) == 1


def test_a_change_without_a_new_secret_leaves_it_broken(world: Home, hook: Integration) -> None:
    broken(world, hook)
    with workspace_context(world.workspace.id, actor=world.anne.id):
        services.update(
            workspace_id=world.workspace.id,
            integration_id=hook.id,
            user=world.anne,
            actor=AuditActor.system(),
            name="Andere naam",
            address=None,
            plain_http=None,
            ca_pem=None,
            consent_address="",
        )
    assert row(world, hook).state == "broken"


# --- N1, N3 --------------------------------------------------------------------------------------


def test_the_preview_of_an_integration_names_what_its_own_kind_sends(world: Home) -> None:
    paperless = make_integration(
        world.workspace, world.anne, kind="paperless", address="https://paperless.thuis.lan/"
    )
    with workspace_context(world.workspace.id, actor=world.anne.id):
        shown = services.preview(
            workspace_id=world.workspace.id,
            kind="webhook",
            address="https://paperless.thuis.lan/",
            plain_http=False,
            integration_id=paperless.id,
        )
    assert "het bestand van de brief" in shown.notice


def test_a_saved_secret_is_not_in_its_repr(world: Home, hook: Integration) -> None:
    saved = services.Saved(hook, "geheim-dat-niemand-ziet")
    assert "geheim-dat-niemand-ziet" not in repr(saved)


# --- N6 ------------------------------------------------------------------------------------------


def test_a_rules_delivery_of_a_letter_reopened_since_is_skipped(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, origin="rule")
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(status="needs_review")
    sender = Recorder()
    run_delivery(world.workspace.id, queued.id, senders=senders(sender))
    assert sender.calls == []
    with workspace_context(world.workspace.id, actor=SYSTEM):
        done = OutboundDelivery.objects.get(id=queued.id)
    assert (done.state, done.failure_code) == ("skipped", "no_longer_allowed")


def test_a_members_delivery_of_an_unconfirmed_letter_still_goes(
    world: Home, hook: Integration
) -> None:
    queued = queue(world, hook, letter(world.workspace, status="needs_review"), origin="member")
    sender = Recorder()
    run_delivery(world.workspace.id, queued.id, senders=senders(sender))
    assert len(sender.calls) == 1


# --- N8 ------------------------------------------------------------------------------------------


def test_a_webhook_test_without_a_secret_signs_nothing() -> None:
    target = CheckTarget(
        kind="webhook",
        address="https://n8n.thuis.lan/",
        secret="",
        workspace_id=uuid.uuid4(),
        integration_id=uuid.uuid4(),
        plain_http=False,
        ca_pem="",
    )
    assert jobs._checker(target) == "secret_missing"
