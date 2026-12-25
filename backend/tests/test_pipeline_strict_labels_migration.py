"""pipeline/0012 switches the label names off under Streng, where they never went along: such a
workspace sends what it sent and has to agree to nothing."""

import importlib
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection

from apps.pipeline.models import AISettings
from apps.pipeline.settings_service import applied, privacy
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.ai_privacy_support import external_with_consent

migration = importlib.import_module("apps.pipeline.migrations.0012_strict_label_names")


@pytest.mark.parametrize(
    ("preset", "mode", "names"),
    [
        ("strict", "external", False),
        ("strict", "off", False),
        ("strict", "local", True),
        ("masked", "external", True),
        ("full", "external", True),
    ],
)
def test_the_migration_switches_labels_off_under_strict_only(
    ws_a: Workspace, ws_b: Workspace, preset: str, mode: str, names: bool
) -> None:
    for workspace in (ws_a, ws_b):
        with workspace_context(workspace.id, actor=SYSTEM):
            AISettings.objects.create(
                workspace=workspace, mode=mode, privacy_preset=preset, privacy_label_names=True
            )

    migration.switch_off(apps, SimpleNamespace(connection=connection))

    for workspace in (ws_a, ws_b):
        with workspace_context(workspace.id, actor=SYSTEM):
            assert AISettings.objects.get().privacy_label_names is names


def test_the_migration_leaves_a_workspace_without_settings_alone(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    with workspace_context(ws_b.id, actor=SYSTEM):
        AISettings.objects.create(
            workspace=ws_b, mode="off", privacy_preset="strict", privacy_label_names=True
        )

    migration.switch_off(apps, SimpleNamespace(connection=connection))

    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AISettings.objects.exists()
        assert privacy(ws_a.id).label_names is True
    with workspace_context(ws_b.id, actor=SYSTEM):
        assert AISettings.objects.get().privacy_label_names is False


@pytest.mark.parametrize("version", [1, 2, 3])
def test_a_workspace_on_strict_agrees_to_nothing_after_the_update(
    ws_a: Workspace, version: int
) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(
            privacy_preset="strict", privacy_label_names=True, external_notice_version=version
        )

    migration.switch_off(apps, SimpleNamespace(connection=connection))

    with workspace_context(ws_a.id, actor=SYSTEM):
        found = privacy(ws_a.id)
        row = AISettings.objects.get()
    assert (found.in_force, found.notice_outdated) == ("strict", False)
    assert not applied(row).policy.label_names
    assert row.external_notice_version == version
