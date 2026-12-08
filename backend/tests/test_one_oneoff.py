"""One-off commands of the brievie image (spec S 7.6, plan T8; one container S 6.1, S 10): a
closed list, each run as root with an environment like the old `admin` service's, then the
owners of the volumes. `import-keys` is the key step itself. A command that needs the
database holds the volume's lock (`database --release`) or runs its own start-step server
around the command (`restore_install`, `manage`), stopped on every way out. Files only under
`tmp_path`; nothing is started."""

import dataclasses
import os
import secrets
import signal
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from apps.installer import database_server, entry, oneoff, placement
from apps.installer.init_secrets import VAULT_NAMES
from tests.test_one_entry import (
    ENVIRON,
    OWNER,
    Recorder,
    _data_places,
    _judge,
    _made_cluster,
    _run_start,
    _start_step,
    make_layout,
    no_chown,
)


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def _signal_handlers() -> Iterator[None]:
    """A one-off installs entry's SIGTERM and SIGINT handlers; give pytest its own back."""
    saved = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    yield
    for number, handler in saved.items():
        signal.signal(number, handler)


MANAGE = [oneoff.PYTHON, oneoff.MANAGE]


# --- the list -----------------------------------------------------------------------------


def test_restore_install_runs_the_management_command_and_settles_every_volume() -> None:
    found = oneoff.resolve(["restore_install", "pre-update-0.5.0", "--replace"])
    assert found.argv == [*MANAGE, "restore_install", "pre-update-0.5.0", "--replace"]
    # The restore makes Caddy's authority chain as root: every tree is walked afterwards,
    # also where a volume's root already looks right.
    assert found.settle == oneoff.SETTLE_ALL
    # Its own start-step server; the one command that may make a cluster next to letters.
    assert found.database == oneoff.DATABASE_SERVER
    assert found.new_cluster is True


def test_manage_runs_any_management_command_then_the_usual_ownership_step() -> None:
    found = oneoff.resolve(["manage", "set_server_admin", "--email", "a@example.invalid"])
    assert found.argv == [*MANAGE, "set_server_admin", "--email", "a@example.invalid"]
    assert found.settle == oneoff.SETTLE
    assert found.database == oneoff.DATABASE_SERVER
    assert found.new_cluster is False


def test_ownership_legacy_is_not_undone_afterwards() -> None:
    found = oneoff.resolve(["ownership", "--legacy"])
    assert found.argv == [oneoff.PYTHON, "-I", "-c", oneoff.OWNERSHIP_CODE, "--legacy"]
    assert found.settle == oneoff.SETTLE_NONE
    # The owners of the volumes need no database (and work on a volume that is refused).
    assert found.database == oneoff.DATABASE_NONE


def test_database_release_holds_the_lock_and_settles_nothing() -> None:
    """One container S 6.3, S 8.3: the claim line goes with the volume's lock held (never
    under a running server's feet); editing a file needs no server."""
    found = oneoff.resolve(["database", "--release"])
    assert found.argv == [oneoff.PYTHON, "-I", "-c", oneoff.RELEASE_CODE]
    assert found.settle == oneoff.SETTLE_NONE
    assert found.database == oneoff.DATABASE_LOCK
    assert found.new_cluster is False


def test_the_release_finds_the_app_although_python_is_isolated() -> None:
    code = oneoff.RELEASE_CODE
    assert code.index(f"sys.path.insert(0, {oneoff.WORKDIR!r})") < code.index("apps.installer")
    assert "release_main" in code
    compile(code, "<release>", "exec")


def test_ownership_finds_the_app_although_python_is_isolated() -> None:
    """`-I` leaves the working directory off the path (found by two-switch, plan T9: `-m
    apps.installer.ownership` failed with ModuleNotFoundError): the code puts /app first."""
    code = oneoff.OWNERSHIP_CODE
    assert code.index(f"sys.path.insert(0, {oneoff.WORKDIR!r})") < code.index("apps.installer")
    assert "ownership import main" in code
    assert "sys.argv[1:]" in code
    compile(code, "<ownership>", "exec")


def test_import_keys_takes_exactly_one_file() -> None:
    found = oneoff.resolve(["import-keys", "/import/env"])
    assert found.import_file == "/import/env"
    assert found.argv == []


