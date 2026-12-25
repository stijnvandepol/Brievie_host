"""The pause (AI and privacy, part A): nothing goes to the AI, on the own network neither, and
the service, key, agreement and every choice stay. A letter that comes in meanwhile is read
without AI and says why (`Document.ai_kept_reason`)."""

from typing import TYPE_CHECKING

import pytest
from django.core.management import call_command
from django.test import Client
from pytest_django import Settings

from apps.audit.models import WorkspaceAuditEvent
from apps.documents.models import Document
from apps.pipeline import plain_reading, settings_service
from apps.pipeline.errors import PermanentError
from apps.pipeline.models import AIRequestLog, AISettings
from apps.pipeline.settings_service import Actor
from apps.pipeline.steps import mark_failed, run_pipeline
from apps.workspaces import visibility_settings
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.policy_text import describe
from tests.ai_privacy_support import choose_privacy, external_with_consent, own_network
from tests.documents_support import admin_of, bearer_for, documents_url
from tests.factories import UserFactory
from tests.test_autopilot_confirm import Answering, new_document, switch_on
from tests.test_autopilot_confirm import run as run_answering
from tests.test_pipeline_steps import TODAY, FakeProvider, answer, make_document, run, state
from tests.test_workspaces_accept_invitation import invite, lookup
from tests.visibility_support import restrict_raw

if TYPE_CHECKING:
    from apps.accounts.models import User
    from tests.helpers import Response

pytestmark = pytest.mark.usefixtures("without_preset_rules")


def _url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/ai"


def _client(user: "User") -> Client:
    client = Client()
    client.force_login(user)
    return client


def _member(workspace: Workspace) -> "User":
    user = UserFactory.create()
    Membership.objects.create(user=user, workspace=workspace, role=Membership.Role.MEMBER)
    return user


def _put(client: Client, url: str, body: dict[str, object]) -> "Response":
    return client.put(url, body, content_type="application/json")


def _pause(workspace: Workspace, paused: bool = True) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.set_paused(workspace_id=workspace.id, paused=paused, actor=Actor())


def _service(workspace: Workspace, mode: str, *answers: str) -> FakeProvider:
    """AI on, and the service that records what it is asked."""
    provider = FakeProvider(*(answers or (answer(),)))
    if mode == "local":
        own_network(workspace)
        provider.name = "local"
    else:
        external_with_consent(workspace)
    return provider


def _settings(workspace: Workspace) -> AISettings:
    with workspace_context(workspace.id, actor=SYSTEM):
        return AISettings.objects.get()


def _reason(workspace: Workspace, document: Document) -> str:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Document.objects.get(id=document.id).ai_kept_reason


def _outcomes(workspace: Workspace) -> list[str]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(AIRequestLog.objects.order_by("created_at").values_list("outcome", flat=True))


def _audit(workspace: Workspace) -> list[object]:
    with workspace_context(workspace.id, actor=SYSTEM):
        rows = WorkspaceAuditEvent.objects.filter(
            code="workspace_setting_changed", values__setting="ai_paused"
        ).order_by("created_at", "id")
        return [row.values["value"] for row in rows]


def _read_plainly(workspace: Workspace, document: Document) -> bool:
    """Waiting for a person, with the proposals of plain reading only."""
    status, failure, proposals = state(workspace, document)
    return (status, failure, {p.provider for p in proposals}) == (
        "needs_review",
        "",
        {plain_reading.PROVIDER},
    )


# --- the letter ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["external", "local"])
def test_a_paused_workspace_sends_nothing(ws_a: Workspace, mode: str) -> None:
    provider = _service(ws_a, mode)
    _pause(ws_a)
    document = make_document(ws_a)

    # The provider is handed over, as by a reading that started before the pause.
    run(ws_a, document, provider)

    assert provider.requests == []
    assert _read_plainly(ws_a, document)
    assert _reason(ws_a, document) == "paused"
    assert _outcomes(ws_a) == []


