"""entry: the start of the brievie image, in its order (S 3.7; one container S 6.1 to 6.4).
Files only under `tmp_path`.

The key step really forks and runs `init_secrets` and `placement` on directories under
`tmp_path` (with the test's own uid as every owner); everything that would start or replace
a process (PostgreSQL's start-step server included) is a recording fake.
"""

import ctypes
import dataclasses
import inspect
import io
import os
import signal
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

import pytest

from apps.common import ids, nosocket
from apps.installer import database_server, entry, legacy_keys, placement
from apps.installer.init_secrets import VAULT_NAMES, Layout
from apps.installer.state import READY, StateFile

OWNER = (os.getuid(), os.getgid())
ROOT = Path(__file__).resolve().parents[2]
LISTS = ROOT / "deploy" / "brievie" / "env"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def _signal_handlers() -> Iterator[None]:
    """`main` installs its own SIGTERM and SIGINT handlers (S 6.1); give pytest its own back."""
    saved = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    yield
    for number, handler in saved.items():
        signal.signal(number, handler)


def make_layout(root: Path) -> Layout:
    for name in ("vault", "backup-config", "documents", "postgres"):
        (root / name).mkdir()
    return Layout(
        vault=root / "vault",
        out={"postgres": root / "postgres"},
        backup_config=root / "backup-config",
        documents=root / "documents",
        pgdata=None,
        owners={"vault": OWNER, "backup_config": OWNER, "postgres": OWNER},
    )


def files_under(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if not p.is_dir()}


class Recorder:
    """The steps of `main` that start or replace something, recorded."""

    def __init__(
        self,
        *,
        refusal: str = "",
        key_result: str = entry.KEY_STEP_OK,
        check: str = "outcome:fresh",
        backup: bool = True,
        ownership: bool = True,
        has_data: bool = False,
        volume: str = "",
        lock_error: Exception | None = None,
        start_error: Exception | None = None,
        stop_error: Exception | None = None,
        claim_error: Exception | None = None,
        in_backup: Callable[[], None] | None = None,
        in_stop: Callable[[], None] | None = None,
        watch_new: bool = False,
    ) -> None:
        # Record the two steps of 0.9.3 too (off: the older lists stay as they were).
        self.watch_new = watch_new
        self.has_data = has_data
        self.volume = volume
        self.lock_error = lock_error
        self.start_error = start_error
        self.stop_error = stop_error
        self.claim_error = claim_error
        self.in_backup = in_backup
        self.in_stop = in_stop
        self.judged_with: list[bool] = []
        self.check_result = check
        self.ownership_result = ownership
        self.backup_result = backup
        self.calls: list[str] = []
        self.refusal = refusal
        self.key_result = key_result
        self.states: list[str] = []
        self.exec_environment: dict[str, str] = {}
        self.exec_argv: list[str] = []

    def steps(self) -> entry.Steps:
        def revision_refusal(revision: int, accepted: frozenset[int]) -> str:
            self.calls.append(f"revision:{revision}")
            return self.refusal

        def key_step(environ: Mapping[str, str]) -> str:
            self.calls.append("key_step")
            return self.key_result

        def write_environments(environ: Mapping[str, str]) -> int:
            self.calls.append("write_environments")
            return 0

        def socket_directories() -> None:
            self.calls.append("socket_directories")

        def addresses_flag() -> None:
            self.calls.append("addresses_flag")

        def settings_copy(environ: Mapping[str, str]) -> None:
            self.calls.append("settings_copy")

        def write_state(text: str) -> None:
            self.calls.append("write_state")
            self.states.append(text)

        def say(code: str, environ: Mapping[str, str]) -> None:
            self.calls.append(f"say:{code}")

        def check(environ: Mapping[str, str]) -> str:
            self.calls.append("check")
            return self.check_result

        def backup(environ: Mapping[str, str], outcome: str) -> bool:
            self.calls.append(f"backup:{outcome}")
            if self.in_backup is not None:
                self.in_backup()
            return self.backup_result

        def thaw(environ: Mapping[str, str]) -> None:
            self.calls.append("thaw")

        def brievie_data() -> bool:
            self.calls.append("brievie_data")
            return self.has_data

        def judge_volume(has_data: bool) -> str:
            self.calls.append("judge_volume")
            self.judged_with.append(has_data)
            return self.volume

        def postgres_directory() -> None:
            self.calls.append("postgres_directory")

        def lock() -> None:
            self.calls.append("lock")
            if self.lock_error is not None:
                raise self.lock_error

        def start_server() -> None:
            self.calls.append("start_server")
            if self.start_error is not None:
                raise self.start_error

        def stop_server() -> None:
            self.calls.append("stop_server")
            if self.in_stop is not None:
                self.in_stop()
            if self.stop_error is not None:
                raise self.stop_error

        def claim() -> None:
            self.calls.append("claim")
            if self.claim_error is not None:
                raise self.claim_error

        def mark_cluster() -> None:
            self.calls.append("mark_cluster")

        def ownership() -> bool:
            self.calls.append("ownership")
            return self.ownership_result

        def legacy(outcome: str) -> None:
            self.calls.append(f"legacy:{outcome}")

        def forget() -> None:
            self.calls.append("forget_wiped")

        def no_new_privs() -> None:
            self.calls.append("no_new_privs")

        def idle() -> None:
            self.calls.append("idle")

        def drop(keep: frozenset[int]) -> None:
            assert keep == entry.SUPERVISOR_CAPABILITIES
            self.calls.append("drop_capabilities")

        def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
            self.calls.append(f"exec:{path}")
            self.exec_argv = argv
            self.exec_environment = environment

        return entry.Steps(
            revision_refusal=revision_refusal,
            key_step=key_step,
            write_environments=write_environments,
            socket_directories=socket_directories,
            addresses_flag=addresses_flag,
            settings_copy=settings_copy,
            write_state=write_state,
            say=say,
            check=check,
            backup=backup,
            # The ownership pass would look at the fixed volumes (test_two_ownership.py), the
            # old key copies at /legacy-keys and /vault (test_two_legacy_keys.py).
            ownership=ownership,
            # /backup's own owner and the start's block (test_installer_backup_folder.py,
            # test_installer_banner.py); their place: the tests below.
            backup_owner=lambda: self.calls.append("backup_owner") if self.watch_new else None,
            banner=lambda _: self.calls.append("banner") if self.watch_new else None,
            wipe_legacy_keys=legacy,
            forget_wiped=forget,
            no_new_privs=no_new_privs,
            idle=idle,
            drop_capabilities=drop,
            execve=execve,
            execvpe=execve,
            thaw=thaw,
            brievie_data=brievie_data,
            judge_volume=judge_volume,
            postgres_directory=postgres_directory,
            lock=lock,
            start_server=start_server,
            stop_server=stop_server,
            claim=claim,
            mark_cluster=mark_cluster,
        )


ENVIRON = {
    "BRIEVIE_COMPOSE_REVISION": "3",
    "PATH": "/opt/venv/bin:/usr/bin:/bin",
    "S6_READ_ONLY_ROOT": "1",
    "BRIEVIE_SETUP_TOKEN": "planted-setup-token-0123456789",
    "BRIEVIE_BACKUP_REST_PASSWORD": "planted-rest-password-0123456789",
}


# --- the order -------------------------------------------------------------------------


def test_a_good_start_checks_makes_keys_writes_and_becomes_the_supervisor() -> None:
    recorder = Recorder()
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.calls == [
        "no_new_privs",
        "revision:3",
        "brievie_data",
        "forget_wiped",
        "key_step",
        "judge_volume",
        "postgres_directory",
        "lock",
        "start_server",
        "check",
        "ownership",
        "claim",
        "legacy:fresh",
        "stop_server",
        "settings_copy",
        "write_environments",
        "socket_directories",
        "addresses_flag",
        "write_state",
        "drop_capabilities",
        f"exec:{entry.SUPERVISOR}",
    ]
    # The check's outcome: `init-migrate` (s6) runs on it and writes `ready` (T7).
    assert recorder.states == ["outcome:fresh"]


def test_the_start_block_comes_after_the_state_of_a_start_that_goes_on() -> None:
    recorder = Recorder(watch_new=True)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.calls.index("banner") == recorder.calls.index("write_state") + 1
    # Every start that passed the check, also one that backs up nothing (a later back-up).
    assert recorder.calls.index("backup_owner") == recorder.calls.index("check") + 1


def test_a_refused_start_prints_no_start_block() -> None:
    recorder = Recorder(check="refused:hostname", watch_new=True)
    entry.main([], ENVIRON, recorder.steps())
    assert "banner" not in recorder.calls


def test_the_back_up_folders_owner_comes_just_before_the_back_up() -> None:
    recorder = Recorder(check="outcome:update", watch_new=True)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.calls.index("backup_owner") + 1 == recorder.calls.index("backup:update")


def test_a_start_block_that_fails_does_not_stop_the_start(
    capsys: pytest.CaptureFixture[str],
) -> None:
    recorder = Recorder()
    steps = recorder.steps()

    def broken(environ: Mapping[str, str]) -> None:
        raise RuntimeError

    steps = dataclasses.replace(steps, banner=broken)
    entry.main([], ENVIRON, steps)
    assert recorder.calls[-1] == f"exec:{entry.SUPERVISOR}"
    assert "no start block (RuntimeError)" in capsys.readouterr().err


def test_the_supervisor_sees_nothing_of_the_users_file() -> None:
    recorder = Recorder()
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.exec_argv == [entry.SUPERVISOR]
    assert recorder.exec_environment == {
        "PATH": ENVIRON["PATH"],
        "S6_READ_ONLY_ROOT": "1",
    }


def test_a_revision_of_1_stops_before_the_key_step() -> None:
    recorder = Recorder(refusal="compose_too_old")
    entry.main([], {**ENVIRON, "BRIEVIE_COMPOSE_REVISION": "1"}, recorder.steps())
    assert "key_step" not in recorder.calls
    assert "write_environments" not in recorder.calls
    assert recorder.calls[:3] == ["no_new_privs", "revision:1", "say:compose_too_old"]
    assert recorder.states == ["refused:compose_too_old"]
    # It still becomes the supervisor, with nothing enabled (S 6.3: no restart loop).
    assert recorder.calls[-2:] == ["drop_capabilities", f"exec:{entry.SUPERVISOR}"]


def test_a_setting_that_cannot_work_stops_before_the_key_step(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # 0.9.5 test report: BRIEVIE_BACKUP_HOUR "25" took 107 s and thousands of lines.
    recorder = Recorder()
    entry.main([], {**ENVIRON, "BRIEVIE_BACKUP_HOUR": "25"}, recorder.steps())
    assert "key_step" not in recorder.calls
    assert "write_environments" not in recorder.calls
    assert recorder.states == ["refused:setting"]
    assert recorder.calls[-2:] == ["drop_capabilities", f"exec:{entry.SUPERVISOR}"]
    lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert [line for line in lines if "BRIEVIE_BACKUP_HOUR" in line] == [
        "BRIEVIE_BACKUP_HOUR heeft een waarde die niet kan: gebruik een heel getal van 0 tot en "
        "met 23, of haal de regel weg. Er is niets veranderd."
    ]
    assert "Traceback" not in "\n".join(lines)


def test_a_revision_of_1_never_calls_init_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.installer import init_secrets

    def spy(*args: object, **kwargs: object) -> None:
        raise AssertionError("init_secrets.run was called")

    monkeypatch.setattr(init_secrets, "run", spy)
    recorder = Recorder()
    steps = dataclasses.replace(
        recorder.steps(), revision_refusal=entry.revision_refusal, key_step=entry.key_step
    )
    entry.main([], {**ENVIRON, "BRIEVIE_COMPOSE_REVISION": "1"}, steps)
    assert recorder.states == ["refused:compose_too_old"]


@pytest.mark.parametrize(
    ("value", "number"), [("2", 2), (" 2 ", 2), ("", 0), ("abc", 0), ("-2", 0), ("²", 0)]
)
def test_the_revision_is_a_plain_number_or_zero(value: str, number: int) -> None:
    assert entry.compose_revision({"BRIEVIE_COMPOSE_REVISION": value}) == number
    assert entry.compose_revision({}) == 0


@pytest.mark.parametrize(
    ("revision", "code"),
    [
        (3, ""),
        (2, "compose_too_old"),
        (1, "compose_too_old"),
        (0, "compose_too_old"),
        (4, "compose_too_new"),
    ],
)
def test_the_image_accepts_revision_3_only(revision: int, code: str) -> None:
    assert entry.revision_refusal(revision, entry.accepted_revisions()) == code


def test_a_refused_key_step_writes_the_code_and_no_environment() -> None:
    recorder = Recorder(key_result="data_without_keys")
    entry.main([], ENVIRON, recorder.steps())
    assert "write_environments" not in recorder.calls
    assert recorder.states == ["refused:data_without_keys"]
    assert recorder.calls[-1] == f"exec:{entry.SUPERVISOR}"


def test_a_failed_key_step_is_a_failure_not_a_refusal() -> None:
    recorder = Recorder(key_result="failed")
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:keys"]


def test_a_one_off_command_never_becomes_the_supervisor() -> None:
    # The one-off list itself is tested in test_one_oneoff.py.
    recorder = Recorder()
    steps = dataclasses.replace(
        recorder.steps(), run_command=lambda argv, environment: 0, ownership=lambda: True
    )
    assert entry.main(["manage", "check"], ENVIRON, steps) == 0
    assert not [c for c in recorder.calls if c.startswith("exec:")]
    assert "drop_capabilities" not in recorder.calls


def test_a_one_off_command_does_not_run_on_a_refusal() -> None:
    recorder = Recorder(key_result="vault_unsafe")
    ran: list[list[str]] = []

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        ran.append(argv)
        return 0

    steps = dataclasses.replace(recorder.steps(), run_command=run_command)
    assert entry.main(["manage", "check"], ENVIRON, steps) == 1
    assert ran == []


@pytest.mark.parametrize("argv", [[], ["manage", "check"]])
def test_no_new_privs_is_the_first_thing_entry_does(argv: list[str]) -> None:
    """Before the check (as `init`) and the back-up (as the keeper) run, also where the
    compose file has no `no-new-privileges` line (review of PR #74, runtime L4); only the
    pure reading of a one-off's words comes before it."""
    recorder = Recorder()
    steps = dataclasses.replace(
        recorder.steps(), run_command=lambda argv, environment: 0, ownership=lambda: True
    )
    entry.main(argv, ENVIRON, steps)
    assert recorder.calls[0] == "no_new_privs"


def test_a_refused_no_new_privs_starts_nothing() -> None:
    recorder = Recorder()

    def refuse() -> None:
        raise OSError("prctl refused")

    steps = dataclasses.replace(recorder.steps(), no_new_privs=refuse)
    assert entry.main([], ENVIRON, steps) == 1
    assert "key_step" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("exec:")]
    assert recorder.calls[-1] == "idle"


