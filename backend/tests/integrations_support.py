"""Integrations and deliveries for the tests of slice 3 (export-integration spec S 5)."""

from uuid import UUID

from apps.accounts.models import User
from apps.integrations import settings_service
from apps.integrations.models import Integration, OutboundDelivery
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace

ADDRESS = "https://paperless.thuis.lan/"
SECRET = "sleutel-geheim-123"


def make_integration(
    workspace: Workspace,
    owner: User,
    *,
    kind: str = Integration.Kind.WEBHOOK,
    address: str = ADDRESS,
    secret: str | None = SECRET,
) -> Integration:
    """An integration with consent in force, given by `owner`."""
    with workspace_context(workspace.id, actor=owner.id):
        return settings_service.configure(
            workspace_id=workspace.id,
            kind=kind,
            name="Koppeling",
            address=address,
            secret=secret,
            actor=settings_service.Actor(user_id=owner.id, label=owner.name),
            consent_address=address,
        )


def delivery(workspace: Workspace, delivery_id: UUID) -> OutboundDelivery:
    """The delivery row as the system (it follows its letter)."""
    with workspace_context(workspace.id, actor=SYSTEM):
        return OutboundDelivery.objects.get(id=delivery_id)
