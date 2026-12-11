"""Paperless-ngx's REST API as Brievie uses it (export-integration spec S 7.2), over the one
guarded call (`apps.common.outbound.call`). No Django, no database: the CI proof
(`.github/scripts/paperless-proof.py`) runs these functions against a real Paperless-ngx, and
`apps.integrations.paperless` (the sender) calls them with no transaction open.

What the proof recorded (DECISIONS, "2026-12: Paperless, what a real one answers") and the
code relies on:

- `Authorization: Token <token>`; a wrong token answers 401 on every list endpoint. The API
  root `/api/` answers a redirect (302) with or without a token, so the test calls a list.
- Every path ends in `/`: without it Paperless redirects, and Brievie follows no redirect.
- Names are looked up with `name__iexact` (exact, case-insensitive); the answer is checked
  here too, so a filter Paperless ignored can never pick another name.
- Correspondents, document types and tags are made with `matching_algorithm` 0 (none):
  Paperless's default would start matching them against the user's other documents.
- `post_document` answers the consumption task's id as a JSON string; `GET
  /api/tasks/?task_id=<id>` answers a list with `status` and `related_document`.

Nothing here logs. An answer's body is parsed only when it was read whole (`truncated`
false) and is never kept beyond the ids it gives.
"""

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final
from urllib.parse import quote

from apps.common import outbound

# Failure codes of this kind (spec S 15), besides the guard's own.
FORBIDDEN: Final = "paperless_forbidden"
DUPLICATE: Final = "paperless_duplicate"
CONSUME_FAILED: Final = "paperless_consume_failed"
# An answer Brievie cannot read (not JSON, not the shape the proof recorded, cut off).
UNEXPECTED: Final = "paperless_unexpected"
# Not Paperless's answer: the caller said no right before a name would be made.
STOPPED: Final = "stopped"
# The letter went, and Brievie will not ask Paperless about it any more (the integration
# stopped, its consent moved, or the last poll had no answer): it stays `sent`.
UNCONFIRMED: Final = "paperless_unconfirmed"

# The kinds of names a letter brings along.
CORRESPONDENTS: Final = "correspondents"
DOCUMENT_TYPES: Final = "document_types"
TAGS: Final = "tags"
KINDS: Final = (CORRESPONDENTS, DOCUMENT_TYPES, TAGS)

# Paperless's own limit on a name (its models: 128 characters).
MAX_NAME: Final = 128
# A title (its model: 128 characters).
MAX_TITLE: Final = 128
# The file name sent with the document.
MAX_FILE_NAME: Final = 100

# The task states of Paperless (lower case in API version 10).
TASK_DONE: Final = "success"
TASK_FAILED: Final = frozenset({"failure", "revoked"})
# The API version Brievie speaks (Paperless-ngx 3.5.1 answers 9 and 10, refuses 8 and 11
# with 406; the default is 10). Pinned, so a later default cannot change the shapes.
API_VERSION: Final = 10

type Caller = Callable[..., outbound.Answer]

_UNSAFE = re.compile(r"[\x00-\x1f\x7f\"\\]")


@dataclass(frozen=True)
class Client:
    """Where and as whom: the integration's address (with any path prefix), its token (for
    this call only; never in a repr), and the guard's settings."""

    address: str
    token: str = field(repr=False)
    plain_http: bool = False
    ca_pem: str = ""
    caller: Caller = outbound.call

    def url(self, path: str) -> str:
        return self.address.rstrip("/") + path

    def call(
        self, method: str, path: str, *, body: bytes = b"", content_type: str = ""
    ) -> outbound.Answer:
        headers = {
            "Authorization": f"Token {self.token}",
            "Accept": f"application/json; version={API_VERSION}",
            "User-Agent": "Brievie",
        }
        if content_type:
            headers["Content-Type"] = content_type
        return self.caller(
            method,
            self.url(path),
            headers=headers,
            body=body,
            allow_plain_http=self.plain_http,
            ca_pem=self.ca_pem,
        )


@dataclass(frozen=True)
class Found:
    """An id, or the failure code ("" with an id)."""

    id: int | None = None
    code: str = ""


@dataclass(frozen=True)
class TaskState:
    """A consumption task: `done` with the document's id, `failed` with a code, or neither
    (still waiting; also when Paperless does not know the task yet)."""

    done: bool = False
    failed: bool = False
    document_id: int | None = None
    code: str = ""


