"""The external notice version a workspace's consent was given under (AI privacy): the send
log records it instead of the code's current version. A consent in force (external, with
the consented address equal to the address) was given under version 1, the only one so far;
every other row holds 0. Filled per workspace, as the system (forced RLS binds the
migrating owner too). The column gets a database default for raw INSERTs."""

from typing import Final

from django.apps.registry import Apps
from django.db import migrations, models
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

from apps.workspaces.context import SYSTEM, workspace_context

SET_DEFAULT: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN external_notice_version SET DEFAULT 0"
)
DROP_DEFAULT: Final = (
    "ALTER TABLE pipeline_aisettings ALTER COLUMN external_notice_version DROP DEFAULT"
)
FILL: Final = (
    "UPDATE pipeline_aisettings SET external_notice_version = 1"
    " WHERE workspace_id = %s AND mode = 'external' AND consented_base_url <> ''"
    " AND consented_base_url = base_url"
)


def fill(apps: Apps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    workspaces = apps.get_model("workspaces", "Workspace")
    for workspace_id in list(workspaces.objects.values_list("id", flat=True)):
        with (
            workspace_context(workspace_id, actor=SYSTEM),
            schema_editor.connection.cursor() as cursor,
        ):
            cursor.execute(FILL, [workspace_id])


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0006_ai_request_log"),
    ]

    operations = [
        migrations.AddField(
            model_name="aisettings",
            name="external_notice_version",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.RunSQL(sql=SET_DEFAULT, reverse_sql=DROP_DEFAULT),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
