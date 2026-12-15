"""The optional parser container (design 2026-12-15): the brievie image started with
`/app/deploy/brievie/parser-external` instead of its entry, for a kernel without seccomp
filters (a Synology on DSM 7).

It runs `apps.parser.server.run` on the socket in the shared tmpfs volume (`parser.EXTERNAL`),
under the compose file's `user: "10006:10012"`, `network_mode: none`, `read_only`, `cap_drop:
ALL` and `no-new-privileges`; it gets no secret, no environment of its own and no Brievie
volume. It fails closed on its own isolation: it serves only as uid `parser`, and without the
socket filter only when the container has no network interface but `lo`. Anything else is
said in one line, the state says `unavailable` and it waits.

The server is PID 1 here (no init): the kernel drops `SIGKILL` and `SIGSTOP` from inside the
container to it, so a child taken over by a file (the same uid) cannot kill it and take over
its socket; `SIGTERM` (`docker stop`) ends it through `serve`'s `finally`, which kills every
child. Not a Django app: nothing here imports Django or reads a setting. Logs hold codes only.
"""

import os
import signal
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from types import FrameType

from apps import parser
from apps.common import ids, nosocket
from apps.parser import client, server

# What `/sys/class/net` lists in the container's own network namespace.
NETWORK = Path("/sys/class/net")
LOOPBACK = "lo"
TEMPORARY = Path("/tmp")  # noqa: S108 (the container's own tmpfs, see the compose file)
HEALTH = "--health"


def isolated(names: Iterable[str] | None) -> bool:
    """Whether a network namespace with these interfaces reaches nothing: only the loopback
    device, or none at all. `None` (the list could not be read) is not isolated."""
    if names is None:
        return False
    return set(names) <= {LOOPBACK}


def interfaces(root: Path = NETWORK) -> list[str] | None:
    """The interfaces of this network namespace, or None when they cannot be listed."""
    try:
        return sorted(entry.name for entry in os.scandir(root))
    except OSError:
        return None


def refusal(uid: int) -> str:
    """Why this process may not serve at all, or "" (it runs as the parser's uid)."""
    if uid != ids.PARSER:
        return f'runs only as uid {ids.PARSER} (user: "{ids.PARSER}:{ids.PARSE_GID}")'
    return ""


def health(read: Callable[[str], str] = client.state) -> int:
    """The container's health check: 0 while the server says `ready` (and said it lately)."""
    return 0 if read(parser.EXTERNAL_STATE) == parser.READY else 1


def _stop(signum: int, frame: FrameType | None) -> None:
    sys.exit(0)


def _on_term() -> None:
    signal.signal(signal.SIGTERM, _stop)


def main(
    argv: Sequence[str],
    *,
    uid: Callable[[], int] = os.getuid,
    run: Callable[..., int] = server.run,
    wait: Callable[[], None] = signal.pause,
    available: Callable[[], bool] = nosocket.available,
    network: Callable[[], list[str] | None] = interfaces,
    on_term: Callable[[], None] = _on_term,
) -> int:
    if list(argv) == [HEALTH]:
        return health()
    if argv:
        print(f"usage: parser-external [{HEALTH}]", file=sys.stderr)
        return 2
    on_term()
    reason = refusal(uid())
    if reason:
        # Nothing is written: a state of another uid is read by nobody (`client.state`).
        print(f"brievie parser: {reason}; not serving", file=sys.stderr)
        while True:
            wait()

    def without_network() -> bool:
        found = network()
        if isolated(found):
            return True
        print(
            "brievie parser: no socket filter on this kernel and the container has a network"
            " (network_mode: none is missing); not serving",
            file=sys.stderr,
        )
        return False

    return run(
        Path(parser.EXTERNAL_SOCKET),
        Path(parser.EXTERNAL_STATE),
        available=available,
        wait=wait,
        temporary=TEMPORARY,
        isolated=without_network,
    )