def test_a_pause_with_a_broken_key_does_not_fail_the_letter(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        # The key was sealed for another address: it no longer opens.
        moved = "https://ai.example.com/v1"
        AISettings.objects.update(base_url=moved, consented_base_url=moved)
        with pytest.raises(PermanentError, match="ai_not_configured"):
            settings_service.provider_for(ws_a.id)
    _pause(ws_a)
    document = make_document(ws_a)

    run_pipeline(ws_a.id, document.id, today=lambda: TODAY)

    assert _read_plainly(ws_a, document)
    assert _reason(ws_a, document) == "paused"


@pytest.mark.parametrize("mode", ["external", "local"])
def test_a_pause_during_the_first_try_stops_the_second(ws_a: Workspace, mode: str) -> None:
    provider = _service(ws_a, mode, "geen json", answer())
    provider.during_call = lambda: _pause(ws_a)
    document = make_document(ws_a)

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert _outcomes(ws_a) == ["failed"]
    assert _read_plainly(ws_a, document)
    assert _reason(ws_a, document) == "paused"


def test_an_answer_that_was_on_its_way_is_kept(ws_a: Workspace) -> None:
    """The text had left already: the letter was read by the AI, so it has no reason."""
    provider = _service(ws_a, "external")
    provider.during_call = lambda: _pause(ws_a)
    document = make_document(ws_a)

    run(ws_a, document, provider)

    status, _, proposals = state(ws_a, document)
    assert (status, {p.provider for p in proposals}) == ("needs_review", {"fake"})
    assert _reason(ws_a, document) == ""
    assert _outcomes(ws_a) == ["sent"]


def test_after_the_pause_the_next_letter_goes_and_the_old_one_does_not(ws_a: Workspace) -> None:
    provider = _service(ws_a, "external")
    _pause(ws_a)
    old = make_document(ws_a)
    run(ws_a, old, provider)

    _pause(ws_a, False)
    new = make_document(ws_a)
    run(ws_a, new, provider)
    # The old letter's job once more: it waits for a person, so nothing is read again.
    run(ws_a, old, provider)

    assert len(provider.requests) == 1
    assert (_reason(ws_a, old), _reason(ws_a, new)) == ("paused", "")
    assert _read_plainly(ws_a, old)
    assert _outcomes(ws_a) == ["sent"]


def test_a_letter_kept_back_without_a_pause_has_no_reason(ws_a: Workspace) -> None:
    provider = _service(ws_a, "external")
    document = make_document(ws_a, never_to_ai=True)

    run(ws_a, document, provider)

    assert _outcomes(ws_a) == ["excluded_flag"]
    assert _reason(ws_a, document) == ""


def test_a_confirm_by_the_ai_clears_an_older_reason(ws_a: Workspace) -> None:
    """A letter that failed during a pause and is tried again: the confirm ends the reading,
    not the save of a letter that waits for a person."""
    switch_on(ws_a)
    document = new_document(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(ai_kept_reason="paused")

    run_answering(ws_a, document, Answering())

    assert state(ws_a, document)[0] == "done"
    assert _reason(ws_a, document) == ""


@pytest.mark.parametrize("paused", [True, False])
def test_a_letter_that_fails_says_whether_the_ai_was_paused(ws_a: Workspace, paused: bool) -> None:
    external_with_consent(ws_a)
    _pause(ws_a, paused)
    document = make_document(ws_a)

    mark_failed(ws_a.id, document.id, "ai_unavailable")

    assert state(ws_a, document)[:2] == ("failed", "ai_unavailable")
    assert _reason(ws_a, document) == ("paused" if paused else "")


def test_a_reader_of_the_letter_sees_the_reason(ws_a: Workspace) -> None:
    provider = _service(ws_a, "external")
    _pause(ws_a)
    document = make_document(ws_a, scanned_by_id=admin_of(ws_a).id)
    run(ws_a, document, provider)

    response = _client(admin_of(ws_a)).get(f"{documents_url(ws_a.id)}/{document.id}")

    assert response.status_code == 200, response.json()
    assert response.json()["ai_kept_reason"] == "paused"


# --- a stored mode nobody knows -----------------------------------------------------------


@pytest.mark.parametrize("name", ["fake", "local"])
def test_an_unknown_mode_sends_nothing(ws_a: Workspace, name: str) -> None:
    """Fail closed: it is no mode whose rules (consent, private letters) are known."""
    provider = _service(ws_a, "external")
    provider.name = name
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(mode="vreemd")
        assert settings_service.send_state(ws_a.id, provider) is None
        with pytest.raises(PermanentError, match="ai_not_configured"):
            settings_service.provider_for(ws_a.id)
    document = make_document(ws_a)
    restrict_raw(document, [admin_of(ws_a)])

    run(ws_a, document, provider)

    assert provider.requests == []
    assert _read_plainly(ws_a, document)
    shown = _client(admin_of(ws_a)).get(f"{documents_url(ws_a.id)}/{document.id}/ai-preview").json()
    assert (shown["sends"], shown["kept"], shown["text"]) == (False, "ai_off", "")


# --- what stays, and what ends a pause ----------------------------------------------------


def _kept(workspace: Workspace) -> dict[str, object]:
    row = _settings(workspace)
    values: dict[str, object] = {
        field.attname: getattr(row, field.attname)
        for field in AISettings._meta.concrete_fields
        if field.attname not in ("paused", "updated_at", "api_key_sealed")
    }
    return values | {"api_key_sealed": bytes(row.api_key_sealed or b"")}


def test_the_choice_survives_a_pause(ws_a: Workspace) -> None:
    switch_on(ws_a, organise=True, confirm=True)
    choose_privacy(ws_a, "strict", ("names", "numbers"))
    before = _kept(ws_a)
    assert (before["auto_organise"], before["auto_confirm"]) == (True, True)
    assert before["api_key_sealed"]
    assert before["consented_base_url"]

    _pause(ws_a)
    assert _settings(ws_a).paused is True
    assert _kept(ws_a) == before
    _pause(ws_a, False)

    assert _settings(ws_a).paused is False
    assert _kept(ws_a) == before
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.provider_for(ws_a.id) is not None
    assert _audit(ws_a) == [True, False]


def _configure(workspace: Workspace, model: str) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id, mode="external", base_url="", model=model, api_key=None
        )


@pytest.mark.parametrize("by_command", [True, False])
def test_switching_ai_off_ends_the_pause(ws_a: Workspace, by_command: bool) -> None:
    external_with_consent(ws_a)
    _pause(ws_a)
    # Another model, and another service, keep it.
    _configure(ws_a, "mistral-large-latest")
    assert _settings(ws_a).paused is True
    own_network(ws_a)
    assert _settings(ws_a).paused is True
    assert _audit(ws_a) == [True]

    if by_command:
        # It switches off twice (`configure_ai`): still one row.
        call_command("configure_ai", "--workspace", str(ws_a.id), "--mode", "off")
    else:
        assert _put(_client(admin_of(ws_a)), _url(ws_a), {"mode": "off"}).status_code == 200

    assert _settings(ws_a).paused is False
    assert _audit(ws_a) == [True, False]
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.is_paused(ws_a.id) is False
        assert settings_service.provider_for(ws_a.id) is not None


def test_a_choice_during_a_pause_asks_as_always(ws_a: Workspace) -> None:
    """Else it would go along unasked once the AI goes on. The agreement itself does not depend
    on the pause: a notice read before it still counts."""
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))
    choices = f"{_url(ws_a)}/choices"
    assert _put(client, choices, {"persons": False}).status_code == 200
    asked = client.post(
        f"{_url(ws_a)}/privacy/preview", {"persons": True}, content_type="application/json"
    ).json()
    _pause(ws_a)

    refused = _put(client, choices, {"persons": True})

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_privacy_ack_required")
    yes = {
        "persons": True,
        "acknowledged": True,
        "consent_fingerprint": asked["fingerprint"],
    }
    agreed = _put(client, choices, yes)
    assert agreed.status_code == 200, agreed.json()
    assert (agreed.json()["persons"], agreed.json()["paused"]) == (True, True)


