"""A parser server for tests, in a process of its own (`start`), with the real launch or a
fake parser function. On Linux it installs the real socket filter (its own and each child's);
elsewhere none, as no other kernel has one.

Fakes run in the server's forked child with the file on stdin and the answer file on stdout,
as the real launch does, and end with `os._exit`.
"""

import errno
import json
import os
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from apps.common import nosocket
from apps.parser import server

BACKEND = Path(__file__).resolve().parents[1]
FILTERED = sys.platform == "linux" and os.uname().machine in ("x86_64", "aarch64")


def _answer(value: object) -> None:
    os.write(1, json.dumps(value).encode())
    os._exit(0)


def _count(request: server.Request) -> None:
    _answer({"ok": True, "pages": len(sys.stdin.buffer.read())})


def _render(request: server.Request) -> None:
    sys.stdin.buffer.read()
    _answer({"ok": True, "pages": [{"jpeg": "/9j/"}] * request.max_pages})


def _large(request: server.Request) -> None:
    _answer({"ok": True, "fill": "x" * 10_000})


def _sleep(request: server.Request) -> None:
    time.sleep(120)
    os._exit(0)


def _fork_and_sleep(request: server.Request) -> None:
    """Writes a grandchild's pid as the answer's first bytes would be, to the file the body
    names, then sleeps (the timeout or a hang-up must kill both)."""
    target = sys.stdin.buffer.read().decode()
    pid = os.fork()
    if pid == 0:
        time.sleep(120)
        os._exit(0)
    Path(target).write_text(f"{os.getpid()} {pid}")
    time.sleep(120)
    os._exit(0)


def _inspect(request: server.Request) -> None:
    """What a child taken over by a file would try against the server, its parent: list its
    descriptors (the files of every request in flight) and attach to it."""
    import ctypes

    parent = os.getppid()
    try:
        os.listdir(f"/proc/{parent}/fd")
        descriptors = "listed"
    except OSError as error:
        descriptors = errno.errorcode.get(error.errno or 0, "?")
    try:
        with open(f"/proc/{parent}/environ", "rb") as handle:
            handle.read(1)
        environment = "read"
    except OSError as error:
        environment = errno.errorcode.get(error.errno or 0, "?")
    libc = ctypes.CDLL(None, use_errno=True)
    attached = libc.ptrace(16, parent, None, None)  # PTRACE_ATTACH
    ptrace = "attached" if attached == 0 else errno.errorcode.get(ctypes.get_errno(), "?")
    _answer({"ok": True, "fd": descriptors, "environ": environment, "ptrace": ptrace})


def _leave_group(request: server.Request) -> None:
    """Moves itself into its parent's process group (a group leader may), writes its pid to
    the file the body names, then sleeps: the timeout must still end it (PR #74, M2)."""
    target = sys.stdin.buffer.read().decode()
    os.setpgid(0, os.getpgid(os.getppid()))
    Path(target).write_text(str(os.getpid()))
    time.sleep(120)
    os._exit(0)


def _signal_parent(request: server.Request) -> None:
    """What a child taken over by a file would try against its server (re-review of PR #74,
    N1): stop it, and limit it to death through `prlimit64`; each by its wrapper, signal 0
    and a limit read only, so nothing happens to the server when a call is let through."""
    parent = os.getppid()
    actions: list[tuple[str, Callable[[], object]]] = [
        ("kill", lambda: os.kill(parent, 0)),
        ("killpg", lambda: os.killpg(0, 0)),
    ]
    if sys.platform == "linux":
        import resource

        actions.append(("prlimit", lambda: resource.prlimit(parent, resource.RLIMIT_CPU)))
    results: dict[str, str] = {}
    for name, action in actions:
        try:
            action()
            results[name] = "done"
        except OSError as error:
            results[name] = errno.errorcode.get(error.errno or 0, "?")
    _answer({"ok": True, **results})


def _refused(family: int) -> bool:
    try:
        socket.socket(family, socket.SOCK_STREAM).close()
    except PermissionError:
        return True
    return False


def _sockets(request: server.Request) -> None:
    _answer(
        {
            "ok": True,
            "inet": _refused(socket.AF_INET),
            "unix": _refused(socket.AF_UNIX),
            "env": sorted(os.environ),
        }
    )


FAKES: dict[str, Callable[[server.Request], None]] = {
    "count": _count,
    "render": _render,
    "large": _large,
    "sleep": _sleep,
    "fork_and_sleep": _fork_and_sleep,
    "sockets": _sockets,
    "inspect": _inspect,
    "leave_group": _leave_group,
    "signal_parent": _signal_parent,
    "real": server.launch,
}


def _no_filter(mode: nosocket.Mode) -> None:
    pass


def main(socket_path: str, fake: str) -> None:
    server.serve(
        Path(socket_path),
        deny=nosocket.deny_sockets if FILTERED else _no_filter,
        run=FAKES[fake],
    )


def main_beating(socket_path: str, beats: str) -> None:
    """A server that beats every 0.2 s, each beat a line in the file `beats` names."""
    server.BEAT = 0.2

    def beat() -> None:
        with open(beats, "a") as handle:
            handle.write("beat\n")

    server.serve(
        Path(socket_path),
        deny=nosocket.deny_sockets if FILTERED else _no_filter,
        run=FAKES["count"],
        beat=beat,
    )


def main_failing_beat(socket_path: str, beats: str) -> None:
    """A server whose beat fails every 0.2 s as a directory planted at `.state.new` makes it
    fail (re-review of PR #88, N7); each try a line in the file `beats` names."""
    server.BEAT = 0.2

    def beat() -> None:
        with open(beats, "a") as handle:
            handle.write("beat\n")
        raise IsADirectoryError(errno.EISDIR, "planted")

    server.serve(
        Path(socket_path),
        deny=nosocket.deny_sockets if FILTERED else _no_filter,
        run=FAKES["count"],
        beat=beat,
    )


@contextmanager
def start(socket_path: Path, fake: str = "real") -> Iterator[Path]:
    """A server at `socket_path` until the block ends; the path once it listens."""
    with start_process(socket_path, fake) as (path, _process):
        yield path


@contextmanager
def start_process(
    socket_path: Path, fake: str = "real"
) -> Iterator[tuple[Path, "subprocess.Popen[bytes]"]]:
    """As `start`, with the server's process."""
    code = (
        f"import sys; sys.path.insert(0, {str(BACKEND)!r});"
        f" from tests.parser_support import main; main({str(socket_path)!r}, {fake!r})"
    )
    process = subprocess.Popen(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-c", code], env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    )
    try:
        deadline = time.monotonic() + 30
        while not (socket_path.exists() and stat.S_ISSOCK(socket_path.lstat().st_mode)):
            if process.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("the test parser did not start")
            time.sleep(0.05)
        yield socket_path, process
    finally:
        process.kill()
        process.wait()
