"""`prepare_server --phase {check,backup,migrate}` (plan T7, spec S 6.2): the start of the
two-container form, split over three processes. `entry` runs `check` as `init`, `backup` as
the keeper (and `check --thaw` as `init` when it fails); s6 runs `migrate` as `init`.

The fakes and the scratch database are those of test_installer_prepare.py: the phases, run
in order as `entry` and s6 run them, make the same calls in the same order as one `run`, and
the review rules of PR #45 hold across the three processes. The state file lives under
`tmp_path`.
"""

from dataclasses import replace
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import TupleRow

from apps.installer import freeze, prepare
from apps.installer.database import Connect, Names
from apps.installer.prepare import BackupResult, MigrateError
from apps.installer.state import READY, StateFile
from tests.installer_support import PASSWORDS, connect_as
from tests.test_installer_prepare import (
    IMAGE,
    RUN_ID,
    Fakes,
    database_exists,
    make_deps,
    prepared,
    seed,
    v,
)


class PhaseFakes(Fakes):
    """As `Fakes`, but `earlier_backup` also finds the back-up a phase made in this start,
    as the real lookup finds the run the keeper wrote."""

    made: UUID | None = None

    def backup(self, label: str) -> BackupResult:
        result = super().backup(label)
        if result.ok:
            self.made = result.run_id
        return result

    def earlier_backup(self, label: str) -> UUID | None:
        self.calls.append(f"earlier:{label}")
        return self.made or self.earlier


def start(deps: prepare.Deps, state: StateFile) -> list[int]:
    """One start as `entry` and s6 make it: check, then the back-up (a failure thaws as
    `init` and starts nothing), then the migrations."""
    codes = [prepare.run_phase("check", deps, state)]
    if codes[-1] != 0:
        return codes
    codes.append(prepare.run_phase("backup", deps, state))
    if codes[-1] != 0:
        prepare.thaw_after_backup(deps)
        return codes
    codes.append(prepare.run_phase("migrate", deps, state))
    return codes


@pytest.fixture
def state(tmp_path: Path) -> StateFile:
    return StateFile(tmp_path / "state")


# --- the same calls as one run -------------------------------------------------------------


