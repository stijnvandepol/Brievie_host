"""Security audit 0.7.0 (M2): an `external` AI service is somebody else's server, so an
address that is a literal IP on this host or an internal network is refused. `local` stays
as it was."""

import pytest
from django.test import Client

from apps.pipeline import settings_service
from apps.pipeline.settings_service import AiSettingsError
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import admin_of

API_KEY = "nep-sleutel-voor-tests"

NOT_PUBLIC = [
    "https://127.0.0.1/v1",
    "https://10.1.2.3/v1",
    "https://172.16.0.9/v1",
    "https://192.168.1.20:8443/v1",
    "https://169.254.169.254/latest",
    "https://100.64.0.1/v1",
    "https://0.0.0.0/v1",
    "https://[::1]/v1",
    "https://[fd00::1]/v1",
    "https://[fe80::1]/v1",
    "https://[::ffff:10.0.0.1]/v1",
    # Numeric forms a resolver reads as 127.0.0.1 or 10.0.0.1 (security review of 0.9.0, K6).
    "https://2130706433/v1",
    "https://0x7f000001/v1",
    "https://0177.0.0.1/v1",
    "https://127.1/v1",
    "https://0x0a.0.0.1/v1",
]


def external(workspace: Workspace, base_url: str) -> object:
    return settings_service.configure(
        workspace_id=workspace.id,
        mode="external",
        base_url=base_url,
        model="m",
        api_key=API_KEY,
        consent=True,
    )


@pytest.mark.parametrize("url", NOT_PUBLIC)
def test_external_refuses_a_non_public_ip_literal(ws_a: Workspace, url: str) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(AiSettingsError) as caught:
        external(ws_a, url)

    assert caught.value.reason == "not_public"


@pytest.mark.parametrize(
    "url",
    ["https://8.8.8.8/v1", "https://[2606:4700:4700::1111]/v1", "https://134744072/v1"],
)
def test_external_accepts_a_public_ip_literal(ws_a: Workspace, url: str) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a, url)


def test_external_still_accepts_a_host_name(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        external(ws_a, "https://llm.example.com/v1")


def test_local_mode_keeps_its_private_addresses(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id, mode="local", base_url="http://192.168.1.20:11434/v1",
            model="qwen", api_key=None,
        )  # fmt: skip


def test_the_api_answers_in_dutch_with_its_own_code(client: Client, ws_a: Workspace) -> None:
    client.force_login(admin_of(ws_a))
    url = "https://10.1.2.3/v1"

    response = client.put(
        f"/api/v1/workspaces/{ws_a.id}/ai",
        {"mode": "external", "base_url": url, "model": "m", "api_key": API_KEY,
         "consent_address": url},
        content_type="application/json",
    )  # fmt: skip

    assert response.status_code == 422
    assert response.json()["code"] == "ai_address_not_public"
    assert "openbaar" in response.json()["message"]