@pytest.mark.skipif(sys.platform != "linux", reason="prctl exists on Linux only")
def test_set_no_new_privs_sets_the_flag_in_a_child() -> None:
    backend = str(Path(__file__).resolve().parents[1])
    code = (
        f"import sys; sys.path.insert(0, {backend!r}); from apps.installer import entry;"
        " entry.set_no_new_privs();"
        " print([l for l in open('/proc/self/status') if l.startswith('NoNewPrivs')][0])"
    )
    done = subprocess.run(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True
    )
    assert done.stdout.split() == ["NoNewPrivs:", "1"]


def test_a_capability_that_cannot_be_dropped_stops_the_start() -> None:
    recorder = Recorder()
    steps = recorder.steps()

    def refuse(keep: frozenset[int]) -> None:
        raise OSError("capset refused")

    steps = dataclasses.replace(steps, drop_capabilities=refuse)
    assert entry.main([], ENVIRON, steps) == 1
    assert not [c for c in recorder.calls if c.startswith("exec:")]
    # It idles instead of exiting: an exit would restart the container, and each round would
    # make another emergency back-up (review of PR #74, lifecycle L3).
    assert recorder.calls[-1] == "idle"
    assert recorder.states[-1] == "failed:capabilities"


class _FakeLibc:
    """`prctl` and `capset` that succeed; `PR_GET_NO_NEW_PRIVS` answers `no_new_privs`."""

    def __init__(self, no_new_privs: int = 1) -> None:
        self.no_new_privs = no_new_privs
        self.options: list[int] = []

    def prctl(self, option: ctypes.c_int, *_args: object) -> int:
        value = option.value
        self.options.append(value)
        return self.no_new_privs if value == entry._PR_GET_NO_NEW_PRIVS else 0

    def capset(self, *_args: object) -> int:
        return 0


def linux_4_4_status(keep: frozenset[int]) -> dict[str, str]:
    """/proc/self/status of a kernel before 4.10 (the Synology DSM 7 kernel, 4.4): every
    capability line, but no `NoNewPrivs` line."""
    held = f"{entry.mask(keep):016x}"
    zero = "0" * 16
    return {"CapInh": zero, "CapPrm": held, "CapEff": held, "CapBnd": held, "CapAmb": zero}


def test_capabilities_drop_on_a_kernel_without_the_no_new_privs_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Linux before 4.10 (a Synology) has no `NoNewPrivs` line: the kernel is asked through
    `PR_GET_NO_NEW_PRIVS`, never a KeyError that stops the start (0.8.0 on a DS)."""
    keep = entry.SUPERVISOR_CAPABILITIES
    libc = _FakeLibc()
    monkeypatch.setattr(entry, "_libc", lambda: libc)
    monkeypatch.setattr(entry, "_status", lambda: linux_4_4_status(keep))
    entry.drop_capabilities(keep)
    assert entry._PR_GET_NO_NEW_PRIVS in libc.options


def test_no_new_privs_that_the_kernel_denies_is_still_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keep = entry.SUPERVISOR_CAPABILITIES
    monkeypatch.setattr(entry, "_libc", lambda: _FakeLibc(no_new_privs=0))
    monkeypatch.setattr(entry, "_status", lambda: linux_4_4_status(keep))
    with pytest.raises(OSError, match="no_new_privs"):
        entry.drop_capabilities(keep)


def test_a_missing_capability_line_is_refused_not_a_key_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    keep = entry.SUPERVISOR_CAPABILITIES
    status = linux_4_4_status(keep)
    del status["CapAmb"]
    monkeypatch.setattr(entry, "_libc", lambda: _FakeLibc())
    monkeypatch.setattr(entry, "_status", lambda: dict(status))
    with pytest.raises(OSError, match="CapAmb"):
        entry.drop_capabilities(keep)


def test_an_unexpected_error_names_its_place_never_its_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`stopped by KeyError` alone cannot be reported: the line names the function and the
    line where it was raised, never the error's text (a KeyError's text is its key)."""
    recorder = Recorder()

    def lookup(keep: frozenset[int]) -> None:
        raise KeyError("hidden-value")

    steps = dataclasses.replace(recorder.steps(), drop_capabilities=lookup)
    assert entry.main([], ENVIRON, steps) == 1
    err = capsys.readouterr().err
    assert "brievie entry: stopped by KeyError in lookup (test_one_entry.py:" in err
    assert "hidden-value" not in err
    assert recorder.states[-1] == "failed:entry"


def test_the_place_of_an_error_is_the_innermost_frame_of_brievie() -> None:
    """A KeyError raised inside the standard library (`os.environ[...]`) names Brievie's own
    function that asked, not the library's."""

    def ask() -> None:
        _ = os.environ["BRIEVIE_NAME_THAT_IS_NEVER_SET_IN_A_TEST"]

    with pytest.raises(KeyError) as caught:
        ask()
    assert entry.error_place(caught.value).startswith("ask (test_one_entry.py:")


def test_an_unexpected_error_of_the_start_idles_and_says_so() -> None:
    recorder = Recorder()

    def broken(environ: Mapping[str, str]) -> str:
        raise OSError("the state file could not be prepared")

    steps = dataclasses.replace(recorder.steps(), check=broken)
    assert entry.main([], ENVIRON, steps) == 1
    assert recorder.states == ["failed:entry"]
    assert recorder.calls[-1] == "idle"
    assert "drop_capabilities" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("exec:")]


def test_an_unexpected_error_of_a_one_off_ends_it_with_its_code() -> None:
    recorder = Recorder()

    def broken(argv: list[str], environment: dict[str, str]) -> int:
        raise OSError("no such program")

    steps = dataclasses.replace(recorder.steps(), run_command=broken, ownership=lambda: True)
    assert entry.main(["manage", "check"], ENVIRON, steps) == 1
    assert "idle" not in recorder.calls


# --- the key step, for real, under tmp_path -------------------------------------------


def no_chown(descriptor: int, uid: int, gid: int) -> None:
    """The tests are not root; ownership is asserted in test_two_placement and two-proof."""


def test_entry_makes_no_key_next_to_data(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    (layout.documents / "ab").mkdir()
    (layout.documents / "ab" / "page-1.sealed").write_bytes(b"sealed")
    keys = tmp_path / "keys"
    state = tmp_path / "run" / "state"
    before = files_under(tmp_path)

    def key_step(environ: Mapping[str, str]) -> str:
        return entry.key_step(environ, layout=layout, keys_root=keys, chown=no_chown)

    def write_state(text: str) -> None:
        entry.write_state(text, state)

    recorder = Recorder()
    steps = dataclasses.replace(recorder.steps(), key_step=key_step, write_state=write_state)
    entry.main([], ENVIRON, steps)

    assert state.read_text() == "refused:data_without_keys\n"
    assert files_under(tmp_path) - {"run/state"} == before
    assert list(layout.vault.iterdir()) == []
    assert not keys.exists()
    assert "write_environments" not in recorder.calls


def test_an_installation_id_alone_is_data_without_keys(tmp_path: Path) -> None:
    # A layout that sees no pgdata: the installation id the first start wrote into the
    # back-up's settings is what says "there is a database" (with the documents).
    layout = make_layout(tmp_path)
    (layout.backup_config / "installation-id").write_text("ab" * 16 + "\n")
    keys = tmp_path / "keys"
    before = files_under(tmp_path)
    result = entry.key_step({}, layout=layout, keys_root=keys, chown=no_chown)
    assert result == "data_without_keys"
    assert files_under(tmp_path) == before
    assert not keys.exists()


def with_pgdata(layout: Layout, root: Path) -> Layout:
    (root / "pgdata").mkdir()
    return dataclasses.replace(layout, pgdata=root / "pgdata", pgdata_must_be_mounted=True)


def test_the_one_container_layout_looks_at_the_pgdata_mount() -> None:
    from apps.installer import init_secrets

    one = init_secrets.CONTAINER_LAYOUT_ONE
    assert one.pgdata == Path("/var/lib/postgresql")
    assert one.pgdata_must_be_mounted


def test_a_database_without_keys_or_settings_refuses_and_makes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Existing PostgreSQL data, but the vault and the back-up's settings are gone (a lost
    # `secrets` volume): never a new master key over that database.
    from apps.installer import init_secrets

    monkeypatch.setattr(init_secrets, "_is_mount", lambda path: True)
    layout = with_pgdata(make_layout(tmp_path), tmp_path)
    (tmp_path / "pgdata" / "18" / "docker").mkdir(parents=True)
    (tmp_path / "pgdata" / "18" / "docker" / "PG_VERSION").write_text("18\n")
    keys = tmp_path / "keys"
    before = files_under(tmp_path)
    result = entry.key_step({}, layout=layout, keys_root=keys, chown=no_chown)
    assert result == "data_without_keys"
    assert files_under(tmp_path) == before
    assert not keys.exists()


def test_an_empty_database_mount_is_a_fresh_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.installer import init_secrets

    monkeypatch.setattr(init_secrets, "_is_mount", lambda path: True)
    layout = with_pgdata(make_layout(tmp_path), tmp_path)
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "keys", chown=no_chown) == "ok"


def test_without_the_pgdata_mount_nothing_is_made(tmp_path: Path) -> None:
    layout = with_pgdata(make_layout(tmp_path), tmp_path)  # a plain folder, not a mount
    keys = tmp_path / "keys"
    before = files_under(tmp_path)
    result = entry.key_step({}, layout=layout, keys_root=keys, chown=no_chown)
    assert result == "pgdata_not_mounted"
    assert files_under(tmp_path) == before
    assert not keys.exists()


def test_the_pgdata_sentence_is_dutch_and_names_the_line() -> None:
    from apps.installer import init_secrets

    # Form one mounts the volume read-write: its advice never names a `:ro` line (that is
    # `pgdata_read_only`); the two-container sentence stays until form two goes (Task 11).
    assert init_secrets.CONTAINER_LAYOUT_ONE.sentences["pgdata_not_mounted"] == (
        "pgdata_not_mounted_one"
    )
    sentence = init_secrets.InitSecretsError(
        "pgdata_not_mounted", init_secrets.CONTAINER_LAYOUT_ONE.sentences["pgdata_not_mounted"]
    ).sentence()
    assert "'pgdata:/var/lib/postgresql'" in sentence
    assert ":ro" not in sentence
    assert "Er is niets veranderd." in sentence
    assert ":ro" in str(init_secrets.REASONS["pgdata_not_mounted"])


def test_the_start_says_the_form_one_sentence_for_a_missing_mount(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    layout = dataclasses.replace(
        with_pgdata(make_layout(tmp_path), tmp_path),
        sentences={"pgdata_not_mounted": "pgdata_not_mounted_one"},
    )
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "k", chown=no_chown) == (
        "pgdata_not_mounted"
    )
    entry.say("pgdata_not_mounted", {})  # the judge's refusal of the same fact
    said = capfd.readouterr().err  # the key step's child writes to the descriptor
    assert said.count("'pgdata:/var/lib/postgresql'") == 2
    assert ":ro" not in said