# --- the API ------------------------------------------------------------------------------


def test_a_pause_needs_ai(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))
    url = f"{_url(ws_a)}/pause"

    # Without a settings row, and with one that is off.
    for _ in range(2):
        refused = _put(client, url, {"paused": True})
        assert (refused.status_code, refused.json()["code"]) == (409, "ai_pause_needs_ai")
        assert refused.json()["message"] == "Zet eerst AI aan voor deze werkruimte."
        going_on = _put(client, url, {"paused": False})
        assert (going_on.status_code, going_on.json()["paused"]) == (200, False)
        assert _put(client, _url(ws_a), {"mode": "off"}).status_code == 200

    assert _settings(ws_a).paused is False
    assert _audit(ws_a) == []


def test_who_may_pause(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    admin = admin_of(ws_a)
    url = f"{_url(ws_a)}/pause"
    body: dict[str, object] = {"paused": True}

    by_member = _put(_client(_member(ws_a)), url, body)
    by_device = Client().put(url, body, content_type="application/json", headers=bearer_for(admin))

    assert (by_member.status_code, by_member.json()["code"]) == (403, "forbidden")
    assert by_device.status_code == 401
    assert _settings(ws_a).paused is False
    assert _audit(ws_a) == []

    client = _client(admin)
    # The same value again changes nothing and writes no row.
    for _ in range(2):
        response = _put(client, url, body)
        assert response.status_code == 200, response.json()
        assert response.json()["paused"] is True
    assert _audit(ws_a) == [True]
    with workspace_context(ws_a.id, actor=SYSTEM):
        row = WorkspaceAuditEvent.objects.get(values__setting="ai_paused")
    assert (row.actor_id, row.values) == (admin.id, {"setting": "ai_paused", "value": True})


def test_the_preview_says_paused(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    document = make_document(ws_a, scanned_by_id=admin_of(ws_a).id, status="needs_review")
    client = _client(admin_of(ws_a))
    url = f"{documents_url(ws_a.id)}/{document.id}/ai-preview"
    assert client.get(url).json()["sends"] is True
    _pause(ws_a)

    body = client.get(url).json()

    assert (body["mode"], body["sends"], body["kept"]) == ("external", False, "paused")
    assert (body["text"], body["persons"], body["labels"]) == ("", [], [])


def test_status_tells_every_member_and_an_invitee(ws_a: Workspace, settings: Settings) -> None:
    settings.BRIEVIE_PUBLIC_URLS = ["https://brievie.local"]
    external_with_consent(ws_a)
    member = _client(_member(ws_a))
    token = invite(ws_a)
    assert member.get(_url(ws_a)).json()["paused"] is False
    _pause(ws_a)

    status = member.get(_url(ws_a)).json()
    invited = lookup(Client(), token)[1]["ai"]

    assert (status["mode"], status["host"], status["paused"]) == (
        "external",
        "api.mistral.ai",
        True,
    )
    assert isinstance(invited, dict)
    assert (invited["mode"], invited["paused"]) == ("external", True)


@pytest.mark.parametrize("mode", ["external", "local"])
def test_who_sees_my_post_does_not_name_a_paused_ai(ws_a: Workspace, mode: str) -> None:
    _service(ws_a, mode)

    def lines() -> list[str]:
        policy = visibility_settings.snapshot(ws_a)
        facts = visibility_settings.policy_facts(ws_a, policy, admin_of(ws_a).id)
        return describe(facts, audience="summary")

    without = "Brieven worden niet door AI gelezen."
    assert without not in lines()

    _pause(ws_a)

    assert without in lines()
    assert not any("Mistral" in line or "eigen netwerk" in line for line in lines())
