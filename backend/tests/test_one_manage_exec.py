"""`brievie-manage` (one container S 10.1, owner decision E2): management commands inside the
running container, by `docker compose exec brievie brievie-manage <command> ...`.

A closed list, each command bound to the process whose identity it borrows; refused before
the state is `ready`; the command runs with that process's environment file, uid, gid and
groups and no capability at all. Files only under `tmp_path`; every step that would change an
id or a capability, or start a process, is a recording fake here (CI's `one-stack` runs the
real one in the image).
"""

import dataclasses
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from apps.common import ids
from apps.installer import entry, manage_exec, oneoff
from apps.installer.state import READY

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "deploy" / "brievie" / "brievie-manage"

PLANTED_SECRET = "planted-manage-secret-0123456789"
PLANTED_EMAIL = "planted-person@example.invalid"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


class Fake:
    """The steps of `manage_exec.main`, recorded in order."""

    def __init__(self, *, state: str = READY, code: int = 0) -> None:
        self.state = state
        self.code = code
        self.calls: list[str] = []
        self.said: list[str] = []
        self.logged: list[str] = []
        self.spawned: list[tuple[list[str], dict[str, str]]] = []
        self.environment = {
            "DJANGO_SETTINGS_MODULE": "brievie.settings",
            "BRIEVIE_BACKUP_REST_PASSWORD": PLANTED_SECRET,
            "BRIEVIE_MASTER_KEY_FILE": "/run/brievie/keys/api/master_key",
        }

    def steps(self) -> manage_exec.Steps:
        def read_state(path: Path) -> str:
            self.calls.append("read_state")
            return self.state

        def read_environment(process: str) -> dict[str, str]:
            self.calls.append(f"environment:{process}")
            return dict(self.environment)

        def set_groups(gid: int, groups: tuple[int, ...]) -> None:
            self.calls.append(f"groups:{gid}:{','.join(str(g) for g in groups)}")

        def drop_bounding_set() -> None:
            self.calls.append("bounding")

        def set_uid(uid: int) -> None:
            self.calls.append(f"uid:{uid}")

        def drop_capabilities(keep: frozenset[int]) -> None:
            self.calls.append(f"drop:{sorted(keep)}")

        def spawn(argv: list[str], environment: dict[str, str], prepare: Callable[[], None]) -> int:
            self.calls.append("spawn")
            self.spawned.append((argv, environment))
            prepare()  # in the child, before the exec
            self.calls.append("exec")
            return self.code

        def say(code: str) -> None:
            self.calls.append(f"say:{code}")
            self.said.append(code)

        def log(line: str) -> None:
            self.logged.append(line)

        return manage_exec.Steps(
            read_state=read_state,
            read_environment=read_environment,
            set_groups=set_groups,
            drop_bounding_set=drop_bounding_set,
            set_uid=set_uid,
            drop_capabilities=drop_capabilities,
            spawn=spawn,
            say=say,
            log=log,
        )


def test_the_commands_are_exactly_the_table_of_s_10_1() -> None:
    # `sweep_storage` reads every page path as the back-up role (BYPASSRLS, sweep.py): only
    # the keeper's uid maps to it, and the keeper is in group `data` (the documents tree).
    assert manage_exec.COMMANDS == {
        "reset_password": "api",
        "prepare_setup_token": "api",
        "set_server_admin": "api",
        "configure_ai": "api",
        "backup_init": "keeper",
        "backup_status": "keeper",
        "sweep_storage": "keeper",
    }


@pytest.mark.parametrize(
    "state", ["", "outcome:fresh", "outcome:update", "refused:database_in_use", "failed:database"]
)
def test_manage_exec_refuses_before_ready(state: str) -> None:
    fake = Fake(state=state)
    assert manage_exec.main(["reset_password", "--email", PLANTED_EMAIL], steps=fake.steps()) == 1
    assert fake.said == ["brievie_not_ready"]
    assert fake.calls == ["read_state", "say:brievie_not_ready"]
    assert fake.spawned == []


def test_the_state_is_read_from_the_file_of_the_start(tmp_path: Path) -> None:
    state = tmp_path / "state"
    fake = Fake()
    steps = dataclasses.replace(fake.steps(), read_state=entry.read_state)
    assert manage_exec.main(["backup_status"], state, steps) == 1  # no file: still starting
    assert fake.said == ["brievie_not_ready"]
    entry.write_state("outcome:update", state)
    assert manage_exec.main(["backup_status"], state, steps) == 1
    entry.write_state(READY, state)
    assert manage_exec.main(["backup_status"], state, steps) == 0
    assert fake.said == ["brievie_not_ready", "brievie_not_ready"]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["migrate"],
        ["shell", "-c", "print(1)"],
        ["dbshell"],
        ["restore_install", "--replace"],
        ["database", "--release"],
        ["import-keys", "/import/env"],
        ["ownership"],
        ["manage", "reset_password"],
        ["reset_password_x"],
        ["../reset_password"],
        ["RESET_PASSWORD"],
        ["--settings=x", "reset_password"],
    ],
)
def test_manage_exec_refuses_unlisted_command(argv: list[str]) -> None:
    fake = Fake()
    assert manage_exec.main(argv, steps=fake.steps()) == 2
    assert fake.said == ["command_not_listed"]
    assert fake.spawned == []
    assert not [c for c in fake.calls if c.startswith("environment:")]