def test_the_key_step_makes_the_vault_and_places_each_processs_keys(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    keys = tmp_path / "keys"
    assert entry.key_step({}, layout=layout, keys_root=keys, chown=no_chown) == "ok"

    assert sorted(p.name for p in layout.vault.iterdir()) == sorted(VAULT_NAMES)
    for name in VAULT_NAMES:
        assert stat.S_IMODE((layout.vault / name).stat().st_mode) == 0o400
    assert stat.S_IMODE(layout.vault.stat().st_mode) == 0o700
    assert [p.name for p in (tmp_path / "postgres").iterdir()] == ["postgres_password"]
    for process, names in placement.PROCESS_FILES.items():
        assert sorted(p.name for p in (keys / process).iterdir()) == sorted(names)

    # A second start makes no new key and places the same files.
    vault = {n: (layout.vault / n).read_bytes() for n in VAULT_NAMES}
    assert entry.key_step({}, layout=layout, keys_root=keys, chown=no_chown) == "ok"
    assert {n: (layout.vault / n).read_bytes() for n in VAULT_NAMES} == vault


def test_the_key_step_refuses_a_vault_file_others_may_read(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    keys = tmp_path / "keys"
    assert entry.key_step({}, layout=layout, keys_root=keys, chown=no_chown) == "ok"
    (layout.vault / "master_key").chmod(0o440)
    keys_after = tmp_path / "keys-again"
    result = entry.key_step({}, layout=layout, keys_root=keys_after, chown=no_chown)
    assert result == "vault_unsafe"
    assert not keys_after.exists()


def test_the_key_step_denies_sockets_before_anything_else(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)

    def deny(scope: str) -> None:
        assert scope == "all"
        raise OSError("filter refused")

    result = entry.key_step({}, layout=layout, keys_root=tmp_path / "k", chown=no_chown, deny=deny)
    assert result == "failed"
    assert list(layout.vault.iterdir()) == []


def test_a_missing_vault_directory_is_a_refusal_with_its_code(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    layout.vault.rmdir()
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "k", chown=no_chown) == (
        "directory_missing"
    )


# --- the environment per process -------------------------------------------------------


def test_each_process_gets_its_list_and_its_fixed_values_only() -> None:
    environ = {
        **ENVIRON,
        "BRIEVIE_HOSTNAME": "brievie.test",
        "DEBUG": "true",
        "LANG": "C.UTF-8",
        "PYTHONUNBUFFERED": "1",
        "BRIEVIE_LAYOUT": "one",
        "BRIEVIE_STRICT_SECRET_FILES": "false",
        "SECRET_KEY": "a-plain-key-that-must-reach-nobody-0123456789",
        "SECRET_KEY_FILE": "/somewhere/else",
    }
    api = entry.environment_for("api", environ, lists=LISTS)
    assert api["BRIEVIE_SETUP_TOKEN"] == ENVIRON["BRIEVIE_SETUP_TOKEN"]
    assert api["BRIEVIE_HOSTNAME"] == "brievie.test"
    # Audit security 7: a server never runs with DEBUG, so the container's value never gets in.
    assert "DEBUG" not in api
    # The fixed values win over the container's.
    assert api["BRIEVIE_STRICT_SECRET_FILES"] == "true"
    assert api["SECRET_KEY_FILE"] == "/run/brievie/keys/api/secret_key"
    assert api["BRIEVIE_MASTER_KEY_FILE"] == "/run/brievie/keys/api/master_key"
    assert "SECRET_KEY" not in api
    assert "BRIEVIE_BACKUP_REST_PASSWORD" not in api
    assert "S6_READ_ONLY_ROOT" not in api
    assert set(api) <= entry.allowed_names("api", lists=LISTS)

    keeper = entry.environment_for("keeper", environ, lists=LISTS)
    assert keeper["BRIEVIE_BACKUP_REST_PASSWORD"] == ENVIRON["BRIEVIE_BACKUP_REST_PASSWORD"]
    assert "BRIEVIE_SETUP_TOKEN" not in keeper
    assert "BRIEVIE_MASTER_KEY_FILE" not in keeper

    parser = entry.environment_for("parser", environ, lists=LISTS)
    assert parser == {"PATH": ENVIRON["PATH"], "LANG": "C.UTF-8"}

    for process in placement.PROCESS_FILES:
        environment = entry.environment_for(process, environ, lists=LISTS)
        assert "SECRET_KEY" not in environment, process
        if process != "api":
            assert "BRIEVIE_SETUP_TOKEN" not in environment, process
        if process != "keeper":
            assert "BRIEVIE_BACKUP_REST_PASSWORD" not in environment, process


@pytest.mark.parametrize(
    "container",
    [{}, {"BRIEVIE_LAYOUT": "services", "BRIEVIE_IN_CONTAINER": "0"}, {"BRIEVIE_LAYOUT": ""}],
)
def test_the_layout_of_every_process_comes_from_the_image(container: dict[str, str]) -> None:
    """A pasted `BRIEVIE_LAYOUT: services` would make the api, the worker and intake parse a
    stranger's file in a child of their own again, with their keys and the network (review
    of PR #74, runtime L5): the start writes the image's values, whatever the container
    says. The parser gets neither (it reads no setting)."""
    environ = {**ENVIRON, **container}
    for process in placement.PROCESS_FILES:
        environment = entry.environment_for(process, environ, lists=LISTS)
        if process == "parser":
            assert "BRIEVIE_LAYOUT" not in environment
            continue
        assert environment["BRIEVIE_LAYOUT"] == "one", process
        assert environment["BRIEVIE_IN_CONTAINER"] == "1", process
        assert set(environment) <= entry.allowed_names(process, lists=LISTS), process


def test_an_environment_survives_the_file_exactly() -> None:
    environment = {"A": "with = and spaces", "B": "", "C": "line\nbreak", "D": "ü"}
    data = entry.encode_environment(environment)
    assert entry.decode_environment(data, frozenset(environment)) == environment
    assert entry.decode_environment(b"", frozenset()) == {}


def test_a_name_outside_the_list_is_refused_when_read() -> None:
    data = entry.encode_environment({"A": "1", "SECRET_KEY": "x"})
    with pytest.raises(entry.EnvironmentListError):
        entry.decode_environment(data, frozenset({"A"}))


def test_the_environment_files_are_roots_alone(tmp_path: Path) -> None:
    root = tmp_path / "run" / "env"
    assert entry.write_environments(ENVIRON, root=root, lists=LISTS) == len(placement.PROCESS_FILES)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert sorted(p.name for p in root.iterdir()) == sorted(placement.PROCESS_FILES)
    for process in placement.PROCESS_FILES:
        assert stat.S_IMODE((root / process).stat().st_mode) == 0o400
        assert entry.read_environment(process, root=root, lists=LISTS) == (
            entry.environment_for(process, ENVIRON, lists=LISTS)
        )


def test_an_environment_file_others_may_read_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "env"
    entry.write_environments(ENVIRON, root=root, lists=LISTS)
    (root / "api").chmod(0o440)
    with pytest.raises(entry.EnvironmentListError):
        entry.read_environment("api", root=root, lists=LISTS)


def test_an_environment_file_that_is_a_link_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "env"
    entry.write_environments(ENVIRON, root=root, lists=LISTS)
    root.chmod(0o700)
    (root / "worker").unlink()
    os.symlink(root / "api", root / "worker")
    with pytest.raises(entry.EnvironmentListError):
        entry.read_environment("worker", root=root, lists=LISTS)


# --- becoming a process ----------------------------------------------------------------


def test_become_execs_s6_applyuidgid_with_the_processs_ids_and_environment(
    tmp_path: Path,
) -> None:
    root = tmp_path / "env"
    state = tmp_path / "state"
    entry.write_environments(ENVIRON, root=root, lists=LISTS)
    entry.write_state(READY, state)
    seen: list[tuple[str, list[str], dict[str, str]]] = []

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        seen.append((path, argv, environment))

    entry.become("api", ["/app/x", "y"], state=state, root=root, lists=LISTS, execve=execve)
    row = ids.PROCESSES["api"]
    path, argv, environment = seen[0]
    assert path == entry.APPLYUIDGID
    assert argv == [
        entry.APPLYUIDGID,
        "-u",
        str(row.uid),
        "-g",
        str(row.gid),
        "-G",
        ",".join(str(g) for g in (row.gid, *row.groups)),
        "/app/x",
        "y",
    ]
    assert environment == entry.environment_for("api", ENVIRON, lists=LISTS)


@pytest.mark.parametrize(
    "text", ["refused:compose_too_old", "failed:keys", "failed:migrate", "outcome:update", ""]
)
def test_become_idles_without_environment_when_the_start_was_not_ok(
    tmp_path: Path, text: str
) -> None:
    state = tmp_path / "state"
    if text:
        entry.write_state(text, state)
    seen: list[tuple[list[str], dict[str, str]]] = []

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        seen.append((argv, environment))

    entry.become("api", ["/app/x"], state=state, root=tmp_path / "none", lists=LISTS, execve=execve)
    argv, environment = seen[0]
    assert argv[-2:] == list(entry.IDLE)
    assert argv[:2] == [entry.APPLYUIDGID, "-u"]
    assert environment == {}


@pytest.mark.parametrize("process", ["entry", "nobody", ""])
def test_become_refuses_a_process_that_is_not_started(process: str) -> None:
    with pytest.raises(entry.EnvironmentListError):
        entry.command(process, ["/bin/true"])


def test_the_state_is_readable_by_every_process(tmp_path: Path) -> None:
    state = tmp_path / "run" / "state"
    entry.write_state("refused:data_without_keys", state)
    assert stat.S_IMODE(state.stat().st_mode) == 0o644
    assert entry.read_state(state) == "refused:data_without_keys"
    assert entry.read_state(tmp_path / "missing") == ""


# --- no sockets (T5) -----------------------------------------------------------------------


def test_the_key_step_uses_the_real_filter() -> None:
    deny = inspect.signature(entry.key_step).parameters["deny"].default
    assert deny is nosocket.deny_sockets


def test_a_kernel_without_the_filter_does_not_stop_the_key_step(tmp_path: Path) -> None:
    # The key step reads only Brievie's own files; refusing it would stop the whole install
    # on such a kernel. It goes on and says so (the parser does not: apps.parser.server).
    layout = make_layout(tmp_path)

    def deny(scope: str) -> None:
        raise nosocket.NoSocketError("no seccomp")

    result = entry.key_step({}, layout=layout, keys_root=tmp_path / "k", chown=no_chown, deny=deny)
    assert result == "ok"
    assert sorted(p.name for p in layout.vault.iterdir()) == sorted(VAULT_NAMES)


def test_the_parsers_socket_directory_is_for_the_parser_and_its_group(tmp_path: Path) -> None:
    owners: list[tuple[str, int, int]] = []

    def chown(handle: int, uid: int, gid: int) -> None:
        inode = os.fstat(handle).st_ino
        name = next(p.name for p in (tmp_path / "run").iterdir() if p.stat().st_ino == inode)
        owners.append((name, uid, gid))

    entry.make_socket_directories(tmp_path / "run", chown=chown)
    entry.make_socket_directories(tmp_path / "run", chown=chown)  # a second start

    directory = tmp_path / "run" / "parser"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o2750
    assert owners.count(("parser", ids.PARSER, ids.PARSE_GID)) == 2


def test_a_link_in_place_of_the_socket_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "run").mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "run" / "parser").symlink_to(tmp_path / "elsewhere")

    with pytest.raises(OSError, match=r"symbolic links|Not a directory"):
        entry.make_socket_directories(tmp_path / "run", chown=lambda *_: None)


def test_a_refused_start_makes_no_socket_directory() -> None:
    recorder = Recorder(refusal="compose_too_old")
    entry.main([], ENVIRON, recorder.steps())
    assert "socket_directories" not in recorder.calls


# --- the services (T6) ---------------------------------------------------------------------


def run_directories(tmp_path: Path) -> dict[str, tuple[int, int, int]]:
    owners: dict[str, tuple[int, int]] = {}

    def chown(handle: int, uid: int, gid: int) -> None:
        inode = os.fstat(handle).st_ino
        name = next(p.name for p in (tmp_path / "run").iterdir() if p.stat().st_ino == inode)
        owners[name] = (uid, gid)

    entry.make_socket_directories(tmp_path / "run", chown=chown)
    return {
        name: (*owner, stat.S_IMODE((tmp_path / "run" / name).stat().st_mode))
        for name, owner in owners.items()
    }


def test_the_run_directories_of_the_services(tmp_path: Path) -> None:
    assert run_directories(tmp_path) == {
        "parser": (ids.PARSER, ids.PARSE_GID, 0o2750),
        # gunicorn gives its socket its own gid, so the directory is the gate: the api and
        # Caddy's group pass, nobody else (spec S 4).
        "api": (ids.API, ids.WEB_GID, 0o750),
        # The CA's public root for the api (publish writes it as the caddy uid).
        "ca": (ids.CADDY, ids.CADDY, 0o755),
        # Caddy's own config directory (autosave), on the tmpfs.
        "caddy-config": (ids.CADDY, ids.CADDY, 0o700),
        # The keeper's HOME (restic's cache) and the parser's temporary files: each its own,
        # not the shared /tmp, where any uid could make the name first (PR #74, runtime L1).
        "keeper-home": (ids.KEEPER, ids.KEEPER, 0o700),
        "parser-tmp": (ids.PARSER, ids.PARSER, 0o700),
        # The worker's heartbeat file, read by the health check (audit ops #5).
        "worker-state": (ids.WORKER, ids.WORKER, 0o700),
    }


def test_the_keeper_has_a_home_of_its_own() -> None:
    keeper = entry.environment_for("keeper", FULL, lists=LISTS)
    assert keeper["HOME"] == "/run/brievie/keeper-home"
    # restic check's temporary cache: on the sized /run, not the shared /tmp (N5).
    assert keeper["TMPDIR"] == "/run/brievie/keeper-home"
    assert set(keeper) <= entry.allowed_names("keeper", lists=LISTS)


def test_a_link_in_place_of_the_apis_socket_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "run").mkdir()
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "run" / "api").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError, match=r"symbolic links|Not a directory"):
        entry.make_socket_directories(tmp_path / "run", chown=lambda *_: None)


FULL = {
    **ENVIRON,
    "LANG": "C.UTF-8",
    "BRIEVIE_LAYOUT": "one",
    "BRIEVIE_HOSTNAME": "brievie.test",
    "BRIEVIE_PUBLIC_HOSTNAME": "brievie.example.test",
}


def test_the_fixed_values_of_the_api() -> None:
    api = entry.environment_for(
        "api", {**FULL, "DATABASE_URL": "postgres://elsewhere"}, lists=LISTS
    )
    assert api["DATABASE_URL"] == "postgres://brievie_app@//run/postgresql/brievie"
    assert api["BRIEVIE_PROXY_COUNT"] == "1"
    assert api["BRIEVIE_BEHIND_CADDY"] == "true"
    assert api["BRIEVIE_COMPOSE_INSTALL"] == "true"
    # Caddy's data is not the api's: it reads the CA's root from what publish copies.
    assert api["BRIEVIE_CA_CERT_PATH"] == "/run/brievie/ca/root.crt"
    # The nine-service file's default, not Django's year (only Caddy sends HSTS).
    assert api["BRIEVIE_HSTS_SECONDS"] == "0"
    assert (
        entry.environment_for("api", {**FULL, "BRIEVIE_HSTS_SECONDS": "60"}, lists=LISTS)[
            "BRIEVIE_HSTS_SECONDS"
        ]
        == "60"
    )
    assert set(api) <= entry.allowed_names("api", lists=LISTS)


def test_only_the_api_is_a_compose_install() -> None:
    holders = {
        process
        for process in placement.PROCESS_FILES
        if "BRIEVIE_COMPOSE_INSTALL" in entry.environment_for(process, FULL, lists=LISTS)
    }
    assert holders == {"api"}
    # The container's own value never reaches a process: the flag is not on any list.
    with_flag = {**FULL, "BRIEVIE_COMPOSE_INSTALL": "false"}
    assert entry.environment_for("api", with_flag, lists=LISTS)["BRIEVIE_COMPOSE_INSTALL"] == "true"
    assert "BRIEVIE_COMPOSE_INSTALL" not in entry.environment_for("worker", with_flag, lists=LISTS)


def test_the_database_addresses_per_process() -> None:
    app = "postgres://brievie_app@//run/postgresql/brievie"
    backup = "postgres://brievie_backup@//run/postgresql/brievie"
    for process in ("worker", "intake", "courier"):
        environment = entry.environment_for(process, FULL, lists=LISTS)
        assert environment["DATABASE_URL"] == app, process
        assert "DATABASE_BACKUP_URL" not in environment, process
    keeper = entry.environment_for("keeper", FULL, lists=LISTS)
    assert (keeper["DATABASE_URL"], keeper["DATABASE_BACKUP_URL"]) == (app, backup)
    init = entry.environment_for("init", FULL, lists=LISTS)
    assert init["BRIEVIE_DB_ROLE"] == "owner"
    assert init["BRIEVIE_INIT_WRITABLE"] == "true"
    assert init["DATABASE_OWNER_URL"] == "postgres://brievie_owner@//run/postgresql/brievie"
    assert init["DATABASE_BACKUP_URL"] == backup
    assert init["DATABASE_SUPERUSER_URL"] == "postgres://postgres@//run/postgresql/postgres"
    for process in ("caddy", "publish", "parser"):
        environment = entry.environment_for(process, FULL, lists=LISTS)
        assert not any(name.startswith("DATABASE") for name in environment), process


