"""`brievie-manage`: management commands on a running server (one container S 10.1, owner
decision E2).

`docker compose exec brievie brievie-manage reset_password --email <adres>` runs
`/usr/local/bin/brievie-manage` (Python `-I`) as root, with the container's capabilities (at
most the seven of the compose file) and `no_new_privs`; it never goes through `entry`. It:

1. refuses unless this start's state is `ready` (`brievie_not_ready`): before that, the
   database and the environments of the processes are not there, or a refused start idles;
2. accepts only the commands of `COMMANDS`, each bound to the process whose identity it
   borrows (`command_not_listed` for anything else, `restore_install` and the other one-offs
   included: they replace data or keys and run with Brievie stopped, `apps.installer.oneoff`);
3. does for the command what `run-as` does for a service, in a child: the process's
   environment from `/run/brievie/env/<process>` (root reads it; its key files are those in
   `/run/brievie/keys/<process>`), its gid and groups, the bounding set emptied while still
   root (through `CAP_SETPCAP`), its uid, then every capability dropped; then
   `exec manage.py <command> ...`. So a command does exactly what that process can, through
   peer authentication as that process's role, and no more. One value may come from the
   caller's own environment (`docker compose exec -e <name>`): that of `FROM_CALLER`.

Output goes to the terminal. The container's log gets one line per call: the command's name,
the process and the exit code, never an argument (an e-mail address) or a value.

Importable without Django (`apps.installer.entry` is): only a refusal's sentence loads it.
"""

import contextlib
import os
import signal
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from apps.common import ids
from apps.installer import entry, oneoff
from apps.installer.state import READY

STATE = entry.STATE

# One container S 10.1: the command and the process whose identity it borrows. The sweep is the
# keeper's: it reads every page path as the back-up role (BYPASSRLS, `apps.backup.sweep`),
# which only the keeper's uid maps to, and the keeper is in group `data` (the documents tree).
# Giving the worker, which handles every letter, a role that bypasses RLS would be worse.
# `prepare_setup_token` (0.9.3): a lost installation code before the setup, on a running server
# (the api's start makes one too; it prints nothing once someone set Brievie up).
COMMANDS: dict[str, str] = {
    "reset_password": "api",
    "prepare_setup_token": "api",
    "set_server_admin": "api",
    "configure_ai": "api",
    "backup_init": "keeper",
    "backup_status": "keeper",
    "sweep_storage": "keeper",
}

# The variables a command takes from the caller's environment, on top of its process's: the AI's
# API key, which must never be an argument. Nothing else of the caller reaches a command.
FROM_CALLER: dict[str, tuple[str, ...]] = {"configure_ai": ("BRIEVIE_AI_API_KEY",)}

NOT_READY = "brievie_not_ready"
NOT_LISTED = "command_not_listed"
# A child that could not become the process: it never execs the command.
NOT_BECOME = entry.NOT_PREPARED
# The exit code of a command killed by a signal is this plus the signal's number.
SIGNALLED = 128
# Where the container's log is: what PID 1 (the supervisor) writes goes to `docker logs`.
CONTAINER_LOG = Path("/proc/1/fd/2")


def _sentence(code: str) -> str:
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print this sentence

    init_secrets._bootstrap_translation()
    if code == NOT_READY:
        return gettext(
            "Brievie is nog niet klaar met starten, of de start is geweigerd. Wacht tot "
            "Brievie draait (de container is 'healthy') en probeer het dan opnieuw. Er is "
            "niets veranderd."
        )
    return gettext(
        "Dit commando kan niet met brievie-manage. Je kunt kiezen uit: %(commands)s. Er is "
        "niets veranderd."
    ) % {"commands": ", ".join(COMMANDS)}


def say(code: str) -> None:
    """A refusal: its code and its Dutch sentence, on the terminal; never an argument."""
    print(f"brievie-manage: {code}", file=sys.stderr)
    print(_sentence(code), file=sys.stderr)


def log(line: str) -> None:
    """One line in the container's log (best effort: the terminal is where the output is)."""
    with contextlib.suppress(OSError), open(CONTAINER_LOG, "a") as handle:
        handle.write(line + "\n")