@pytest.mark.parametrize(("command", "process"), sorted(manage_exec.COMMANDS.items()))
def test_manage_exec_becomes_the_listed_process(command: str, process: str) -> None:
    """S 10.1: what `run-as` does for a service. The process's environment file (root reads
    it), its gid and groups, the bounding set emptied while still root (through SETPCAP),
    then its uid, then every capability dropped (`drop_capabilities(frozenset())`), and only
    then the exec of manage.py with the command."""
    fake = Fake(code=7)
    row = ids.PROCESSES[process]
    argv = [command, "--example", "value"]
    assert manage_exec.main(argv, steps=fake.steps()) == 7
    assert fake.calls == [
        "read_state",
        f"environment:{process}",
        "spawn",
        f"groups:{row.gid}:{','.join(str(g) for g in (row.gid, *row.groups))}",
        "bounding",
        f"uid:{row.uid}",
        "drop:[]",
        "exec",
    ]
    assert fake.spawned == [([oneoff.PYTHON, oneoff.MANAGE, *argv], fake.environment)]
    # Never root, never another process's ids.
    assert row.uid != 0
    assert row.gid != 0


def test_backup_init_new_disk_reaches_the_keepers_command() -> None:
    """`docker compose exec brievie brievie-manage backup_init --new-disk`: the flag reaches
    manage.py as the keeper (Synology test of 0.9.8, K2)."""
    fake = Fake(code=0)
    assert manage_exec.main(["backup_init", "--new-disk"], steps=fake.steps()) == 0
    assert fake.spawned == [
        ([oneoff.PYTHON, oneoff.MANAGE, "backup_init", "--new-disk"], fake.environment)
    ]
    assert "environment:keeper" in fake.calls


AI_KEY = "BRIEVIE_AI_API_KEY"


