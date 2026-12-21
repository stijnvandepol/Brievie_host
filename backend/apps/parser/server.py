"""The parser process (spec S 5.1): uid `parser`, no key, no group, a unix socket only.

`run` is what the s6 service starts. It first tries the socket filter (`nosocket`); what
happens on a kernel that refuses it is `WITHOUT_FILTER` (owner ruling O3). Then `serve`:

- the process forbids itself every socket but `AF_UNIX` before it binds;
- the process makes itself undumpable first (`hardening.forbid_inspection`): a child taken
  over by a file may not list its descriptors (every request's files), read its memory or
  attach to it;
- per connection it reads the header (`HEADER_WAIT`), checks it and forks a child, one at a
  time (`MAX_CHILDREN`); a further caller waits in the backlog;
- the child takes its own process group, forbids itself every socket (`deny_sockets("all")`),
  reads the file into an unnamed temporary file the parent made for it before the fork (so
  a child needs no directory it may write; security review of 0.9.0, K1) and execs what
  `sandbox.command_for` names
  (a fresh `python -I parsers.py ...`, which sets its own limits, or Tesseract under
  `parsers.set_limits`), with the file on stdin and its stdout in another unnamed file;
- the parent kills the child (its pid and its process group: a group leader may move itself
  into another group) after the header's `timeout`, when the caller hangs up and at
  shutdown, and the group again when the child ended; it sends the answer only when the
  child exited 0 and wrote at most the answer's limit.

Nothing of a file, an answer or a child's error output is logged; the log holds codes only.
"""

import contextlib
import errno
import json
import os
import secrets
import select
import shutil
import signal
import socket
import stat
import struct
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from apps import parser
from apps.common import hardening, nosocket
from apps.common.mountpoint import is_mount_point
from apps.intake import parsers, sandbox

# Owner ruling O3 (decided 2026-12-02: refuse): what the parser does on a kernel without
# seccomp filters.
# "refuse": it does not serve; nothing is read (an upload is refused, a letter waits) and
# the server admin's status page says so. "uid_only": it serves with the uid separation only
# (no key, but a network) and the status page says that. One line decides.
WITHOUT_FILTER: Literal["refuse", "uid_only"] = "refuse"

# One child at a time (security review of PR #74, M1): a second one would be a sibling of the
# same uid, and an exec makes a process dumpable again (a Python child until it says
# otherwise, Tesseract always), so a child taken over by a file could read the other
# request's letter from /proc/<sibling>/fd. A caller waits up to `client.QUEUE_WAIT`.
MAX_CHILDREN = 1
HEADER_WAIT = 5.0
SEND_WAIT = 30.0
# What a header may ask: the parser reads no setting, so these bound a confused caller.
TIMEOUT_MAX = 3600.0
PAGES_MAX = 1000
_LENGTH = struct.Struct(">I")
# The state file is written again every BEAT seconds while the server serves; the api reads
# a word older than `parser.STALE` as unavailable: a server that was stopped or hangs is no
# longer `ready` (re-review of PR #74, N1). The loop blocks at most
# `2 * HEADER_WAIT + SEND_WAIT` between two beats.
BEAT = 20.0
# After the socket could not be bound: unavailable, then exit after this wait so s6 tries
# again, rather than a failing start every second (N2).
RETRY_WAIT = 60.0
# poll(2): a caller that hung up. Requested as no event at all: POLLHUP and POLLERR are
# always reported.
_GONE = select.POLLHUP | select.POLLERR | select.POLLNVAL

Deny = Callable[[nosocket.Mode], None]
# The uid and gid a child takes before it reads a byte (the parser container, design
# 2026-12-15): not the server's, so a child taken over by a file cannot replace the socket in
# the server's directory, signal the server or read its state. None in the image's own service,
# whose children cannot make a socket at all (`deny("all")`).
ChildIds = tuple[int, int] | None


class DropError(Exception):
    """A child could not take its own uid and gid; it reads nothing."""


class _Ids(Protocol):
    """The calls `drop_to` makes; Linux has them, macOS does not (tests pass fakes)."""

    def setgroups(self, groups: list[int], /) -> None: ...
    def setresgid(self, rgid: int, egid: int, sgid: int, /) -> None: ...
    def setresuid(self, ruid: int, euid: int, suid: int, /) -> None: ...
    def getresuid(self) -> tuple[int, int, int]: ...
    def getresgid(self) -> tuple[int, int, int]: ...


