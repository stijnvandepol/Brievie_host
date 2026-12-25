"""Helpers for the AI privacy tests: an external service with consent, and a preset."""

from collections.abc import Iterable

from apps.pipeline import settings_service
from apps.pipeline.models import PRIVACY_CATEGORIES
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace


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
