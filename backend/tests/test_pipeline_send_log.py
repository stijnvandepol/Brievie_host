"""The AI send log as a table (AI privacy, PR A): forced RLS, append-only for the app role,
emptied after 180 days only through its purge function, one writer, never content."""

import importlib
import re
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.db import DatabaseError, DataError, connection, transaction
from django.utils import timezone
from procrastinate.contrib.django import app as procrastinate_app

from apps.pipeline import jobs, send_log
from apps.pipeline.models import AIRequestLog
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from apps.workspaces.rls import SETTING_NAME

APP_ROLE = "brievie_app"
TABLE = "pipeline_airequestlog"
FUNCTION = "brievie_purge_ai_request_log(uuid)"
APPS = Path(settings.BASE_DIR) / "apps"


class Provider:
    name = "api.mistral.ai"
    model = "mistral-small-latest"

    def extract(self, request: object) -> str:
        raise AssertionError("the send log never asks the service")


def add_row(
    workspace: Workspace,
    *,
    outcome: AIRequestLog.Outcome = AIRequestLog.Outcome.SENT,
    notice_version: int = 1,
    preset: str = "masked",
    counts: dict[str, int] | None = None,
    age_days: int = 0,
) -> uuid.UUID:
    """A row through the one writer, aged as the owner (who may update) when asked."""
    document_id = uuid.uuid4()
    send_log.record(
        workspace.id,
        document_id,
        provider=Provider(),
        notice_version=notice_version,
        outcome=outcome,
        preset=preset,
        counts=counts,
    )
    if age_days:
        with workspace_context(workspace.id, actor=SYSTEM):
            AIRequestLog.objects.filter(document_id=document_id).update(
                created_at=timezone.now() - timedelta(days=age_days)
            )
    return document_id


def documents_in(workspace: Workspace) -> set[uuid.UUID]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return set(AIRequestLog.objects.values_list("document_id", flat=True))


def row_of(workspace: Workspace, document_id: uuid.UUID) -> AIRequestLog:
    with workspace_context(workspace.id, actor=SYSTEM):
        return AIRequestLog.objects.get(document_id=document_id)


# --- what a row holds -------------------------------------------------------------------


def test_a_sent_row_holds_host_model_counts_and_the_notice_version(ws_a: Workspace) -> None:
    counts = {"names": 1, "addresses": 0, "contact": 0, "numbers": 3, "bsn": 2}
    document_id = add_row(ws_a, counts=counts)

    row = row_of(ws_a, document_id)

    assert (row.host, row.model, row.preset, row.outcome) == (
        "api.mistral.ai",
        "mistral-small-latest",
        "masked",
        "sent",
    )
    assert row.masked_counts == counts
    assert row.notice_version == 1


def test_a_kept_letter_has_no_counts(ws_a: Workspace) -> None:
    document_id = add_row(ws_a, outcome=AIRequestLog.Outcome.EXCLUDED_FLAG, counts={"bsn": 1})

    assert row_of(ws_a, document_id).masked_counts == {}


def test_a_guard_block_holds_what_the_guard_found(ws_a: Workspace) -> None:
    found = {"names": 1, "addresses": 0, "contact": 0, "numbers": 0, "bsn": 0}
    document_id = add_row(ws_a, outcome=AIRequestLog.Outcome.BLOCKED_BY_GUARD, counts=found)

    assert row_of(ws_a, document_id).masked_counts == found


@pytest.mark.parametrize("value", ["Jan de Vries", 1.5, True])
def test_a_count_that_is_no_number_is_refused(ws_a: Workspace, value: object) -> None:
    with pytest.raises(ValueError, match="counts only"):
        add_row(ws_a, counts={"names": value})  # type: ignore[dict-item]


def test_a_row_holds_the_notice_version_it_is_given(ws_a: Workspace) -> None:
    """The version the admin agreed to (`AISettings.external_notice_version`), not the
    code's current one: the pipeline passes it in."""
    document_id = add_row(ws_a, notice_version=0)

    assert row_of(ws_a, document_id).notice_version == 0


def test_a_row_holds_no_text_of_the_letter(ws_a: Workspace) -> None:
    """The writer takes no text at all: only the counts the masker made."""
    document_id = add_row(ws_a, counts={"names": 1, "numbers": 1, "bsn": 0})

    row = row_of(ws_a, document_id)
    stored = " ".join(str(getattr(row, f.attname)) for f in AIRequestLog._meta.concrete_fields)

    for word in ("Jan", "Vries", "polis", "4471"):
        assert word not in stored


_WRITES = re.compile(r"AIRequestLog\.objects\.(create|bulk_create|update|get_or_create)")


def test_send_log_is_the_only_writer() -> None:
    writers = {
        str(path.relative_to(APPS.parent))
        for path in sorted(APPS.rglob("*.py"))
        if "/migrations/" not in str(path) and _WRITES.search(path.read_text())
    }
    assert writers == {"apps/pipeline/send_log.py"}


# --- row-level security -----------------------------------------------------------------


def test_a_workspace_sees_only_its_own_rows(ws_a: Workspace, ws_b: Workspace) -> None:
    mine = add_row(ws_a)
    theirs = add_row(ws_b)

    assert documents_in(ws_a) == {mine}
    assert documents_in(ws_b) == {theirs}
    # No context: no rows.
    assert not AIRequestLog.objects.exists()


