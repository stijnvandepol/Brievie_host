"""Before every start of the parser server: no other process of uid `parser` is left
(re-review of PR #74, N1).

A child taken over by a file shares the server's uid. Should the server end while that child
lives (killed, out of memory), the child is re-parented to PID 1, which reaps but does not
kill, and could then look into every later request's child from /proc. The parser's run
script therefore runs `deploy/brievie/parser-sweep` as root (s6 keeps `CAP_KILL`), before
`run-as` drops to the parser's uid: every process whose real, effective, saved or file uid is
the parser's gets `SIGKILL`, until none is left (a zombie holds nothing and counts as gone)
or `DEADLINE` passes; then the start does not go on.

Exact (re-review of PR #88, N10): a `Z` at a thread group's id whose other threads still run
(its leader exited) is a stray, not a zombie; and each process is signalled through a pidfd
opened before its uid is read again, so a pid given to another process meanwhile is never
hit. Where the kernel or the runtime has no `pidfd_open`, `kill` by pid.

Standard library and `apps.common.ids` only: no Django, nothing that parses a file.
"""

import errno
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


def _threads(entry: Path) -> int:
    """How many tasks the thread group has (1 when it cannot be read)."""
    try:
        return sum(1 for _ in (entry / "task").iterdir())
    except OSError:
        return 1


def is_stray(entry: Path, uid: int) -> bool:
    """Whether /proc/<pid> (`entry`) is a living process with `uid` among its four uids. A
    `Z` is one only while other threads of its group run (a leader that exited first)."""
    try:
        fields = _status(entry)
    except OSError:
        return False  # gone meanwhile
    state = fields.get("State", "")
    if state.startswith("X") or (state.startswith("Z") and _threads(entry) <= 1):
        return False
    return str(uid) in fields.get("Uid", "").split()


def strays(uid: int, *, proc: Path = PROC, own: int | None = None) -> list[int]:
    """The pids of every living process (not a zombie) with `uid` among its four uids,
    this process aside."""
    own = os.getpid() if own is None else own
    found: list[int] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == own:
            continue
        if is_stray(entry, uid):
            found.append(int(entry.name))
    return sorted(found)


def _open_pidfd(pid: int) -> int:
    if sys.platform != "linux":
        raise OSError(errno.ENOSYS, "no pidfd")
    return os.pidfd_open(pid)


def _signal_pidfd(descriptor: int, number: int) -> None:
    if sys.platform != "linux":
        raise OSError(errno.ENOSYS, "no pidfd")
    signal.pidfd_send_signal(descriptor, number)


Kill = Callable[[int, int], None]
OpenPidfd = Callable[[int], int]
SignalPidfd = Callable[[int, int], None]


def end(
    pid: int,
    uid: int,
    *,
    proc: Path = PROC,
    kill: Kill = os.kill,
    open_pidfd: OpenPidfd = _open_pidfd,
    signal_pidfd: SignalPidfd = _signal_pidfd,
) -> bool:
    """`SIGKILL` for `pid` when it is still a stray of `uid`; whether a signal was sent.
    The pidfd first: once it holds the process, /proc/<pid> is that process or the pid is
    gone (it cannot be given out again while the process lives), so the uid read then is
    its own. A kernel or runtime without pidfds (`ENOSYS`, `EPERM` from an older seccomp
    profile) gets `kill`, on the pid `strays` just read."""
    try:
        descriptor = open_pidfd(pid)
    except ProcessLookupError:
        return False
    except OSError:
        try:
            kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            return False
        return True
    try:
        if not is_stray(proc / str(pid), uid):
            return False
        try:
            signal_pidfd(descriptor, signal.SIGKILL)
        except ProcessLookupError:
            return False
        return True
    finally:
        os.close(descriptor)


def end_strays(
    uid: int,
    *,
    proc: Path = PROC,
    kill: Kill = os.kill,
    open_pidfd: OpenPidfd = _open_pidfd,
    signal_pidfd: SignalPidfd = _signal_pidfd,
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
            sent = end(
                pid, uid, proc=proc, kill=kill, open_pidfd=open_pidfd, signal_pidfd=signal_pidfd
            )
            if sent:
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
