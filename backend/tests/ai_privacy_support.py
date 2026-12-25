"""Helpers for the AI privacy tests: an external service with consent, and a preset."""

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from django.test import Client

from apps.audit.models import WorkspaceAuditEvent
from apps.people.models import Person
from apps.pipeline import settings_service
from apps.pipeline.models import PRIVACY_CATEGORIES, AIConsentEvent, AIExclusion, AISettings
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.helpers import post_json

if TYPE_CHECKING:
    from tests.helpers import Response


def everything_stored(workspace: Workspace) -> list[dict[str, object]]:
    """The whole settings row, every audit row and every consent event, to see that a refused
    change left nothing behind."""
    with workspace_context(workspace.id, actor=SYSTEM):
        return [
            *(dict(row) for row in AISettings.objects.values()),
            *(dict(row) for row in WorkspaceAuditEvent.objects.order_by("id").values()),
            *(dict(row) for row in AIConsentEvent.objects.order_by("id").values()),
        ]


def external_with_consent(workspace: Workspace) -> None:
    """Mistral with consent under the current notice, as `configureAi` stores it."""
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id,
            mode="external",
            supplier="mistral",
            base_url="",
            model="",
            api_key="nep-sleutel-voor-tests",
            consent=True,
        )


def choose_privacy(
    workspace: Workspace, preset: str, categories: Iterable[str] = PRIVACY_CATEGORIES
) -> None:
    """Store `preset` (agreed to, also for `full`) by the command line."""
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure_privacy(
            workspace_id=workspace.id,
            preset=preset,
            categories=categories,
            acknowledged=True,
            actor=settings_service.Actor(),
        )


def keep_from_ai(
    workspace: Workspace,
    kind: str,
    *,
    person: Person | None = None,
    sender: str = "",
    code: str = "",
) -> AIExclusion:
    """The workspace puts this person, sender, subject or the scan folder on "Nooit naar AI"."""
    with workspace_context(workspace.id, actor=SYSTEM):
        return AIExclusion.objects.create(
            workspace=workspace, kind=kind, person=person, sender=sender, code=code
        )


def send_whole_text(workspace: Workspace) -> None:
    """An external service that reads the whole BSN-masked text (`full`): for tests about
    something else than masking that pick persons by name. Only the persons the letter names
    go along; `own_network` sends them all."""
    external_with_consent(workspace)
    choose_privacy(workspace, "full")


def own_network(workspace: Workspace) -> None:
    """A service on the own network: it reads the whole BSN-masked text and gets every
    person, also one the letter does not name. The test's provider must be named `local`."""
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id,
            mode="local",
            base_url="http://ollama:11434/v1",
            model="qwen",
            api_key=None,
        )


# --- a yes over the API: the notice first, its fingerprint back with the yes ---

# What `previewAiSettings` takes of the body of `updateAiSettings`.
SERVICE_FIELDS = ("mode", "supplier", "base_url", "model")


def _agree(
    client: Client,
    workspace: Workspace,
    ends: tuple[str, str],
    asks: Mapping[str, object],
    body: Mapping[str, object],
) -> "Response":
    preview, save = ends
    asked = post_json(client, f"/workspaces/{workspace.id}/ai{preview}", asks)
    assert asked.status_code == 200, asked.json()
    return client.put(
        f"/api/v1/workspaces/{workspace.id}/ai{save}",
        {**body, "consent_fingerprint": asked.json()["fingerprint"]},
        content_type="application/json",
    )


def agree_to_privacy(
    client: Client, workspace: Workspace, choice: Mapping[str, object]
) -> "Response":
    """`updateAiPrivacy` with a yes to the notice of exactly this choice."""
    ends = ("/privacy/preview", "/privacy")
    return _agree(client, workspace, ends, dict(choice), {**choice, "acknowledged": True})


def agree_to_choices(
    client: Client, workspace: Workspace, switches: Mapping[str, bool]
) -> "Response":
    """`updateAiChoices` with a yes to the notice of exactly these switches."""
    asks = {"label_names" if name == "labels" else name: on for name, on in switches.items()}
    ends = ("/privacy/preview", "/choices")
    return _agree(client, workspace, ends, asks, {**switches, "acknowledged": True})


def agree_to_service(
    client: Client, workspace: Workspace, body: Mapping[str, object]
) -> "Response":
    """`updateAiSettings` with a yes (`consent_address` in `body`) to the notice of exactly
    these settings."""
    asks = {name: value for name, value in body.items() if name in SERVICE_FIELDS}
    return _agree(client, workspace, ("/preview", ""), asks, dict(body))
