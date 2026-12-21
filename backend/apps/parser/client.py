"""Asking the parser process (spec S 5.1): the api, the worker and intake, under layout `two`.

`ask` sends one request and returns the answer as a JSON object with a boolean `ok`, checked
like `sandbox.execute` checks its child's. A parser that cannot be reached, refuses no header
but takes no request within `QUEUE_WAIT`, is `ParserUnavailableError`; anything else that goes
wrong (a malformed or oversized answer, no answer in time, a closed connection) is
`IsolationError("")`. Nothing of the file or the answer is logged.

Which parser: `choose` (pure) and `socket_path`. The built-in one when it says it serves, else
the parser container (design 2026-12-15) when it does, else the built-in path, which answers
`ParserUnavailableError` as before. `apps.intake.sandbox`, `apps.access.reading` and
`apps.access.status` all ask `choose`, so the banner says what the worker does.
"""

import json
import os
import socket
import stat
import struct
import time
from collections.abc import Callable, Mapping
from typing import Literal

from apps import parser
from apps.common import ids
from apps.intake.sandbox import IsolationError, ParserUnavailableError

# The parser runs one request at a time; the next waits for the child up to this long.
QUEUE_WAIT = 120.0
CONNECT_WAIT = 5.0
# Starting the child (a fresh interpreter) and sending the answer, beyond its own time.
SLACK = 10.0
_LENGTH = struct.Struct(">I")
# Who must hold the other end of the socket, and own the state file (`SO_PEERCRED`, read
# after `connect` and before a byte is sent): the image's own parser server runs as uid
# `parser`; the parser container's server as root of that container (with SETUID, SETGID and
# KILL only), its children as uid `parser` (design 2026-12-15, threat model). A child can
# therefore never pass for the server there, and a name that leads anywhere else (a link to
# PostgreSQL's or the api's socket, swapped in after `lstat`) is refused.
BUILTIN_UID = ids.PARSER
EXTERNAL_UID = 0
_CREDENTIALS = struct.Struct("3i")