def test_caddy_listens_on_8080_and_8443_and_proxies_to_the_socket() -> None:
    caddy = entry.environment_for("caddy", FULL, lists=LISTS)
    assert caddy["BRIEVIE_CADDY_HTTP"] == "8080"
    assert caddy["BRIEVIE_CADDY_HTTPS"] == "8443"
    assert caddy["BRIEVIE_API_UPSTREAM"] == "unix//run/brievie/api/api.sock"
    assert caddy["BRIEVIE_CADDY_ADMIN"] == "off"
    assert caddy["XDG_DATA_HOME"] == "/caddy-data"
    assert caddy["XDG_CONFIG_HOME"] == "/run/brievie/caddy-config"
    assert set(caddy) <= entry.allowed_names("caddy", lists=LISTS)


FIB_TRIE = """Main:
  +-- 0.0.0.0/0 3 0 5
     |-- 0.0.0.0
        /0 universe UNICAST
     +-- 127.0.0.0/8 2 0 2
        +-- 127.0.0.0/31 1 0 0
           |-- 127.0.0.0
              /8 host LOCAL
           |-- 127.0.0.1
              /32 host LOCAL
        |-- 127.255.255.255
           /32 link BROADCAST
     +-- 172.18.0.0/16 2 0 2
        +-- 172.18.0.0/29 2 0 2
           |-- 172.18.0.0
              /16 link UNICAST
           |-- 172.18.0.3
              /32 host LOCAL
        |-- 172.18.255.255
           /32 link BROADCAST
     |-- 192.168.80.2
        /32 host LOCAL
Local:
  +-- 0.0.0.0/0 3 0 5
     |-- 172.18.0.3
        /32 host LOCAL
"""
IF_INET6 = (
    "00000000000000000000000000000001 01 80 10 80       lo\n"
    "fd000000000000000000000000000003 02 40 00 80     eth0\n"
)


def test_the_containers_own_addresses_are_read_from_proc() -> None:
    assert entry.own_ipv4(FIB_TRIE) == ["127.0.0.1", "172.18.0.3", "192.168.80.2"]
    assert entry.own_ipv6(IF_INET6) == ["::1", "fd00::3"]
    assert entry.own_ipv4("") == []
    assert entry.own_ipv6("not a line\n") == []


def test_caddy_counts_every_local_address_as_inside(monkeypatch: pytest.MonkeyPatch) -> None:
    """A process in the container can bind any local address as its source: loopback
    (127.0.0.0/8, ::1) or the container's own. Caddy treats each as the 127.0.0.1 of the
    spec, never as home, also where the user set BRIEVIE_TRUSTED_PROXIES (review of PR #74,
    runtime L2)."""
    monkeypatch.setattr(entry, "own_addresses", lambda: ["172.18.0.3", "fd00::3"])
    for proxies in ("", "192.0.2.10/32"):
        caddy = entry.environment_for(
            "caddy", {**FULL, "BRIEVIE_TRUSTED_PROXIES": proxies}, lists=LISTS
        )
        assert caddy["BRIEVIE_LOCAL_ADDRESSES"] == "127.0.0.0/8 ::1/128 172.18.0.3/32 fd00::3/128"
        assert set(caddy) <= entry.allowed_names("caddy", lists=LISTS)
    # The container cannot set it.
    planted = {**FULL, "BRIEVIE_LOCAL_ADDRESSES": "203.0.113.9/32"}
    caddy = entry.environment_for("caddy", planted, lists=LISTS)
    assert caddy["BRIEVIE_LOCAL_ADDRESSES"] == "127.0.0.0/8 ::1/128 172.18.0.3/32 fd00::3/128"