def test_a_row_cannot_be_written_into_another_workspace(ws_a: Workspace, ws_b: Workspace) -> None:
    with (
        pytest.raises(DatabaseError, match="row-level security"),
        transaction.atomic(),
        workspace_context(ws_a.id, actor=SYSTEM),
    ):
        AIRequestLog.objects.create(
            workspace_id=ws_b.id, document_id=uuid.uuid4(), host="x", outcome="sent"
        )


# --- append-only for the application's role ---------------------------------------------


def has_table_privilege(privilege: str) -> bool:
    with connection.cursor() as c:
        c.execute("SELECT has_table_privilege(%s, %s, %s)", [APP_ROLE, TABLE, privilege])
        row = c.fetchone()
    assert row is not None
    return bool(row[0])


def test_the_app_role_may_add_and_read_rows_but_not_change_them() -> None:
    assert has_table_privilege("SELECT")
    assert has_table_privilege("INSERT")
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not has_table_privilege(privilege), privilege


def test_the_migration_revokes_what_default_privileges_grant() -> None:
    """Production's default privileges give the app role UPDATE and DELETE on every new
    table; grant them here as production would, run the migration's statement again: it
    must take them away."""
    migration = importlib.import_module("apps.pipeline.migrations.0006_ai_request_log")
    with connection.cursor() as c:
        c.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON "{TABLE}" TO {APP_ROLE}')
        assert has_table_privilege("UPDATE")
        c.execute(migration.APPEND_ONLY)
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not has_table_privilege(privilege), privilege


def test_the_log_has_no_foreign_key() -> None:
    """A purged letter or a deleted workspace would need DELETE on the log through a
    cascade, which the app role may not."""
    with connection.cursor() as c:
        c.execute(
            "SELECT conname FROM pg_constraint WHERE contype = 'f' AND conrelid = %s::regclass",
            [TABLE],
        )
        assert c.fetchall() == []


# --- the purge --------------------------------------------------------------------------


def purge(workspace_id: uuid.UUID | None) -> int:
    with connection.cursor() as c:
        c.execute("SELECT brievie_purge_ai_request_log(%s)", [workspace_id])
        row = c.fetchone()
    assert row is not None
    return int(row[0])


def current_workspace_setting() -> str:
    with connection.cursor() as c:
        c.execute("SELECT COALESCE(current_setting(%s, true), '')", [SETTING_NAME])
        row = c.fetchone()
    assert row is not None
    return str(row[0])


def test_purge_removes_rows_older_than_180_days_of_that_workspace_only(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    gone = add_row(ws_a, age_days=send_log.RETENTION_DAYS + 1)
    kept = add_row(ws_a, age_days=send_log.RETENTION_DAYS - 1)
    other = add_row(ws_b, age_days=send_log.RETENTION_DAYS + 1)

    assert purge(ws_a.id) == 1

    assert documents_in(ws_a) == {kept}
    assert gone not in documents_in(ws_a)
    assert documents_in(ws_b) == {other}


def test_purge_restores_the_previous_workspace_setting(ws_a: Workspace, ws_b: Workspace) -> None:
    add_row(ws_a, age_days=200)

    with workspace_context(ws_b.id, actor=SYSTEM):
        assert purge(ws_a.id) == 1
        assert current_workspace_setting() == str(ws_b.id)
    assert current_workspace_setting() == ""


def test_purge_refuses_no_workspace() -> None:
    with pytest.raises(DataError), transaction.atomic():
        purge(None)


def test_the_app_role_may_execute_the_purge_function_and_public_may_not() -> None:
    with connection.cursor() as c:
        c.execute(
            "SELECT has_function_privilege('brievie_app', %s, 'EXECUTE'),"
            " has_function_privilege('public', %s, 'EXECUTE')",
            [FUNCTION, FUNCTION],
        )
        assert c.fetchone() == (True, False)
        c.execute(
            "SELECT p.prosecdef, p.proconfig FROM pg_proc p WHERE p.oid = %s::regprocedure",
            [FUNCTION],
        )
        row = c.fetchone()
    assert row is not None
    security_definer, config = row
    assert security_definer is True
    # pg_temp last, so a temporary object can never shadow the log.
    assert config == ["search_path=pg_catalog, public, pg_temp"]


def test_the_job_purges_every_workspace(ws_a: Workspace, ws_b: Workspace) -> None:
    kept = add_row(ws_a, age_days=10)
    add_row(ws_a, age_days=400)
    add_row(ws_b, age_days=400)

    jobs.purge_ai_request_log(timestamp=0)

    assert documents_in(ws_a) == {kept}
    assert documents_in(ws_b) == set()


def test_the_purge_task_is_registered_nightly_with_a_queueing_lock() -> None:
    task = procrastinate_app.tasks["purge_ai_request_log"]
    assert task.queue == "pipeline"
    assert task.queueing_lock == "purge_ai_request_log"
    periodic = {
        entry.task.name: entry.cron
        for entry in procrastinate_app.periodic_registry.periodic_tasks.values()
    }
    assert periodic["purge_ai_request_log"] == "27 3 * * *"