def peer_uid(connection: socket.socket) -> int | None:
    """The uid of the process that holds the other end (Linux `SO_PEERCRED`); None where
    the kernel cannot say."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        return None
    try:
        raw = connection.getsockopt(socket.SOL_SOCKET, option, _CREDENTIALS.size)
    except OSError:
        return None
    _pid, uid, _gid = _CREDENTIALS.unpack(raw)
    return int(uid)


def peer_is(expected: int, found: int | None) -> bool:
    """Pure: the peer may be sent a letter only when the kernel named exactly this uid."""
    return found is not None and found == expected


def _receive(connection: socket.socket, count: int, deadline: float) -> bytes:
    chunks: list[bytes] = []
    left = count
    while left:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        connection.settimeout(remaining)
        chunk = connection.recv(min(left, 1024 * 1024))
        if not chunk:
            raise ConnectionError("closed")
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def _header_bytes(header: Mapping[str, object], data: bytes) -> bytes:
    if header.get("size") != len(data) or len(data) > parser.BODY_BYTES_MAX:
        raise IsolationError("")
    encoded = json.dumps(dict(header), separators=(",", ":")).encode()
    if len(encoded) > parser.HEADER_BYTES_MAX:
        raise IsolationError("")
    return _LENGTH.pack(len(encoded)) + encoded


def _still_served(target: str, peer: int) -> bool:
    """Whether a server of uid `peer` still listens at `target`. The probe sends nothing:
    the server reads no header and closes it."""
    try:
        if not stat.S_ISSOCK(os.lstat(target).st_mode):
            return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(CONNECT_WAIT)
            probe.connect(target)
            return peer_is(peer, peer_uid(probe))
    except OSError:
        return False


def ask(
    header: Mapping[str, object],
    data: bytes,
    *,
    timeout: float,
    answer_limit: int,
    path: str | None = None,
    peer: int | None = None,
) -> dict[str, object]:
    """One request to the parser at `path` (default `apps.parser.SOCKET`), whose server must
    run as uid `peer` (default `BUILTIN_UID`); anything else is `ParserUnavailableError`
    before the header is sent."""
    request = _header_bytes(header, data)
    target = path or parser.SOCKET
    # The parser owns the directory of its socket (and in the parser container a child
    # without the filter could make files there): only a socket is connected to, never a
    # link or anything else planted at its name.
    try:
        if not stat.S_ISSOCK(os.lstat(target).st_mode):
            raise ParserUnavailableError
    except OSError:
        raise ParserUnavailableError from None
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        try:
            connection.settimeout(CONNECT_WAIT)
            connection.connect(target)
            if not peer_is(BUILTIN_UID if peer is None else peer, peer_uid(connection)):
                raise ParserUnavailableError
            connection.sendall(request)
            taken = _receive(connection, 1, time.monotonic() + QUEUE_WAIT)
        except OSError:
            # Not there, not ours to open, gone, or busy past QUEUE_WAIT (TimeoutError).
            raise ParserUnavailableError from None
        if taken != parser.TAKEN:
            raise IsolationError("")
        try:
            deadline = time.monotonic() + timeout + SLACK
            connection.settimeout(max(deadline - time.monotonic(), 0.001))
            connection.sendall(data)
            (length,) = _LENGTH.unpack(_receive(connection, _LENGTH.size, deadline))
            if length > answer_limit:
                raise IsolationError("")
            raw = _receive(connection, length, deadline)
        except OSError:
            # The parser itself went away while it read (stopped, restarted): not the file's
            # fault, so the letter waits instead of failing `file_unreadable` (e2e test of
            # 0.9.0, K13). A server that stops closes its listener first (`server.serve`).
            if not _still_served(target, BUILTIN_UID if peer is None else peer):
                raise ParserUnavailableError from None
            raise IsolationError("") from None
    finally:
        connection.close()
    try:
        answer = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise IsolationError("") from None
    if not isinstance(answer, dict) or not isinstance(answer.get("ok"), bool):
        raise IsolationError("")
    return answer


_WORDS = frozenset({parser.READY, parser.UNFILTERED, parser.UNAVAILABLE})


def state(
    path: str | None = None, *, owner: int | None = None, now: Callable[[], float] = time.time
) -> str:
    """What the parser wrote about itself: `apps.parser.READY`, `UNFILTERED` or
    `UNAVAILABLE`, else `""` (not started yet, not this form, or anything else). A word the
    server has not written again for `parser.STALE` seconds reads as `UNAVAILABLE`: the
    server was stopped or hangs (re-review of PR #74, N1).

    The parser owns the directory, so a child taken over by a file could put a link to a
    key the api may read there (review of PR #74, runtime L3): the name is opened without
    following a link, must be a regular file of the parser's uid, and only one of the three
    words is ever returned. A time after now is stale too: a child could otherwise date the
    file in a far year, and a server stopped then would read `ready` for ever (re-review of
    PR #88, N10)."""
    found = _word(path or parser.STATE, ids.PARSER if owner is None else owner)
    if found is None:
        return ""
    word, written = found
    age = now() - written
    if age < 0 or age > parser.STALE:
        return parser.UNAVAILABLE
    return word


def _word(path: str, owner: int) -> tuple[str, float] | None:
    """The word in the state file and when it was written; None when there is none (no
    link followed, a regular file of `owner`, one of the three words)."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        found = os.fstat(descriptor)
        if not stat.S_ISREG(found.st_mode) or found.st_uid != owner:
            return None
        word = os.read(descriptor, 64).decode("ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(descriptor)
    return (word, found.st_mtime) if word in _WORDS else None


def refused(path: str | None = None, *, owner: int | None = None) -> bool:
    """Whether the built-in parser said itself that it does not serve: the word
    `unavailable`, which only its refusal on a kernel without the filter writes (once, so its
    age does not count). A parser that hangs or restarts leaves `ready` or nothing (review of
    PR #180, B-2)."""
    found = _word(path or parser.STATE, ids.PARSER if owner is None else owner)
    return found is not None and found[0] == parser.UNAVAILABLE


Where = Literal["builtin", "external", ""]
# The words with which the built-in parser serves (`UNFILTERED` only under the other answer
# of owner ruling O3).
_SERVING = frozenset({parser.READY, parser.UNFILTERED})


def choose(builtin: str, external: str) -> Where:
    """Which parser reads, from the two states (`state()` of each): the built-in one when it
    serves, else the parser container when it says `ready`, else none ("")."""
    if builtin in _SERVING:
        return "builtin"
    if external == parser.READY:
        return "external"
    return ""


def external_state() -> str:
    """The parser container's word (`state` of `parser.EXTERNAL_STATE`, written by its
    server, root of that container)."""
    return state(parser.EXTERNAL_STATE, owner=EXTERNAL_UID)


def where() -> Where:
    return choose(state(), external_state())


def target() -> tuple[str, int]:
    """The socket to ask and the uid its server must run as: the parser container's only
    when `choose` says so."""
    if where() == "external":
        return parser.EXTERNAL_SOCKET, EXTERNAL_UID
    return parser.SOCKET, BUILTIN_UID


def socket_path() -> str:
    return target()[0]
