"""A fake Paperless-ngx for the tests of slice 5: it answers as the CI proof recorded
(`.github/scripts/paperless-proof.py`, DECISIONS) and records every call."""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlsplit

from apps.common import outbound

TASK_ID = "0b6c8d0e-5f8e-4a43-9a0e-3d0b8c1f2a44"


@dataclass
class Seen:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes = field(repr=False)


@dataclass
class FakePaperless:
    """Names by kind (`{"tags": {"Belasting": 3}}`), documents by SHA-256, and the answers to
    change: `refuse` a path prefix with a status; `before` runs a hook before a call to a
    path prefix (a change made "at the same time")."""

    names: dict[str, dict[str, int]] = field(
        default_factory=lambda: {"correspondents": {}, "document_types": {}, "tags": {}}
    )
    checksums: dict[str, int] = field(default_factory=dict)
    # As a Paperless that does not know the checksum filter: every document answers.
    ignore_checksum_filter: bool = False
    refuse: dict[str, int] = field(default_factory=dict)
    before: dict[str, Callable[[], object]] = field(default_factory=dict)
    task_answer: object = field(default_factory=lambda: TASK_ID)
    calls: list[Seen] = field(default_factory=list)
    next_id: int = 100

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
        allow_plain_http: bool = False,
        ca_pem: str = "",
    ) -> outbound.Answer:
        parts = urlsplit(url)
        seen = Seen(method, parts.path, parse_qs(parts.query), dict(headers or {}), body)
        self.calls.append(seen)
        for prefix, hook in self.before.items():
            if parts.path.endswith(prefix):
                hook()
        for prefix, status in self.refuse.items():
            if parts.path.endswith(prefix):
                return outbound.Answer(outbound.failure_for_status(status), status)
        match = re.search(r"/api/(correspondents|document_types|tags)/$", parts.path)
        if match:
            return self._names(match.group(1), seen)
        if parts.path.endswith("/api/documents/") and method == "GET":
            wanted = seen.query.get("checksum__iexact", [""])[0].lower()
            if self.ignore_checksum_filter:
                rows = [{"id": number} for number in self.checksums.values()]
            else:
                found = self.checksums.get(wanted)
                rows = [{"id": found}] if found is not None else []
            return self._json({"count": len(rows), "results": rows})
        meta = re.search(r"/api/documents/(\d+)/metadata/$", parts.path)
        if meta:
            number = int(meta.group(1))
            held = [value for value, n in self.checksums.items() if n == number]
            return self._json({"original_checksum": held[0] if held else ""})
        if parts.path.endswith("/api/documents/post_document/"):
            return self._json(self.task_answer)
        return outbound.Answer("rejected", 404)

    def _json(self, value: object, status: int = 200) -> outbound.Answer:
        return outbound.Answer("", status, json.dumps(value).encode())

    def _names(self, kind: str, seen: Seen) -> outbound.Answer:
        table = self.names[kind]
        if seen.method == "GET":
            wanted = unquote(seen.query.get("name__iexact", [""])[0])
            rows = [
                {"id": number, "name": name}
                for name, number in table.items()
                if name.casefold() == wanted.casefold()
            ]
            return self._json({"count": len(rows), "results": rows})
        data = json.loads(seen.body)
        name = data["name"]
        if any(existing.casefold() == name.casefold() for existing in table):
            return outbound.Answer("rejected", 400, b'{"name": ["exists"]}')
        self.next_id += 1
        table[name] = self.next_id
        return self._json({"id": self.next_id, "name": name, **data}, 201)

    def posted(self) -> list[Seen]:
        return [c for c in self.calls if c.path.endswith("/post_document/")]