def test_a_fresh_server_in_phases_makes_the_calls_of_one_run(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    fakes = PhaseFakes()
    assert start(make_deps(connect, scratch, fakes), state) == [0, 0, 0]
    assert fakes.calls == ["auto_init", "migrate", "record", "copy"]
    assert fakes.recorded == [(None, IMAGE, None)]
    assert state.read() == READY
    assert not fakes.is_frozen()


def test_the_same_version_in_phases_makes_the_calls_of_one_run(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.5.0")
    fakes = PhaseFakes()
    assert start(make_deps(connect, scratch, fakes), state) == [0, 0, 0]
    assert fakes.calls == ["auto_init", "migrate", "record", "copy"]
    assert fakes.frozen_during == {"migrate": False, "record": False}
    assert state.read() == READY


def test_an_update_in_phases_makes_the_calls_of_one_run_and_finds_its_back_up(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes()
    assert start(make_deps(connect, scratch, fakes), state) == [0, 0, 0]
    # One run's calls, plus the lookup of the run the keeper made: the run's id cannot
    # travel through the state file (never more than a word), so `migrate` finds it by its
    # label and refuses to migrate without it.
    assert fakes.calls == [
        "auto_init",
        "backup:pre-update-0.5.0",
        "verify",
        "earlier:pre-update-0.5.0",
        "migrate",
        "record",
        "copy",
    ]
    assert fakes.frozen_during == {"backup": True, "verify": True, "migrate": True, "record": True}
    assert fakes.recorded == [(v("0.4.0"), IMAGE, RUN_ID)]
    assert state.read() == READY
    assert not fakes.is_frozen()


def test_an_adoption_in_phases_backs_up_under_its_own_label(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=None)
    fakes = PhaseFakes()
    assert start(make_deps(connect, scratch, fakes, adopt=IMAGE), state) == [0, 0, 0]
    assert fakes.calls[:2] == ["auto_init", "backup:pre-adopt-0.5.0"]
    assert fakes.recorded == [(None, IMAGE, RUN_ID)]


def test_the_check_writes_the_outcome_and_freezes_only_for_an_update(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes()
    assert prepare.run_phase("check", make_deps(connect, scratch, fakes), state) == 0
    assert state.read() == "outcome:update"
    assert fakes.is_frozen()
    assert not freeze.is_migrating(connect, scratch)
    # The check makes no back-up and holds nothing of one.
    assert fakes.calls == []


def test_the_back_up_phase_after_the_same_version_makes_no_back_up(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.5.0")
    state.write("outcome:same")
    fakes = PhaseFakes()
    assert prepare.run_phase("backup", make_deps(connect, scratch, fakes), state) == 0
    # Only the back-up folder's own preparation (a no-op unless BRIEVIE_BACKUP_AUTO_INIT),
    # as one run makes it at this point: no back-up, no check, no freeze.
    assert fakes.calls == ["auto_init"]
    assert not fakes.is_frozen()
    assert state.read() == "outcome:same"


def test_the_back_up_phase_names_a_back_up_folder_brievie_did_not_prepare(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    """The one-container start (0.9.3): the keeper's phase says why, the start stops."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes(backup_ok=False, backup_reason="destination_not_ready")
    assert start(make_deps(connect, scratch, fakes), state) == [0, 1]
    (sentence,) = fakes.complained
    assert "/backup" in sentence
    assert "backup_init" in sentence
    assert "Er is niets veranderd" in sentence
    assert not fakes.is_frozen()


@pytest.mark.parametrize("text", ["", "refused:jump_too_large", "failed:check", READY])
def test_the_back_up_phase_without_an_outcome_does_nothing_and_fails(
    connect: Connect, scratch: Names, state: StateFile, text: str
) -> None:
    if text:
        state.write(text)
    fakes = PhaseFakes()
    assert prepare.run_phase("backup", make_deps(connect, scratch, fakes), state) == 1
    assert fakes.calls == []


# --- a refusal changes nothing, and nothing runs after it -----------------------------------


@pytest.mark.parametrize(
    ("installed", "code"), [("0.2.0", "jump_too_large"), ("0.6.0", "downgrade")]
)
def test_a_refusal_in_the_check_writes_its_code_and_migrate_does_nothing(
    connect: Connect, scratch: Names, state: StateFile, installed: str, code: str
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=installed)
    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes)
    assert prepare.run_phase("check", deps, state) == 1
    assert state.read() == f"refused:{code}"
    assert fakes.complained
    assert prepare.run_phase("migrate", deps, state) == 1
    assert prepare.run_phase("backup", deps, state) == 1
    assert fakes.calls == []
    assert state.read() == f"refused:{code}"
    assert not fakes.is_frozen()


def test_a_bad_host_name_is_refused_in_the_check_before_the_database(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes, hostname="verander-mij.local")
    assert prepare.run_phase("check", deps, state) == 1
    assert state.read() == "refused:hostname"
    assert not database_exists(connect, scratch)


def test_no_space_for_the_back_up_is_refused_before_the_freeze(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes, free=1, needed=2)
    assert prepare.run_phase("check", deps, state) == 1
    assert state.read() == "refused:no_space"
    assert not fakes.is_frozen()


# --- the review rules of PR #45, across the processes ---------------------------------------


@pytest.mark.parametrize("failure", ["fails", "raises", "check_fails"])
def test_a_back_up_that_fails_thaws_and_migrates_nothing(
    connect: Connect, scratch: Names, state: StateFile, failure: str
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes(
        backup_ok=failure != "fails",
        backup_raises=failure == "raises",
        verify_ok=failure != "check_fails",
    )
    assert start(make_deps(connect, scratch, fakes), state) == [0, 1]
    assert "Er is niets veranderd" in fakes.complained[0]
    assert "migrate" not in fakes.calls
    # The keeper cannot thaw (no superuser password); `init`'s --thaw did.
    assert not fakes.is_frozen()
    assert not freeze.is_migrating(connect, scratch)


def test_the_thaw_after_the_back_up_refuses_while_the_migrating_mark_stands(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes(migrate_error=MigrateError(applied_any=True))
    deps = make_deps(connect, scratch, fakes)
    assert start(deps, state) == [0, 0, 1]
    assert prepare.thaw_after_backup(deps) == 1
    assert fakes.is_frozen()
    assert freeze.is_migrating(connect, scratch)


def test_a_migration_failing_before_any_applied_thaws(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes(migrate_error=MigrateError(applied_any=False))
    assert start(make_deps(connect, scratch, fakes), state) == [0, 0, 1]
    assert state.read() == "failed:migrate"
    assert "Er is niets veranderd" in fakes.complained[0]
    assert not fakes.is_frozen()


def test_a_migration_failing_halfway_stays_frozen_with_the_way_back(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes(migrate_error=MigrateError(applied_any=True))
    assert start(make_deps(connect, scratch, fakes), state) == [0, 0, 1]
    assert state.read() == "failed:migrate"
    assert "halverwege mislukt" in fakes.complained[0]
    assert "pre-update-0.5.0" in fakes.complained[0]
    assert fakes.is_frozen()
    assert freeze.is_migrating(connect, scratch)


def test_three_starts_in_phases_never_make_a_second_back_up(
    connect: Connect, scratch: Names, tmp_path: Path
) -> None:
    """Re-review of PR #45: a resume that fails at once keeps the freeze and the mark, and
    no start makes a back-up of a half-migrated database."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    first = PhaseFakes(migrate_error=MigrateError(applied_any=True))
    assert start(make_deps(connect, scratch, first), StateFile(tmp_path / "1")) == [0, 0, 1]
    assert "backup:pre-update-0.5.0" in first.calls

    second = PhaseFakes(earlier=RUN_ID, migrate_error=MigrateError(applied_any=False))
    second_state = StateFile(tmp_path / "2")
    assert start(make_deps(connect, scratch, second), second_state) == [0, 0, 1]
    assert second_state.read() == "failed:migrate"
    assert "restore_install pre-update-0.5.0 --replace" in second.complained[0]
    assert second.is_frozen()
    assert freeze.is_migrating(connect, scratch)

    third = PhaseFakes(earlier=RUN_ID)
    third_state = StateFile(tmp_path / "3")
    assert start(make_deps(connect, scratch, third), third_state) == [0, 0, 0]
    for fakes in (second, third):
        assert not any(call.startswith("backup:") for call in fakes.calls)
    assert third.recorded == [(v("0.4.0"), IMAGE, RUN_ID)]
    assert third_state.read() == READY
    assert not third.is_frozen()


def test_a_resume_without_the_first_back_up_refuses_and_stays_frozen(
    connect: Connect, scratch: Names, tmp_path: Path
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    first = PhaseFakes(migrate_error=MigrateError(applied_any=True))
    start(make_deps(connect, scratch, first), StateFile(tmp_path / "1"))
    # The run of the first start is gone (a lost back-up folder, say).
    second = Fakes(earlier=None)
    second_state = StateFile(tmp_path / "2")
    assert start(make_deps(connect, scratch, second), second_state) == [0, 0, 1]
    assert "pre-update-0.5.0" in second.complained[0]
    assert second.calls == ["auto_init", "earlier:pre-update-0.5.0"]
    assert second.is_frozen()
    assert freeze.is_migrating(connect, scratch)


def test_a_back_up_interrupted_before_any_migration_is_made_again(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    # A start that froze and stopped during its back-up (a power cut): frozen, no mark.
    freeze.freeze(connect, scratch)
    fakes = PhaseFakes()
    assert start(make_deps(connect, scratch, fakes), state) == [0, 0, 0]
    assert any("opnieuw gemaakt" in line for line in fakes.said)
    assert fakes.calls.count("backup:pre-update-0.5.0") == 1
    assert not fakes.is_frozen()


def test_migrate_without_the_back_up_of_this_update_thaws_and_migrates_nothing(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    """Fail closed: an update whose back-up phase never ran (or left no run) is not
    migrated, whatever the state file says."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = PhaseFakes(earlier=None)
    deps = make_deps(connect, scratch, fakes)
    assert prepare.run_phase("check", deps, state) == 0
    assert prepare.run_phase("migrate", deps, state) == 1
    assert "migrate" not in fakes.calls
    assert "pre-update-0.5.0" in fakes.complained[0]
    assert state.read() == "failed:migrate"
    assert not fakes.is_frozen()


@pytest.mark.parametrize("text", ["", "refused:no_space", "failed:backup", READY])
def test_migrate_runs_only_after_a_check_that_let_it(
    connect: Connect, scratch: Names, state: StateFile, text: str
) -> None:
    if text:
        state.write(text)
    fakes = PhaseFakes()
    assert prepare.run_phase("migrate", make_deps(connect, scratch, fakes), state) == 1
    assert fakes.calls == []
    assert state.read() == text


# --- waiting for PostgreSQL ------------------------------------------------------------------


def test_the_check_waits_for_postgresql_and_then_fails_with_its_own_state(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    now = [0.0]
    slept: list[float] = []

    def unreachable(dbname: str) -> psycopg.Connection[psycopg.rows.TupleRow]:
        raise psycopg.OperationalError("connection refused")

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes)
    deps = replace(
        deps, connect=unreachable, database_wait=120.0, sleep=sleep, clock=lambda: now[0]
    )
    assert prepare.run_phase("check", deps, state) == 1
    assert state.read() == "failed:check"
    assert 110 <= sum(slept) <= 125
    assert "niet bereikbaar" in fakes.complained[0]


def test_the_check_goes_on_once_postgresql_answers(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    tries = [0]

    def late(dbname: str) -> psycopg.Connection[psycopg.rows.TupleRow]:
        tries[0] += 1
        if tries[0] <= 3:
            raise psycopg.OperationalError("the database system is starting up")
        return connect(dbname)

    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes)
    deps = replace(deps, connect=late, database_wait=120.0, sleep=lambda _s: None)
    assert prepare.run_phase("check", deps, state) == 0
    assert state.read() == "outcome:fresh"


# --- the keeper reads the mark without the superuser ----------------------------------------


def test_any_session_of_the_app_role_sees_the_migrating_mark(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")

    def mark() -> bool:
        with connect_as(scratch, scratch.app, PASSWORDS.app) as conn:
            return freeze.session_is_migrating(conn)

    assert not mark()
    freeze.freeze(connect, scratch)
    assert not mark()
    freeze.mark_migrating(connect, scratch)
    assert mark()
    freeze.thaw(connect, scratch)
    assert not mark()


# --- form one: PostgreSQL in the container (one container S 6.2, S 8.1, S 16.9) -------------

# What libpq says when the server cannot use a database's locale (PostgreSQL's
# `CheckMyDatabase`); unproven against the real image until `one-gate` (Task 9).
LOCALE_FAILURE = (
    'connection failed: connection to server on socket "/run/postgresql/.s.PGSQL.5432" '
    "failed: FATAL:  database locale is incompatible with operating system\n"
    'DETAIL:  The database was initialized with LC_COLLATE "en_US.utf8",  which is not '
    "recognized by setlocale()."
)


def test_a_missing_locale_is_told_from_other_connection_failures() -> None:
    assert prepare.locale_missing(LOCALE_FAILURE)
    assert not prepare.locale_missing("connection failed: No such file or directory")
    assert not prepare.locale_missing("FATAL:  the database system is starting up")


def test_the_two_container_file_on_the_one_container_image_is_compose_too_old_one(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes, compose_revision=2, layout="one")
    assert prepare.run_phase("check", deps, state) == 1
    assert state.read() == "refused:compose_too_old_one"
    assert "brievie.com/nl/install" in fakes.complained[-1]
    assert not database_exists(connect, scratch)


def test_a_missing_locale_is_refused_at_once_and_changes_nothing(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    def no_locale(dbname: str) -> psycopg.Connection[TupleRow]:
        raise psycopg.OperationalError(LOCALE_FAILURE)

    slept: list[float] = []
    fakes = PhaseFakes()
    deps = replace(
        make_deps(connect, scratch, fakes, compose_revision=3, layout="one"),
        connect=no_locale,
        database_wait=120.0,
        sleep=slept.append,
    )
    assert prepare.run_phase("check", deps, state) == 1
    assert state.read() == "refused:locale_missing"
    # The server is up; waiting would not make the locale appear.
    assert slept == []
    assert fakes.complained[-1].endswith("Er is niets veranderd.")
    assert "en_US" not in fakes.complained[-1]  # no value from the server's message
    assert not database_exists(connect, scratch)


def test_form_one_reports_settings_per_role_or_database(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    with connect("postgres") as server:
        server.execute(
            sql.SQL("ALTER ROLE {} SET work_mem = '4MB'").format(sql.Identifier(scratch.app))
        )
        row = server.execute("SELECT count(*) FROM pg_db_role_setting").fetchone()
    count = int(row[0]) if row else 0
    fakes = PhaseFakes()
    deps = make_deps(connect, scratch, fakes, compose_revision=3, layout="one")
    assert prepare.run_phase("check", deps, state) == 0
    lines = [line for line in fakes.said if "pg_db_role_setting" in line]
    assert len(lines) == 1
    assert str(count) in lines[0]
    assert "work_mem" not in lines[0]
    assert "4MB" not in lines[0]


def test_the_reports_never_stop_the_check() -> None:
    said: list[str] = []

    def broken(dbname: str) -> psycopg.Connection[TupleRow]:
        raise psycopg.OperationalError("gone")

    prepare.report_server_settings(broken, said.append)
    assert said == []


def test_other_forms_report_nothing_of_the_kind(
    connect: Connect, scratch: Names, state: StateFile
) -> None:
    prepared(connect, scratch)
    with connect("postgres") as server:
        server.execute(
            sql.SQL("ALTER ROLE {} SET work_mem = '4MB'").format(sql.Identifier(scratch.app))
        )
    fakes = PhaseFakes()
    assert prepare.run_phase("check", make_deps(connect, scratch, fakes), state) == 0
    assert not [line for line in fakes.said if "pg_db_role_setting" in line]
