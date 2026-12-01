"""Asking the parser process (spec S 5.1): the api, the worker and intake, under layout `two`.

`ask` sends one request and returns the answer as a JSON object with a boolean `ok`, checked
like `sandbox.execute` checks its child's. A parser that cannot be reached, refuses no header
but takes no request within `QUEUE_WAIT`, is `ParserUnavailableError`; anything else that goes
wrong (a malformed or oversized answer, no answer in time, a closed connection) is
`IsolationError("")`. Nothing of the file or the answer is logged.
"""

import json
import socket
import struct
import time
from collections.abc import Mapping
from pathlib import Path

from apps import parser
from apps.intake.sandbox import IsolationError, ParserUnavailableError

# The parser runs two requests at once; a third waits for a free child up to this long.
QUEUE_WAIT = 120.0
CONNECT_WAIT = 5.0
# Starting the child (a fresh interpreter) and sending the answer, beyond its own time.
SLACK = 10.0
_LENGTH = struct.Struct(">I")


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


def ask(
    header: Mapping[str, object],
    data: bytes,
    *,
    timeout: float,
    answer_limit: int,
    path: str | None = None,
) -> dict[str, object]:
    """One request to the parser at `path` (default `apps.parser.SOCKET`)."""
    request = _header_bytes(header, data)
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        try:
            connection.settimeout(CONNECT_WAIT)
            connection.connect(path or parser.SOCKET)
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


def state(path: str | None = None) -> str:
    """What the parser wrote about itself (`apps.parser.READY` and so on); `""` when there
    is nothing to read (not started yet, or not this form)."""
    try:
        with Path(path or parser.STATE).open(encoding="ascii") as handle:
            return handle.read(64).strip()
    except (OSError, UnicodeDecodeError):
        return ""
