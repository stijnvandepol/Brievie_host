"""The Paperless proof of export-integration plan Task 5 (job `paperless-proof`, spec S 7.2,
S 17): what a real Paperless-ngx answers, read through Brievie's own guarded way out.

Run from `backend/` with its environment, after the job started Paperless-ngx and Redis:
`uv run python ../.github/scripts/paperless-proof.py`.

Environment (set by the job): `PAPERLESS_PROOF_URL` (`http://<container address>:8000`, a
private address, so the guard allows it under the http tick), `PAPERLESS_PROOF_USER` and
`PAPERLESS_PROOF_PASSWORD` (the throwaway administrator the container made; the password is
made per run and masked). Every request goes through `apps.common.outbound.call`, the one
call an integration makes: judged, pinned, no redirect, the answer read up to 64 KiB.

The script prints facts (status codes, header values, the shape of the JSON), never a token
or a password, and fails only when a fact Brievie's client relies on does not hold. The data
is made up here; nothing leaves the runner.
"""

import hashlib
import importlib.util
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from apps.common import outbound

BASE = os.environ["PAPERLESS_PROOF_URL"].rstrip("/")
ADMIN = os.environ["PAPERLESS_PROOF_USER"]
PASSWORD = os.environ["PAPERLESS_PROOF_PASSWORD"]
problems: list[str] = []
facts: dict[str, object] = {}


def check(ok: bool, what: str) -> None:
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        problems.append(what)


def fact(name: str, value: object) -> None:
    facts[name] = value
    print(f"FACT {name} = {json.dumps(value, ensure_ascii=False)}")


