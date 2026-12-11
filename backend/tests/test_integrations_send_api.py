"""`sendDocument` and `listDocumentDeliveries` (export-integration spec S 12, S 5.6): a member
who reads the letter, in a web session only (a device token gets 401; on the public route a
session counts only after the second step), a private letter only with the second
sentence, an audit row per send, the Paperless link for administrators only."""

from typing import TYPE_CHECKING

import pytest
from django.test import Client
from pytest_django import Settings

from apps.accounts.models import UserSession
from apps.audit.models import WorkspaceAuditEvent
from apps.documents.models import Document
from apps.integrations.models import Integration, OutboundDelivery
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership
from tests.documents_support import bearer_for
from tests.integrations_support import make_integration
from tests.members_support import as_user
from tests.visibility_support import Home, _member, home, letter, private_letter

if TYPE_CHECKING:
    from tests.helpers import Response

PUBLIC = {"X-Brievie-Route": "public"}
JSON = "application/json"
ADDRESS = "https://paperless.thuis.lan/"


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def box(world: Home) -> Integration:
    return make_integration(
        world.workspace,
        world.anne,
        kind=Integration.Kind.PAPERLESS,
        address=ADDRESS,
        secret="paperless-token-0123456789",
    )


def url(world: Home, document: Document, rest: str) -> str:
    return f"/api/v1/workspaces/{world.workspace.id}/documents/{document.id}/{rest}"


def send(
    client: Client,
    world: Home,
    document: Document,
    box: Integration,
    *,
    headers: dict[str, str] | None = None,
    **extra: object,
) -> "Response":
    return client.post(
        url(world, document, "send"),
        {"integration_id": str(box.id), **extra},
        content_type=JSON,
        headers=headers,
    )


def rows(world: Home) -> list[OutboundDelivery]:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        return list(OutboundDelivery.objects.order_by("created_at"))


def sent_audit(world: Home) -> list[dict[str, object]]:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        return [
            dict(row.values or {})
            for row in WorkspaceAuditEvent.objects.filter(code="document_sent")
        ]


def test_a_member_sends_a_letter_as_themselves(world: Home, box: Integration) -> None:
    document = letter(world.workspace)
    response = send(as_user(world.bob), world, document, box)
    assert response.status_code == 202
    body = response.json()
    assert (body["state"], body["kind"], body["integration_name"]) == (
        "waiting",
        "paperless",
        "Koppeling",
    )
    [row] = rows(world)
    assert (row.origin, row.started_by_id, row.private_confirmed) == ("member", world.bob.id, False)
    assert sent_audit(world) == [{"integration_kind": "paperless"}]


def test_a_device_token_gets_401_for_both(client: Client, world: Home, box: Integration) -> None:
    document = letter(world.workspace)
    headers = bearer_for(world.bob)
    assert send(client, world, document, box, headers=headers).status_code == 401
    assert client.get(url(world, document, "deliveries"), headers=headers).status_code == 401
    assert rows(world) == []


