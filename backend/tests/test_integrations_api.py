"""Koppelingen endpoints (export-integration spec S 12): administrators in a web session, the
consent before saving, a webhook's secret once with `no-store`, audit rows without values."""

import logging
from typing import TYPE_CHECKING

import pytest
from django.test import Client
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.audit.models import WorkspaceAuditEvent
from apps.integrations import deliveries, settings_service
from apps.integrations.models import Integration, OutboundConsentEvent, OutboundDelivery
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import bearer_for
from tests.helpers import post_json
from tests.visibility_support import Home, home, letter

if TYPE_CHECKING:
    from tests.helpers import Response

ADDRESS = "https://n8n.kantoor.lan/webhook/brievie-abc"
OTHER = "https://n8n.kantoor.lan/webhook/ander"
JSON = "application/json"


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def admin(client: Client, world: Home) -> Client:
    client.force_login(world.anne)
    return client


def base(workspace: Workspace, rest: str = "") -> str:
    return f"/workspaces/{workspace.id}/integrations{rest}"


def create(client: Client, workspace: Workspace, **body: object) -> "Response":
    data: dict[str, object] = {
        "kind": "webhook",
        "name": "Tickets",
        "address": ADDRESS,
        "consent_address": ADDRESS,
    }
    data.update(body)
    return post_json(client, base(workspace), data)


def patch(client: Client, workspace: Workspace, integration_id: str, **body: object) -> "Response":
    return client.patch(f"/api/v1{base(workspace, f'/{integration_id}')}", body, content_type=JSON)


def audit(workspace: Workspace) -> list[tuple[str, dict[str, object]]]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return [
            (row.code, dict(row.values or {}))
            for row in WorkspaceAuditEvent.objects.filter(code__startswith="integration_").order_by(
                "created_at", "id"
            )
        ]


def secret_of(workspace: Workspace, integration_id: str) -> str | None:
    with workspace_context(workspace.id, actor=SYSTEM):
        return settings_service.open_secret(Integration.objects.get(id=integration_id))


def stored(workspace: Workspace, integration_id: str) -> Integration:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Integration.objects.get(id=integration_id)


# --- who ---------------------------------------------------------------------------------------


def test_a_member_may_not(client: Client, world: Home) -> None:
    client.force_login(world.bob)
    assert client.get(f"/api/v1{base(world.workspace)}").status_code == 403
    assert create(client, world.workspace).status_code == 403


def test_a_device_token_gets_401(client: Client, world: Home) -> None:
    headers = bearer_for(world.anne)
    assert client.get(f"/api/v1{base(world.workspace)}", headers=headers).status_code == 401
    response = post_json(
        client,
        base(world.workspace),
        {"kind": "webhook", "name": "x", "address": ADDRESS, "consent_address": ADDRESS},
        headers=headers,
    )
    assert response.status_code == 401


# --- preview and create ------------------------------------------------------------------------