def _pdf_module():
    path = Path(__file__).resolve().parent / "make-test-pdf.py"
    spec = importlib.util.spec_from_file_location("make_test_pdf", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def call(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: bytes = b"",
    content_type: str = "",
    version: int | None = None,
) -> outbound.Answer:
    headers = {"Accept": "application/json" + (f"; version={version}" if version else "")}
    if token is not None:
        headers["Authorization"] = f"Token {token}"
    if content_type:
        headers["Content-Type"] = content_type
    return outbound.call(method, BASE + path, headers=headers, body=body, allow_plain_http=True)


def as_json(answer: outbound.Answer) -> object:
    try:
        return json.loads(answer.body)
    except ValueError:
        return None


def shape(value: object, depth: int = 0) -> object:
    """The keys and types of a JSON value, not its content."""
    if depth > 3:
        return type(value).__name__
    if isinstance(value, dict):
        return {key: shape(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [shape(value[0], depth + 1)] if value else []
    return type(value).__name__


def multipart(fields: list[tuple[str, str]], file_name: str, data: bytes) -> tuple[bytes, str]:
    boundary = "brievie-proof-" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields:
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        out += value.encode() + b"\r\n"
    out += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
        f'filename="{file_name}"\r\nContent-Type: application/pdf\r\n\r\n'
    ).encode()
    out += data + b"\r\n" + f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def token_for(user: str, password: str) -> str | None:
    body = f"username={quote(user)}&password={quote(password)}".encode()
    answer = call("POST", "/api/token/", body=body, content_type="application/x-www-form-urlencoded")
    data = as_json(answer)
    if answer.status != 200 or not isinstance(data, dict) or "token" not in data:
        print(f"token for a user: status {answer.status}")
        return None
    return str(data["token"])


def wait_until_up() -> None:
    for attempt in range(90):
        answer = call("GET", "/api/")
        if answer.status:
            # Any answer: Paperless is up (without a token /api/ redirects, a fact below).
            fact("api_root_without_token", {"status": answer.status, "code": answer.code})
            return
        if attempt % 10 == 0:
            verdict = outbound.judge(BASE + "/api/", allow_plain_http=True)
            print(
                f"not yet: code {answer.code!r} status {answer.status}; verdict allowed "
                f"{verdict.allowed} code {verdict.code!r} reason {verdict.reason!r}"
            )
        time.sleep(4)
    print("Paperless did not answer within 6 minutes")
    sys.exit(1)


def json_body(value: object) -> bytes:
    return json.dumps(value).encode()


def create(token: str, kind: str, name: str, **extra: object) -> outbound.Answer:
    return call(
        "POST",
        f"/api/{kind}/",
        token=token,
        body=json_body({"name": name, **extra}),
        content_type="application/json",
    )


def count(token: str, kind: str, query: str) -> object:
    answer = call("GET", f"/api/{kind}/?{query}", token=token)
    data = as_json(answer)
    if isinstance(data, dict):
        return {"status": answer.status, "count": data.get("count")}
    return {"status": answer.status, "body": shape(data)}


def poll(token: str, task: str, *, seconds: int = 240) -> object:
    last: object = None
    for _ in range(seconds // 3):
        answer = call("GET", f"/api/tasks/?task_id={quote(task)}", token=token)
        data = as_json(answer)
        last = data
        rows = data.get("results") if isinstance(data, dict) else data
        if isinstance(rows, list) and rows:
            row = rows[0]
            if isinstance(row, dict) and row.get("status") in ("SUCCESS", "FAILURE", "REVOKED"):
                return data
        time.sleep(3)
    return last


def first_row(data: object) -> dict[str, object]:
    rows = data.get("results") if isinstance(data, dict) else data
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return {}


def main() -> None:
    wait_until_up()
    admin = token_for(ADMIN, PASSWORD)
    check(admin is not None, "the administrator gets a token from /api/token/")
    if admin is None:
        sys.exit(1)

    # --- versions, auth, slashes -----------------------------------------------------------
    root = call("GET", "/api/", token=admin)
    fact("api_root_status", root.status)
    for path in ("/api/tags/", "/api/ui_settings/", "/api/profile/", "/api/status/",
                 "/api/documents/?page_size=1"):  # fmt: skip
        answer = call("GET", path, token=admin)
        fact(f"get_{path}_status", answer.status)
        fact(f"get_{path}_wrong_token_status", call("GET", path, token="0" * 40).status)
        fact(f"get_{path}_no_token_status", call("GET", path).status)
    for version in (8, 9, 10, 11, 99):
        answer = call("GET", "/api/tags/", token=admin, version=version)
        fact(f"tags_version_{version}_status", answer.status)
    fact("no_slash_status", call("GET", "/api/tags", token=admin).status)
    # The version headers and a redirect's target are not in `Answer` (Brievie keeps none):
    # read them with the standard library, for this record only, without following.

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: object, **kwargs: object) -> None:
            return None

    opener = urllib.request.build_opener(NoRedirect)
    for path, version in (("/api/", None), ("/api/tags/", None), ("/api/tags/", 9),
                          ("/api/tags/", 10)):  # fmt: skip
        request = urllib.request.Request(
            BASE + path,
            headers={
                "Authorization": f"Token {admin}",
                "Accept": "application/json" + (f"; version={version}" if version else ""),
            },
        )
        try:
            with opener.open(request, timeout=10) as raw:
                status, headers = raw.status, raw.headers
        except urllib.error.HTTPError as error:
            status, headers = error.code, error.headers
        location = headers.get("Location") or ""
        fact(
            f"headers_{path}_{version}",
            {"status": status, "X-Api-Version": headers.get("X-Api-Version"),
             "X-Version": headers.get("X-Version"),
             "Location-path": location.split("?")[0].replace(BASE, "")},
        )  # fmt: skip

    # --- names: create, filter, duplicates -------------------------------------------------
    pdf = _pdf_module()
    for kind in ("correspondents", "document_types", "tags"):
        made = create(admin, kind, "Gemeente Proef")
        data = as_json(made)
        fact(f"{kind}_create_status", made.status)
        fact(f"{kind}_create_shape", shape(data))
        if isinstance(data, dict):
            fact(f"{kind}_default_matching_algorithm", data.get("matching_algorithm"))
            fact(f"{kind}_owner_set", data.get("owner") is not None)
        fact(f"{kind}_iexact_same", count(admin, kind, "name__iexact=Gemeente%20Proef"))
        fact(f"{kind}_iexact_lower", count(admin, kind, "name__iexact=gemeente%20proef"))
        fact(f"{kind}_iexact_part", count(admin, kind, "name__iexact=Gemeente"))
        fact(f"{kind}_unknown_filter", count(admin, kind, "name__bogus=nothing"))
        fact(f"{kind}_all", count(admin, kind, ""))
        again = create(admin, kind, "Gemeente Proef")
        fact(f"{kind}_create_same_status", again.status)
        fact(f"{kind}_create_same_body", shape(as_json(again)))
        lower = create(admin, kind, "gemeente proef")
        fact(f"{kind}_create_other_case_status", lower.status)
        odd = "Zorg & Co / Noord – B.V. \"x\""
        made_odd = create(admin, kind, odd, matching_algorithm=0)
        fact(f"{kind}_create_odd_status", made_odd.status)
        odd_data = as_json(made_odd)
        if isinstance(odd_data, dict):
            fact(f"{kind}_matching_algorithm_0_kept", odd_data.get("matching_algorithm"))
            fact(f"{kind}_odd_name_round_trip", odd_data.get("name") == odd)
        fact(f"{kind}_iexact_odd", count(admin, kind, "name__iexact=" + quote(odd, safe="")))

    # --- a user with fewer rights ----------------------------------------------------------
    limited_password = uuid.uuid4().hex
    print(f"::add-mask::{limited_password}")
    for name, permissions in (
        ("proef-alleen-kijken", ["view_document", "view_tag", "view_correspondent",
                                 "view_documenttype", "add_document"]),
        ("proef-maken", ["view_document", "add_document", "view_tag", "add_tag",
                         "view_correspondent", "add_correspondent", "view_documenttype",
                         "add_documenttype"]),
        ("proef-niets", ["view_tag"]),
    ):  # fmt: skip
        made = call(
            "POST",
            "/api/users/",
            token=admin,
            body=json_body(
                {"username": name, "password": limited_password, "user_permissions": permissions}
            ),
            content_type="application/json",
        )
        fact(f"user_{name}_create_status", made.status)
        if made.status not in (200, 201):
            fact(f"user_{name}_create_body", as_json(made))
    viewer = token_for("proef-alleen-kijken", limited_password)
    maker = token_for("proef-maken", limited_password)
    nobody = token_for("proef-niets", limited_password)
    check(viewer is not None and maker is not None and nobody is not None,
          "the limited users get tokens")  # fmt: skip
    if viewer is not None:
        fact("viewer_create_tag_status", create(viewer, "tags", "Kijker").status)
        fact("viewer_create_correspondent_status",
             create(viewer, "correspondents", "Kijker").status)  # fmt: skip
        fact("viewer_sees_admins_tag", count(viewer, "tags", "name__iexact=Gemeente%20Proef"))
        fact("viewer_api_root_status", call("GET", "/api/", token=viewer).status)
    if maker is not None:
        made = create(maker, "tags", "Maker")
        fact("maker_create_tag_status", made.status)
        fact("maker_create_admin_named_tag_status", create(maker, "tags", "Gemeente Proef").status)
        fact("maker_sees_admins_tag", count(maker, "tags", "name__iexact=Gemeente%20Proef"))
    if nobody is not None:
        data = pdf.pdf("Brievie proef zonder recht")
        body, content_type = multipart([("title", "Zonder recht")], "geen.pdf", data)
        answer = call(
            "POST", "/api/documents/post_document/", token=nobody, body=body,
            content_type=content_type,
        )  # fmt: skip
        fact("nobody_post_document_status", answer.status)
        fact("nobody_api_root_status", call("GET", "/api/", token=nobody).status)

    # --- post a document, poll its task, read it back --------------------------------------
    ids: dict[str, int] = {}
    for kind in ("correspondents", "document_types", "tags"):
        answer = call("GET", f"/api/{kind}/?name__iexact=Gemeente%20Proef", token=admin)
        row = first_row(as_json(answer))
        if isinstance(row.get("id"), int):
            ids[kind] = int(str(row["id"]))
    second = as_json(create(admin, "tags", "brievie"))
    second_id = second.get("id") if isinstance(second, dict) else None
    data = pdf.pdf(f"Brievie proef {uuid.uuid4().hex}")
    md5 = hashlib.md5(data).hexdigest()  # noqa: S324 - Paperless's own checksum
    fields = [
        ("title", "Gemeente Proef - 9 december 2026"),
        ("created", "2026-12-09"),
        ("correspondent", str(ids.get("correspondents", ""))),
        ("document_type", str(ids.get("document_types", ""))),
        ("tags", str(ids.get("tags", ""))),
        ("tags", str(second_id or "")),
    ]
    body, content_type = multipart(fields, "brief.pdf", data)
    posted = call(
        "POST", "/api/documents/post_document/", token=admin, body=body, content_type=content_type
    )
    fact("post_document_status", posted.status)
    task = as_json(posted)
    fact("post_document_body_shape", shape(task))
    task_id = task if isinstance(task, str) else (task.get("task_id") if isinstance(task, dict) else None)
    check(isinstance(task_id, str), "post_document answers a task id")
    for version in (9, 10):
        answer = call("GET", f"/api/tasks/?task_id={quote(str(task_id))}", token=admin,
                      version=version)  # fmt: skip
        fact(f"tasks_v{version}_status", answer.status)
        fact(f"tasks_v{version}_shape_now", shape(as_json(answer)))
    done = poll(admin, str(task_id))
    row = first_row(done)
    fact("task_shape_done", shape(done))
    fact("task_status", row.get("status"))
    fact("task_related_document", row.get("related_document"))
    fact("task_result_text", str(row.get("result"))[:300])
    document_id = row.get("related_document")
    if document_id is not None:
        read = call("GET", f"/api/documents/{document_id}/", token=admin)
        doc = as_json(read)
        fact("document_read_status", read.status)
        if isinstance(doc, dict):
            fact("document_title", doc.get("title"))
            fact("document_created", doc.get("created"))
            fact("document_correspondent_matches", doc.get("correspondent") == ids.get("correspondents"))
            fact("document_type_matches", doc.get("document_type") == ids.get("document_types"))
            fact("document_tags", sorted(doc.get("tags") or []))
            fact("document_tags_expected", sorted(i for i in (ids.get("tags"), second_id) if i))
            fact("document_owner_set", doc.get("owner") is not None)
        fact("checksum_lookup", count(admin, "documents", f"checksum__iexact={md5}"))
        fact("checksum_lookup_upper", count(admin, "documents", f"checksum__iexact={md5.upper()}"))
        fact("checksum_lookup_other", count(admin, "documents", "checksum__iexact=" + "0" * 32))
        if viewer is not None:
            fact("viewer_checksum_lookup", count(viewer, "documents", f"checksum__iexact={md5}"))

    # --- the same file again -------------------------------------------------------------------
    body, content_type = multipart([("title", "Nog een keer")], "brief.pdf", data)
    again = call(
        "POST", "/api/documents/post_document/", token=admin, body=body, content_type=content_type
    )
    fact("duplicate_post_status", again.status)
    duplicate_task = as_json(again)
    fact("duplicate_post_body_shape", shape(duplicate_task))
    if isinstance(duplicate_task, str):
        done = poll(admin, duplicate_task)
        row = first_row(done)
        fact("duplicate_task_status", row.get("status"))
        fact("duplicate_task_related_document", row.get("related_document"))
        fact("duplicate_task_result_text", str(row.get("result"))[:300])
    # An unknown task id.
    fact("unknown_task", shape(as_json(call("GET", f"/api/tasks/?task_id={uuid.uuid4()}", token=admin))))
    # A file Paperless cannot read.
    body, content_type = multipart([("title", "Kapot")], "kapot.pdf", b"%PDF-1.4 not really")
    broken = call(
        "POST", "/api/documents/post_document/", token=admin, body=body, content_type=content_type
    )
    fact("broken_post_status", broken.status)
    broken_task = as_json(broken)
    if isinstance(broken_task, str):
        row = first_row(poll(admin, broken_task))
        fact("broken_task_status", row.get("status"))
        fact("broken_task_result_text", str(row.get("result"))[:300])
    # A created date with a time, and a bad date.
    body, content_type = multipart([("created", "niet-een-datum")], "x.pdf", pdf.pdf("datum"))
    fact("bad_created_status", call("POST", "/api/documents/post_document/", token=admin,
                                    body=body, content_type=content_type).status)  # fmt: skip

    print()
    print("FACTS-JSON " + json.dumps(facts, ensure_ascii=False, sort_keys=True))
    if problems:
        print(f"{len(problems)} problem(s)")
        sys.exit(1)


if __name__ == "__main__":
    main()