def _code(answer: outbound.Answer) -> str:
    """A failure of a call as Brievie names it; "" for a 2xx."""
    if answer.ok:
        return ""
    if answer.code == outbound.FORBIDDEN:
        return FORBIDDEN
    return answer.code


def _json(answer: outbound.Answer) -> object:
    """The answer's JSON, or None when it was cut off or is not JSON."""
    if answer.truncated:
        return None
    try:
        parsed: object = json.loads(answer.body)
    except ValueError:
        return None
    return parsed


def clean(text: str, limit: int) -> str:
    """Text for a name, a title or a form field: one line, no quote or backslash (a
    multipart header and a JSON value stay what they are), at most `limit` characters."""
    return " ".join(_UNSAFE.sub(" ", text).split())[:limit]


def check(client: Client) -> str:
    """ "Verbinding testen": one authenticated read of a list ("" when it answered)."""
    return _code(client.call("GET", "/api/tags/?page_size=1"))


def _rows(data: object) -> list[dict[str, object]]:
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


def find(client: Client, kind: str, name: str) -> Found:
    """The id of the correspondent, document type or tag called `name` (case-insensitive);
    `Found()` (no id, no code) when there is none."""
    if kind not in KINDS:
        raise ValueError("Unknown kind of name.")
    answer = client.call("GET", f"/api/{kind}/?name__iexact={quote(name, safe='')}")
    code = _code(answer)
    if code:
        return Found(code=code)
    data = _json(answer)
    if not isinstance(data, dict):
        return Found(code=UNEXPECTED)
    for row in _rows(data):
        found_id, found_name = row.get("id"), row.get("name")
        if isinstance(found_id, int) and isinstance(found_name, str) and _same(found_name, name):
            return Found(found_id)
    return Found()


def find_or_create(
    client: Client, kind: str, name: str, *, may_create: Callable[[], bool] = lambda: True
) -> Found:
    """The id for `name`, made when Paperless has none (with automatic matching off). A
    second try after a refused create finds one that another call made meanwhile.
    `may_create` is asked right before a name is made: no, and nothing is made (`STOPPED`)."""
    shown = clean(name, MAX_NAME)
    if not shown:
        raise ValueError("An empty name.")
    found = find(client, kind, shown)
    if found.id is not None or found.code:
        return found
    if not may_create():
        return Found(code=STOPPED)
    answer = client.call(
        "POST",
        f"/api/{kind}/",
        body=json.dumps({"name": shown, "matching_algorithm": 0}).encode(),
        content_type="application/json",
    )
    code = _code(answer)
    if code == outbound.REJECTED:
        # 400: the name exists already (made meanwhile, or not visible to this user).
        again = find(client, kind, shown)
        return again if again.id is not None or again.code else Found(code=FORBIDDEN)
    if code:
        return Found(code=code)
    data = _json(answer)
    made = data.get("id") if isinstance(data, dict) else None
    return Found(made) if isinstance(made, int) else Found(code=UNEXPECTED)


def find_document(client: Client, sha256: str) -> Found:
    """A document Paperless already holds with exactly this file. Paperless 3.5.1 keeps the
    original's SHA-256 as `checksum` and filters on `checksum__iexact`; an unknown filter
    would be ignored (every document answered), so a hit counts only when the document's
    own `original_checksum` (its metadata) is this one."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError("Not a SHA-256 checksum.")
    answer = client.call("GET", f"/api/documents/?checksum__iexact={sha256}&fields=id")
    code = _code(answer)
    if code:
        return Found(code=code)
    data = _json(answer)
    if not isinstance(data, dict):
        return Found(code=UNEXPECTED)
    for row in _rows(data)[:1]:
        found_id = row.get("id")
        if not isinstance(found_id, int) or isinstance(found_id, bool):
            continue
        meta = client.call("GET", f"/api/documents/{found_id}/metadata/")
        code = _code(meta)
        if code:
            return Found(code=code)
        details = _json(meta)
        if isinstance(details, dict) and details.get("original_checksum") == sha256:
            return Found(found_id)
    return Found()


@dataclass(frozen=True)
class Letter:
    """What goes with the file (B9): the title, the letter's date, the sender, the type in
    Dutch and the label names (with the tag "brievie"). Never the summary, the text, the
    tasks or the persons."""

    data: bytes = field(repr=False)
    content_type: str
    file_name: str
    title: str
    created: date | None
    correspondent: int | None
    document_type: int | None
    tags: Sequence[int]


def multipart(letter: Letter, boundary: str) -> bytes:
    """The `post_document` body: the fields, then the file. Values are cleaned (`clean`),
    the boundary is Brievie's own random string."""
    fields: list[tuple[str, str]] = [("title", clean(letter.title, MAX_TITLE))]
    if letter.created is not None:
        fields.append(("created", letter.created.isoformat()))
    if letter.correspondent is not None:
        fields.append(("correspondent", str(letter.correspondent)))
    if letter.document_type is not None:
        fields.append(("document_type", str(letter.document_type)))
    fields.extend(("tags", str(tag)) for tag in letter.tags)
    out = bytearray()
    for name, value in fields:
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        out += value.encode() + b"\r\n"
    file_name = clean(letter.file_name, MAX_FILE_NAME) or "brief.pdf"
    content_type = clean(letter.content_type, 100) or "application/octet-stream"
    out += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
        f'filename="{file_name}"\r\nContent-Type: {content_type}\r\n\r\n'
    ).encode()
    out += letter.data + b"\r\n" + f"--{boundary}--\r\n".encode()
    return bytes(out)