def test_unreadable_own_addresses_make_every_source_public(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Re-review of PR #74, N6: where /proc/net cannot be read, a process inside could pass
    as a home device from the container's own address. Fail closed (every source public)
    and say so in one line, with an errno name only."""
    fib, six = tmp_path / "fib_trie", tmp_path / "if_inet6"
    fib.write_text(FIB_TRIE)
    six.write_text(IF_INET6)
    assert entry.own_addresses(fib, six) == [
        "127.0.0.1",
        "172.18.0.3",
        "192.168.80.2",
        "::1",
        "fd00::3",
    ]
    # No IPv6 in the kernel: no file, no address, not a failure.
    assert entry.own_addresses(fib, tmp_path / "missing") == [
        "127.0.0.1",
        "172.18.0.3",
        "192.168.80.2",
    ]
    with pytest.raises(entry.AddressesUnknownError, match="ENOENT"):
        entry.own_addresses(tmp_path / "missing", six)
    folder = tmp_path / "folder"
    folder.mkdir()
    with pytest.raises(entry.AddressesUnknownError):
        entry.own_addresses(fib, folder)  # exists, cannot be read as a file

    def unreadable() -> list[str]:
        raise entry.AddressesUnknownError("EACCES")

    capsys.readouterr()
    assert entry.local_addresses(unreadable) == "0.0.0.0/0 ::/0"
    logged = capsys.readouterr().err.strip().splitlines()
    assert logged == [
        "brievie entry: the container's own addresses could not be read (EACCES); every"
        " source is treated as public, at every start until /proc/net can be read again:"
        " home devices cannot pair (the status page says so)"
    ]
    assert entry.local_addresses(lambda: ["172.18.0.3"]) == "127.0.0.0/8 ::1/128 172.18.0.3/32"


ROUTE_TABLE = (
    "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"
    "eth0\t00000000\t010012AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"
    "eth0\t000012AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"
)
IPV6_ROUTE = (
    "fd000000000000000000000000000000 40 " + "0" * 32 + " 00 " + "0" * 32 + " 100 1 0 1 eth0\n"
)


def test_the_gateways_are_read_from_the_route_tables(tmp_path: Path) -> None:
    route, six = tmp_path / "route", tmp_path / "ipv6_route"
    route.write_text(ROUTE_TABLE)
    six.write_text(IPV6_ROUTE)
    assert entry.own_gateways(route, six) == ["172.18.0.1/32", "fd00::1/128"]
    # No IPv6 in the kernel: no file, no address, not a failure.
    assert entry.own_gateways(route, tmp_path / "missing") == ["172.18.0.1/32"]
    with pytest.raises(entry.AddressesUnknownError, match="ENOENT"):
        entry.own_gateways(tmp_path / "missing", six)
    folder = tmp_path / "folder"
    folder.mkdir()
    with pytest.raises(entry.AddressesUnknownError):
        entry.own_gateways(folder, six)


def test_docker_s_gateway_is_left_out_of_home_unless_the_owner_trusts_it() -> None:
    read = lambda: ["172.18.0.1/32"]  # noqa: E731
    expected = ["172.18.0.1/32", "192.168.65.0/24", "10.0.2.0/24"]
    assert entry.gateway_ranges({}, read) == expected
    assert entry.gateway_ranges({"BRIEVIE_TRUST_DOCKER_GATEWAY": "false"}, read) == expected
    for yes in ("true", "TRUE", "1", "yes"):
        assert entry.gateway_ranges({"BRIEVIE_TRUST_DOCKER_GATEWAY": yes}, read) == []


def test_unreadable_gateways_make_every_source_public(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """As for the own addresses (N6): a list that cannot be read fails closed, with one
    line that holds an errno name and no address; trusting the gateway needs no list."""

    def unreadable() -> list[str]:
        raise entry.AddressesUnknownError("EACCES")

    capsys.readouterr()
    assert entry.gateway_ranges({}, unreadable) == ["0.0.0.0/0", "::/0"]
    logged = capsys.readouterr().err.strip().splitlines()
    assert len(logged) == 1
    assert "EACCES" in logged[0]
    assert not any(character.isdigit() for character in logged[0].replace("/proc/net", ""))
    assert entry.gateway_ranges({"BRIEVIE_TRUST_DOCKER_GATEWAY": "true"}, unreadable) == []


def test_caddy_and_the_api_get_the_same_gateways(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(entry, "own_gateways", lambda: ["172.18.0.1/32", "fd00::1/128"])
    caddy = entry.environment_for("caddy", FULL, lists=LISTS)
    api = entry.environment_for("api", FULL, lists=LISTS)
    listed = "172.18.0.1/32 fd00::1/128 192.168.65.0/24 10.0.2.0/24"
    assert caddy["BRIEVIE_DOCKER_GATEWAYS"] == listed
    assert api["BRIEVIE_DOCKER_GATEWAYS"] == caddy["BRIEVIE_DOCKER_GATEWAYS"]
    for process in ("caddy", "api"):
        assert "BRIEVIE_DOCKER_GATEWAYS" in entry.allowed_names(process, lists=LISTS)
    # The container cannot set the list: the start derives it.
    planted = {**FULL, "BRIEVIE_DOCKER_GATEWAYS": "203.0.113.9/32"}
    for process in ("caddy", "api"):
        derived = entry.environment_for(process, planted, lists=LISTS)
        assert derived["BRIEVIE_DOCKER_GATEWAYS"] == listed
    # The other processes need no list.
    for process in ("worker", "intake", "keeper", "init"):
        assert "BRIEVIE_DOCKER_GATEWAYS" not in entry.environment_for(process, FULL, lists=LISTS)


@pytest.mark.parametrize(
    ("value", "routes"),
    [("", "private"), ("false", "private"), ("nonsense", "private"),
     ("true", "private public"), (" On ", "private public")],
)  # fmt: skip
def test_caddy_serves_the_web_files_outside_only_while_the_web_is_open_there(
    value: str, routes: str
) -> None:
    """Caddy serves the web app's files itself; the api's gate (`PublicRouteGate`) does not see
    those requests, so the start tells Caddy on which routes the web interface is open."""
    caddy = entry.environment_for("caddy", {**FULL, "BRIEVIE_PUBLIC_WEB": value}, lists=LISTS)
    assert caddy["BRIEVIE_WEB_ROUTES"] == routes
    planted = {**FULL, "BRIEVIE_PUBLIC_WEB": value, "BRIEVIE_WEB_ROUTES": "private public"}
    assert entry.environment_for("caddy", planted, lists=LISTS)["BRIEVIE_WEB_ROUTES"] == routes
    assert "BRIEVIE_WEB_ROUTES" in entry.allowed_names("caddy", lists=LISTS)


def test_trusting_the_gateway_gives_caddy_a_range_that_matches_no_home_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(entry, "own_gateways", lambda: ["172.18.0.1/32"])
    trusted = {**FULL, "BRIEVIE_TRUST_DOCKER_GATEWAY": "true"}
    caddy = entry.environment_for("caddy", trusted, lists=LISTS)
    api = entry.environment_for("api", trusted, lists=LISTS)
    assert caddy["BRIEVIE_DOCKER_GATEWAYS"] == "127.0.0.1/32"
    assert api["BRIEVIE_DOCKER_GATEWAYS"] == ""
    # The api reads the switch itself (settings.py).
    assert api["BRIEVIE_TRUST_DOCKER_GATEWAY"] == "true"
    assert "BRIEVIE_TRUST_DOCKER_GATEWAY" not in caddy


def test_the_address_flag_tells_the_api_while_the_fallback_applies(tmp_path: Path) -> None:
    """Re-review of PR #88, N9: the fallback holds at every start until /proc/net can be
    read again, and the admin is told on the status page, not only in the container log.
    Entry publishes `addresses-unknown` beside `legacy-wiped` while it applies."""
    flags = tmp_path / "flags"

    def unreadable() -> list[str]:
        raise entry.AddressesUnknownError("EACCES")

    entry.addresses_flag_step(read=unreadable, flags=flags)
    flag = flags / legacy_keys.ADDRESSES_UNKNOWN
    assert flag.is_file()
    assert not flag.is_symlink()
    assert flag.stat().st_mode & 0o777 == 0o644
    assert legacy_keys.flag_is_set(flag)
    # Written again at the next start: nothing changes.
    entry.addresses_flag_step(read=unreadable, flags=flags)
    assert legacy_keys.flag_is_set(flag)
    # Readable again: the flag goes.
    entry.addresses_flag_step(read=lambda: ["172.18.0.3"], flags=flags)
    assert not flag.exists()
    entry.addresses_flag_step(read=lambda: ["172.18.0.3"], flags=flags)
    assert not flag.exists()


def test_an_address_flag_that_cannot_be_written_never_stops_the_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    planted = tmp_path / "flags"
    planted.write_text("not a directory")

    def unreadable() -> list[str]:
        raise entry.AddressesUnknownError("EACCES")

    capsys.readouterr()
    entry.addresses_flag_step(read=unreadable, flags=planted)
    logged = capsys.readouterr().err.strip().splitlines()
    assert len(logged) == 1
    assert logged[0].startswith("brievie entry: the address flag not written (")


def test_the_address_flag_is_where_the_api_reads_it() -> None:
    assert Path("/run/brievie/flags/addresses-unknown") == legacy_keys.ADDRESSES_UNKNOWN_FLAG


def test_caddy_gets_the_defaults_of_the_nine_service_file() -> None:
    caddy = entry.environment_for("caddy", {**FULL, "BRIEVIE_TRUSTED_PROXIES": ""}, lists=LISTS)
    assert caddy["BRIEVIE_PUBLIC_HOST_MATCH"] == "brievie.example.test"
    assert caddy["BRIEVIE_MAX_BODY_BYTES"] == "2621440"
    assert caddy["BRIEVIE_MAX_UPLOAD_BYTES"] == "33554432"
    assert caddy["BRIEVIE_HSTS_SECONDS"] == "0"
    assert caddy["BRIEVIE_TRUSTED_PROXIES"] == "127.0.0.1/32"
    without = {k: v for k, v in FULL.items() if k != "BRIEVIE_PUBLIC_HOSTNAME"}
    caddy = entry.environment_for("caddy", without, lists=LISTS)
    assert caddy["BRIEVIE_PUBLIC_HOST_MATCH"] == "public-hostname-not-set.invalid"
    # The VPN name Caddy matches for Tailscale's CGNAT range (security review of PR #142):
    # a name that resolves nowhere while unset or empty, and the container cannot set it.
    for vpn in ({}, {"BRIEVIE_VPN_HOSTNAME": ""}, {"BRIEVIE_VPN_HOSTNAME": "  "}):
        caddy = entry.environment_for("caddy", {**without, **vpn}, lists=LISTS)
        assert caddy["BRIEVIE_VPN_HOST_MATCH"] == "vpn-hostname-not-set.invalid"
    named = {**FULL, "BRIEVIE_VPN_HOSTNAME": "nas.tail1234.ts.net"}
    assert entry.environment_for("caddy", named, lists=LISTS)["BRIEVIE_VPN_HOST_MATCH"] == (
        "nas.tail1234.ts.net"
    )
    planted = {**FULL, "BRIEVIE_VPN_HOST_MATCH": "evil.example"}
    caddy = entry.environment_for("caddy", planted, lists=LISTS)
    assert caddy["BRIEVIE_VPN_HOST_MATCH"] != "evil.example"
    set_ = {**FULL, "BRIEVIE_MAX_UPLOAD_BYTES": "1000", "BRIEVIE_TRUSTED_PROXIES": "10.0.0.0/8"}
    caddy = entry.environment_for("caddy", set_, lists=LISTS)
    assert caddy["BRIEVIE_MAX_UPLOAD_BYTES"] == "1000"
    assert caddy["BRIEVIE_TRUSTED_PROXIES"] == "10.0.0.0/8"


def test_publish_copies_from_caddys_data_to_the_api_and_the_keeper() -> None:
    publish = entry.environment_for("publish", FULL, lists=LISTS)
    assert publish["BRIEVIE_PUBLISH_PKI"] == "/caddy-data/caddy/pki/authorities/local"
    assert publish["BRIEVIE_PUBLISH_CA"] == "/run/brievie/ca"
    assert publish["BRIEVIE_PUBLISH_AUTHORITY"] == "/data/authority"
    assert publish["BRIEVIE_PUBLISH_OWNER"] == f"{ids.CADDY}:{ids.AUTHORITY_GID}"
    assert publish["BRIEVIE_PUBLISH_FILE_MODE"] == "0640"
    assert publish["BRIEVIE_PUBLISH_DIRECTORY_MODE"] == "2750"
    assert publish["BRIEVIE_PUBLISH_RUN_CADDY"] == "false"


def test_the_parser_still_gets_path_and_lang_only() -> None:
    assert entry.environment_for("parser", FULL, lists=LISTS) == {
        "PATH": FULL["PATH"],
        "LANG": "C.UTF-8",
    }


# The scan folder (spec S 8): only intake gets the share's group, and only a real group.


@pytest.mark.parametrize(
    ("value", "gid"),
    [("100", 100), (" 1000 ", 1000), ("", 100), (None, 100)],
)
def test_the_scan_group_is_a_plain_number(value: str | None, gid: int) -> None:
    environ = dict(FULL) if value is None else {**FULL, "BRIEVIE_SCAN_GID": value}
    intake = entry.environment_for("intake", environ, lists=LISTS)
    assert entry.scan_group(intake) == gid


@pytest.mark.parametrize(
    "value",
    [
        "0",
        "abc",
        "10.0",
        "-5",
        "+5",
        "1e3",
        "\u0661\u0660\u0660",  # Arabic-Indic digits: isdigit() but no plain number
        str(ids.WEB_GID),
        str(ids.PARSE_GID),
        str(ids.DATA_GID),
        str(ids.AUTHORITY_GID),
        str(ids.KEEPER),
        str(ids.CADDY),
        "99999999999",
    ],
)
def test_a_scan_group_that_is_no_group_or_brievies_own_is_refused(value: str) -> None:
    intake = entry.environment_for("intake", {**FULL, "BRIEVIE_SCAN_GID": value}, lists=LISTS)
    assert entry.scan_group(intake) is None


def become_intake(
    tmp_path: Path, *, mounted: bool, gid: str = "100"
) -> tuple[list[str], dict[str, str]]:
    root = tmp_path / "env"
    state = tmp_path / "state"
    entry.write_environments({**FULL, "BRIEVIE_SCAN_GID": gid}, root=root, lists=LISTS)
    entry.write_state(READY, state)
    seen: list[tuple[list[str], dict[str, str]]] = []

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        seen.append((argv, environment))

    entry.become(
        "intake",
        ["/app/x"],
        state=state,
        root=root,
        lists=LISTS,
        execve=execve,
        is_mount=lambda path: mounted and path == "/scan",
        sentence=lambda: "sentence",
    )
    return seen[0]


def test_intake_gets_the_scan_group_when_the_share_is_mounted(tmp_path: Path) -> None:
    argv, environment = become_intake(tmp_path, mounted=True, gid="1000")
    row = ids.PROCESSES["intake"]
    assert argv[argv.index("-G") + 1] == ",".join(str(g) for g in (row.gid, *row.groups, 1000))
    assert argv[-1] == "/app/x"
    assert environment["BRIEVIE_SCAN_GID"] == "1000"


def test_intake_idles_without_a_scan_folder(tmp_path: Path) -> None:
    argv, environment = become_intake(tmp_path, mounted=False, gid="1000")
    assert argv[-2:] == list(entry.IDLE)
    assert "1000" not in argv[argv.index("-G") + 1].split(",")
    assert environment == {}


@pytest.mark.parametrize("own_gid", [ids.WEB_GID, ids.DB_GID, ids.POSTGRES])
def test_intake_idles_and_says_why_with_a_wrong_scan_group(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], own_gid: int
) -> None:
    # `db` would let a scan folder's group open PostgreSQL's socket as another process; 999 is
    # the postgres group of the image (a host group 999 must be remapped, DECISIONS 2026-12).
    argv, environment = become_intake(tmp_path, mounted=True, gid=str(own_gid))
    assert argv[-2:] == list(entry.IDLE)
    # Only the process's own groups: the scan group was refused, not appended.
    row = ids.PROCESSES["intake"]
    assert argv[argv.index("-G") + 1].split(",") == [str(g) for g in (row.gid, *row.groups)]
    assert environment == {}
    assert "sentence" in capsys.readouterr().err


def test_the_scan_group_sentence_is_dutch_and_names_the_setting() -> None:
    sentence = entry.scan_group_sentence()
    assert "BRIEVIE_SCAN_GID" in sentence
    assert "scanmap" in sentence


def test_another_process_never_gets_the_scan_group(tmp_path: Path) -> None:
    root = tmp_path / "env"
    state = tmp_path / "state"
    entry.write_environments({**FULL, "BRIEVIE_SCAN_GID": "1000"}, root=root, lists=LISTS)
    for process in ("api", "worker", "courier", "keeper", "caddy", "parser", "publish", "init"):
        # init (the one-shot init-migrate) runs on the check's outcome, the others on ready.
        entry.write_state("outcome:same" if process == "init" else READY, state)
        seen: list[list[str]] = []

        def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
            seen.append(argv)  # noqa: B023 (used before the loop moves on)

        entry.become(
            process,
            ["/app/x"],
            state=state,
            root=root,
            lists=LISTS,
            execve=execve,
            is_mount=lambda path: True,
        )
        assert "1000" not in seen[0][seen[0].index("-G") + 1].split(","), process


# The settings copy for a restore on a new machine (T6): init's uid cannot write the keeper's
# back-up config, so the start writes it, after the gate, for the keeper.


def test_a_refused_start_writes_no_settings_copy() -> None:
    recorder = Recorder(refusal="compose_too_old")
    entry.main([], ENVIRON, recorder.steps())
    assert "settings_copy" not in recorder.calls


def test_a_settings_copy_that_cannot_be_written_starts_no_service() -> None:
    recorder = Recorder()
    steps = dataclasses.replace(
        recorder.steps(), settings_copy=lambda environ: (_ for _ in ()).throw(OSError("full"))
    )
    entry.main([], ENVIRON, steps)
    assert recorder.states == ["failed:settings"]
    assert "write_environments" not in recorder.calls


def test_the_settings_copy_is_the_keepers_and_holds_no_secret(tmp_path: Path) -> None:
    from apps.backup.envcopy import ENV_COPY_NAME, _leaks

    owners: list[tuple[int, int]] = []
    config = tmp_path / "backup-config"
    config.mkdir(mode=0o700)
    environ = {
        **ENVIRON,
        "BRIEVIE_HOSTNAME": "mijnnas.local",
        "BRIEVIE_MASTER_KEY": "ab" * 32,
        "BRIEVIE_REQUIRE_SECOND_FACTOR": "everyone",
    }
    for _ in range(2):  # every start, the same file replaced
        entry.write_settings_copy(
            environ, directory=config, chown=lambda handle, uid, gid: owners.append((uid, gid))
        )
    copy = config / ENV_COPY_NAME
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600
    assert owners == [(ids.KEEPER, ids.KEEPER)] * 2
    text = copy.read_text()
    assert "BRIEVIE_HOSTNAME=mijnnas.local" in text
    assert "BRIEVIE_REQUIRE_SECOND_FACTOR=everyone" in text
    # The one-container file's default (S 12.1): 8443, and no published HTTP port.
    assert "BRIEVIE_HTTPS_PORT=8443" in text
    assert "BRIEVIE_HTTP_PORT" not in text
    for secret in (
        "ab" * 32,
        ENVIRON["BRIEVIE_SETUP_TOKEN"],
        ENVIRON["BRIEVIE_BACKUP_REST_PASSWORD"],
    ):
        assert secret not in text
    assert not any(_leaks(line) for line in text.splitlines())
    assert sorted(p.name for p in config.iterdir()) == [ENV_COPY_NAME]


def test_the_settings_copy_never_writes_through_a_link(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "backup-config").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError, match=r"symbolic links|Not a directory"):
        entry.write_settings_copy(
            ENVIRON, directory=tmp_path / "backup-config", chown=lambda *_: None
        )
    assert not list((tmp_path / "elsewhere").iterdir())


# --- init in phases (T7) ---------------------------------------------------------------------


@pytest.mark.parametrize("outcome", ["update", "adopt"])
def test_an_update_or_an_adoption_is_backed_up_before_the_owners_change(outcome: str) -> None:
    recorder = Recorder(check=f"outcome:{outcome}")
    entry.main([], ENVIRON, recorder.steps())
    start = recorder.calls.index("check")
    assert recorder.calls[start : start + 6] == [
        "check",
        f"backup:{outcome}",
        "ownership",
        "claim",
        f"legacy:{outcome}",
        "stop_server",
    ]
    assert recorder.states == [f"outcome:{outcome}"]


@pytest.mark.parametrize("outcome", ["fresh", "same"])
def test_a_plain_start_runs_no_back_up_phase(outcome: str) -> None:
    recorder = Recorder(check=f"outcome:{outcome}")
    entry.main([], ENVIRON, recorder.steps())
    assert not [c for c in recorder.calls if c.startswith("backup:")]


@pytest.mark.parametrize("value", ["true", "True", "1", "yes", "on"])
def test_a_plain_start_runs_the_keepers_phase_to_prepare_the_back_up_folder(value: str) -> None:
    """BRIEVIE_BACKUP_AUTO_INIT: only the keeper can prepare its folder (restic's password,
    the folder's owner), so its phase runs on a plain start too; it makes no back-up then."""
    recorder = Recorder(check="outcome:same")
    entry.main([], {**ENVIRON, "BRIEVIE_BACKUP_AUTO_INIT": value}, recorder.steps())
    assert "backup:same" in recorder.calls


@pytest.mark.parametrize("state", ["refused:jump_too_large", "refused:no_space", "failed:check"])
def test_a_refused_or_failed_check_changes_nothing_after_it(state: str) -> None:
    recorder = Recorder(check=state)
    entry.main([], {**ENVIRON, "BRIEVIE_BACKUP_AUTO_INIT": "true"}, recorder.steps())
    assert recorder.states == [state]
    for step in ("settings_copy", "write_environments", "socket_directories"):
        assert step not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("backup:")]
    # Still the supervisor: the container stays up, idle (S 6.3).
    assert recorder.calls[-1] == f"exec:{entry.SUPERVISOR}"


def test_a_failed_back_up_starts_nothing() -> None:
    recorder = Recorder(check="outcome:update", backup=False)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:backup"]
    assert "settings_copy" not in recorder.calls
    assert "write_environments" not in recorder.calls


def test_the_keepers_phase_reads_the_copy_of_the_last_good_start() -> None:
    """K1 of the Synology test of 0.9.8 rests on this order (review of PR #180): the keeper's
    phase (auto-init, the update's back-up) runs before the settings copy is written, and a
    failed back-up leaves the older copy as it is (above)."""
    recorder = Recorder(check="outcome:update")
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.calls.index("backup:update") < recorder.calls.index("settings_copy")


class Runs:
    """`run_as`, recorded: the process, the argument list, the extra groups and variables;
    `write` is what the phase leaves in the state file."""

    def __init__(self, state: StateFile, results: list[tuple[int, str]]) -> None:
        self.state = state
        self.results = results
        self.seen: list[tuple[str, list[str], tuple[int, ...], dict[str, str]]] = []

    def __call__(
        self,
        process: str,
        argv: Sequence[str],
        environ: Mapping[str, str],
        *,
        extra_groups: Sequence[int] = (),
        extra_env: Mapping[str, str] | None = None,
    ) -> int:
        self.seen.append((process, list(argv), tuple(extra_groups), dict(extra_env or {})))
        code, write = self.results.pop(0)
        if write:
            self.state.write(write)
        return code


def test_the_check_runs_as_init_and_its_outcome_is_the_state(tmp_path: Path) -> None:
    state = StateFile(tmp_path / "state")
    runs = Runs(state, [(0, "outcome:update")])
    prepared: list[int] = []
    result = entry.check(
        ENVIRON, state=state, run=runs, prepare_state=lambda uid: prepared.append(uid)
    )
    assert result == "outcome:update"
    # The file is init's before the phase runs (it writes the outcome).
    assert prepared == [ids.INIT]
    process, argv, groups, extra = runs.seen[0]
    assert process == "init"
    assert argv == ["/opt/venv/bin/python", "/app/manage.py", "prepare_server", "--phase", "check"]
    # The space check walks the documents tree (as init did with documents:ro); nothing else.
    assert groups == (ids.DATA_GID,)
    assert extra == {}


@pytest.mark.parametrize(
    ("code", "written", "expected"),
    [
        (1, "refused:downgrade", "refused:downgrade"),
        (1, "failed:check", "failed:check"),
        (1, "", "failed:check"),
        (0, "", "failed:check"),
        (0, "ready", "failed:check"),
        (1, "outcome:same", "failed:check"),
        (139, "", "failed:check"),
    ],
)
def test_a_check_that_did_not_say_go_on_is_its_refusal_or_a_failure(
    tmp_path: Path, code: int, written: str, expected: str
) -> None:
    state = StateFile(tmp_path / "state")
    runs = Runs(state, [(code, written)])
    assert entry.check(ENVIRON, state=state, run=runs, prepare_state=lambda _uid: None) == expected


def test_the_back_up_runs_as_the_keeper_writable_for_this_call_only(tmp_path: Path) -> None:
    state = StateFile(tmp_path / "state")
    runs = Runs(state, [(0, "")])
    made: list[bool] = []
    assert entry.backup(
        {**ENVIRON, "BRIEVIE_BACKUP_AUTO_INIT": "true"},
        "update",
        run=runs,
        home=lambda: made.append(True),
    )
    # The keeper's HOME (restic's cache) exists before its phase runs.
    assert made == [True]
    process, argv, groups, extra = runs.seen[0]
    assert process == "keeper"
    assert argv[-3:] == ["prepare_server", "--phase", "backup"]
    assert groups == ()
    assert extra == {"BRIEVIE_INIT_WRITABLE": "true", "BRIEVIE_BACKUP_AUTO_INIT": "true"}
    # Never in the keeper's own environment: the running keeper respects the freeze.
    assert "BRIEVIE_INIT_WRITABLE" not in entry.environment_for("keeper", ENVIRON, lists=LISTS)


def test_a_failed_back_up_is_thawed_by_init(tmp_path: Path) -> None:
    state = StateFile(tmp_path / "state")
    runs = Runs(state, [(1, ""), (0, "")])
    assert entry.backup(ENVIRON, "update", run=runs, home=lambda: None) is False
    assert [(process, argv[2:]) for process, argv, _g, _e in runs.seen] == [
        ("keeper", ["prepare_server", "--phase", "backup"]),
        ("init", ["prepare_server", "--phase", "check", "--thaw"]),
    ]
    assert runs.seen[1][3] == {}


def test_the_keepers_home_alone_is_made_before_its_phase(tmp_path: Path) -> None:
    entry.make_socket_directories(
        tmp_path, chown=lambda *_: None, only=frozenset({entry.KEEPER_HOME})
    )
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keeper-home"]
    assert stat.S_IMODE((tmp_path / "keeper-home").stat().st_mode) == 0o700


def test_a_phase_gets_its_processs_environment_and_the_extras_only() -> None:
    full, environment = entry.phase_command(
        "keeper",
        ["/opt/venv/bin/python", "manage.py", "prepare_server", "--phase", "backup"],
        ENVIRON,
        lists=LISTS,
        extra_groups=(),
        extra_env={"BRIEVIE_INIT_WRITABLE": "true"},
    )
    assert full[0] == entry.APPLYUIDGID
    assert environment == {
        **entry.environment_for("keeper", ENVIRON, lists=LISTS),
        "BRIEVIE_INIT_WRITABLE": "true",
    }
    full, _env = entry.phase_command(
        "init", ["/bin/true"], ENVIRON, lists=LISTS, extra_groups=(ids.DATA_GID,)
    )
    groups = full[full.index("-G") + 1].split(",")
    assert groups == [str(ids.INIT), str(ids.DB_GID), str(ids.DATA_GID)]


def test_init_migrate_runs_on_an_outcome_only(tmp_path: Path) -> None:
    root = tmp_path / "env"
    state = tmp_path / "state"
    entry.write_environments(ENVIRON, root=root, lists=LISTS)
    seen: list[list[str]] = []

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        seen.append(argv)

    for outcome in ("fresh", "same", "update", "adopt"):
        entry.write_state(f"outcome:{outcome}", state)
        entry.become("init", ["/app/migrate"], state=state, root=root, lists=LISTS, execve=execve)
        assert seen[-1][-1] == "/app/migrate"


@pytest.mark.parametrize(
    "text", ["refused:compose_too_old", "failed:backup", "failed:ownership", READY, ""]
)
def test_init_migrate_ends_at_once_on_any_other_state(tmp_path: Path, text: str) -> None:
    """No sleep: a one-shot that never ends would hold s6 (and `docker stop`) up. It fails,
    so no service that depends on it starts (spec S 6.3)."""
    state = tmp_path / "state"
    if text:
        entry.write_state(text, state)

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        raise AssertionError("init ran")

    with pytest.raises(SystemExit) as caught:
        entry.become(
            "init", ["/app/migrate"], state=state, root=tmp_path, lists=LISTS, execve=execve
        )
    assert caught.value.code == 1


def test_the_state_file_keeps_inits_ownership_when_entry_writes_it(tmp_path: Path) -> None:
    state = tmp_path / "state"
    entry.write_state("outcome:update", state)
    before = state.stat().st_ino
    entry.write_state("failed:ownership", state)
    assert state.stat().st_ino == before


# --- the old key copies (T9) -------------------------------------------------------------------


def test_a_refused_revision_forgets_nothing_and_wipes_nothing() -> None:
    recorder = Recorder(refusal="compose_too_old")
    entry.main([], {**ENVIRON, "BRIEVIE_COMPOSE_REVISION": "1"}, recorder.steps())
    assert "forget_wiped" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("legacy:")]


