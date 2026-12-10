"""A restore that did not finish never serves (review of PR #130, I2; spec 2026-12-09 B13).

`pg_restore --single-transaction` commits the dump; the pause of every open grant to post
(and the closing of the runs and the queue) follows in a transaction of its own. A restore
stopped in between (a killed one-off, a dropped connection, a queue that cannot be settled)
would leave the dump's grants open. So the restore marks the database (`brievie.restoring`,
a setting of the database, outside the dump) before it loads anything, and only the
transaction that pauses the grants removes the mark. The start (`prepare.judge`, both
layouts) refuses while it is there: `restore_incomplete`, nothing changed.

On a scratch database as the superuser (the CI service), as `init` and the restore run.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from apps.backup import destination, restore
from apps.backup.errors import BackupError
from apps.backup.queue import QueueSettled
from apps.installer import freeze, prepare
from apps.installer.database import Connect, Names
from tests.test_installer_prepare import Fakes, make_deps, prepared, seed

WORKSPACE = uuid4()


def _conninfo(names: Names) -> str:
    """The superuser's conninfo of the scratch database, as `superuser_conninfo` gives."""
    return make_conninfo(
        dbname=names.database,
        user=os.environ.get("POSTGRES_USER", "postgres"),
        options="-c default_transaction_read_only=off",
    )


def _dumped(connect: Connect, names: Names) -> None:
    """What a dump of a Brievie with one open grant brings back (the columns the restore
    step reads), on a server that was set up as `init` does."""
    prepared(connect, names)
    seed(connect, names, installed="0.5.0")
    with connect(names.database) as conn:
        conn.execute(
            "CREATE TABLE backup_backuprun (status text, reason_code text, reason text,"
            " finished_at timestamptz, updated_at timestamptz)"
        )
        conn.execute("CREATE TABLE workspaces_workspace (id uuid PRIMARY KEY)")
        conn.execute(
            "CREATE TABLE people_postgrant (id uuid PRIMARY KEY, workspace_id uuid,"
            " ended_at timestamptz, suspended_at timestamptz, suspended_reason text,"
            " suspension_recorded boolean, updated_at timestamptz)"
        )
        conn.execute("INSERT INTO workspaces_workspace VALUES (%s)", [WORKSPACE])
        conn.execute(
            "INSERT INTO people_postgrant VALUES (%s, %s, NULL, NULL, '', true, now())",
            [uuid4(), WORKSPACE],
        )


def _open_grants(connect: Connect, names: Names) -> int:
    with connect(names.database) as conn:
        row = conn.execute(
            "SELECT count(*) FROM people_postgrant WHERE suspended_at IS NULL"
        ).fetchone()
    return int(row[0]) if row else -1


def _settled(conn: object) -> QueueSettled:
    return QueueSettled(failed=0, requeued=0, workers=0)


def _queue_fails(conn: object) -> QueueSettled:
    raise psycopg.errors.UndefinedFunction("the dump's queue functions differ")


def test_a_restore_stopped_between_load_and_pause_refuses_every_start(
    connect: Connect, scratch: Names, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dumped(connect, scratch)
    with psycopg.connect(_conninfo(scratch), autocommit=True) as conn:
        freeze.mark_restoring(conn)
    # The settling fails (the same way every time): the pause is rolled back with it.
    monkeypatch.setattr(restore, "settle_restored_queue", _queue_fails)
    with pytest.raises(BackupError):
        restore.close_interrupted_runs(_conninfo(scratch))
    assert _open_grants(connect, scratch) == 1
    assert freeze.is_restoring(connect, scratch)

    # Both layouts start through the same check: refused before anything changes.
    for layout in ("services", "two", "one"):
        fakes = Fakes()
        assert prepare.run(make_deps(connect, scratch, fakes, layout=layout)) == 1
        assert fakes.complained == [str(prepare.SENTENCES["restore_incomplete"])]
        assert fakes.calls == []
    assert _open_grants(connect, scratch) == 1
    assert freeze.is_restoring(connect, scratch)

    # The restore once more, through to the end: paused, the mark gone, the start goes on.
    monkeypatch.setattr(restore, "settle_restored_queue", _settled)
    restore.close_interrupted_runs(_conninfo(scratch))
    assert _open_grants(connect, scratch) == 0
    assert not freeze.is_restoring(connect, scratch)
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert fakes.complained == []


def test_the_mark_is_set_before_the_dump_is_loaded(
    connect: Connect, scratch: Names, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load that is killed half way (here: it fails) leaves the mark: never a start."""
    _dumped(connect, scratch)
    seen: list[bool] = []

    @contextmanager
    def no_lock(conninfo: str) -> Iterator[None]:
        yield

    def load(*args: object, **kwargs: object) -> None:
        seen.append(freeze.is_restoring(connect, scratch))
        raise BackupError("restore_failed")

    monkeypatch.setattr(destination, "configured_repository", lambda: object())
    monkeypatch.setattr(destination, "backup_password", lambda: "unused")
    monkeypatch.setattr(restore, "find_run", lambda *a, **k: SimpleNamespace(db="db"))
    monkeypatch.setattr(restore, "superuser_conninfo", lambda dbname: _conninfo(scratch))
    monkeypatch.setattr(restore, "database_lock", no_lock)
    monkeypatch.setattr(restore, "_dump_through", load)
    with pytest.raises(BackupError):
        restore.restore_database(run=None, dbname=scratch.database)
    assert seen == [True]
    assert freeze.is_restoring(connect, scratch)
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert fakes.complained == [str(prepare.SENTENCES["restore_incomplete"])]


def test_a_restore_that_finishes_leaves_no_mark(
    connect: Connect, scratch: Names, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dumped(connect, scratch)

    @contextmanager
    def no_lock(conninfo: str) -> Iterator[None]:
        yield

    monkeypatch.setattr(destination, "configured_repository", lambda: object())
    monkeypatch.setattr(destination, "backup_password", lambda: "unused")
    monkeypatch.setattr(restore, "find_run", lambda *a, **k: SimpleNamespace(db="db"))
    monkeypatch.setattr(restore, "superuser_conninfo", lambda dbname: _conninfo(scratch))
    monkeypatch.setattr(restore, "database_lock", no_lock)
    monkeypatch.setattr(restore, "_dump_through", lambda *a, **k: None)
    monkeypatch.setattr(restore, "settle_restored_queue", _settled)
    assert restore.restore_database(run=None, dbname=scratch.database) == 0
    assert _open_grants(connect, scratch) == 0
    assert not freeze.is_restoring(connect, scratch)


def test_the_check_reads_no_mark_on_a_server_never_restored(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.5.0")
    assert not freeze.is_restoring(connect, scratch)
    assert prepare.read_state(make_deps(connect, scratch, Fakes())).restoring is False
