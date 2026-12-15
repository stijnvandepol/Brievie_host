"""The parser's wire (spec S 5.1, plan T5): a real unix socket under `tmp_path`, a server in a
process of its own (`tests.parser_support`) with a fake parser function or the real launch.
On Linux the server and its children run under the real socket filter."""

import contextlib
import json
import logging
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from apps import parser
from apps.common import ids, nosocket
from apps.intake import sandbox
from apps.intake.sandbox import IsolationError, ParserUnavailableError
from apps.parser import client, server, sweep
from tests import parser_support
from tests.intake_fixtures import make_pdf


@pytest.fixture(autouse=True)
def _server_is_this_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real parser server here runs as this test's own uid, not uid parser: the client
    expects that uid of its peer (`SO_PEERCRED`), as it expects uid parser in the image."""
    monkeypatch.setattr(client, "BUILTIN_UID", os.getuid())


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use no database."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def header(
    op: str = "count", *, size: int, timeout: float = 10, max_pages: int = 1
) -> dict[str, object]:
    return {"op": op, "kind": "pdf", "max_pages": max_pages, "timeout": timeout, "size": size}


def ask(
    path: Path,
    data: bytes,
    *,
    op: str = "count",
    timeout: float = 10,
    max_pages: int = 1,
    limit: int = 1 << 20,
) -> dict[str, object]:
    return client.ask(
        header(op, size=len(data), timeout=timeout, max_pages=max_pages),
        data,
        timeout=timeout,
        answer_limit=limit,
        path=str(path),
    )


@pytest.fixture
def counting(tmp_path: Path) -> Iterator[Path]:
    with parser_support.start(tmp_path / "p.sock", "count") as path:
        yield path


def test_a_count_round_trips(counting: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    assert ask(counting, b"x" * 300_000) == {"ok": True, "pages": 300_000}
    assert ask(counting, b"") == {"ok": True, "pages": 0}
    # Nothing of the file or the answer is logged.
    assert caplog.records == []


def test_a_render_round_trips(tmp_path: Path) -> None:
    with parser_support.start(tmp_path / "p.sock", "render") as path:
        answer = ask(path, b"%PDF", op="render", max_pages=3)

    assert sandbox.pages_from(answer, max_pages=3)[0].jpeg.startswith(b"\xff\xd8")
    assert len(sandbox.pages_from(answer, max_pages=3)) == 3


def test_the_socket_is_for_its_group_only(counting: Path) -> None:
    assert counting.stat().st_mode & 0o777 == 0o660


def test_a_header_of_5_kib_is_refused_before_sending(counting: Path) -> None:
    big = {**header(size=1), "kind": "x" * 5 * 1024}

    with pytest.raises(IsolationError) as caught:
        client.ask(big, b"x", timeout=10, answer_limit=1024, path=str(counting))

    assert str(caught.value) == ""


def test_a_body_longer_than_its_size_is_refused(counting: Path) -> None:
    with pytest.raises(IsolationError) as caught:
        client.ask(header(size=3), b"four", timeout=10, answer_limit=1024, path=str(counting))

    assert str(caught.value) == ""


def test_an_answer_over_the_callers_limit_is_refused(counting: Path) -> None:
    with pytest.raises(IsolationError) as caught:
        ask(counting, b"x" * 1000, limit=10)

    assert str(caught.value) == ""


def test_an_answer_over_the_servers_limit_is_not_sent(tmp_path: Path) -> None:
    # A count may answer 4 KiB (sandbox.COUNT_ANSWER_BYTES); the fake writes 10 KB.
    with parser_support.start(tmp_path / "p.sock", "large") as path, pytest.raises(IsolationError):
        ask(path, b"%PDF")


def test_a_header_the_server_will_not_run_is_refused(counting: Path) -> None:
    with pytest.raises(IsolationError) as caught:
        client.ask(
            {**header(size=1), "op": "shell"},
            b"x",
            timeout=10,
            answer_limit=1024,
            path=str(counting),
        )

    assert str(caught.value) == ""


@contextmanager
def silent_peer(path: Path, *, take: bool) -> Iterator[None]:
    """A peer that reads the header, says TAKEN (or nothing) and never answers. Its thread
    is gone when the block ends: a later test that forks must not see a second thread."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    done = threading.Event()

    def serve() -> None:
        connection, _ = listener.accept()
        connection.recv(8192)
        if take:
            connection.sendall(parser.TAKEN)
        done.wait(10)
        connection.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join(10)
        listener.close()


def test_a_silent_peer_after_taking_the_request_is_an_isolation_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "SLACK", 0.5)
    started = time.monotonic()

    with silent_peer(tmp_path / "s.sock", take=True), pytest.raises(IsolationError) as caught:
        ask(tmp_path / "s.sock", b"x", timeout=0.5)

    assert str(caught.value) == ""
    assert time.monotonic() - started < 4