@pytest.mark.parametrize(
    "argv",
    [
        ["sh"],
        ["/bin/sh", "-c", "id"],
        ["python", "manage.py", "check"],
        ["manage"],
        ["import-keys"],
        ["import-keys", "/a", "/b"],
        ["ownership", "--other"],
        ["database"],
        ["database", "--claim"],
        ["database", "--release", "--force"],
        ["/init"],
    ],
)
def test_anything_else_is_refused(argv: list[str]) -> None:
    with pytest.raises(oneoff.OneOffError):
        oneoff.resolve(argv)


# --- the environment ------------------------------------------------------------------------


def test_the_environment_is_the_old_admins_with_the_keys_read_from_the_vault() -> None:
    environment = oneoff.environment(
        {
            **ENVIRON,
            "BRIEVIE_HOSTNAME": "nas.local",
            "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY": "planted-s3-secret-0123456789",
            "DATABASE_URL": "postgres://someone@elsewhere/x",
            "DATABASE_PASSWORD": "planted-password-0123456789",
            "BRIEVIE_DB_ROLE": "owner",
        }
    )
    for name, variable in placement.FILE_VARIABLES.items():
        assert environment[variable] == f"/vault/{name}"
    assert environment["DATABASE_URL"] == "postgres://brievie_app@//run/postgresql/brievie"
    assert environment["DATABASE_SUPERUSER_URL"] == "postgres://postgres@//run/postgresql/brievie"
    assert (
        environment["DATABASE_BACKUP_URL"] == "postgres://brievie_backup@//run/postgresql/brievie"
    )
    assert environment["BRIEVIE_STRICT_SECRET_FILES"] == "true"
    # The root file system is read-only: restic's cache and Python's files go to the tmpfs.
    assert environment["HOME"] == "/tmp"  # noqa: S108
    # The user's settings reach it, as they reached `admin` (a remote back-up's secret too).
    assert environment["BRIEVIE_HOSTNAME"] == "nas.local"
    assert environment["BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY"] == "planted-s3-secret-0123456789"
    # What would point it at another database or role is not taken from the container.
    assert "DATABASE_PASSWORD" not in environment
    assert "BRIEVIE_DB_ROLE" not in environment


# --- entry with a command -------------------------------------------------------------------


class OneOffRecorder(Recorder):
    def __init__(
        self,
        *,
        code: int = 0,
        settled: bool = True,
        refusal: str = "",
        key_result: str = entry.KEY_STEP_OK,
    ) -> None:
        super().__init__(refusal=refusal, key_result=key_result)
        self.code = code
        self.settled = settled
        self.ran: list[tuple[list[str], dict[str, str]]] = []

    def steps(self) -> entry.Steps:
        def run_command(argv: list[str], environment: dict[str, str]) -> int:
            self.calls.append("run")
            self.ran.append((argv, environment))
            return self.code

        def ownership() -> bool:
            self.calls.append("ownership")
            return self.settled

        def ownership_all() -> bool:
            self.calls.append("ownership_all")
            return self.settled

        def import_keys(environ: Mapping[str, str], path: str) -> str:
            self.calls.append(f"import_keys:{path}")
            return self.key_result

        def mark_cluster() -> None:
            self.calls.append("mark_cluster")

        return dataclasses.replace(
            super().steps(),
            run_command=run_command,
            ownership=ownership,
            ownership_all=ownership_all,
            import_keys=import_keys,
            mark_cluster=mark_cluster,
        )


# The steps of a one-off with its own start-step server (one container S 10), in order.
WITH_SERVER = [
    "judge_volume",
    "postgres_directory",
    "lock",
    "start_server",
    "run",
    "stop_server",
    "mark_cluster",
]