def set_groups(gid: int, groups: tuple[int, ...]) -> None:
    """The process's supplementary groups and gid (its own gid first, as s6-applyuidgid
    lists it), while still root."""
    os.setgroups(list(groups))
    os.setgid(gid)


def drop_bounding_set() -> None:
    """Every capability out of the bounding set, while still root: it needs `CAP_SETPCAP`,
    which the container gives (S 12.1). Without it the command never runs with the
    container's bounding set: refused."""
    status = entry._status()
    if not int(status["CapEff"], 16) >> entry.CAP_SETPCAP & 1:
        raise OSError("CAP_SETPCAP is not held: the bounding set cannot be emptied")
    entry.shrink_bounding_set(frozenset())


def drop_capabilities(keep: frozenset[int]) -> None:
    """After the uid change: `entry.drop_capabilities` (no_new_privs, ambient, effective,
    permitted and inheritable to `keep`, read back), and the bounding set read back too."""
    entry.drop_capabilities(keep)
    if int(entry._status()["CapBnd"], 16) & ~entry.mask(keep):
        raise OSError("the bounding set is not empty after dropping")


def spawn(argv: list[str], environment: dict[str, str], prepare: Callable[[], None]) -> int:
    """The command in a child that first becomes the process (`prepare`); its exit code.
    This process ignores SIGINT and SIGTERM while it waits, so a Ctrl-C ends the command and
    its code is still logged; the child gets the default handlers back. The working directory
    stays `docker exec`'s, as `run-as` leaves a service's."""
    saved = {number: signal.getsignal(number) for number in entry.STOP_SIGNALS}
    for number in entry.STOP_SIGNALS:
        signal.signal(number, signal.SIG_IGN)
    try:
        return entry.run_child(argv, environment, prepare=prepare)
    finally:
        for number, handler in saved.items():
            signal.signal(number, handler)


def read_environment(process: str) -> dict[str, str]:
    return entry.read_environment(process)


@dataclass(frozen=True)
class Steps:
    """What `main` does, as functions (the tests replace them)."""

    read_state: Callable[[Path], str] = entry.read_state
    read_environment: Callable[[str], dict[str, str]] = read_environment
    set_groups: Callable[[int, tuple[int, ...]], None] = set_groups
    drop_bounding_set: Callable[[], None] = drop_bounding_set
    set_uid: Callable[[int], None] = os.setuid
    drop_capabilities: Callable[[frozenset[int]], None] = drop_capabilities
    spawn: Callable[[list[str], dict[str, str], Callable[[], None]], int] = spawn
    say: Callable[[str], None] = say
    log: Callable[[str], None] = log


def main(argv: Sequence[str], state: Path = STATE, steps: Steps | None = None) -> int:
    """0 or the command's own code; 1 before `ready` or when the process's environment
    cannot be read; 2 for a command that is not on the list."""
    steps = steps or Steps()
    if steps.read_state(state) != READY:
        steps.say(NOT_READY)
        return 1
    if not argv or argv[0] not in COMMANDS:
        steps.say(NOT_LISTED)
        return 2
    name = argv[0]
    process = COMMANDS[name]
    try:
        environment = dict(steps.read_environment(process))
    except (entry.EnvironmentListError, OSError):
        print(f"brievie-manage: the environment of {process} cannot be read", file=sys.stderr)
        return 1
    for variable in FROM_CALLER.get(name, ()):
        if value := os.environ.get(variable):
            environment[variable] = value
    row = ids.PROCESSES[process]

    def become() -> None:
        # The order matters: the gid and groups and the bounding set need root's
        # capabilities, and the uid change clears the permitted set by itself.
        steps.set_groups(row.gid, (row.gid, *row.groups))
        steps.drop_bounding_set()
        steps.set_uid(row.uid)
        steps.drop_capabilities(frozenset())

    code = steps.spawn([oneoff.PYTHON, oneoff.MANAGE, *argv], environment, become)
    if code < 0:
        # Killed by a signal (`waitstatus_to_exitcode` gives -<signal>): as a shell says it,
        # 130 for a Ctrl-C, never `sys.exit(-2)` (254).
        code = SIGNALLED + -code
    steps.log(f"brievie-manage: {name} as {process}, exit {code}")
    return code
