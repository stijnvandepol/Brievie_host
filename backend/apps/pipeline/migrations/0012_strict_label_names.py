"""Label names under `strict` become a choice (AI and privacy, part A). Until now they never went
along there, whatever was stored, so a stored "on" becomes what was applied: off. The own network
applied no preset and got them, so it keeps what is stored. Nothing else changes: no workspace
sends more or less than before, and none has to agree again. Per workspace, as the system
(forced RLS binds the migrating owner too)."""

from typing import Final

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

from apps.workspaces.context import SYSTEM, workspace_context

SWITCH_OFF: Final = (
    "UPDATE pipeline_aisettings SET privacy_label_names = false"
    " WHERE workspace_id = %s AND privacy_preset = 'strict' AND mode <> 'local'"
)


def switch_off(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    workspaces = apps.get_model("workspaces", "Workspace")
    for workspace_id in list(workspaces.objects.values_list("id", flat=True)):
        with (
            workspace_context(workspace_id, actor=SYSTEM),
            schema_editor.connection.cursor() as cursor,
        ):
            cursor.execute(SWITCH_OFF, [workspace_id])


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0011_ai_tasks_pause"),
    ]

    operations = [
        migrations.RunPython(switch_off, migrations.RunPython.noop),
    ]
