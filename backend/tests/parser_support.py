"""A parser server for tests, in a process of its own (`start`), with the real launch or a
fake parser function. On Linux it installs the real socket filter (its own and each child's);
elsewhere none, as no other kernel has one.

Fakes run in the server's forked child with the file on stdin and the answer file on stdout,
as the real launch does, and end with `os._exit`.
"""

import json
import os
import socket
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


@contextmanager
def start(socket_path: Path, fake: str = "real") -> Iterator[Path]:
    """A server at `socket_path` until the block ends; the path once it listens."""
    code = (
        f"import sys; sys.path.insert(0, {str(BACKEND)!r});"
        f" from tests.parser_support import main; main({str(socket_path)!r}, {fake!r})"
    )
    process = subprocess.Popen(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-c", code], env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    )
    try:
        deadline = time.monotonic() + 30
        while not socket_path.exists():
            if process.poll() is not None or time.monotonic() > deadline:
                raise AssertionError("the test parser did not start")
            time.sleep(0.05)
        yield socket_path
    finally:
        process.kill()
        process.wait()
