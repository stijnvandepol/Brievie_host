"""Before every start of the parser server: no other process of uid `parser` is left
(re-review of PR #74, N1).

A child taken over by a file shares the server's uid. Should the server end while that child
lives (killed, out of memory), the child is re-parented to PID 1, which reaps but does not
kill, and could then look into every later request's child from /proc. The parser's run
script therefore runs `deploy/brievie/parser-sweep` as root (s6 keeps `CAP_KILL`), before
`run-as` drops to the parser's uid: every process whose real, effective, saved or file uid is
the parser's gets `SIGKILL`, until none is left (a zombie holds nothing and counts as gone)
or `DEADLINE` passes; then the start does not go on.

Standard library and `apps.common.ids` only: no Django, nothing that parses a file.
"""

import contextlib
import os
import signal
import sys
import time
from collections.abc import Callable
from pathlib import Path

from apps.common import ids

PROC = Path("/proc")
DEADLINE = 5.0
_PAUSE = 0.05


def _status(entry: Path) -> dict[str, str]:
    fields: dict[str, str] = {}
    with open(entry / "status", encoding="ascii", errors="replace") as handle:
        for line in handle:
            name, _, value = line.partition(":")
            fields[name] = value.strip()
    return fields


def strays(uid: int, *, proc: Path = PROC, own: int | None = None) -> list[int]:
    """The pids of every living process (not a zombie) with `uid` among its four uids,
    this process aside."""
    own = os.getpid() if own is None else own
    found: list[int] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == own:
            continue
        try:
            fields = _status(entry)
        except OSError:
            continue  # gone meanwhile
        if fields.get("State", "").startswith(("Z", "X")):
            continue
        if str(uid) in fields.get("Uid", "").split():
            found.append(int(entry.name))
    return sorted(found)


def end_strays(
    uid: int,
    *,
    proc: Path = PROC,
    kill: Callable[[int, int], None] = os.kill,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], None] = time.sleep,
    deadline: float = DEADLINE,
) -> tuple[int, list[int]]:
    """`SIGKILL` for each process of `uid` until none is left; how many were ended, and
    the pids still there when `deadline` passed (empty: the start may go on). Never uid 0."""
    if uid == 0:
        raise ValueError("never root's processes")
    ended: set[int] = set()
    until = clock() + deadline
    while True:
        left = strays(uid, proc=proc)
        if not left or clock() > until:
            return len(ended), left
        for pid in left:
            with contextlib.suppress(ProcessLookupError):
                kill(pid, signal.SIGKILL)
            ended.add(pid)
        pause(_PAUSE)


def main() -> int:
    """The run script's step: 0 when no process of the parser's uid is left, else 1 (s6
    then tries again). Root on Linux only; anywhere else it refuses (2) and kills nothing."""
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        print("parser-sweep: only as root in the image", file=sys.stderr)
        return 2
    ended, left = end_strays(ids.PARSER)
    if ended:
        print(f"brievie parser: {ended} leftover process(es) of its uid ended", file=sys.stderr)
    if left:
        print(
            f"brievie parser: {len(left)} process(es) of its uid remain; not starting",
            file=sys.stderr,
        )
        return 1
    return 0