@contextmanager
def vanishing_peer(path: Path) -> Iterator[threading.Event]:
    """A peer that takes the request and then stops, as a server that is stopped while it
    reads: its listener first, then the caller's connection (`server.serve`)."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    gone = threading.Event()

    def serve() -> None:
        connection, _ = listener.accept()
        connection.recv(8192)
        connection.sendall(parser.TAKEN)
        listener.close()
        connection.close()
        gone.set()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield gone
    finally:
        thread.join(10)
        listener.close()


def test_a_parser_that_stops_while_it_reads_is_unavailable_not_unreadable(
    tmp_path: Path,
) -> None:
    """K13 of the e2e test of 0.9.0: the letter waits for the parser instead of failing as a
    broken file."""
    with vanishing_peer(tmp_path / "s.sock") as gone, pytest.raises(ParserUnavailableError):
        ask(tmp_path / "s.sock", b"x", timeout=5)
    assert gone.wait(5)


def test_a_stopping_server_closes_its_listener_before_its_callers() -> None:
    """K13: `serve` closes the listener before the connections of its children."""
    import inspect

    source = inspect.getsource(server.serve)
    finally_part = source.rsplit("finally:", 1)[1]
    assert finally_part.index("listener.close()") < finally_part.index("job.connection.close()")


def test_a_peer_that_takes_nothing_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "QUEUE_WAIT", 0.5)
    with silent_peer(tmp_path / "s.sock", take=False), pytest.raises(ParserUnavailableError):
        ask(tmp_path / "s.sock", b"x")


def test_no_socket_is_unavailable_not_unreadable(tmp_path: Path) -> None:
    with pytest.raises(ParserUnavailableError):
        ask(tmp_path / "missing.sock", b"x")


def test_a_socket_nobody_listens_on_is_unavailable(tmp_path: Path) -> None:
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(tmp_path / "stale.sock"))
    stale.close()

    with pytest.raises(ParserUnavailableError):
        ask(tmp_path / "stale.sock", b"x")


def _gone(pid: int, *, within: float = 10.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        try:
            state = Path(f"/proc/{pid}/status").read_text().split("State:", 1)[1]
            if state.lstrip().startswith("Z"):
                return True
        except (OSError, IndexError):
            pass
        time.sleep(0.1)
    return False


def _pids(path: Path) -> list[int]:
    for _ in range(100):
        text = path.read_text() if path.exists() else ""
        if text:
            return [int(part) for part in text.split()]
        time.sleep(0.05)
    raise AssertionError("the child never wrote its pids")


def test_a_timeout_kills_the_childs_whole_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "SLACK", 5.0)
    pid_file = tmp_path / "pids"
    with parser_support.start(tmp_path / "p.sock", "fork_and_sleep") as path:
        started = time.monotonic()
        with pytest.raises(IsolationError):
            ask(path, str(pid_file).encode(), timeout=1)
        assert time.monotonic() - started < 6
        assert all(_gone(pid) for pid in _pids(pid_file))


@pytest.mark.skipif(sys.platform != "linux", reason="poll(2) reports POLLHUP unasked on Linux")
def test_a_caller_that_hangs_up_gets_its_child_killed(tmp_path: Path) -> None:
    pid_file = tmp_path / "pids"
    data = str(pid_file).encode()
    with parser_support.start(tmp_path / "p.sock", "fork_and_sleep") as path:
        connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.connect(str(path))
        encoded = json.dumps(header(size=len(data), timeout=600)).encode()
        connection.sendall(struct.pack(">I", len(encoded)) + encoded)
        assert connection.recv(1) == parser.TAKEN
        connection.sendall(data)
        pids = _pids(pid_file)
        connection.close()

        assert all(_gone(pid) for pid in pids)


def test_one_child_runs_at_a_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # No sibling exists for a child taken over by a file to look into: a Python child is
    # dumpable from its exec until it says otherwise, Tesseract always (PR #74, M1).
    assert server.MAX_CHILDREN == 1
    monkeypatch.setattr(client, "QUEUE_WAIT", 1.0)
    with parser_support.start(tmp_path / "p.sock", "sleep") as path:
        held = []
        for _ in range(server.MAX_CHILDREN):
            connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            connection.connect(str(path))
            encoded = json.dumps(header(size=0, timeout=60)).encode()
            connection.sendall(struct.pack(">I", len(encoded)) + encoded)
            assert connection.recv(1) == parser.TAKEN
            held.append(connection)

        # The next waits in the backlog, past QUEUE_WAIT: busy, try again later.
        with pytest.raises(ParserUnavailableError):
            ask(path, b"")

        for connection in held:
            connection.close()


@pytest.mark.skipif(sys.platform != "linux", reason="PR_SET_DUMPABLE exists on Linux only")
def test_a_child_cannot_look_into_the_server(tmp_path: Path) -> None:
    """The server is undumpable: its own uid may not list its descriptors (the files of
    every request), read its environment or attach to it (security review of PR #74, M1)."""
    with parser_support.start(tmp_path / "p.sock", "inspect") as path:
        answer = ask(path, b"")

    assert answer["fd"] == "EACCES"
    assert answer["environ"] == "EACCES"
    assert answer["ptrace"] == "EPERM"


@pytest.mark.skipif(not parser_support.FILTERED, reason="the filter exists on Linux only")
def test_a_child_cannot_signal_or_limit_its_server(tmp_path: Path) -> None:
    """Re-review of PR #74, N1: a child may not end or stop the server that enforces its
    timeout (signal 0 to it, or to its own group), nor set the server's limits; the server
    still answers afterwards."""
    with parser_support.start(tmp_path / "p.sock", "signal_parent") as path:
        answer = ask(path, b"")
        assert answer == {"ok": True, "kill": "EPERM", "killpg": "EPERM", "prlimit": "EPERM"}
        assert ask(path, b"")["ok"] is True


def test_a_child_that_leaves_its_group_is_still_killed_at_the_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client, "SLACK", 5.0)
    monkeypatch.setattr(client, "QUEUE_WAIT", 5.0)
    first, second = tmp_path / "first", tmp_path / "second"
    with parser_support.start(tmp_path / "p.sock", "leave_group") as path:
        with pytest.raises(IsolationError):
            ask(path, str(first).encode(), timeout=1)
        assert all(_gone(pid) for pid in _pids(first))
        # Its slot is free again: the next request is taken (not "busy"), and ended too.
        with pytest.raises(IsolationError):
            ask(path, str(second).encode(), timeout=1)
        assert all(_gone(pid) for pid in _pids(second))