def drop_to(uid: int, gid: int, *, system: _Ids | None = None) -> None:
    """No supplementary group, then the gid, then the uid (real, effective and saved, so
    there is no way back), then read back. From root to another uid the kernel clears every
    capability. Raises `DropError` when anything differs or the system cannot do it."""
    if uid == 0 or gid == 0:
        raise DropError("a child never runs as root")
    calls: object = os if system is None else system
    try:
        getattr(calls, "setgroups")([])  # noqa: B009 (absent on macOS)
        getattr(calls, "setresgid")(gid, gid, gid)  # noqa: B009
        getattr(calls, "setresuid")(uid, uid, uid)  # noqa: B009
        held_uid = getattr(calls, "getresuid")()  # noqa: B009
        held_gid = getattr(calls, "getresgid")()  # noqa: B009
    except (OSError, AttributeError) as error:
        raise DropError(type(error).__name__) from None
    if held_uid != (uid, uid, uid) or held_gid != (gid, gid, gid):
        raise DropError("the ids did not hold")


@dataclass(frozen=True)
class Request:
    op: str
    kind: str
    max_pages: int
    timeout: float
    size: int


def parse_header(raw: bytes) -> Request | None:
    """The header as a `Request`, or None for anything this parser does not run."""
    try:
        header = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    if not isinstance(header, dict):
        return None
    op, kind = header.get("op"), header.get("kind")
    max_pages, timeout, size = header.get("max_pages"), header.get("timeout"), header.get("size")
    if not isinstance(op, str) or op not in sandbox.OPERATIONS:
        return None
    if not isinstance(kind, str) or kind not in sandbox.KINDS:
        return None
    if type(max_pages) is not int or not 1 <= max_pages <= PAGES_MAX:
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, int | float):
        return None
    if not 0 < timeout <= TIMEOUT_MAX:
        return None
    if type(size) is not int or not 0 <= size <= parser.BODY_BYTES_MAX:
        return None
    return Request(op, kind, max_pages, float(timeout), size)


def launch(request: Request) -> None:
    """In the child, stdin and stdout set: exec what the request names. Never returns."""
    command, limit = sandbox.command_for(
        request.op, request.kind, request.max_pages, request.timeout
    )
    if request.op == "ocr":
        parsers.set_limits(
            cpu_seconds=int(sandbox._cpu_seconds(request.timeout)),
            memory_bytes=sandbox.MEMORY_LIMIT,
            answer_bytes=limit,
        )
        environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "OMP_THREAD_LIMIT": "1"}
        os.execvpe(command[0], command, environment)  # noqa: S606 (fixed arguments)
    os.execve(command[0], command, sandbox._child_env())  # noqa: S606 (our interpreter)


Launch = Callable[[Request], None]


@dataclass
class _Job:
    connection: socket.socket
    answer: BinaryIO
    request: Request
    limit: int
    deadline: float
    killed: bool = False


def _receive(connection: socket.socket, count: int, deadline: float) -> bytes | None:
    chunks: list[bytes] = []
    left = count
    while left:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        connection.settimeout(remaining)
        try:
            chunk = connection.recv(min(left, 1024 * 1024))
        except OSError:
            return None
        if not chunk:
            return None
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def _child(
    connection: socket.socket,
    answer: BinaryIO,
    body: BinaryIO,
    request: Request,
    deny: Deny,
    run: Launch,
    child_ids: ChildIds = None,
) -> None:  # pragma: no cover (runs in the forked child; measured by its answers)
    """The forked child: never returns. `body` (made by the parent, empty) becomes its
    stdin, `answer` its stdout."""
    try:
        os.setpgid(0, 0)
        if child_ids is not None:
            drop_to(*child_ids)
        deny("all")
        deadline = time.monotonic() + request.timeout
        left = request.size
        while left:
            chunk = _receive(connection, min(left, 1024 * 1024), deadline)
            if chunk is None:
                os._exit(1)
            body.write(chunk)
            left -= len(chunk)
        body.flush()
        body.seek(0)
        os.dup2(body.fileno(), 0)
        os.dup2(answer.fileno(), 1)
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 2)
        os.closerange(3, 65536)
        run(request)
    finally:
        os._exit(1)


def _kill_group(pid: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signal.SIGKILL)