@pytest.mark.parametrize("command", sorted(manage_exec.COMMANDS))
def test_only_the_ai_key_of_the_caller_reaches_only_configure_ai(
    command: str, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    """`docker compose exec -e BRIEVIE_AI_API_KEY brievie brievie-manage configure_ai ...`."""
    from apps.pipeline.management.commands.configure_ai import KEY_VARIABLE

    assert KEY_VARIABLE == AI_KEY
    monkeypatch.setenv(AI_KEY, PLANTED_SECRET)
    monkeypatch.setenv("DJANGO_SETTINGS_MODULE", "planted.settings")
    monkeypatch.setenv("BRIEVIE_PLANTED", "planted")
    fake = Fake()

    assert manage_exec.main([command], steps=fake.steps()) == 0

    [(argv, environment)] = fake.spawned
    extra = {AI_KEY: PLANTED_SECRET} if command == "configure_ai" else {}
    assert environment == {**fake.environment, **extra}
    # In the environment only: no argument, no log line, no output.
    assert argv == [oneoff.PYTHON, oneoff.MANAGE, command]
    out, err = capfd.readouterr()
    assert PLANTED_SECRET not in "".join([out, err, *fake.logged])


def test_an_empty_ai_key_is_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(AI_KEY, "")
    fake = Fake()

    assert manage_exec.main(["configure_ai"], steps=fake.steps()) == 0

    assert fake.spawned[0][1] == fake.environment


def test_the_borrowed_groups_include_db_for_every_command() -> None:
    """Peer authentication as that process's role: the socket is for group `db` only."""
    for process in set(manage_exec.COMMANDS.values()):
        assert ids.DB_GID in ids.PROCESSES[process].groups


def test_manage_exec_prints_no_value(capfd: pytest.CaptureFixture[str]) -> None:
    """Output goes to the terminal; the log line holds the command name, the process and the
    exit code, never an argument (an e-mail address) or a value of the environment."""
    for state, argv in (
        (READY, ["reset_password", "--email", PLANTED_EMAIL]),
        (READY, ["shell", "-c", PLANTED_SECRET]),
        ("outcome:update", ["set_server_admin", "--email", PLANTED_EMAIL]),
    ):
        fake = Fake(state=state)
        steps = dataclasses.replace(fake.steps(), say=manage_exec.say)
        manage_exec.main(argv, steps=steps)
        out, err = capfd.readouterr()
        for text in (out, err, *fake.logged):
            assert PLANTED_SECRET not in text
            assert PLANTED_EMAIL not in text
        if state == READY and argv[0] in manage_exec.COMMANDS:
            assert fake.logged == ["brievie-manage: reset_password as api, exit 0"]
        else:
            assert fake.logged == []
            assert err.strip()  # a sentence


def test_the_refusals_have_dutch_sentences(capfd: pytest.CaptureFixture[str]) -> None:
    manage_exec.say("brievie_not_ready")
    err = capfd.readouterr().err
    assert "brievie_not_ready" in err
    assert "Er is niets veranderd." in err
    manage_exec.say("command_not_listed")
    err = capfd.readouterr().err
    assert "command_not_listed" in err
    for command in manage_exec.COMMANDS:
        assert command in err


def test_an_unreadable_environment_runs_nothing() -> None:
    fake = Fake()

    def broken(process: str) -> dict[str, str]:
        raise entry.EnvironmentListError(f"the environment file of {process} cannot be opened")

    steps = dataclasses.replace(fake.steps(), read_environment=broken)
    assert manage_exec.main(["backup_status"], steps=steps) == 1
    assert fake.spawned == []


# --- the real child, without an id change (the tests are not root) -----------------------------


@pytest.fixture
def _no_stop_handlers() -> Iterator[None]:
    import signal

    saved = {number: signal.getsignal(number) for number in (signal.SIGTERM, signal.SIGINT)}
    yield
    for number, handler in saved.items():
        signal.signal(number, handler)


@pytest.mark.usefixtures("_no_stop_handlers")
def test_the_real_spawn_runs_prepare_in_the_child_and_returns_the_code(tmp_path: Path) -> None:
    marker = tmp_path / "prepared"

    def prepare() -> None:
        marker.write_text(str(os.getpid()))

    code = manage_exec.spawn(["/bin/sh", "-c", "exit 4"], {"PATH": "/usr/bin:/bin"}, prepare)
    assert code == 4
    assert int(marker.read_text()) != os.getpid()  # in the child, not here
    assert not entry.PHASE_CHILDREN


@pytest.mark.usefixtures("_no_stop_handlers")
def test_a_child_that_cannot_become_the_process_never_execs(tmp_path: Path) -> None:
    ran = tmp_path / "ran"

    def prepare() -> None:
        raise OSError("capset refused")

    code = manage_exec.spawn(["/bin/sh", "-c", f"touch {ran}"], {"PATH": "/usr/bin:/bin"}, prepare)
    assert code == manage_exec.NOT_BECOME
    assert not ran.exists()


@pytest.mark.skipif(sys.platform != "linux", reason="capabilities are Linux only")
def test_without_setpcap_the_bounding_set_is_refused_not_kept() -> None:
    """The container gives SETPCAP (S 12.1); without it in the effective set the bounding set
    cannot be emptied, and a command never runs with the container's bounding set."""
    status = entry._status()
    if int(status["CapEff"], 16) >> entry.CAP_SETPCAP & 1:
        pytest.skip("this test runs with CAP_SETPCAP")
    with pytest.raises(OSError, match="CAP_SETPCAP"):
        manage_exec.drop_bounding_set()


def test_the_script_is_manage_exec_under_python_minus_i() -> None:
    assert SCRIPT.stat().st_mode & 0o111
    text = SCRIPT.read_text()
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert 'sys.path.insert(0, "/app")' in text
    assert "from apps.installer.manage_exec import main" in text
    assert "sys.exit(main(sys.argv[1:]))" in text


def test_the_image_installs_it_root_owned_0755() -> None:
    dockerfile = (ROOT / "deploy" / "Dockerfile.brievie").read_text()
    assert (
        "install -o root -g root -m 0755 /app/deploy/brievie/brievie-manage "
        "/usr/local/bin/brievie-manage"
    ) in dockerfile


def test_one_stack_runs_brievie_manage_after_the_steps_with_the_cookie_jar() -> None:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    block = ci.split("\n  one-stack:\n", 1)[1].split("\n  one-oldest:\n", 1)[0]
    call = '.github/scripts/one-check.sh manage "$($COMPOSE ps -q brievie)"'
    assert call in block
    assert block.index('routes-check.sh session "$RUNNER_TEMP/jar"') < block.index(call)
    assert block.index("one-check.sh proof") < block.index(call)
    check = (ROOT / ".github" / "scripts" / "one-check.sh").read_text()
    # Up to the next function: the Python inside it closes a dict with `}` at a line's start.
    function = check.split("\nbrievie_manage() {\n", 1)[1].split("\n}\n\nscan() {\n", 1)[0]
    assert function.rstrip().endswith(
        'passed "brievie-manage reset_password works as the api\'s uid with no capability"'
    )
    for needle in (
        "brievie_not_ready",
        "command_not_listed",
        "brievie-manage reset_password --email",
        "brievie-manage backup_status",
        "brievie-manage sweep_storage",
        "brievie-manage set_server_admin",
        "brievie-manage configure_ai",
        "brievie-manage backup_init",
        '"CapBnd": "0" * 16',
        '"NoNewPrivs": "1"',
        "::add-mask::$password",
        'grep -qF "$password"',
    ):
        assert needle in function, needle


def test_a_command_killed_by_a_signal_exits_as_a_shell_says_it() -> None:
    """`run_child` gives -<signal> for a child killed by a signal; brievie-manage exits
    128 + signal (130 for a Ctrl-C), never `sys.exit(-2)` (254), and logs that code."""
    fake = Fake(code=-2)
    assert manage_exec.main(["backup_status"], steps=fake.steps()) == 130
    assert fake.logged == ["brievie-manage: backup_status as keeper, exit 130"]