@pytest.mark.skipif(not parser_support.FILTERED, reason="the filter exists on Linux only")
def test_a_child_can_open_no_socket_and_has_no_environment(tmp_path: Path) -> None:
    with parser_support.start(tmp_path / "p.sock", "sockets") as path:
        answer = ask(path, b"")

    assert answer["inet"] is True
    assert answer["unix"] is True
    # The server's own (PATH only here); Python adds LC_CTYPE when it coerces the C locale.
    seen = answer["env"]
    assert isinstance(seen, list)
    assert set(seen) <= {"PATH", "LC_CTYPE"}


def test_the_real_launch_counts_a_pdf(tmp_path: Path) -> None:
    with parser_support.start(tmp_path / "p.sock", "real") as path:
        answer = ask(path, make_pdf(["een", "twee"]), limit=sandbox.COUNT_ANSWER_BYTES)

    assert sandbox.count_from(answer) == 2


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[]",
        b'{"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 10}',
        b'{"op": "count", "kind": "pdf", "max_pages": 0, "timeout": 10, "size": 1}',
        b'{"op": "count", "kind": "pdf", "max_pages": 1, "timeout": true, "size": 1}',
        b'{"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 0, "size": 1}',
        b'{"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 99999, "size": 1}',
        b'{"op": "count", "kind": "exe", "max_pages": 1, "timeout": 10, "size": 1}',
        b'{"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 10, "size": -1}',
        b'{"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 10, "size": 999999999999}',
    ],
)
def test_a_header_out_of_bounds_is_not_run(raw: bytes) -> None:
    assert server.parse_header(raw) is None


def test_a_good_header_is_read() -> None:
    raw = json.dumps(header("render", size=5, timeout=30, max_pages=4)).encode()

    assert server.parse_header(raw) == server.Request("render", "pdf", 4, 30.0, 5)


# --- the service: the filter, and what O3 decides -------------------------------------------


class StopError(Exception):
    pass


def _waits() -> None:
    raise StopError


def test_without_a_filter_the_parser_refuses_and_says_so(tmp_path: Path) -> None:
    assert server.WITHOUT_FILTER == "refuse"  # owner ruling O3, the default until it is made
    served: list[Path] = []

    with pytest.raises(StopError):
        server.run(
            tmp_path / "p.sock",
            tmp_path / "state",
            available=lambda: False,
            wait=_waits,
            serve=lambda path, **_: served.append(path),
        )

    assert served == []
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNAVAILABLE
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o640