def post_document(client: Client, letter: Letter, *, boundary: str) -> Found | str:
    """Hand the file over: the consumption task's id, or a `Found` with the failure code."""
    if not re.fullmatch(r"[A-Za-z0-9-]{16,70}", boundary):
        raise ValueError("A boundary of letters, digits and dashes.")
    answer = client.call(
        "POST",
        "/api/documents/post_document/",
        body=multipart(letter, boundary),
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    code = _code(answer)
    if code:
        return Found(code=code)
    data = _json(answer)
    if isinstance(data, str) and re.fullmatch(r"[0-9a-f-]{36}", data):
        return data
    return Found(code=UNEXPECTED)


def _document_id(row: dict[str, object]) -> int | None:
    """The document a finished task made: `result_data.document_id` (API version 10), else
    the first of `related_document_ids`."""
    result = row.get("result_data")
    if isinstance(result, dict):
        number = result.get("document_id")
        if isinstance(number, int) and not isinstance(number, bool):
            return number
    related = row.get("related_document_ids")
    if isinstance(related, list) and related:
        first = related[0]
        if isinstance(first, int) and not isinstance(first, bool):
            return first
    return None


def _mentions_duplicate(value: object) -> bool:
    if isinstance(value, str):
        return "duplicate" in value.casefold()
    if isinstance(value, dict):
        return any(_mentions_duplicate(k) or _mentions_duplicate(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_mentions_duplicate(item) for item in value)
    return False


def task_state(client: Client, task_id: str) -> TaskState:
    """Where the consumption of `task_id` stands (API version 10: a page of tasks, `status`
    in lower case)."""
    if not re.fullmatch(r"[0-9a-f-]{36}", task_id):
        raise ValueError("Not a task id.")
    answer = client.call("GET", f"/api/tasks/?task_id={task_id}")
    code = _code(answer)
    if code:
        return TaskState(code=code)
    data = _json(answer)
    if not isinstance(data, dict):
        return TaskState(code=UNEXPECTED)
    for row in _rows(data):
        # Only a row that names this task (review of PR #131, M3): were the filter ignored,
        # another task's row must never be taken for this one.
        if row.get("task_id") != task_id:
            continue
        status = str(row.get("status") or "").casefold()
        if status == TASK_DONE:
            number = _document_id(row)
            if number is None:
                return TaskState(failed=True, code=CONSUME_FAILED)
            return TaskState(done=True, document_id=number)
        if status in TASK_FAILED:
            duplicate = _mentions_duplicate(row.get("result_data"))
            return TaskState(failed=True, code=DUPLICATE if duplicate else CONSUME_FAILED)
    return TaskState()


__all__ = [
    "CONSUME_FAILED",
    "CORRESPONDENTS",
    "DOCUMENT_TYPES",
    "DUPLICATE",
    "FORBIDDEN",
    "STOPPED",
    "TAGS",
    "UNCONFIRMED",
    "UNEXPECTED",
    "Client",
    "Found",
    "Letter",
    "TaskState",
    "check",
    "clean",
    "find",
    "find_document",
    "find_or_create",
    "multipart",
    "post_document",
    "task_state",
]