def test_the_marker_is_judged_before_the_key_step_gives_the_vault_to_root() -> None:
    """The old form gives the vault to 10001: that is only seen before the key step."""
    for argv in ([], ["manage", "check"]):
        recorder = Recorder()
        steps = dataclasses.replace(recorder.steps(), run_command=lambda argv, environment: 0)
        entry.main(argv, ENVIRON, steps)
        assert recorder.calls.index("forget_wiped") < recorder.calls.index("key_step")


@pytest.mark.parametrize(
    "state", ["refused:jump_too_large", "refused:no_space", "failed:check", "refused:hostname"]
)
def test_a_refused_check_wipes_nothing(state: str) -> None:
    recorder = Recorder(check=state)
    entry.main([], ENVIRON, recorder.steps())
    assert not [c for c in recorder.calls if c.startswith("legacy:")]
    assert "ownership" not in recorder.calls


def test_a_failed_back_up_wipes_nothing() -> None:
    recorder = Recorder(check="outcome:update", backup=False)
    entry.main([], ENVIRON, recorder.steps())
    assert not [c for c in recorder.calls if c.startswith("legacy:")]


def test_an_ownership_pass_that_stopped_wipes_nothing() -> None:
    recorder = Recorder(check="outcome:update", ownership=False)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:ownership"]
    assert not [c for c in recorder.calls if c.startswith("legacy:")]


def test_a_one_off_command_wipes_nothing() -> None:
    recorder = Recorder()
    steps = dataclasses.replace(recorder.steps(), run_command=lambda argv, environment: 0)
    entry.main(["ownership", "--legacy"], ENVIRON, steps)
    assert not [c for c in recorder.calls if c.startswith("legacy:")]


class LegacyPlaces:
    """The places of the old key copies under `tmp_path`: a complete vault, the four role
    volumes as the nine-service init-secrets filled them, and the flags directory."""

    def __init__(self, root: Path, *, complete: bool = True, roles: Sequence[str] = ()) -> None:
        from apps.installer import init_secrets

        self.vault = root / "vault"
        self.vault.mkdir(mode=0o700)
        for name in VAULT_NAMES if complete else VAULT_NAMES[:-1]:
            (self.vault / name).write_text("made-up-value-0123456789\n")
            (self.vault / name).chmod(0o400)
        self.legacy = root / "legacy-keys"
        self.legacy.mkdir()
        for role in roles:
            (self.legacy / role).mkdir()
            for name in init_secrets.ROLE_FILES[role]:
                (self.legacy / role / name).write_text("made-up-value-0123456789\n")
        self.flags = root / "run" / "flags"
        self.flag = self.flags / legacy_keys.MARKER
        self.mounted = {str(self.legacy / role) for role in roles}

    def step(self, outcome: str) -> None:
        entry.legacy_step(
            outcome,
            root=self.legacy,
            vault=self.vault,
            flags=self.flags,
            is_mount=lambda path: path in self.mounted,
            sentence=lambda: "ZIN",
        )

    def copies(self) -> set[str]:
        return {p.name for p in self.legacy.rglob("*")} & set(VAULT_NAMES)


def test_the_moving_variant_wipes_marks_and_publishes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.installer.legacy_keys import ROLES

    places = LegacyPlaces(tmp_path, roles=ROLES)
    places.step("update")
    assert places.copies() == set()
    assert legacy_keys.flag_is_set(places.flag)
    out = capsys.readouterr().out
    # Counts and the sentence only, never a name of a key or a value.
    assert "ZIN" in out
    assert "made-up-value" not in out
    assert "master_key" not in out
    # At the next start, with the lines still there, it says it again and stays set.
    places.step("same")
    assert legacy_keys.flag_is_set(places.flag)
    assert "ZIN" in capsys.readouterr().out


def test_the_plain_file_leaves_the_flag_away(tmp_path: Path) -> None:
    places = LegacyPlaces(tmp_path)
    places.step("update")
    assert not legacy_keys.flag_is_set(places.flag)


def test_an_incomplete_vault_wipes_nothing(tmp_path: Path) -> None:
    from apps.installer.legacy_keys import ROLES

    places = LegacyPlaces(tmp_path, complete=False, roles=ROLES)
    before = places.copies()
    places.step("update")
    assert places.copies() == before
    assert not legacy_keys.flag_is_set(places.flag)


def test_an_adoption_has_no_old_role_volumes_to_wipe(tmp_path: Path) -> None:
    """A `./brievie` install keeps its keys in deploy/.env and never had role volumes; a
    nine-service install always has a recorded version, so its move is an update."""
    places = LegacyPlaces(tmp_path)
    places.step("adopt")
    assert legacy_keys.flag_is_set(places.flag)
    (tmp_path / "other").mkdir()
    other = LegacyPlaces(tmp_path / "other")
    other.step("update")
    assert not legacy_keys.flag_is_set(other.flag)


def test_an_adoption_with_an_incomplete_vault_is_not_marked(tmp_path: Path) -> None:
    places = LegacyPlaces(tmp_path, complete=False)
    places.step("adopt")
    assert not legacy_keys.flag_is_set(places.flag)


def test_a_wipe_that_fails_never_stops_the_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.installer.legacy_keys import ROLES

    places = LegacyPlaces(tmp_path, roles=ROLES[1:])
    # A link in place of a role directory: refused, said, and the start goes on.
    (tmp_path / "elsewhere").mkdir()
    (places.legacy / "api").symlink_to(tmp_path / "elsewhere")
    places.mounted.add(str(places.legacy / "api"))
    places.step("update")
    assert not legacy_keys.flag_is_set(places.flag)
    assert "not wiped" in capsys.readouterr().err


def test_the_wipe_sentence_is_dutch_and_names_the_volumes() -> None:
    text = entry.legacy_sentence()
    assert "sleutels" in text
    for volume in ("secrets-api", "secrets-keeper", "secrets-init", "secrets-intake"):
        assert volume in text


# --- PostgreSQL in the container: the start step (one container S 6.1 to 6.4) ---------------


def test_order_is_judge_lock_server_check_backup_ownership_claim_stop_drop() -> None:
    recorder = Recorder(check="outcome:update")
    entry.main([], ENVIRON, recorder.steps())
    order = [
        "key_step",
        "judge_volume",
        "postgres_directory",
        "lock",
        "start_server",
        "check",
        "backup:update",
        "ownership",
        "claim",
        "stop_server",
        "drop_capabilities",
        f"exec:{entry.SUPERVISOR}",
    ]
    assert [call for call in recorder.calls if call in order] == order
    assert recorder.states == ["outcome:update"]
    # The server is stopped once, before anything after the phases.
    assert recorder.calls.count("stop_server") == 1
    assert recorder.calls.index("stop_server") < recorder.calls.index("settings_copy")


@pytest.mark.parametrize(
    "code",
    [
        "pgdata_not_mounted",
        "pgdata_read_only",
        "pgdata_layout_unknown",
        "postgres_major_differs",
        "pgdata_owner_differs",
        "database_missing",
    ],
)
def test_refusal_before_server_starts_no_server(code: str) -> None:
    recorder = Recorder(volume=code)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == [f"refused:{code}"]
    assert f"say:{code}" in recorder.calls
    for step in ("postgres_directory", "lock", "start_server", "stop_server", "check", "claim"):
        assert step not in recorder.calls
    # Still the supervisor with idle services (S 18.3.7): no restart loop.
    assert recorder.calls[-2:] == ["drop_capabilities", f"exec:{entry.SUPERVISOR}"]


@pytest.mark.parametrize(
    "state", ["refused:jump_too_large", "refused:locale_missing", "failed:check"]
)
def test_check_refusal_stops_server_before_drop(state: str) -> None:
    recorder = Recorder(check=state)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == [state]
    assert "claim" not in recorder.calls
    assert "ownership" not in recorder.calls
    calls = recorder.calls
    assert calls.index("check") < calls.index("stop_server") < calls.index("drop_capabilities")
    assert calls.count("stop_server") == 1


def test_a_failed_back_up_stops_the_server_and_claims_nothing() -> None:
    recorder = Recorder(check="outcome:update", backup=False)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:backup"]
    assert "claim" not in recorder.calls
    assert recorder.calls.index("stop_server") < recorder.calls.index("drop_capabilities")


def _raise_sigterm() -> None:
    signal.raise_signal(signal.SIGTERM)


def test_sigterm_during_backup_thaws_and_stops_server() -> None:
    recorder = Recorder(check="outcome:update", in_backup=_raise_sigterm)
    assert entry.main([], ENVIRON, recorder.steps()) == 0
    calls = recorder.calls
    # The freeze of the check is lifted while the server still runs, then it stops fast.
    assert calls[calls.index("backup:update") :] == ["backup:update", "thaw", "stop_server"]
    assert not [c for c in calls if c.startswith("exec:")]
    assert "drop_capabilities" not in calls
    assert "idle" not in calls
    assert recorder.states == []


def test_sigterm_before_the_freeze_stops_the_server_without_a_thaw() -> None:
    recorder = Recorder(check="outcome:fresh")

    def ownership() -> bool:
        recorder.calls.append("ownership")
        _raise_sigterm()
        return True

    steps = dataclasses.replace(recorder.steps(), ownership=ownership)
    assert entry.main([], ENVIRON, steps) == 0
    assert "thaw" not in recorder.calls
    assert recorder.calls[-1] == "stop_server"
    assert not [c for c in recorder.calls if c.startswith("exec:")]


