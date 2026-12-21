"""pipeline/0007 fills the external notice version a consent in force was given under: 1 for
a workspace sending to an external service with consent for its address, 0 for every other
row (the send log records it)."""

import importlib
from types import SimpleNamespace

from django.apps import apps
from django.db import connection

from apps.pipeline.models import AISettings
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.ai_privacy_support import external_with_consent

migration = importlib.import_module(
    "apps.pipeline.migrations.0007_aisettings_external_notice_version"
)


def _version(workspace: Workspace) -> int:
    with workspace_context(workspace.id, actor=SYSTEM):
        return AISettings.objects.get(workspace=workspace).external_notice_version


def test_a_consent_in_force_gets_version_1_and_every_other_row_0(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    external_with_consent(ws_a)
    external_with_consent(ws_b)
    with workspace_context(ws_b.id, actor=SYSTEM):
        # Consent for another address: not in force.
        AISettings.objects.filter(workspace=ws_b).update(
            consented_base_url="https://elders.example/v1"
        )
    for workspace in (ws_a, ws_b):
        with workspace_context(workspace.id, actor=SYSTEM):
            AISettings.objects.filter(workspace=workspace).update(external_notice_version=0)

    migration.fill(apps, SimpleNamespace(connection=connection))

    assert (_version(ws_a), _version(ws_b)) == (1, 0)