@pytest.fixture
def outside(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind Caddy, with the web on at the public address (S 7.6)."""
    from apps.common import net

    monkeypatch.setattr(net, "caddy_addresses", lambda **_kwargs: frozenset({"127.0.0.1"}))
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_PUBLIC_WEB = True


@pytest.mark.usefixtures("outside")
def test_on_the_public_route_only_after_the_second_step(world: Home, box: Integration) -> None:
    document = letter(world.workspace)
    client = as_user(world.bob)
    assert send(client, world, document, box, headers=PUBLIC).status_code == 401
    listed = client.get(url(world, document, "deliveries"), headers=PUBLIC)
    assert listed.status_code == 401
    UserSession.objects.filter(user=world.bob).update(second_factor=True)
    assert send(client, world, document, box, headers=PUBLIC).status_code == 202
    assert client.get(url(world, document, "deliveries"), headers=PUBLIC).status_code == 200


def test_a_viewer_reads_the_deliveries_but_sends_nothing(world: Home, box: Integration) -> None:
    viewer = _member(world.workspace, "Dirk", role=Membership.Role.VIEWER)
    document = letter(world.workspace)
    client = as_user(viewer)
    response = send(client, world, document, box)
    assert response.status_code == 403
    listed = client.get(url(world, document, "deliveries")).json()
    assert listed == {"deliveries": [], "targets": []}


def test_a_letter_the_member_may_not_see_is_not_found(world: Home, box: Integration) -> None:
    hidden = private_letter(world.workspace, scanned_by=world.anne)
    client = as_user(world.bob)
    response = send(client, world, hidden, box, private_confirmed=True)
    assert response.status_code == 404
    assert response.json()["code"] == "document_not_found"
    assert client.get(url(world, hidden, "deliveries")).status_code == 404
    assert rows(world) == []


def test_a_private_letter_needs_the_second_sentence(world: Home, box: Integration) -> None:
    private = private_letter(world.workspace, scanned_by=world.bob)
    client = as_user(world.bob)
    refused = send(client, world, private, box)
    assert refused.status_code == 409
    assert refused.json() == {
        "code": "document_private_needs_confirm",
        "message": "Deze brief is privé. In Paperless ziet iedereen met toegang hem.",
    }
    assert send(client, world, private, box, private_confirmed=True).status_code == 202
    [row] = rows(world)
    assert row.private_confirmed


def test_a_confirmation_for_a_letter_that_is_not_private_is_not_kept(
    world: Home, box: Integration
) -> None:
    """A client that always says yes confirms nothing for a letter made private later."""
    document = letter(world.workspace)
    assert send(as_user(world.bob), world, document, box, private_confirmed=True).status_code == 202
    [row] = rows(world)
    assert not row.private_confirmed


def test_once_unless_asked_again(world: Home, box: Integration) -> None:
    document = letter(world.workspace)
    client = as_user(world.bob)
    assert send(client, world, document, box).status_code == 202
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.update(state="sent", finished_at=None)
    twice = send(client, world, document, box)
    assert twice.status_code == 409
    assert twice.json()["code"] == "already_sent"
    assert send(client, world, document, box, again=True).status_code == 202
    assert len(rows(world)) == 2


@pytest.mark.parametrize("status", ["processing", "failed"])
def test_a_letter_that_is_not_ready_waits(world: Home, box: Integration, status: str) -> None:
    document = letter(world.workspace, status=status)
    response = send(as_user(world.bob), world, document, box)
    assert response.status_code == 409
    assert response.json()["code"] == "document_not_ready"


def test_only_a_working_paperless_integration_of_the_workspace(
    world: Home, box: Integration
) -> None:
    document = letter(world.workspace)
    client = as_user(world.bob)
    hook = make_integration(world.workspace, world.anne, address="https://n8n.thuis.lan/x")
    other = home()
    elsewhere = make_integration(
        other.workspace, other.anne, kind=Integration.Kind.PAPERLESS, address=ADDRESS
    )
    for target in (hook, elsewhere):
        response = send(client, world, document, target)
        assert response.status_code == 404
        assert response.json()["code"] == "integration_not_found"
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=box.id).update(state="paused")
    paused = send(client, world, document, box)
    assert paused.status_code == 409
    assert paused.json()["code"] == "integration_paused"
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=box.id).update(state="active", consented_address="")
    assert send(client, world, document, box).status_code == 404
    assert rows(world) == []


def test_the_deliveries_and_the_targets(world: Home, box: Integration) -> None:
    make_integration(world.workspace, world.anne, address="https://n8n.thuis.lan/x")
    document = letter(world.workspace)
    send(as_user(world.bob), world, document, box)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.update(state="sent", remote_id="doc:42")
    member = as_user(world.bob).get(url(world, document, "deliveries")).json()
    assert member["targets"] == [{"id": str(box.id), "kind": "paperless", "name": "Koppeling"}]
    [shown] = member["deliveries"]
    assert (shown["state"], shown["in_paperless"], shown["link"]) == ("sent", True, "")
    assert shown["integration_id"] == str(box.id)
    assert "paperless.thuis.lan" not in str(member)
    admin = as_user(world.anne).get(url(world, document, "deliveries")).json()
    assert admin["deliveries"][0]["link"] == "https://paperless.thuis.lan/documents/42/details"


def test_no_token_in_any_answer(world: Home, box: Integration) -> None:
    document = letter(world.workspace)
    for client in (as_user(world.anne), as_user(world.bob)):
        listed = client.get(url(world, document, "deliveries"))
        assert "paperless-token" not in listed.content.decode()
    integrations = as_user(world.anne).get(f"/api/v1/workspaces/{world.workspace.id}/integrations")
    assert "paperless-token" not in integrations.content.decode()


def test_a_member_sends_at_most_60_a_minute(world: Home, box: Integration) -> None:
    """M4 (review of PR #131): a script cannot queue every letter at once."""
    from django.core.cache import cache

    cache.clear()
    client = as_user(world.bob)
    documents = [letter(world.workspace) for _ in range(61)]
    answers = [send(client, world, document, box).status_code for document in documents]
    assert answers[:60] == [202] * 60
    assert answers[60] == 429
    cache.clear()