def test_sigterm_during_the_stop_lets_the_stop_finish_then_exits() -> None:
    recorder = Recorder(check="outcome:fresh", in_stop=_raise_sigterm)
    assert entry.main([], ENVIRON, recorder.steps()) == 0
    # Never a second, cut-short stop: the first one waits for PostgreSQL to be down.
    assert recorder.calls.count("stop_server") == 1
    assert "drop_capabilities" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("exec:")]


def test_a_second_signal_during_the_stop_step_is_ignored() -> None:
    def interrupt() -> None:
        signal.raise_signal(signal.SIGINT)

    recorder = Recorder(check="outcome:update", in_backup=_raise_sigterm, in_stop=interrupt)
    assert entry.main([], ENVIRON, recorder.steps()) == 0
    assert recorder.calls.count("thaw") == 1
    assert recorder.calls.count("stop_server") == 1


def test_sigterm_after_the_start_step_exits_without_the_supervisor() -> None:
    recorder = Recorder()
    steps = dataclasses.replace(recorder.steps(), addresses_flag=_raise_sigterm)
    assert entry.main([], ENVIRON, steps) == 0
    assert recorder.calls.count("stop_server") == 1
    assert not [c for c in recorder.calls if c.startswith("exec:")]


def test_a_one_off_stops_its_server_on_a_stop_signal() -> None:
    """Plan Task 7: a one-off's start-step server comes with entry's own stop handler (the
    paths are in test_one_oneoff.py); a stop ends it with a non-zero code."""
    recorder = Recorder()

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        _raise_sigterm()
        return 0

    steps = dataclasses.replace(recorder.steps(), run_command=run_command, ownership=lambda: True)
    assert entry.main(["manage", "check"], ENVIRON, steps) == 130
    assert recorder.calls.count("stop_server") == 1


def _real_phase(monkeypatch: pytest.MonkeyPatch, argv: list[str]) -> None:
    """`run_as` forks and execs `argv` itself (no s6-applyuidgid outside the image)."""

    def phase_command(
        process: str, _argv: Sequence[str], _environ: Mapping[str, str], **_options: object
    ) -> tuple[list[str], dict[str, str]]:
        return argv, {"PATH": "/usr/bin:/bin"}

    monkeypatch.setattr(entry, "phase_command", phase_command)


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="Linux reads the mask")
def test_a_phase_does_not_inherit_the_held_back_stop_signals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither the mask held during the fork nor PID 1's dispositions: an ignored SIGTERM
    would survive `execve`, a caught one would run PID 1's handler in the child."""
    out = tmp_path / "status"
    _real_phase(
        monkeypatch, ["/bin/sh", "-c", f"grep -E 'SigBlk|SigIgn' /proc/self/status > {out}"]
    )
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, signal.SIG_IGN)  # the autouse fixture gives pytest its own back
    before = signal.pthread_sigmask(signal.SIG_BLOCK, set())
    assert entry.run_as("init", ["x"], ENVIRON) == 0
    masks = {line.split(":")[0]: int(line.split()[1], 16) for line in out.read_text().splitlines()}
    assert set(masks) == {"SigBlk", "SigIgn"}
    for number in (signal.SIGTERM, signal.SIGINT):
        assert not masks["SigBlk"] & (1 << (number - 1))
        assert not masks["SigIgn"] & (1 << (number - 1))
        assert signal.getsignal(number) == signal.SIG_IGN  # the parent's own are left alone
    assert signal.pthread_sigmask(signal.SIG_BLOCK, set()) == before
    assert not entry.PHASE_CHILDREN


def test_sigterm_during_a_real_phase_ends_and_reaps_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _real_phase(monkeypatch, ["/bin/sleep", "30"])
    recorder = Recorder()
    seen: list[set[int]] = []
    main_thread = threading.main_thread().ident
    assert main_thread is not None

    def docker_stop() -> None:
        seen.append(set(entry.PHASE_CHILDREN))
        # To the waiting thread, as Docker's SIGTERM reaches the single-threaded PID 1.
        signal.pthread_kill(main_thread, signal.SIGTERM)

    def check(environ: Mapping[str, str]) -> str:
        recorder.calls.append("check")
        timer = threading.Timer(0.5, docker_stop)
        timer.start()
        try:
            entry.run_as("init", ["x"], environ)
        finally:
            timer.cancel()
        return "outcome:fresh"

    steps = dataclasses.replace(recorder.steps(), check=check)
    started = time.monotonic()
    assert entry.main([], ENVIRON, steps) == 0
    assert time.monotonic() - started < 10
    assert len(seen) == 1
    assert len(seen[0]) == 1
    for child in seen[0]:
        with pytest.raises(ChildProcessError):
            os.waitpid(child, os.WNOHANG)  # reaped
    assert not entry.PHASE_CHILDREN
    assert recorder.calls.count("stop_server") == 1
    assert "drop_capabilities" not in recorder.calls


def test_a_stop_after_an_unexpected_error_exits_quietly() -> None:
    recorder = Recorder()

    def broken(environ: Mapping[str, str]) -> str:
        raise OSError("the state file could not be prepared")

    def write_state(word: str) -> None:
        recorder.calls.append("write_state")
        _raise_sigterm()

    steps = dataclasses.replace(recorder.steps(), check=broken, write_state=write_state)
    with pytest.raises(SystemExit) as stopped:
        entry.main([], ENVIRON, steps)
    assert stopped.value.code == 0
    assert "idle" not in recorder.calls


class _StopWhileSaying(io.StringIO):
    """stderr that receives a SIGTERM while "stopped by" is written: the window between the
    error and the handler of the except branch (final review, traceback window)."""

    def write(self, text: str) -> int:
        if "stopped by" in text:
            _raise_sigterm()
        return super().write(text)


def test_a_stop_while_the_error_is_reported_exits_quietly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()

    def broken(environ: Mapping[str, str]) -> str:
        raise OSError("the state file could not be prepared")

    monkeypatch.setattr(sys, "stderr", _StopWhileSaying())
    steps = dataclasses.replace(recorder.steps(), check=broken)
    # `quiet_stop` is the first line of the except branch: exit 0, no traceback (no
    # StopRequested out of `main`), and no idle after the stop.
    with pytest.raises(SystemExit) as stopped:
        entry.main([], ENVIRON, steps)
    assert stopped.value.code == 0
    assert "idle" not in recorder.calls


def test_a_one_off_stopped_while_its_error_is_reported_is_not_a_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = Recorder()

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        raise OSError("the command could not start")

    monkeypatch.setattr(sys, "stderr", _StopWhileSaying())
    steps = dataclasses.replace(recorder.steps(), run_command=run_command, ownership=lambda: True)
    assert entry.main(["manage", "check"], ENVIRON, steps) == entry.STOPPED


def test_exception_stops_server_then_idles() -> None:
    recorder = Recorder()

    def broken(environ: Mapping[str, str]) -> str:
        recorder.calls.append("check")
        raise OSError("the state file could not be prepared")

    steps = dataclasses.replace(recorder.steps(), check=broken)
    assert entry.main([], ENVIRON, steps) == 1
    assert recorder.calls[-4:] == ["check", "stop_server", "write_state", "idle"]
    assert recorder.states == ["failed:entry"]
    assert "drop_capabilities" not in recorder.calls


def test_run_dir_postgresql_made_before_server(tmp_path: Path) -> None:
    recorder = Recorder()
    entry.main([], ENVIRON, recorder.steps())
    calls = recorder.calls
    assert calls.index("postgres_directory") < calls.index("start_server")

    owners: list[tuple[int, int]] = []

    def chown(descriptor: int, uid: int, gid: int) -> None:
        # The mode is set first (S 5.3: without CAP_FSETID a chmod after the chown loses
        # the set-group-id bit).
        assert stat.S_IMODE(os.fstat(descriptor).st_mode) == 0o2750
        owners.append((uid, gid))

    directory = tmp_path / "postgresql"
    entry.make_postgres_run_directory(directory, chown=chown)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o2750
    assert owners == [(ids.POSTGRES, ids.DB_GID)]
    assert entry.POSTGRES_RUN == database_server.SOCKET_DIR == Path("/run/postgresql")
    # Again on a directory that is there: the same result.
    entry.make_postgres_run_directory(directory, chown=chown)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o2750


def test_a_link_in_place_of_the_postgresql_run_directory_is_refused(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "postgresql").symlink_to(tmp_path / "elsewhere")
    # O_NOFOLLOW with O_DIRECTORY: ENOTDIR on Linux, ELOOP on macOS; never the link's target.
    with pytest.raises(OSError, match=r"Too many levels|Not a directory"):
        entry.make_postgres_run_directory(tmp_path / "postgresql", chown=lambda *_: None)


def test_a_run_directory_that_cannot_be_made_is_a_database_failure() -> None:
    recorder = Recorder()

    def refuse() -> None:
        raise OSError("read-only")

    steps = dataclasses.replace(recorder.steps(), postgres_directory=refuse)
    entry.main([], ENVIRON, steps)
    assert recorder.states == ["failed:database"]
    assert "lock" not in recorder.calls
    assert "start_server" not in recorder.calls


def test_revision_2_is_compose_too_old_one(capsys: pytest.CaptureFixture[str]) -> None:
    from apps.updates import gate

    assert entry.revision_refusal(2, entry.accepted_revisions()) == "compose_too_old"
    assert gate.reason_code("compose_too_old", entry.LAYOUT) == "compose_too_old_one"
    entry.say("compose_too_old", {"BRIEVIE_VERSION": "0.7.0"})
    sentence = capsys.readouterr().err
    assert "brievie.com/nl/install" in sentence
    assert "postgres" in sentence
    assert "Er is niets veranderd." in sentence


@pytest.mark.parametrize("name", ["BRIEVIE_DATABASE_URL", "BRIEVIE_DATABASE_URL_FILE"])
def test_external_database_url_refused(name: str) -> None:
    recorder = Recorder()
    environ = {**ENVIRON, name: "postgres://brievie@db.example:5432/brievie"}
    entry.main([], environ, recorder.steps())
    assert recorder.states == ["refused:external_database_unsupported"]
    assert "say:external_database_unsupported" in recorder.calls
    # Judged before anything is made: no key, no lock, no server.
    for step in ("key_step", "judge_volume", "lock", "start_server"):
        assert step not in recorder.calls
    assert recorder.calls[-1] == f"exec:{entry.SUPERVISOR}"


def test_an_empty_external_database_url_is_not_set() -> None:
    recorder = Recorder()
    entry.main([], {**ENVIRON, "BRIEVIE_DATABASE_URL": " "}, recorder.steps())
    assert recorder.states == ["outcome:fresh"]


def test_database_in_use_refused_without_waiting(tmp_path: Path) -> None:
    recorder = Recorder(lock_error=database_server.DatabaseInUseError("database_in_use"))
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["refused:database_in_use"]
    assert "say:database_in_use" in recorder.calls
    assert "start_server" not in recorder.calls
    assert "check" not in recorder.calls

    # The real lock answers at once while another description holds it (no wait, no retry).
    lock = tmp_path / "brievie.lock"
    held = database_server.take_lock(lock)
    try:
        began = time.monotonic()
        with pytest.raises(database_server.DatabaseInUseError):
            database_server.take_lock(lock)
        assert time.monotonic() - began < 1.0
    finally:
        os.close(held)


def test_an_old_database_running_is_refused_and_the_lock_released() -> None:
    recorder = Recorder(start_error=database_server.OldDatabaseRunningError("x"))
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["refused:old_database_running"]
    assert "say:old_database_running" in recorder.calls
    assert "check" not in recorder.calls
    # stop_server also lets go of a lock that no server took over.
    assert recorder.calls.index("start_server") < recorder.calls.index("stop_server")


@pytest.mark.parametrize(
    "error", [database_server.DatabaseStartError("database"), OSError("initdb could not start")]
)
def test_a_server_that_does_not_start_is_a_database_failure(error: Exception) -> None:
    recorder = Recorder(start_error=error)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:database"]
    assert "check" not in recorder.calls
    assert "stop_server" in recorder.calls


def test_a_claim_that_cannot_be_written_is_failed_claim() -> None:
    recorder = Recorder(claim_error=OSError("read-only"))
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:claim"]
    assert "legacy:fresh" not in recorder.calls
    assert recorder.calls.index("claim") < recorder.calls.index("stop_server")
    assert "write_environments" not in recorder.calls


def test_a_stop_that_fails_is_a_database_failure() -> None:
    recorder = Recorder(stop_error=database_server.DatabaseStartError("database"))
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.states == ["failed:database"]
    assert "write_environments" not in recorder.calls
    assert recorder.calls[-1] == f"exec:{entry.SUPERVISOR}"


def test_whether_brievie_data_exists_is_read_before_the_key_step() -> None:
    """Sampled once, before anything of the start is written."""
    recorder = Recorder(has_data=True)
    entry.main([], ENVIRON, recorder.steps())
    assert recorder.calls.index("brievie_data") < recorder.calls.index("key_step")
    assert recorder.judged_with == [True]


def _data_places(tmp_path: Path) -> tuple[Path, Path, Path]:
    config, documents, pgroot = tmp_path / "config", tmp_path / "documents", tmp_path / "pg"
    for path in (config, documents, pgroot):
        path.mkdir()
    return config, documents, pgroot


def _data(config: Path, documents: Path) -> bool:
    return entry.brievie_data_exists(config=config, documents=documents)


def test_brievie_data_is_the_marker_or_a_document_never_the_keys(tmp_path: Path) -> None:
    config, documents, _pgroot = _data_places(tmp_path)
    (config / "installation-id").write_text("ab" * 16 + "\n")
    assert _data(config, documents) is False  # the key step's id alone is no lost database
    (documents / "ab").mkdir()
    assert _data(config, documents) is False  # an empty folder is no letter
    (documents / "ab" / "page-1.sealed").write_bytes(b"sealed")
    assert _data(config, documents) is True
    (documents / "ab" / "page-1.sealed").unlink()
    (config / database_server.MARKER).write_text("18\n")
    assert _data(config, documents) is True


def test_the_judgement_of_brievie_data_is_pure() -> None:
    judge = database_server.has_brievie_data
    assert judge(marker=False, documents=False) is False
    assert judge(marker=True, documents=False) is True
    assert judge(marker=False, documents=True) is True