def test_the_preview_names_the_host_and_what_leaves_and_stores_nothing(
    admin: Client, world: Home
) -> None:
    response = post_json(
        admin, base(world.workspace, "/preview"), {"kind": "webhook", "address": ADDRESS}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["needs_consent"] is True
    assert body["address"] == ADDRESS
    assert body["host"] == "n8n.kantoor.lan"
    assert "n8n.kantoor.lan" in body["notice"]
    assert "geen afzender" in body["notice"]
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert not Integration.objects.exists()


@pytest.mark.parametrize(
    ("address", "code"),
    [
        ("ftp://n8n.kantoor.lan/", "address_invalid"),
        ("https://127.0.0.1:8443/", "address_refused"),
        ("https://169.254.169.254/latest", "address_refused"),
        ("http://n8n.kantoor.lan/hook", "address_refused"),
    ],
)
def test_the_preview_refuses_an_address_brievie_may_not_use(
    admin: Client, world: Home, address: str, code: str
) -> None:
    response = post_json(
        admin, base(world.workspace, "/preview"), {"kind": "webhook", "address": address}
    )
    assert response.status_code == 422
    assert response.json()["code"] == code


def test_a_webhook_is_made_with_consent_and_its_secret_is_shown_once(
    admin: Client, world: Home, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        response = create(admin, world.workspace)
    assert response.status_code == 201
    assert response["Cache-Control"] == "no-store"
    body = response.json()
    secret = body["webhook_secret"]
    assert len(secret) >= 43
    assert body["integration"]["has_secret"] is True
    assert body["integration"]["consent_in_force"] is True
    assert body["integration"]["owner_name"] == "Anne"
    assert secret not in caplog.text
    row = stored(world.workspace, body["integration"]["id"])
    assert secret_of(world.workspace, row.id.hex) == secret
    # Never again: the list has no secret.
    listed = admin.get(f"/api/v1{base(world.workspace)}")
    assert secret not in listed.content.decode()
    assert listed.json()[0]["has_secret"] is True
    assert audit(world.workspace) == [
        ("integration_created", {"kind": "webhook"}),
        ("integration_consent_given", {"kind": "webhook"}),
    ]
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert OutboundConsentEvent.objects.filter(granted=True).count() == 1
    for code, values in audit(world.workspace):
        assert ADDRESS not in str(values), code
        assert "Tickets" not in str(values), code


def test_without_the_consent_nothing_is_made(admin: Client, world: Home) -> None:
    response = create(admin, world.workspace, consent_address="")
    assert response.status_code == 409
    assert response.json()["code"] == "consent_required"
    other = create(admin, world.workspace, consent_address=OTHER)
    assert other.status_code == 409
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert not Integration.objects.exists()


PAPERLESS = "https://paperless.thuis.lan/"
TOKEN = "0123456789abcdef0123456789abcdef01234567"


def test_paperless_is_added_with_its_token_which_never_comes_back(
    admin: Client, world: Home
) -> None:
    missing = create(admin, world.workspace, kind="paperless", address=PAPERLESS,
                     consent_address=PAPERLESS)  # fmt: skip
    assert missing.status_code == 422
    assert missing.json()["code"] == "token_missing"
    spaced = create(admin, world.workspace, kind="paperless", address=PAPERLESS,
                    consent_address=PAPERLESS, token="een sleutel")  # fmt: skip
    assert spaced.json()["code"] == "token_missing"
    response = create(admin, world.workspace, kind="paperless", address=PAPERLESS,
                      consent_address=PAPERLESS, token=f" {TOKEN} ")  # fmt: skip
    assert response.status_code == 201
    assert TOKEN not in response.content.decode()
    assert response.json()["webhook_secret"] == ""
    assert response.json()["integration"]["has_secret"] is True
    integration_id = response.json()["integration"]["id"]
    assert secret_of(world.workspace, integration_id) == TOKEN
    listed = admin.get(f"/api/v1{base(world.workspace)}")
    assert TOKEN not in listed.content.decode()
    assert audit(world.workspace) == [
        ("integration_created", {"kind": "paperless"}),
        ("integration_consent_given", {"kind": "paperless"}),
    ]


def test_a_paperless_token_never_moves_to_another_address(admin: Client, world: Home) -> None:
    made = create(admin, world.workspace, kind="paperless", address=PAPERLESS,
                  consent_address=PAPERLESS, token=TOKEN)  # fmt: skip
    integration_id = made.json()["integration"]["id"]
    other = "https://paperless.kantoor.lan/"
    moved = patch(admin, world.workspace, integration_id, address=other, consent_address=other)
    assert moved.status_code == 422
    assert moved.json()["code"] == "token_missing"
    moved = patch(admin, world.workspace, integration_id, address=other, consent_address=other,
                  token="nieuwe-sleutel-123")  # fmt: skip
    assert moved.status_code == 200
    assert "nieuwe-sleutel-123" not in moved.content.decode()
    assert secret_of(world.workspace, integration_id) == "nieuwe-sleutel-123"
    renewed = patch(admin, world.workspace, integration_id, token="derde-sleutel-456")
    assert renewed.status_code == 200
    assert secret_of(world.workspace, integration_id) == "derde-sleutel-456"


def test_a_paperless_token_never_moves_to_another_certificate(admin: Client, world: Home) -> None:
    """Security review of 0.9.0, K7: a new certificate could be anyone's; the token is typed
    again, so it never goes to a server the administrator did not mean."""
    made = create(admin, world.workspace, kind="paperless", address=PAPERLESS,
                  consent_address=PAPERLESS, token=TOKEN)  # fmt: skip
    integration_id = made.json()["integration"]["id"]
    pem = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"
    refused = patch(admin, world.workspace, integration_id, ca_pem=pem)
    assert (refused.status_code, refused.json()["code"]) == (422, "token_missing")
    assert stored(world.workspace, integration_id).ca_pem == ""
    assert secret_of(world.workspace, integration_id) == TOKEN
    changed = patch(admin, world.workspace, integration_id, ca_pem=pem, token="vierde")
    assert changed.status_code == 200
    assert stored(world.workspace, integration_id).ca_pem == pem
    assert secret_of(world.workspace, integration_id) == "vierde"
    # The name alone keeps the token.
    renamed = patch(admin, world.workspace, integration_id, name="Archief")
    assert renamed.status_code == 200
    assert secret_of(world.workspace, integration_id) == "vierde"


def test_at_most_ten(admin: Client, world: Home) -> None:
    for number in range(10):
        address = f"https://n8n.kantoor.lan/webhook/{number}"
        assert (
            create(admin, world.workspace, address=address, consent_address=address).status_code
            == 201
        )
    response = create(admin, world.workspace)
    assert response.status_code == 409
    assert response.json()["code"] == "integrations_max"


# --- change, renew, test, delete ----------------------------------------------------------------


def made(admin: Client, world: Home) -> dict[str, object]:
    response = create(admin, world.workspace)
    assert response.status_code == 201
    body: dict[str, object] = response.json()
    return body


def test_another_address_needs_consent_and_gets_a_new_secret(admin: Client, world: Home) -> None:
    first = made(admin, world)
    integration = first["integration"]
    assert isinstance(integration, dict)
    iid = str(integration["id"])
    refused = patch(admin, world.workspace, iid, address=OTHER)
    assert refused.status_code == 409
    assert refused.json()["code"] == "consent_required"
    moved = patch(admin, world.workspace, iid, address=OTHER, consent_address=OTHER)
    assert moved.status_code == 200
    assert moved["Cache-Control"] == "no-store"
    secret = moved.json()["webhook_secret"]
    assert secret
    assert secret != first["webhook_secret"]
    assert secret_of(world.workspace, iid) == secret
    assert audit(world.workspace)[2:] == [
        ("integration_changed", {"setting": "address"}),
        ("integration_changed", {"setting": "secret"}),
        ("integration_consent_given", {"kind": "webhook"}),
    ]


def test_a_name_or_certificate_change_keeps_the_secret_and_is_audited_without_values(
    admin: Client, world: Home
) -> None:
    first = made(admin, world)
    integration = first["integration"]
    assert isinstance(integration, dict)
    iid = str(integration["id"])
    pem = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"
    response = patch(admin, world.workspace, iid, name="Tickets kantoor", ca_pem=pem)
    assert response.status_code == 200
    assert response.json()["webhook_secret"] == ""
    assert secret_of(world.workspace, iid) == first["webhook_secret"]
    assert audit(world.workspace)[2:] == [
        ("integration_changed", {"setting": "name"}),
        ("integration_changed", {"setting": "ca_pem"}),
    ]


def test_renewing_the_secret_stops_the_old_one(admin: Client, world: Home) -> None:
    first = made(admin, world)
    integration = first["integration"]
    assert isinstance(integration, dict)
    iid = str(integration["id"])
    response = post_json(admin, base(world.workspace, f"/{iid}/renew-secret"))
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store"
    renewed = response.json()["webhook_secret"]
    assert renewed
    assert renewed != first["webhook_secret"]
    assert secret_of(world.workspace, iid) == renewed
    assert audit(world.workspace)[-1] == ("integration_changed", {"setting": "secret"})


def test_a_test_is_a_courier_job(admin: Client, world: Home) -> None:
    first = made(admin, world)
    integration = first["integration"]
    assert isinstance(integration, dict)
    iid = str(integration["id"])
    response = post_json(admin, base(world.workspace, f"/{iid}/test"))
    assert response.status_code == 202
    job = ProcrastinateJob.objects.get(task_name="check_integration", args__integration_id=iid)
    assert (job.queue_name, job.status) == ("outbound", "todo")


def test_removing_takes_the_consent_back_and_skips_what_waits(admin: Client, world: Home) -> None:
    first = made(admin, world)
    integration = first["integration"]
    assert isinstance(integration, dict)
    iid = str(integration["id"])
    document = letter(world.workspace)
    with workspace_context(world.workspace.id, actor=world.bob.id):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind="webhook",
            integration_id=stored(world.workspace, iid).id,
            origin="member",
            started_by=world.bob.id,
        )
    assert queued is not None
    response = admin.delete(f"/api/v1{base(world.workspace, f'/{iid}')}")
    assert response.status_code == 204
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert not Integration.objects.filter(id=iid).exists()
        row = OutboundDelivery.objects.get(id=queued.id)
        taken_back = OutboundConsentEvent.objects.filter(granted=False).count()
    assert (row.state, row.failure_code) == ("skipped", "no_longer_allowed")
    assert taken_back == 1
    assert audit(world.workspace)[-1] == ("integration_deleted", {"kind": "webhook"})


def test_another_workspaces_integration_is_not_found(admin: Client, world: Home) -> None:
    first = made(admin, world)
    integration = first["integration"]
    assert isinstance(integration, dict)
    iid = str(integration["id"])
    other = home()
    admin.force_login(other.anne)
    assert patch(admin, other.workspace, iid, name="x").status_code == 404
    assert admin.delete(f"/api/v1{base(other.workspace, f'/{iid}')}").status_code == 404