def test_the_other_ruling_serves_without_a_filter_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "WITHOUT_FILTER", "uid_only")
    seen: dict[str, object] = {}

    def serve(path: Path, **options: object) -> None:
        seen.update(options)
        ready = options["ready"]
        assert callable(ready)
        ready()

    server.run(tmp_path / "p.sock", tmp_path / "state", available=lambda: False, serve=serve)

    assert seen["deny"] is not nosocket.deny_sockets
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNFILTERED


def test_with_a_filter_the_parser_serves_filtered(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def serve(path: Path, **options: object) -> None:
        seen.update(options)
        ready = options["ready"]
        assert callable(ready)
        ready()

    server.run(tmp_path / "p.sock", tmp_path / "state", available=lambda: True, serve=serve)

    assert seen["deny"] is nosocket.deny_sockets
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.READY


def test_the_parser_keeps_its_temporary_files_in_its_own_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every request's file and answer: in the parser's own `0700` directory, not the shared
    /tmp (review of PR #74, runtime L1)."""
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", None)
    own = tmp_path / "parser-tmp"
    own.mkdir()
    seen: list[str] = []

    def serve(path: Path, **options: object) -> None:
        seen.append(tempfile.gettempdir())

    server.run(
        tmp_path / "p.sock",
        tmp_path / "state",
        available=lambda: True,
        serve=serve,
        temporary=own,
    )

    assert seen == [str(own)]


def test_a_filter_refused_at_serving_is_unavailable(tmp_path: Path) -> None:
    def serve(path: Path, **options: object) -> None:
        raise nosocket.NoSocketError("refused")

    with pytest.raises(StopError):
        server.run(
            tmp_path / "p.sock",
            tmp_path / "state",
            available=lambda: True,
            wait=_waits,
            serve=serve,
        )

    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNAVAILABLE


def test_a_serving_server_writes_its_state_again(tmp_path: Path) -> None:
    """The beat (N1): while it serves, the server writes its state again, so a stopped one
    goes stale."""
    beats = tmp_path / "beats"
    code = (
        f"import sys; sys.path.insert(0, {str(parser_support.BACKEND)!r});"
        " from tests.parser_support import main_beating;"
        f" main_beating({str(tmp_path / 'p.sock')!r}, {str(beats)!r})"
    )
    process = subprocess.Popen(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-c", code], env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if beats.exists() and len(beats.read_text().splitlines()) >= 3:
                break
            time.sleep(0.1)
        assert beats.exists()
        assert len(beats.read_text().splitlines()) >= 3
    finally:
        process.kill()
        process.wait()


def test_a_state_not_written_again_reads_as_unavailable(tmp_path: Path) -> None:
    """A server that was stopped (SIGSTOP) or hangs no longer beats: its `ready` goes stale
    and the status page then says the parser is unavailable (N1)."""
    state = tmp_path / "state"
    server.write_state(parser.READY, state)
    written = state.stat().st_mtime

    def at(seconds: float) -> float:
        return written + seconds

    assert client.state(str(state), owner=os.getuid(), now=lambda: at(10)) == parser.READY
    assert client.state(str(state), owner=os.getuid(), now=lambda: at(parser.STALE + 1)) == (
        parser.UNAVAILABLE
    )
    server.write_state(parser.UNFILTERED, state)
    later = state.stat().st_mtime + parser.STALE + 1
    assert client.state(str(state), owner=os.getuid(), now=lambda: later) == parser.UNAVAILABLE
    assert server.BEAT * 3 < parser.STALE
    assert 2 * server.HEADER_WAIT + server.SEND_WAIT + server.BEAT < parser.STALE


def test_a_state_written_in_the_future_reads_as_unavailable(tmp_path: Path) -> None:
    """A child could set the state file's time to a far year; were the server then to stop,
    `ready` would never go stale (re-review of PR #88, N10). A time after now is stale."""
    state = tmp_path / "state"
    server.write_state(parser.READY, state)
    now = time.time()
    os.utime(state, (now + 10 * 365 * 86400, now + 10 * 365 * 86400))
    assert client.state(str(state), owner=os.getuid(), now=lambda: now) == parser.UNAVAILABLE
    os.utime(state, (now + 60, now + 60))
    assert client.state(str(state), owner=os.getuid(), now=lambda: now) == parser.UNAVAILABLE
    os.utime(state, (now - 1, now - 1))
    assert client.state(str(state), owner=os.getuid(), now=lambda: now) == parser.READY


def test_no_state_file_reads_as_nothing(tmp_path: Path) -> None:
    assert client.state(str(tmp_path / "missing"), owner=os.getuid()) == ""


# --- what the api reads from the parser's directory (review of PR #74, runtime L3) ---------


def test_the_state_is_one_of_three_words_or_nothing(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.write_text("ready\n")
    assert client.state(str(state), owner=os.getuid()) == parser.READY
    state.write_text("anything else the parser could write\n")
    assert client.state(str(state), owner=os.getuid()) == ""


def test_a_state_that_is_a_link_is_not_followed(tmp_path: Path) -> None:
    # A child taken over by a file could point `state` at a key the api may read.
    target = tmp_path / "master_key"
    target.write_text("ready\n")
    (tmp_path / "state").symlink_to(target)
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == ""


def test_a_state_of_another_owner_or_not_a_file_is_nothing(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.write_text("ready\n")
    assert client.state(str(state), owner=os.getuid() + 1) == ""
    assert client.state(str(state)) == ("ready" if os.getuid() == ids.PARSER else "")
    folder = tmp_path / "folder"
    folder.mkdir()
    assert client.state(str(folder), owner=os.getuid()) == ""


def test_a_server_whose_socket_name_is_gone_stops(tmp_path: Path) -> None:
    """A child that unlinks `parser.sock` must not leave a server listening on a name nobody
    can reach: it stops, and s6 starts it again (review of PR #74, runtime L3)."""
    with parser_support.start_process(tmp_path / "p.sock", "count") as (path, process):
        path.unlink()
        deadline = time.monotonic() + 10
        while process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        assert process.poll() is not None


def test_a_file_planted_at_the_socket_name_does_not_stop_the_next_start(tmp_path: Path) -> None:
    """A child could leave a regular file (or a link) at `parser.sock`; the server started
    again must still bind there, not fail every second (review of PR #74, runtime L3)."""
    planted = tmp_path / "p.sock"
    planted.write_text("not a socket")
    with parser_support.start(planted, "count") as path:
        assert ask(path, b"abc") == {"ok": True, "pages": 3}


def test_a_directory_planted_at_the_socket_name_does_not_stop_the_next_start(
    tmp_path: Path,
) -> None:
    """`unlink` + `mkdir` of `parser.sock` by a child must not make every later bind fail
    (re-review of PR #74, N2), whatever the directory holds: one the owner cannot list
    included. It is moved aside, then removed as far as it can be."""
    folder = tmp_path / "f.sock"
    folder.mkdir()
    (folder / "inside").write_text("x")
    closed = folder / "closed"
    closed.mkdir()
    (closed / "deeper").write_text("x")
    closed.chmod(0)
    try:
        with parser_support.start(folder, "count") as path:
            assert ask(path, b"abc") == {"ok": True, "pages": 3}
        assert not any(entry.is_symlink() for entry in tmp_path.iterdir())
    finally:
        for leftover in tmp_path.glob(".f.sock.stale-*/closed"):
            leftover.chmod(0o700)


def test_a_socket_that_cannot_be_bound_says_unavailable_and_exits(tmp_path: Path) -> None:
    """No crash every second, no `ready` left from before: the state says unavailable, and
    the process ends after a wait so s6 tries again (N2)."""
    state = tmp_path / "state"
    server.write_state(parser.READY, state)
    waited: list[bool] = []

    def serve(path: Path, **options: object) -> None:
        raise server.ListenError("OSError")

    code = server.run(
        tmp_path / "p.sock",
        state,
        available=lambda: True,
        serve=serve,
        retry=lambda: waited.append(True),
    )

    assert code == 1
    assert waited == [True]
    assert client.state(str(state), owner=os.getuid()) == parser.UNAVAILABLE


def test_a_name_that_cannot_be_cleared_is_a_listen_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    planted = tmp_path / "p.sock"
    planted.mkdir()

    def refuse(source: object, target: object) -> None:
        raise PermissionError(13, "refused")

    monkeypatch.setattr(os, "rename", refuse)

    with pytest.raises(server.ListenError):
        server._listen(planted, 1)


def test_a_server_whose_socket_name_points_elsewhere_stops(tmp_path: Path) -> None:
    with parser_support.start_process(tmp_path / "p.sock", "count") as (path, process):
        path.unlink()
        other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        other.bind(str(path))
        try:
            deadline = time.monotonic() + 10
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            assert process.poll() is not None
        finally:
            other.close()


# --- the state file in the parser's own directory (re-review of PR #88, N7) ---------------


def test_a_failing_beat_is_said_once_and_the_server_serves_on(tmp_path: Path) -> None:
    """A directory at `.state.new`, or the parser's directories at mode 000, make the beat
    fail. The server must not crash on it (every later start would fail the same way): one
    line with the errno name, then it serves on."""
    beats = tmp_path / "beats"
    socket_path = tmp_path / "p.sock"
    code = (
        f"import sys; sys.path.insert(0, {str(parser_support.BACKEND)!r});"
        " from tests.parser_support import main_failing_beat;"
        f" main_failing_beat({str(socket_path)!r}, {str(beats)!r})"
    )
    process = subprocess.Popen(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-c", code],
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if beats.exists() and len(beats.read_text().splitlines()) >= 3:
                break
            time.sleep(0.1)
        assert len(beats.read_text().splitlines()) >= 3
        assert process.poll() is None
        assert ask(socket_path, b"abc") == {"ok": True, "pages": 3}
    finally:
        process.kill()
        _out, err = process.communicate()
    lines = [line for line in err.decode().splitlines() if line.strip()]
    assert lines == [
        "brievie parser: the state could not be written (EISDIR); serving on",
    ]


def test_a_beat_that_works_again_is_said_once(capsys: pytest.CaptureFixture[str]) -> None:
    results: list[OSError | None] = [
        PermissionError(13, "x"),
        PermissionError(13, "x"),
        None,
        None,
        OSError(28, "x"),
    ]

    def write() -> None:
        failure = results.pop(0)
        if failure is not None:
            raise failure

    said = server._StateWriter(write)
    assert [said() for _ in range(5)] == [False, False, True, True, False]
    assert capsys.readouterr().err.splitlines() == [
        "brievie parser: the state could not be written (EACCES); serving on",
        "brievie parser: the state is written again",
        "brievie parser: the state could not be written (ENOSPC); serving on",
    ]


@pytest.mark.parametrize("planted", ["directory", "link", "fifo", "file"])
def test_whatever_is_at_the_states_new_name_is_stepped_aside(tmp_path: Path, planted: str) -> None:
    """A child taken over by a file may leave anything at `.state.new` (the directory is the
    parser's own). The next write must neither fail on it, nor follow a link, nor block on a
    FIFO; it goes the way N2 clears the socket's name."""
    state = tmp_path / "state"
    scratch = tmp_path / ".state.new"
    target = tmp_path / "elsewhere"
    target.write_text("untouched\n")
    if planted == "directory":
        scratch.mkdir()
        (scratch / "inside").write_text("x")
    elif planted == "link":
        scratch.symlink_to(target)
    elif planted == "fifo":
        os.mkfifo(scratch)
    else:
        scratch.write_text("anything")

    server.write_state(parser.READY, state)

    assert client.state(str(state), owner=os.getuid()) == parser.READY
    assert target.read_text() == "untouched\n"
    assert not scratch.exists()
    assert not scratch.is_symlink()


def test_a_directory_at_the_states_own_name_is_stepped_aside(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()
    (state / "inside").write_text("x")

    server.write_state(parser.READY, state)

    assert client.state(str(state), owner=os.getuid()) == parser.READY


def test_a_state_that_cannot_be_written_does_not_crash_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The parser's directories at mode 000: the bind fails and so does the state. The start
    says both and exits after its wait, so s6 does not start it again every second (N7)."""

    def refuse(text: str, path: Path) -> None:
        raise PermissionError(13, "refused")

    monkeypatch.setattr(server, "write_state", refuse)
    waited: list[bool] = []

    def serve(path: Path, **options: object) -> None:
        raise server.ListenError("PermissionError")

    code = server.run(
        tmp_path / "p.sock",
        tmp_path / "state",
        available=lambda: True,
        serve=serve,
        retry=lambda: waited.append(True),
    )

    assert code == 1
    assert waited == [True]
    err = capsys.readouterr().err
    assert "the state could not be written (EACCES)" in err


def test_an_os_error_while_serving_exits_after_the_wait(tmp_path: Path) -> None:
    """Whatever else fails as an OSError while serving ends with a wait and exit 1, never a
    traceback that s6 repeats every second."""
    waited: list[bool] = []

    def serve(path: Path, **options: object) -> None:
        raise PermissionError(13, "refused")

    code = server.run(
        tmp_path / "p.sock",
        tmp_path / "state",
        available=lambda: True,
        serve=serve,
        retry=lambda: waited.append(True),
    )

    assert code == 1
    assert waited == [True]
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNAVAILABLE


# --- the sweep before every start (re-review of PR #74, N1) -------------------------------


def _process(
    proc: Path, pid: int, uids: str, state: str = "S (sleeping)", *, threads: int = 1
) -> None:
    folder = proc / str(pid)
    folder.mkdir()
    (folder / "status").write_text(f"Name:\tx\nState:\t{state}\nUid:\t{uids}\nGid:\t1 1 1 1\n")
    (folder / "task").mkdir()
    for number in range(threads):
        (folder / "task" / str(pid + number)).mkdir()


def _ended_in(proc: Path, pid: int) -> None:
    """The fake process ended: its /proc entry goes."""
    shutil.rmtree(proc / str(pid))


def _no_pidfd(pid: int) -> int:
    """A kernel or runtime without `pidfd_open`: the sweep falls back to `kill`."""
    raise OSError(38, "ENOSYS")


def test_the_sweep_finds_every_process_of_the_parsers_uid_but_zombies(tmp_path: Path) -> None:
    uid = ids.PARSER
    _process(tmp_path, 1, "0\t0\t0\t0")
    _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")
    _process(tmp_path, 41, f"{uid}\t{uid}\t{uid}\t{uid}", "T (stopped)")
    _process(tmp_path, 42, f"{ids.API}\t{ids.API}\t{uid}\t{ids.API}")  # a saved uid counts
    _process(tmp_path, 43, f"{uid}\t{uid}\t{uid}\t{uid}", "Z (zombie)")
    _process(tmp_path, 44, f"{ids.API}\t{ids.API}\t{ids.API}\t{ids.API}")
    (tmp_path / "self").mkdir()

    assert sweep.strays(uid, proc=tmp_path, own=99) == [40, 41, 42]
    assert sweep.strays(uid, proc=tmp_path, own=40) == [41, 42]


def test_the_sweep_kills_until_none_is_left(tmp_path: Path) -> None:
    uid = ids.PARSER
    _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")
    _process(tmp_path, 41, f"{uid}\t{uid}\t{uid}\t{uid}", "T (stopped)")
    _process(tmp_path, 44, f"{ids.API}\t{ids.API}\t{ids.API}\t{ids.API}")
    sent: list[tuple[int, int]] = []

    def kill(pid: int, number: int) -> None:
        sent.append((pid, number))
        _ended_in(tmp_path, pid)

    ended, left = sweep.end_strays(
        uid, proc=tmp_path, kill=kill, open_pidfd=_no_pidfd, pause=lambda _s: None
    )

    assert (ended, left) == (2, [])
    assert sent == [(40, signal.SIGKILL), (41, signal.SIGKILL)]
    assert (tmp_path / "44").exists()


def test_the_sweep_gives_up_at_its_deadline_and_says_who_is_left(tmp_path: Path) -> None:
    uid = ids.PARSER
    _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")
    clock = iter([0.0, 1.0, 10.0])

    ended, left = sweep.end_strays(
        uid,
        proc=tmp_path,
        kill=lambda _pid, _number: None,
        open_pidfd=_no_pidfd,
        clock=lambda: next(clock),
        pause=lambda _s: None,
        deadline=5.0,
    )

    assert (ended, left) == (1, [40])


def test_the_sweep_ends_a_thread_group_whose_leader_is_dead(tmp_path: Path) -> None:
    """A thread group whose leader exited while other threads run shows `Z` at its tgid
    (re-review of PR #88, N10). A real zombie (one task) holds nothing and counts as gone;
    a `Z` with living threads is a stray."""
    uid = ids.PARSER
    _process(tmp_path, 43, f"{uid}\t{uid}\t{uid}\t{uid}", "Z (zombie)")
    _process(tmp_path, 50, f"{uid}\t{uid}\t{uid}\t{uid}", "Z (zombie)", threads=3)
    _process(tmp_path, 60, f"{ids.API}\t{ids.API}\t{ids.API}\t{ids.API}", "Z (zombie)", threads=3)
    _process(tmp_path, 70, f"{uid}\t{uid}\t{uid}\t{uid}", "X (dead)", threads=2)

    assert sweep.strays(uid, proc=tmp_path, own=99) == [50]


class FakePidfds:
    """`pidfd_open` and `pidfd_send_signal` for a fake /proc: a real descriptor (of
    /dev/null) per opened pid, and what was signalled through which."""

    def __init__(self, proc: Path, *, reuse: dict[int, str] | None = None) -> None:
        self.proc = proc
        self.reuse = reuse or {}
        self.opened: dict[int, int] = {}
        self.signalled: list[tuple[int, int]] = []

    def open(self, pid: int) -> int:
        if not (self.proc / str(pid)).exists():
            raise ProcessLookupError(3, "ESRCH")
        descriptor = os.open(os.devnull, os.O_RDONLY)
        self.opened[descriptor] = pid
        # The pid was given to another process between the sweep's read and the open.
        if pid in self.reuse:
            (self.proc / str(pid) / "status").write_text(self.reuse[pid])
        return descriptor

    def send(self, descriptor: int, number: int) -> None:
        pid = self.opened[descriptor]
        self.signalled.append((pid, number))
        _ended_in(self.proc, pid)


def test_the_sweep_signals_through_a_pidfd_and_never_kills_by_pid(tmp_path: Path) -> None:
    uid = ids.PARSER
    _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")
    _process(tmp_path, 50, f"{uid}\t{uid}\t{uid}\t{uid}", "Z (zombie)", threads=2)
    pidfds = FakePidfds(tmp_path)

    def kill(pid: int, number: int) -> None:
        raise AssertionError("kill by pid while a pidfd exists")

    ended, left = sweep.end_strays(
        uid,
        proc=tmp_path,
        kill=kill,
        open_pidfd=pidfds.open,
        signal_pidfd=pidfds.send,
        pause=lambda _s: None,
    )

    assert (ended, left) == (2, [])
    assert pidfds.signalled == [(40, signal.SIGKILL), (50, signal.SIGKILL)]
    for descriptor in pidfds.opened:
        with pytest.raises(OSError, match="Bad file descriptor"):
            os.fstat(descriptor)  # closed again


def test_the_sweep_reads_the_uid_again_through_the_pidfd(tmp_path: Path) -> None:
    """Between reading /proc/<pid> and opening its pidfd the pid may be given to another
    process (of another uid): the uid is read again once the descriptor holds the process,
    and that process is left alone."""
    uid = ids.PARSER
    _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")
    other = f"Name:\tx\nState:\tS (sleeping)\nUid:\t{ids.API}\t{ids.API}\t{ids.API}\t{ids.API}\n"
    pidfds = FakePidfds(tmp_path, reuse={40: other})

    ended, left = sweep.end_strays(
        uid,
        proc=tmp_path,
        kill=lambda _pid, _number: None,
        open_pidfd=pidfds.open,
        signal_pidfd=pidfds.send,
        pause=lambda _s: None,
    )

    assert pidfds.signalled == []
    assert (ended, left) == (0, [])


def test_the_sweep_falls_back_to_kill_without_pidfds(tmp_path: Path) -> None:
    uid = ids.PARSER
    _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")
    sent: list[tuple[int, int]] = []

    def kill(pid: int, number: int) -> None:
        sent.append((pid, number))
        _ended_in(tmp_path, pid)

    for refusal in (OSError(38, "ENOSYS"), PermissionError(1, "EPERM")):
        sent.clear()
        if not (tmp_path / "40").exists():
            _process(tmp_path, 40, f"{uid}\t{uid}\t{uid}\t{uid}")

        def refuse(pid: int, error: OSError = refusal) -> int:
            raise error

        ended, left = sweep.end_strays(
            uid, proc=tmp_path, kill=kill, open_pidfd=refuse, pause=lambda _s: None
        )
        assert (ended, left) == (1, [])
        assert sent == [(40, signal.SIGKILL)]


real_pidfds = pytest.mark.skipif(
    sys.platform != "linux" or os.uname().machine not in ("x86_64", "aarch64"),
    reason="pidfds and /proc exist on Linux",
)


def _killed(pid: int) -> bool:
    _, status = os.waitpid(pid, 0)
    return os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL


@real_pidfds
def test_the_sweep_ends_a_real_process_through_its_pidfd() -> None:
    """The real `pidfd_open` and `pidfd_send_signal` on a child of this test's own uid;
    `kill` by pid is never used."""
    pid = os.fork()
    if pid == 0:  # pragma: no cover (the child sleeps until killed)
        time.sleep(60)
        os._exit(0)

    def kill(target: int, number: int) -> None:
        raise AssertionError("kill by pid while a pidfd exists")

    try:
        assert sweep.end(pid, os.getuid(), kill=kill)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    assert _killed(pid)


@real_pidfds
def test_a_real_thread_group_whose_leader_exited_is_a_stray() -> None:
    """A leader that called the raw `exit` (not `exit_group`) while a thread runs shows `Z`
    at its tgid with two tasks: a stray, and the sweep ends the whole group."""
    exit_call = {"x86_64": 60, "aarch64": 93}[os.uname().machine]
    pid = os.fork()
    if pid == 0:  # pragma: no cover (the leader exits, its thread sleeps until killed)
        import ctypes

        threading.Thread(target=time.sleep, args=(60,), daemon=True).start()
        time.sleep(0.2)
        ctypes.CDLL(None).syscall(exit_call, 0)
        os._exit(1)
    entry = Path(f"/proc/{pid}")
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            state = (entry / "status").read_text()
            if "\nState:\tZ" in state and len(list((entry / "task").iterdir())) == 2:
                break
            time.sleep(0.05)
        assert sweep.is_stray(entry, os.getuid())
        assert sweep.end(pid, os.getuid())
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
    assert _killed(pid)


def test_the_sweep_never_touches_root_and_refuses_off_the_image() -> None:
    with pytest.raises(ValueError, match="root"):
        sweep.end_strays(0)
    if sys.platform != "linux" or os.geteuid() != 0:
        assert sweep.main() == 2