def test_an_unreadable_documents_tree_counts_as_data(tmp_path: Path) -> None:
    config, documents, _pgroot = _data_places(tmp_path)
    (documents / "ab").mkdir()
    (documents / "ab").chmod(0)
    try:
        if os.access(documents / "ab", os.R_OK):
            pytest.skip("root reads everything")
        assert _data(config, documents)
    finally:
        (documents / "ab").chmod(0o700)


# --- the marker of a cluster on a start (one container S 6.1) ------------------------------


class FakeServer:
    """The start-step server: started, and stopped by closing the lock it was handed."""

    def __init__(self, descriptor: int) -> None:
        self.descriptor = descriptor

    def __enter__(self) -> "FakeServer":
        return self

    def stop(self) -> None:
        os.close(self.descriptor)


def _made_cluster(root: Path) -> None:
    pgdata = root / "18" / "docker"
    pgdata.mkdir(parents=True, mode=0o700)
    pgdata.chmod(0o700)
    (pgdata / "PG_VERSION").write_text("18\n")
    (pgdata / "postgresql.conf").write_text("#listen_addresses = 'localhost'\n")


def _failed_initdb(root: Path) -> None:
    raise database_server.DatabaseStartError("database")


def _start_step(
    tmp_path: Path, initdb: Callable[[Path], None] = _made_cluster
) -> entry.StartStepDatabase:
    database = entry.StartStepDatabase(
        pgroot=tmp_path / "pg",
        config=tmp_path / "config",
        initdb=initdb,
        marker_owner=OWNER,
        server=FakeServer,
    )
    database._lock = os.open(tmp_path / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    return database


def _run_start(database: entry.StartStepDatabase) -> None:
    try:
        database.start()
    finally:
        database.stop()


def _judge(tmp_path: Path, *, writable: bool = True) -> str:
    return database_server.judge_volume(
        tmp_path / "pg",
        has_brievie_data=_data(tmp_path / "config", tmp_path / "documents"),
        is_mount=lambda _path: True,
        writable=lambda _path: writable,
        uid=os.getuid(),
    )


def _first_start_wrote_its_keys(tmp_path: Path) -> None:
    _data_places(tmp_path)
    (tmp_path / "config" / "installation-id").write_text("ab" * 16 + "\n")


def test_a_refused_first_start_starts_again_on_the_same_files(tmp_path: Path) -> None:
    """A first start refused `pgdata_read_only` wrote its keys and installation id, no
    cluster; the next start on the same files makes the cluster and is no lost database."""
    _first_start_wrote_its_keys(tmp_path)
    assert _judge(tmp_path, writable=False) == "pgdata_read_only"
    assert _judge(tmp_path) == ""
    _run_start(_start_step(tmp_path))
    assert (tmp_path / "pg" / "18" / "docker" / "PG_VERSION").exists()
    assert (tmp_path / "config" / database_server.MARKER).exists()
    assert _judge(tmp_path) == ""


def test_a_first_initdb_that_failed_starts_again_on_the_same_files(tmp_path: Path) -> None:
    """`failed:database` before the temporary directory: no marker, so the next start is a
    first start again."""
    _first_start_wrote_its_keys(tmp_path)
    with pytest.raises(database_server.DatabaseStartError):
        _run_start(_start_step(tmp_path, _failed_initdb))
    assert not (tmp_path / "config" / database_server.MARKER).exists()
    assert _judge(tmp_path) == ""
    _run_start(_start_step(tmp_path))
    assert (tmp_path / "config" / database_server.MARKER).exists()


def test_a_cluster_the_start_made_is_claimed_before_the_server_starts(tmp_path: Path) -> None:
    """A kill after `initdb` and before the claim step must be a normal restart: the fresh
    cluster holds the claim line (and the marker) when `start` returns, so a postmaster.pid an
    early kill left is judged Brievie's (`judge_pid_file`, `claimed`)."""
    _first_start_wrote_its_keys(tmp_path)
    pgdata = tmp_path / "pg" / "18" / "docker"
    seen: list[bool] = []

    def server(descriptor: int) -> FakeServer:
        seen.append(database_server.is_claimed(pgdata))
        return FakeServer(descriptor)

    database = entry.StartStepDatabase(
        pgroot=tmp_path / "pg",
        config=tmp_path / "config",
        initdb=_made_cluster,
        marker_owner=OWNER,
        server=server,
    )
    database._lock = os.open(tmp_path / "lock", os.O_RDWR | os.O_CREAT, 0o600)
    _run_start(database)
    assert seen == [True]
    assert database_server.is_claimed(pgdata)
    assert (tmp_path / "config" / database_server.MARKER).exists()
    pid = database_server.PidFile("", "")
    assert database_server.judge_pid_file(pid, claimed=True) == "remove_then_start"


def test_a_cluster_that_is_not_claimable_stops_the_start_without_a_marker(
    tmp_path: Path,
) -> None:
    _first_start_wrote_its_keys(tmp_path)

    def cluster_without_conf(root: Path) -> None:
        _made_cluster(root)
        (root / "18" / "docker" / "postgresql.conf").unlink()

    with pytest.raises(database_server.DatabaseStartError):
        _run_start(_start_step(tmp_path, cluster_without_conf))
    assert not (tmp_path / "config" / database_server.MARKER).exists()


def test_a_cluster_found_is_not_claimed_by_the_start(tmp_path: Path) -> None:
    """Only a cluster the start made is claimed at once; a found one waits for the gate."""
    _first_start_wrote_its_keys(tmp_path)
    _made_cluster(tmp_path / "pg")

    def no_initdb(root: Path) -> None:
        raise AssertionError("an existing cluster is never made again")

    _run_start(_start_step(tmp_path, no_initdb))
    assert not database_server.is_claimed(tmp_path / "pg" / "18" / "docker")


def test_the_marker_next_to_an_empty_volume_is_a_lost_database(tmp_path: Path) -> None:
    _first_start_wrote_its_keys(tmp_path)
    (tmp_path / "config" / database_server.MARKER).write_text("18\n")
    assert _judge(tmp_path) == "database_missing"


def test_a_letter_without_the_marker_next_to_an_empty_volume_is_a_lost_database(
    tmp_path: Path,
) -> None:
    _data_places(tmp_path)
    (tmp_path / "documents" / "page-1.sealed").write_bytes(b"sealed")
    assert _judge(tmp_path) == "database_missing"


def test_a_cluster_of_before_the_marker_gets_it_on_its_first_good_start(tmp_path: Path) -> None:
    _first_start_wrote_its_keys(tmp_path)
    _made_cluster(tmp_path / "pg")

    def no_initdb(root: Path) -> None:
        raise AssertionError("an existing cluster is never made again")

    _run_start(_start_step(tmp_path, no_initdb))
    marker = tmp_path / "config" / database_server.MARKER
    # Not before the gate: a refused start leaves the volume as it was (S 6.2, one-orphan).
    assert not marker.exists()
    entry.mark_cluster(pgroot=tmp_path / "pg", config=tmp_path / "config", owner=OWNER)
    assert marker.read_text() == "18\n"
    assert stat.S_IMODE(marker.lstat().st_mode) == 0o400
    assert [p.name for p in (tmp_path / "config").iterdir() if p.name.startswith(".")] == []
    entry.mark_cluster(pgroot=tmp_path / "pg", config=tmp_path / "config", owner=OWNER)
    assert marker.read_text() == "18\n"  # there already: left as it is


def test_the_claim_step_writes_the_claim_then_the_marker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(database_server, "write_claim", lambda _path: calls.append("claim"))
    monkeypatch.setattr(entry, "mark_cluster", lambda: calls.append("marker"))
    entry.claim_step()
    assert calls == ["claim", "marker"]


def test_a_marker_that_cannot_be_written_stops_the_start(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    _data_places(tmp_path)
    (tmp_path / "config").rmdir()
    (tmp_path / "config").symlink_to(tmp_path / "documents")
    with pytest.raises(database_server.DatabaseStartError):
        _run_start(_start_step(tmp_path))
    assert list((tmp_path / "documents").iterdir()) == []
    err = capfd.readouterr().err
    assert "niet opschrijven dat er een database is" in err
    assert str(tmp_path) not in err


@pytest.mark.parametrize("failing", ["fchown", "replace"])
def test_a_marker_write_that_fails_leaves_no_temporary_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    config = tmp_path / "config"
    config.mkdir()

    def broken(*_args: object, **_kwargs: object) -> None:
        raise OSError("refused")

    monkeypatch.setattr(os, failing, broken)  # only while the marker is written
    with pytest.raises(OSError, match="refused"):
        database_server.write_marker(config, owner=OWNER)
    assert list(config.iterdir()) == []


def test_the_database_refusals_have_their_sentences(capsys: pytest.CaptureFixture[str]) -> None:
    for code in (
        "pgdata_read_only",
        "pgdata_layout_unknown",
        "pgdata_owner_differs",
        "database_missing",
        "database_in_use",
        "old_database_running",
        "external_database_unsupported",
        "postgres_major_differs",
    ):
        entry.say(code, {})
        text = capsys.readouterr().err
        assert text.strip() != code, code
        assert "Er is niets veranderd." in text, code


# --- the supervised PostgreSQL (one container S 6.3, S 6.4) --------------------------------


def become_postgres(tmp_path: Path, text: str) -> tuple[list[Mapping[str, str]], list[list[str]]]:
    state = tmp_path / "state"
    if text:
        entry.write_state(text, state)
    started: list[Mapping[str, str]] = []
    idled: list[list[str]] = []

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        idled.append(argv)
        assert environment == {}

    entry.become(
        "postgres",
        ["/usr/lib/postgresql/18/bin/postgres"],
        state=state,
        root=tmp_path / "none",
        lists=LISTS,
        execve=execve,
        database=started.append,
    )
    return started, idled


@pytest.mark.parametrize("text", ["outcome:fresh", "outcome:same", "outcome:update", READY])
def test_postgres_runs_on_an_outcome_or_ready(tmp_path: Path, text: str) -> None:
    started, idled = become_postgres(tmp_path, text)
    assert started == [{"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8"}]
    assert not idled


@pytest.mark.parametrize(
    "text",
    [
        "refused:database_in_use",
        "refused:compose_too_old_one",
        "failed:database",
        "failed:backup",
        "",
    ],
)
def test_postgres_runs_only_on_outcome_or_ready(tmp_path: Path, text: str) -> None:
    started, idled = become_postgres(tmp_path, text)
    assert not started
    argv = idled[0]
    # Nothing of uid 999 after a refusal (S 18.4): the idle runs as nobody, no table row.
    assert argv[:7] == [entry.APPLYUIDGID, "-u", "65534", "-g", "65534", "-G", "65534"]
    assert argv[-2:] == list(entry.IDLE)
    assert str(ids.POSTGRES) not in argv
    assert entry.NOBODY not in {row.uid for row in ids.PROCESSES.values()}


def exec_database(
    events: list[str], *, lock: Callable[[Path], int], clear: Callable[[Path], None]
) -> list[tuple[str, list[str], dict[str, str]]]:
    seen: list[tuple[str, list[str], dict[str, str]]] = []

    def execve(path: str, argv: list[str], environment: dict[str, str]) -> None:
        events.append("exec")
        seen.append((path, argv, environment))

    entry.exec_database(
        {"PATH": "/bin", "LANG": "C"},
        drop=lambda uid, gid: events.append(f"drop:{uid}:{gid}"),
        lock=lock,
        clear=clear,
        execve=execve,
        chdir=lambda path: events.append(f"chdir:{path}"),
    )
    return seen


def test_postgres_run_execs_postmaster() -> None:
    events: list[str] = []

    def lock(path: Path) -> int:
        events.append("lock")
        assert path == database_server.LOCK
        return 9

    def clear(path: Path) -> None:
        events.append("clear")
        assert path == database_server.PGDATA

    seen = exec_database(events, lock=lock, clear=clear)
    # Uid 999 first (the supervisor cannot open the lock file), then the lock, then the
    # pid file judged under the lock, then the postmaster itself.
    assert events == ["drop:999:999", "lock", "clear", "chdir:/", "exec"]
    path, argv, environment = seen[0]
    assert argv == database_server.postgres_argv()
    assert path == argv[0]
    assert environment == {"PATH": "/bin", "LANG": "C"}


@pytest.mark.parametrize(
    "error",
    [
        database_server.DatabaseInUseError("database_in_use"),
        database_server.OldDatabaseRunningError("old_database_running"),
    ],
)
def test_postgres_refused_by_the_lock_or_the_pid_file_exits_1_and_never_execs(
    error: database_server.DatabaseServerError,
) -> None:
    events: list[str] = []

    def lock(path: Path) -> int:
        raise error

    with pytest.raises(SystemExit) as caught:
        exec_database(events, lock=lock, clear=lambda path: None)
    assert caught.value.code == 1
    assert "exec" not in events


def test_a_held_lock_logs_one_short_line_not_the_sentence(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """s6 retries every second while a left-over backend holds the lock; that recovers by
    itself, so the log gets a code, not the advice to stop something."""

    def lock(path: Path) -> int:
        raise database_server.DatabaseInUseError("database_in_use")

    with pytest.raises(SystemExit):
        exec_database([], lock=lock, clear=lambda path: None)
    assert capsys.readouterr().err == "brievie: refused:database_in_use\n"


def test_postgres_that_cannot_open_its_lock_exits_1() -> None:
    def lock(path: Path) -> int:
        raise PermissionError(13, "no")

    with pytest.raises(SystemExit) as caught:
        exec_database([], lock=lock, clear=lambda path: None)
    assert caught.value.code == 1


def test_a_refusal_of_the_file_names_the_images_version_without_brievie_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Task 9 (one-gate): the brievie image sets no BRIEVIE_VERSION, so `compose_too_new`
    said "versie ?". The version now comes from the image's release.json."""
    release = tmp_path / "release.json"
    release.write_text('{"format": 1, "version": "0.7.3", "min_upgrade_from": "0.6.0"}')
    monkeypatch.setattr(entry, "IMAGE_RELEASE", release)
    entry.say("compose_too_new", {})
    sentence = capsys.readouterr().err
    assert "versie 0.7.3" in sentence
    assert "?" not in sentence
    assert entry.image_version(tmp_path / "missing.json") == ""
    release.write_text('{"version": "../x"}')
    assert entry.image_version(release) == ""
