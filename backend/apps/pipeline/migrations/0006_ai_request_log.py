"""The AI send log (AI privacy, PR A): one row per letter read with AI on, sent or kept
from the service. A workspace table under forced RLS, append-only for the application's
role, emptied of rows older than 180 days only through the purge function below."""

import uuid
from typing import Final

import django.db.models.deletion
from django.db import migrations, models

from apps.workspaces.rls import enable_rls

# The app role may add and read rows, never change or delete them (as the audit log,
# audit 0001). Production grants the app role everything through default privileges, so
# the REVOKE matters there; the test database has none, so the GRANT makes the positive
# half of the privilege test meaningful. Guarded: a database without the role (a
# developer's own) has nothing to revoke.
APPEND_ONLY: Final = """
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'brievie_app') THEN
    REVOKE UPDATE, DELETE, TRUNCATE ON pipeline_airequestlog FROM brievie_app;
    GRANT SELECT, INSERT ON pipeline_airequestlog TO brievie_app;
  END IF;
END $$;
"""

# Old rows go only through this function (as audit 0002 and 0003): it runs as its owner,
# whom forced RLS binds as well, so it enters the workspace's context itself and puts the
# previous one back. The 180 days are its own, by the database's clock: no caller can ask
# for a younger cut-off. `pg_temp` last in its search path, so a caller's temporary table
# cannot stand in for the log.
PURGE_FUNCTION: Final = """
CREATE FUNCTION brievie_purge_ai_request_log(p_workspace uuid)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
  previous text;
  removed integer;
BEGIN
  IF p_workspace IS NULL THEN
    RAISE EXCEPTION 'a workspace is required' USING ERRCODE = '22023';
  END IF;
  previous := current_setting('brievie.workspace_id', true);
  PERFORM set_config('brievie.workspace_id', p_workspace::text, true);
  DELETE FROM pipeline_airequestlog
    WHERE workspace_id = p_workspace AND created_at < now() - interval '180 days';
  GET DIAGNOSTICS removed = ROW_COUNT;
  PERFORM set_config('brievie.workspace_id', coalesce(previous, ''), true);
  RETURN removed;
END
$$;

REVOKE ALL ON FUNCTION brievie_purge_ai_request_log(uuid) FROM PUBLIC;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'brievie_app') THEN
    GRANT EXECUTE ON FUNCTION brievie_purge_ai_request_log(uuid) TO brievie_app;
  END IF;
END $$;
"""

DROP_PURGE_FUNCTION: Final = "DROP FUNCTION brievie_purge_ai_request_log(uuid);"


class Migration(migrations.Migration):
    dependencies = [
        ("pipeline", "0005_aisettings_autopilot_notice_version"),
        ("workspaces", "0013_handle_post_ids"),
    ]

    operations = [
        migrations.CreateModel(
            name="AIRequestLog",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("document_id", models.UUIDField()),
                ("host", models.CharField(max_length=253)),
                ("model", models.CharField(blank=True, default="", max_length=100)),
                ("preset", models.CharField(default="full", max_length=20)),
                (
                    "outcome",
                    models.CharField(
                        choices=[
                            ("sent", "Sent"),
                            ("excluded_private", "Excluded Private"),
                            ("excluded_flag", "Excluded Flag"),
                            ("excluded_label", "Excluded Label"),
                            ("blocked_by_guard", "Blocked By Guard"),
                            ("failed", "Failed"),
                        ],
                        max_length=20,
                    ),
                ),
                ("masked_counts", models.JSONField(blank=True, default=dict)),
                ("notice_version", models.PositiveSmallIntegerField(default=0)),
                (
                    "workspace",
                    models.ForeignKey(
                        db_constraint=False,
                        on_delete=django.db.models.deletion.DO_NOTHING,
                        related_name="+",
                        to="workspaces.workspace",
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at", "-id"],
                "indexes": [
                    models.Index(
                        fields=["workspace", "-created_at"], name="pipeline_airequest_latest"
                    )
                ],
            },
        ),
        enable_rls("pipeline_airequestlog"),
        migrations.RunSQL(sql=APPEND_ONLY, reverse_sql=migrations.RunSQL.noop),
        migrations.RunSQL(sql=PURGE_FUNCTION, reverse_sql=DROP_PURGE_FUNCTION),
    ]