def test_a_restore_runs_after_the_key_step_and_before_the_owners_never_s6() -> None:
    recorder = OneOffRecorder()
    assert entry.main(["restore_install", "--replace"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == [
        "no_new_privs",
        "revision:3",
        "brievie_data",
        "forget_wiped",
        "key_step",
        *WITH_SERVER,
        "ownership_all",
    ]
    argv, environment = recorder.ran[0]
    assert argv == [*MANAGE, "restore_install", "--replace"]
    assert environment == oneoff.environment(ENVIRON)
    assert not [c for c in recorder.calls if c.startswith("exec:")]
    assert "drop_capabilities" not in recorder.calls


def test_a_failed_command_still_settles_the_owners_and_returns_its_code() -> None:
    recorder = OneOffRecorder(code=1)
    assert entry.main(["restore_install"], ENVIRON, recorder.steps()) == 1
    assert recorder.calls[-4:] == ["run", "stop_server", "mark_cluster", "ownership_all"]


def test_an_ownership_pass_that_stopped_fails_a_good_command() -> None:
    recorder = OneOffRecorder(settled=False)
    assert entry.main(["manage", "check"], ENVIRON, recorder.steps()) == 1
    assert recorder.calls[-4:] == ["run", "stop_server", "mark_cluster", "ownership"]


def test_the_way_back_of_the_ownership_is_not_undone() -> None:
    recorder = OneOffRecorder()
    assert entry.main(["ownership", "--legacy"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == ["no_new_privs", "revision:3", "forget_wiped", "key_step", "run"]


# --- the database of a one-off (one container S 6.1, S 10; plan Task 7) ----------------------


def test_restore_on_empty_pgdata_runs_initdb_not_database_missing(tmp_path: Path) -> None:
    """A new machine, or a lost `pgdata` next to letters: only `restore_install` may make the
    cluster. The marker (it travels in a back-up, and a normal start refuses on it) is not
    counted for the restore; the start-step server makes the cluster and writes the marker."""
    recorder = OneOffRecorder()
    recorder.has_data = True
    assert entry.main(["restore_install", "--replace"], ENVIRON, recorder.steps()) == 0
    # The marker or a letter exists, yet the volume is judged as for a fresh install.
    assert recorder.judged_with == [False]
    assert "say:database_missing" not in recorder.calls
    assert recorder.calls[-len(WITH_SERVER) - 1 :] == [*WITH_SERVER, "ownership_all"]

    # The same on files: the marker next to an empty volume is `database_missing` for a
    # start, nothing for the restore, and the restore's server makes the cluster.
    config, _documents, pgroot = _data_places(tmp_path)
    (config / database_server.MARKER).write_text("18\n")
    assert _judge(tmp_path) == "database_missing"
    restore_judgement = database_server.judge_volume(
        pgroot,
        has_brievie_data=False,
        is_mount=lambda _path: True,
        writable=lambda _path: True,
        uid=os.getuid(),
    )
    assert restore_judgement == ""
    (config / database_server.MARKER).unlink()
    made: list[Path] = []

    def initdb(root: Path) -> None:
        made.append(root)
        _made_cluster(root)

    _run_start(_start_step(tmp_path, initdb))
    assert made == [pgroot]
    assert (pgroot / "18" / "docker" / "PG_VERSION").exists()
    assert (config / database_server.MARKER).exists()


def test_a_restore_writes_the_marker_again_after_it_emptied_the_config(tmp_path: Path) -> None:
    """`restore_files --replace` empties the back-up config (the marker with it); the
    cluster exists, so the one-off writes it again before the owners are set."""
    config, _documents, pgroot = _data_places(tmp_path)
    _made_cluster(pgroot)
    entry.mark_cluster(pgroot=pgroot, config=config, owner=OWNER)
    marker = config / database_server.MARKER
    assert marker.read_text() == "18\n"
    marker.unlink()
    entry.mark_cluster(pgroot=pgroot, config=config, owner=OWNER)
    assert marker.exists()
    # Without a cluster nothing is marked.
    marker.unlink()
    (pgroot / "18" / "docker" / "PG_VERSION").unlink()
    entry.mark_cluster(pgroot=pgroot, config=config, owner=OWNER)
    assert not marker.exists()


@pytest.mark.parametrize("argv", [["manage", "check"], ["database", "--release"]])
def test_only_the_restore_may_make_a_cluster_next_to_letters(argv: list[str]) -> None:
    recorder = OneOffRecorder()
    recorder.has_data = True
    recorder.volume = "database_missing"
    assert entry.main(argv, ENVIRON, recorder.steps()) == 1
    assert recorder.judged_with == [True]
    assert "say:database_missing" in recorder.calls
    for step in ("postgres_directory", "lock", "start_server", "run", "stop_server"):
        assert step not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("ownership")]


def test_database_release_removes_claim(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The way back after a migration (S 8.3): with the lock held and no server, exactly the
    claim line goes; a second call and a volume without a cluster change nothing."""
    recorder = OneOffRecorder()
    assert entry.main(["database", "--release"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == [
        "no_new_privs",
        "revision:3",
        "brievie_data",
        "forget_wiped",
        "key_step",
        "judge_volume",
        "lock",
        "run",
        "stop_server",
    ]
    assert recorder.ran[0][0] == [oneoff.PYTHON, "-I", "-c", oneoff.RELEASE_CODE]

    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    official = "listen_addresses = '*'\n"
    conf = pgdata / "postgresql.conf"
    conf.write_text(official)
    database_server.write_claim(pgdata)
    assert database_server.CLAIM_LINE in conf.read_text()
    capsys.readouterr()
    assert entry.release_main(pgdata) == 0
    assert conf.read_text() == official
    said = capsys.readouterr()
    assert said.out.strip()  # a sentence, not a value
    assert str(tmp_path) not in said.out + said.err
    assert entry.release_main(pgdata) == 0  # nothing left to release
    assert conf.read_text() == official
    assert entry.release_main(tmp_path / "no-cluster") == 0
    assert not (tmp_path / "no-cluster").exists()


def test_a_release_of_a_linked_configuration_is_refused(tmp_path: Path) -> None:
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    (tmp_path / "real.conf").write_text(database_server.CLAIM_LINE + "\n")
    (pgdata / "postgresql.conf").symlink_to(tmp_path / "real.conf")
    assert entry.release_main(pgdata) == 1
    assert (tmp_path / "real.conf").read_text() == database_server.CLAIM_LINE + "\n"


def _raise(number: signal.Signals) -> None:
    signal.raise_signal(number)


@pytest.mark.parametrize(
    ("path", "code"),
    [("normal", 0), ("error", 1), ("exception", 1), ("SIGTERM", 130), ("SIGINT", 130)],
)
def test_oneoff_takes_lock_and_stops_server_on_every_path(path: str, code: int) -> None:
    """The lock and the server of a one-off (one container S 6.1): taken before the
    command, stopped once on every way out: a good or failed command, an error of entry, and
    a SIGTERM (`docker stop`) or SIGINT (Ctrl-C) during the command. A stop ends with a
    non-zero code: an interrupted restore did not happen."""
    recorder = OneOffRecorder(code=0 if path == "normal" else 1)

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        recorder.calls.append("run")
        if path == "exception":
            raise OSError("no such program")
        if path in ("SIGTERM", "SIGINT"):
            _raise(getattr(signal, path))
        return recorder.code

    steps = dataclasses.replace(recorder.steps(), run_command=run_command)
    assert entry.main(["restore_install", "--replace"], ENVIRON, steps) == code
    calls = recorder.calls
    assert calls.index("lock") < calls.index("start_server") < calls.index("run")
    assert calls.count("stop_server") == 1
    assert calls.index("run") < calls.index("stop_server")
    if path in ("normal", "error"):
        assert calls[-3:] == ["stop_server", "mark_cluster", "ownership_all"]
    elif path == "exception":
        # An error of entry: nothing more after the server is down.
        assert calls[-1] == "stop_server"
    else:
        # A stop of the restore: with the server down, every tree gets its owners (a stop
        # between restic's write and the restore's own owner step leaves none to the next
        # start), and the user is told to run the restore again before `up -d`.
        assert calls[-3:] == ["stop_server", "ownership_all", "say:restore_interrupted"]
        assert "mark_cluster" not in calls


@pytest.mark.parametrize("signal_name", ["SIGTERM", "SIGINT"])
def test_a_stopped_one_off_says_it_was_stopped_not_the_start(
    signal_name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    recorder = OneOffRecorder()

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        recorder.calls.append("run")
        _raise(getattr(signal, signal_name))
        return 0

    steps = dataclasses.replace(recorder.steps(), run_command=run_command)
    assert entry.main(["manage", "check"], ENVIRON, steps) == entry.STOPPED
    err = capsys.readouterr().err
    assert "during the start" not in err
    assert "brievie entry: the one-off manage was stopped; no PostgreSQL left running" in err
    # Only the restore is told to run again; a stopped manage command settles nothing.
    assert "say:restore_interrupted" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("ownership")]


def test_a_restore_stopped_before_its_command_changes_no_owner() -> None:
    """A stop before the command ran (here while the server starts) restored nothing: no
    owner pass over data the restore never touched, and no sentence about running it again."""
    recorder = OneOffRecorder()
    base = recorder.steps()

    def start_server() -> None:
        recorder.calls.append("start_server")
        _raise(signal.SIGTERM)

    steps = dataclasses.replace(base, start_server=start_server)
    assert entry.main(["restore_install", "--replace"], ENVIRON, steps) == entry.STOPPED
    assert "run" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("ownership")]
    assert "say:restore_interrupted" not in recorder.calls


def test_the_interrupted_restore_has_a_dutch_sentence_with_its_english() -> None:
    from django.utils import translation

    from apps.installer import init_secrets

    dutch = str(init_secrets.REASONS["restore_interrupted"])
    assert "docker compose up -d" in dutch
    assert "opnieuw" in dutch
    with translation.override("en"):
        english = str(init_secrets.REASONS["restore_interrupted"])
    assert english != dutch
    assert "again" in english


def test_a_one_off_installs_the_stop_handler_of_the_start() -> None:
    installed: list[object] = []
    recorder = OneOffRecorder()
    steps = dataclasses.replace(recorder.steps(), stop_signals=installed.append)
    entry.main(["restore_install"], ENVIRON, steps)
    assert len(installed) == 1


def test_a_held_lock_refuses_the_one_off_and_changes_nothing() -> None:
    recorder = OneOffRecorder()
    recorder.lock_error = database_server.DatabaseInUseError("database_in_use")
    assert entry.main(["restore_install", "--replace"], ENVIRON, recorder.steps()) == 1
    # Brievie runs: the sentence names the line that stops it.
    assert "say:database_in_use_oneoff" in recorder.calls
    for step in ("start_server", "run", "mark_cluster"):
        assert step not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("ownership")]
    # The lock file's descriptor (if any) is closed: the stop step runs once.
    assert recorder.calls.count("stop_server") == 1


def test_a_server_that_does_not_start_runs_no_command() -> None:
    recorder = OneOffRecorder()
    recorder.start_error = database_server.DatabaseStartError("database")
    assert entry.main(["manage", "check"], ENVIRON, recorder.steps()) == 1
    assert "run" not in recorder.calls
    assert recorder.calls.count("stop_server") == 1
    assert not [c for c in recorder.calls if c.startswith("ownership")]


def test_a_server_that_does_not_stop_fails_a_good_command() -> None:
    recorder = OneOffRecorder()
    recorder.stop_error = database_server.DatabaseStartError("database")
    assert entry.main(["restore_install"], ENVIRON, recorder.steps()) == 1
    assert "run" in recorder.calls


def test_import_keys_and_ownership_need_no_database() -> None:
    for argv in (["import-keys", "/import/env"], ["ownership"]):
        recorder = OneOffRecorder()
        entry.main(argv, ENVIRON, recorder.steps())
        for step in ("brievie_data", "judge_volume", "lock", "start_server", "stop_server"):
            assert step not in recorder.calls, (argv, step)


def test_sigterm_during_a_real_one_off_ends_and_reaps_it(tmp_path: Path) -> None:
    """The command is a child entry knows (`PHASE_CHILDREN`): a stop ends and reaps it before
    the server stops, and the one-off ends at once with a non-zero code."""
    recorder = OneOffRecorder()
    seen: list[set[int]] = []
    main_thread = threading.main_thread().ident
    assert main_thread is not None

    def docker_stop() -> None:
        seen.append(set(entry.PHASE_CHILDREN))
        signal.pthread_kill(main_thread, signal.SIGTERM)

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        recorder.calls.append("run")
        timer = threading.Timer(0.5, docker_stop)
        timer.start()
        try:
            return entry.run_command(
                ["/bin/sleep", "30"], {"PATH": "/usr/bin:/bin"}, cwd=str(tmp_path)
            )
        finally:
            timer.cancel()

    steps = dataclasses.replace(recorder.steps(), run_command=run_command)
    started = time.monotonic()
    assert entry.main(["restore_install"], ENVIRON, steps) == 130
    assert time.monotonic() - started < 10
    assert len(seen) == 1
    assert len(seen[0]) == 1
    for child in seen[0]:
        with pytest.raises(ChildProcessError):
            os.waitpid(child, os.WNOHANG)  # reaped
    assert not entry.PHASE_CHILDREN
    assert recorder.calls.count("stop_server") == 1
    assert recorder.calls.index("run") < recorder.calls.index("stop_server")


def test_a_real_one_off_returns_its_childs_code(tmp_path: Path) -> None:
    here = str(tmp_path.resolve())
    argv = ["/bin/sh", "-c", 'test "$(pwd -P)" = "$1" || exit 9; exit 3', "sh", here]
    assert entry.run_command(argv, {"PATH": "/usr/bin:/bin"}, cwd=str(tmp_path)) == 3
    assert not entry.PHASE_CHILDREN


def test_an_unknown_command_runs_nothing() -> None:
    recorder = OneOffRecorder()
    assert entry.main(["sh", "-c", "id"], ENVIRON, recorder.steps()) == 2
    assert recorder.calls == []


def test_a_refused_start_runs_no_command() -> None:
    recorder = OneOffRecorder(key_result="vault_unsafe")
    assert entry.main(["restore_install"], ENVIRON, recorder.steps()) == 1
    assert "run" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("ownership")]


def test_a_wrong_compose_file_runs_no_command_and_makes_no_key() -> None:
    recorder = OneOffRecorder(refusal="compose_too_old")
    assert entry.main(["import-keys", "/import/env"], ENVIRON, recorder.steps()) == 1
    assert recorder.calls == ["no_new_privs", "revision:3", "say:compose_too_old"]


def test_import_keys_is_the_key_step_and_nothing_else() -> None:
    # Never the plain key step first: on an empty vault it would make a master key, and the
    # sheet's key would then be refused as different (Review Focus 1).
    recorder = OneOffRecorder()
    assert entry.main(["import-keys", "/import/env"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == [
        "no_new_privs",
        "revision:3",
        "forget_wiped",
        "import_keys:/import/env",
    ]


def test_a_refused_import_says_so_with_exit_1() -> None:
    recorder = OneOffRecorder(key_result="import_differs")
    assert entry.main(["import-keys", "/import/env"], ENVIRON, recorder.steps()) == 1


# --- the import, for real, under tmp_path ------------------------------------------------------


def write_sheet(path: Path, key: str) -> Path:
    path.write_text(f"BRIEVIE_MASTER_KEY={key}\n")
    path.chmod(0o600)
    return path


def test_the_sheets_key_becomes_the_vaults_on_an_empty_machine(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    key = secrets.token_hex(32)
    sheet = write_sheet(tmp_path / "sheet.env", key)
    result = entry.key_step(
        {}, layout=layout, keys_root=tmp_path / "keys", chown=no_chown, import_path=str(sheet)
    )
    assert result == "ok"
    assert (layout.vault / "master_key").read_text().strip() == key
    assert sorted(p.name for p in layout.vault.iterdir()) == sorted(VAULT_NAMES)
    # A start afterwards keeps the imported key.
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "k2", chown=no_chown) == "ok"
    assert (layout.vault / "master_key").read_text().strip() == key


def test_another_key_than_the_vaults_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "k", chown=no_chown) == "ok"
    before = {n: (layout.vault / n).read_bytes() for n in VAULT_NAMES}
    sheet = write_sheet(tmp_path / "sheet.env", secrets.token_hex(32))
    result = entry.key_step(
        {}, layout=layout, keys_root=tmp_path / "k2", chown=no_chown, import_path=str(sheet)
    )
    assert result == "import_differs"
    assert {n: (layout.vault / n).read_bytes() for n in VAULT_NAMES} == before


@pytest.mark.parametrize(
    ("content", "code"),
    [("BRIEVIE_MASTER_KEY=short\n", "import_invalid"), (None, "import_unreadable")],
)
def test_a_bad_sheet_is_refused_and_makes_no_key(
    tmp_path: Path, content: str | None, code: str
) -> None:
    layout = make_layout(tmp_path)
    sheet = tmp_path / "sheet.env"
    if content is None:
        os.symlink(tmp_path / "nowhere", sheet)
    else:
        sheet.write_text(content)
    result = entry.key_step(
        {}, layout=layout, keys_root=tmp_path / "k", chown=no_chown, import_path=str(sheet)
    )
    assert result == code
    assert list(layout.vault.iterdir()) == []


def test_a_one_off_runs_in_the_images_layout_whatever_the_container_says() -> None:
    """Review of PR #74, runtime L5: a restore reads `BRIEVIE_LAYOUT` for the owners and
    modes it gives; the image's value wins over a pasted line."""
    environment = oneoff.environment({"BRIEVIE_LAYOUT": "services", "BRIEVIE_IN_CONTAINER": ""})
    assert environment["BRIEVIE_LAYOUT"] == "one"
    assert environment["BRIEVIE_IN_CONTAINER"] == "1"