def _kill(pid: int) -> None:
    """A child not yet reaped: its pid first, as it may have left its group for another of
    the session (`setpgid`; security review of PR #74, M2), then the group. It cannot fork
    (`RLIMIT_NPROC` 0), so the pid is all of it. Never after `waitpid` reaped it: the pid
    may then be another process's."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(pid, signal.SIGKILL)
    _kill_group(pid)


def _framed(job: _Job) -> bytes | None:
    """The answer to send, or None: too large, or not what the child should write."""
    size = os.fstat(job.answer.fileno()).st_size
    if size > job.limit:
        return None
    job.answer.seek(0)
    raw = job.answer.read(job.limit + 1)
    if job.request.op == "ocr":
        text = raw.decode("utf-8", errors="replace")
        raw = json.dumps({"ok": True, "text": text}, ensure_ascii=False).encode()
    return _LENGTH.pack(len(raw)) + raw


def _finish(job: _Job, status: int) -> None:
    """The child ended: answer when it exited 0 in time, then close."""
    try:
        if not job.killed and os.waitstatus_to_exitcode(status) == 0:
            framed = _framed(job)
            if framed is not None:
                job.connection.settimeout(SEND_WAIT)
                job.connection.sendall(framed)
    except OSError:
        pass
    finally:
        job.answer.close()
        job.connection.close()


def _take(
    connection: socket.socket,
    jobs: dict[int, _Job],
    deny: Deny,
    run: Launch,
    child_ids: ChildIds = None,
) -> None:
    """A new caller: read and check its header, fork its child."""
    raw_length = _receive(connection, _LENGTH.size, time.monotonic() + HEADER_WAIT)
    request = None
    if raw_length is not None:
        (length,) = _LENGTH.unpack(raw_length)
        if length <= parser.HEADER_BYTES_MAX:
            raw = _receive(connection, length, time.monotonic() + HEADER_WAIT)
            request = parse_header(raw) if raw is not None else None
    if request is None:
        with contextlib.suppress(OSError):
            connection.settimeout(HEADER_WAIT)
            connection.sendall(parser.REFUSED)
        connection.close()
        return
    _command, limit = sandbox.command_for(
        request.op, request.kind, request.max_pages, request.timeout
    )
    answer = tempfile.TemporaryFile()  # noqa: SIM115 (closed by _finish)
    # The body too, here: the child then writes into the files it was given only, and the
    # parser container can keep its temporary directory closed to every child (K1).
    body = tempfile.TemporaryFile()  # noqa: SIM115 (the child's; closed here after the fork)
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        pid = os.fork()
        if pid == 0:  # pragma: no cover (the child execs or exits)
            _child(connection, answer, body, request, deny, run, child_ids)
    finally:
        # The child holds its own descriptor; the file goes with the child.
        body.close()
    # Also here: the group exists before the parent may kill it.
    with contextlib.suppress(OSError):
        os.setpgid(pid, pid)
    jobs[pid] = _Job(connection, answer, request, limit, time.monotonic() + request.timeout)
    try:
        connection.settimeout(HEADER_WAIT)
        connection.sendall(parser.TAKEN)
    except OSError:
        _kill(pid)
        jobs[pid].killed = True


class ListenError(Exception):
    """The socket could not be bound at its name (and nothing at that name could be moved
    away). Not an `OSError`, so `run` tells it apart from anything else."""


def _clear(path: Path, *, keep_files: bool = False) -> None:
    """Whatever is at `path` goes (with `keep_files`, a regular file stays). The directory is
    the parser's own, so a child taken over by a file could leave a file, a link, a FIFO or
    a directory at the socket's name or the state's (review of PR #74, runtime L3;
    re-reviews N2 and N7), and the next bind or beat would then fail every time. A
    directory is first renamed aside (that works whatever it holds), then removed without
    following a link; what cannot be removed stays under the hidden name."""
    try:
        found = path.lstat()
    except FileNotFoundError:
        return
    if keep_files and stat.S_ISREG(found.st_mode):
        return
    if not stat.S_ISDIR(found.st_mode):
        path.unlink()
        return
    aside = path.with_name(f".{path.name}.stale-{secrets.token_hex(8)}")
    os.rename(path, aside)
    shutil.rmtree(aside, ignore_errors=True)


def _listen(socket_path: Path, backlog: int) -> socket.socket:
    try:
        _clear(socket_path)
    except OSError as error:
        raise ListenError(type(error).__name__) from None
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.umask(0o117)
    try:
        listener.bind(str(socket_path))
        os.chmod(socket_path, 0o660)
        listener.listen(backlog)
    except OSError as error:
        listener.close()
        raise ListenError(type(error).__name__) from None
    finally:
        os.umask(previous)
    return listener


def _still_ours(socket_path: Path, bound: os.stat_result) -> bool:
    """Whether `socket_path` still names the socket this server bound."""
    try:
        now = os.lstat(socket_path)
    except OSError:
        return False
    return (now.st_dev, now.st_ino) == (bound.st_dev, bound.st_ino)


def _errno_name(error: OSError) -> str:
    return errno.errorcode.get(error.errno or 0, type(error).__name__)


class _StateWriter:
    """Runs `write` (the state file). An `OSError` (a directory planted in its way, the
    parser's directories at mode 000, a full /run) is said in one line with its errno name
    and serving goes on (re-review of PR #88, N7); the next line comes only when a write
    works again. The word then goes stale, so the status page says the parser is
    unavailable. Returns whether it was written."""

    def __init__(self, write: Callable[[], None], *, then: str = "; serving on") -> None:
        self._write = write
        self._then = then
        self._failing = False

    def __call__(self) -> bool:
        try:
            self._write()
        except OSError as error:
            if not self._failing:
                print(
                    f"brievie parser: the state could not be written ({_errno_name(error)})"
                    f"{self._then}",
                    file=sys.stderr,
                )
            self._failing = True
            return False
        if self._failing:
            print("brievie parser: the state is written again", file=sys.stderr)
        self._failing = False
        return True


def serve(
    socket_path: Path,
    *,
    backlog: int = 8,
    deny: Deny = nosocket.deny_sockets,
    run: Launch = launch,
    ready: Callable[[], None] = lambda: None,
    stop: Callable[[], bool] = lambda: False,
    beat: Callable[[], None] | None = None,
    child_ids: ChildIds = None,
) -> None:
    """Serves until `stop()` says so (never, in the service). The process is made
    undumpable first; `deny("unix_only")` comes before the bind; it raises `NoSocketError`
    when the kernel refuses the filter and `ListenError` when it cannot bind. `beat` (by
    default `ready` again) runs every `BEAT` seconds while it serves; an `OSError` from
    either is said and serving goes on (`_StateWriter`)."""
    hardening.forbid_inspection()
    deny("unix_only")
    listener = _listen(socket_path, backlog)
    bound = os.lstat(socket_path)
    say_ready = _StateWriter(ready)
    say_beat = _StateWriter(beat) if beat is not None else say_ready
    say_ready()
    last_beat = time.monotonic()
    jobs: dict[int, _Job] = {}
    poller = select.poll()
    try:
        while not stop():
            if time.monotonic() - last_beat >= BEAT:
                say_beat()
                last_beat = time.monotonic()
            if not _still_ours(socket_path, bound):
                # Its name was removed or replaced (the directory is the parser's own, so a
                # child taken over by a file can): nobody reaches this listener any more.
                # Stop; s6 starts the service again, which binds anew (PR #74, runtime L3).
                print("brievie parser: the socket's name is gone; stopping", file=sys.stderr)
                return
            for pid in list(jobs):
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    _kill_group(pid)
                    _finish(jobs.pop(pid), status)
            now = time.monotonic()
            for pid, job in jobs.items():
                if not job.killed and now > job.deadline:
                    _kill(pid)
                    job.killed = True
            watched: dict[int, int] = {}
            for pid, job in jobs.items():
                watched[job.connection.fileno()] = pid
                poller.register(job.connection.fileno(), 0)
            if len(jobs) < MAX_CHILDREN:
                poller.register(listener.fileno(), select.POLLIN)
            try:
                events = poller.poll(100)
            finally:
                for descriptor in watched:
                    poller.unregister(descriptor)
                with contextlib.suppress(KeyError):
                    poller.unregister(listener.fileno())
            for descriptor, event in events:
                if descriptor == listener.fileno():
                    with contextlib.suppress(OSError):
                        connection, _ = listener.accept()
                        _take(connection, jobs, deny, run, child_ids)
                elif event & _GONE and descriptor in watched:
                    # The caller hung up: nobody waits for this answer any more.
                    pid = watched[descriptor]
                    _kill(pid)
                    jobs[pid].killed = True
    finally:
        # The listener first: a caller whose reading ends here then finds no server, and its
        # letter waits for the parser instead of failing as unreadable (K13 of the e2e test).
        listener.close()
        for pid, job in jobs.items():
            _kill(pid)
            with contextlib.suppress(ChildProcessError):
                os.waitpid(pid, 0)
            job.answer.close()
            job.connection.close()


def write_state(text: str, path: Path) -> None:
    """`parser.READY`, `UNFILTERED` or `UNAVAILABLE`, for the api's status page (`0640`;
    the directory's group `parse` reads it). Whatever a child left at the temporary name
    (a directory, a link, a FIFO) is stepped aside first and the name made anew, and a
    directory at the state's own name too (re-review of PR #88, N7)."""
    temporary = path.with_name(f".{path.name}.new")
    _clear(temporary)
    _clear(path, keep_files=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK
    descriptor = os.open(temporary, flags, 0o640)
    try:
        os.write(descriptor, f"{text}\n".encode("ascii"))
        os.fchmod(descriptor, 0o640)
    finally:
        os.close(descriptor)
    os.replace(temporary, path)


def _no_filter(mode: nosocket.Mode) -> None:
    """`WITHOUT_FILTER = "uid_only"`: serve without the filter."""


def refusal_line(parser_container: bool) -> str:
    """The built-in parser's line where the kernel has no filter. With the parser container
    mounted that is expected, and the line says so (Synology test of 0.9.8)."""
    line = "brievie parser: no socket filter on this kernel; not serving"
    if parser_container:
        return f"{line} here; the parser container reads the letters instead, which is fine"
    return line


def run(
    socket_path: Path = Path(parser.SOCKET),
    state_path: Path = Path(parser.STATE),
    *,
    available: Callable[[], bool] = nosocket.available,
    wait: Callable[[], None] = signal.pause,
    serve: Callable[..., None] = serve,
    temporary: Path = Path(parser.TEMPORARY),
    retry: Callable[[], None] = lambda: time.sleep(RETRY_WAIT),
    isolated: Callable[[], bool] = lambda: False,
    child_ids: ChildIds = None,
) -> int:
    """The service: tries the filter, then serves or, refused, says so and waits.

    `isolated` is the parser container's (`apps.parser.external`, design 2026-12-15): it
    says whether this process has no network at all (only `lo`). Then a kernel without the
    filter is no reason to refuse: the server serves without it and says `ready`. The image's
    own service never passes it, so O3 holds there unchanged. `child_ids` (the parser
    container's too) is the uid and gid every child takes before it reads (`drop_to`).

    Waiting instead of exiting keeps s6 from starting it again every second; the socket does
    not exist, so every caller gets `ParserUnavailableError`. A socket that cannot be bound
    is said the same way, and the process exits (1) after `retry`, so s6 tries again; so
    is any other `OSError` while it serves (N7). A state that cannot be written is said,
    never a crash.
    Temporary files go to the parser's own directory when it exists (entry makes it), not
    the shared /tmp.
    """
    if temporary.is_dir():
        tempfile.tempdir = str(temporary)

    def unavailable() -> None:
        _StateWriter(lambda: write_state(parser.UNAVAILABLE, state_path), then="")()

    deny: Deny = nosocket.deny_sockets
    state = parser.READY
    if not available():
        if isolated():
            deny = _no_filter
            print(
                "brievie parser: no socket filter on this kernel; serving without a network",
                file=sys.stderr,
            )
        elif WITHOUT_FILTER == "refuse":
            unavailable()
            print(refusal_line(is_mount_point(parser.EXTERNAL)), file=sys.stderr)
            while True:
                wait()
        else:
            deny, state = _no_filter, parser.UNFILTERED
            print(
                "brievie parser: no socket filter on this kernel; serving without",
                file=sys.stderr,
            )
    try:
        serve(
            socket_path,
            deny=deny,
            ready=lambda: write_state(state, state_path),
            child_ids=child_ids,
        )
    except ListenError as error:
        unavailable()
        print(
            f"brievie parser: the socket could not be bound ({error}); trying again",
            file=sys.stderr,
        )
        retry()
        return 1
    except OSError as error:
        # Anything else of the parser's directory that a child could break (N7): said by
        # its errno name, then the same wait as for the bind, so s6 does not spin.
        unavailable()
        print(f"brievie parser: stopped ({_errno_name(error)}); trying again", file=sys.stderr)
        retry()
        return 1
    except nosocket.NoSocketError:
        unavailable()
        print("brievie parser: the socket filter was refused; not serving", file=sys.stderr)
        while True:
            wait()
    except SystemExit:
        # Stopped (`SIGTERM`, `docker stop` of the parser container): said at once, so the
        # status and `reading_available` do not say `ready` until the word goes stale while
        # every reading fails (e2e test of 0.9.0, K14).
        unavailable()
        raise
    return 0
