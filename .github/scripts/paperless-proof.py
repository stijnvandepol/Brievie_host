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
    for _ in range(4):
        answer = call("POST", "/api/token/", body=body,
                      content_type="application/x-www-form-urlencoded")  # fmt: skip
        if answer.status != 429:
            break
        # A fact: Paperless throttles /api/token/ after a few calls a minute.
        time.sleep(20)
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
            status = str(row.get("status") or "").casefold() if isinstance(row, dict) else ""
            if status in ("success", "failure", "revoked"):
                return data
        time.sleep(3)
    return last


def first_row(data: object) -> dict[str, object]:
    rows = data.get("results") if isinstance(data, dict) else data
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return rows[0]
    return {}


SELFHOST_RIGHTS = [
    "add_document",
    "view_document",
    "view_correspondent",
    "add_correspondent",
    "view_documenttype",
    "add_documenttype",
    "view_tag",
    "add_tag",
    # Without it /api/tasks/ answers 403 (run of 10-12-2026): the poll could not see the task.
    "view_paperlesstask",
]


def client_proof(admin: str, tokens: dict[str, str | None], pdf: object) -> None:
    """`apps.integrations.paperless_api` as the sender uses it, through the guard, as a
    user with exactly the rights SELFHOST lists (not the superuser)."""
    from datetime import date

    from apps.integrations import paperless_api as api

    def client(token: str) -> api.Client:
        return api.Client(address=BASE + "/", token=token, plain_http=True)

    # Tokens are fetched once in main: /api/token/ answers 429 after a few calls.
    own = tokens.get("proef-brievie")
    check(own is not None, "client: Brievie's user gets a token")
    if own is None:
        return
    for probe in ("/api/tasks/?page_size=1", "/api/documents/?page_size=1", "/api/tags/"):
        fact(f"selfhost_rights_{probe}", call("GET", probe, token=own).status)
    brievie = client(own)
    check(api.check(brievie) == "", "client: the test answers")
    check(api.check(client("0" * 40)) == outbound.UNAUTHORIZED,
          "client: a wrong token is unauthorized")  # fmt: skip
    first = api.find_or_create(brievie, api.CORRESPONDENTS, "Brievie Proef B.V.")
    again = api.find_or_create(brievie, api.CORRESPONDENTS, "brievie proef b.v.")
    check(first.id is not None and first.id == again.id,
          "client: a name is made once and found again in another case")  # fmt: skip
    made = as_json(call("GET", f"/api/correspondents/{first.id}/", token=admin))
    check(isinstance(made, dict) and made.get("matching_algorithm") == 0,
          "client: a made name matches nothing automatically")  # fmt: skip
    kind = api.find_or_create(brievie, api.DOCUMENT_TYPES, "Aanslag")
    tags = [api.find_or_create(brievie, api.TAGS, name) for name in ("Belasting", "brievie")]
    check(kind.id is not None and all(t.id is not None for t in tags), "client: type and tags")
    data = pdf.pdf(f"Brievie client {uuid.uuid4().hex}")  # type: ignore[attr-defined]
    letter = api.Letter(
        data=data,
        content_type="application/pdf",
        file_name="brievie-proef.pdf",
        title="Brievie Proef B.V. \u2013 9 december 2026",
        created=date(2026, 12, 9),
        correspondent=first.id,
        document_type=kind.id,
        tags=[t.id for t in tags if t.id is not None],
    )
    task = api.post_document(brievie, letter, boundary="brievie-" + uuid.uuid4().hex)
    check(isinstance(task, str), "client: the file is handed over, a task id comes back")
    if not isinstance(task, str):
        fact("client_post", str(task))
        return
    state = api.TaskState()
    for _ in range(60):
        state = api.task_state(brievie, task)
        if state.done or state.failed or state.code:
            break
        time.sleep(3)
    fact("client_task_state", str(state))
    check(state.done and state.document_id is not None, "client: the task names the document")
    if state.document_id is None:
        return
    doc = as_json(call("GET", f"/api/documents/{state.document_id}/", token=admin))
    if isinstance(doc, dict):
        fact("client_document", {k: doc.get(k) for k in ("title", "created", "correspondent",
             "document_type", "tags", "owner")})  # fmt: skip
        check(doc.get("title") == letter.title, "client: the title")
        check(str(doc.get("created", "")).startswith("2026-12-09"), "client: the letter's date")
        check(doc.get("correspondent") == first.id, "client: the correspondent")
        check(doc.get("document_type") == kind.id, "client: the type")
        check(sorted(doc.get("tags") or []) == sorted(letter.tags), "client: the tags")
    md5 = hashlib.md5(data).hexdigest()  # noqa: S324 - Paperless's own checksum
    sha256 = hashlib.sha256(data).hexdigest()
    meta = as_json(call("GET", f"/api/documents/{state.document_id}/metadata/", token=admin))
    if isinstance(meta, dict):
        original = meta.get("original_checksum")
        fact("metadata_keys", sorted(meta))
        fact("original_checksum_is", {"md5": original == md5, "sha256": original == sha256,
             "length": len(original) if isinstance(original, str) else None})  # fmt: skip
    for name, value in (("md5", md5), ("sha256", sha256)):
        for flt in ("checksum__iexact", "checksum", "original_checksum__iexact"):
            got = as_json(call("GET", f"/api/documents/?{flt}={value}&fields=id", token=admin))
            ids = [r.get("id") for r in got.get("results", []) if isinstance(r, dict)] \
                if isinstance(got, dict) else got  # fmt: skip
            fact(f"lookup_{flt}_{name}", ids)
    found = api.find_document(brievie, sha256)
    check(found.id == state.document_id, "client: the checksum finds the document")
    check(api.find_document(brievie, "0" * 64).id is None, "client: another checksum finds none")
    # The same file again: what Paperless does with it, through the client.
    second = api.post_document(brievie, letter, boundary="brievie-" + uuid.uuid4().hex)
    if isinstance(second, str):
        for _ in range(60):
            state = api.task_state(brievie, second)
            if state.done or state.failed or state.code:
                break
            time.sleep(3)
        fact("client_same_file_state", str(state))
        fact("client_same_file_is_the_first", state.document_id == found.id)
    viewer = tokens.get("proef-alleen-kijken")
    nobody = tokens.get("proef-niets")
    check(viewer is not None and nobody is not None, "client: the limited users have tokens")
    if viewer is not None:
        refused = api.find_or_create(client(viewer), api.TAGS, "Niet toegestaan")
        check(refused.code == api.FORBIDDEN, "client: no right to make a tag is paperless_forbidden")
    if nobody is not None:
        refused_post = api.post_document(client(nobody), letter,
                                         boundary="brievie-" + uuid.uuid4().hex)  # fmt: skip
        check(isinstance(refused_post, api.Found) and refused_post.code == api.FORBIDDEN,
              "client: no right to add a document is paperless_forbidden")  # fmt: skip
    broken = api.post_document(
        brievie,
        api.Letter(data=b"%PDF-1.4 kapot", content_type="application/pdf", file_name="k.pdf",
                   title="Kapot", created=None, correspondent=None, document_type=None, tags=[]),
        boundary="brievie-" + uuid.uuid4().hex,
    )  # fmt: skip
    if isinstance(broken, str):
        for _ in range(60):
            state = api.task_state(brievie, broken)
            if state.done or state.failed or state.code:
                break
            time.sleep(3)
        fact("client_broken_state", str(state))
        check(state.failed and state.code == api.CONSUME_FAILED,
              "client: a file Paperless cannot read is paperless_consume_failed")  # fmt: skip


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
    # A random password for throwaway users of the throwaway Paperless of this run; it is
    # never printed (the script prints facts only), so there is nothing to mask.
    limited_password = uuid.uuid4().hex
    for name, permissions in (
        ("proef-alleen-kijken", ["view_document", "view_tag", "view_correspondent",
                                 "view_documenttype", "add_document"]),
        ("proef-maken", ["view_document", "add_document", "view_tag", "add_tag",
                         "view_correspondent", "add_correspondent", "view_documenttype",
                         "add_documenttype"]),
        ("proef-niets", ["view_tag"]),
        # Exactly the rights SELFHOST tells an administrator to give Brievie's user.
        ("proef-brievie", SELFHOST_RIGHTS),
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
    own = token_for("proef-brievie", limited_password)
    tokens = {"proef-alleen-kijken": viewer, "proef-niets": nobody, "proef-brievie": own}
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

    # --- the task of a document, of the same file again, of a broken file (raw) -----------
    data = pdf.pdf(f"Brievie proef {uuid.uuid4().hex}")
    body, content_type = multipart([("title", "Rauw")], "rauw.pdf", data)
    raw_task = as_json(call("POST", "/api/documents/post_document/", token=admin, body=body,
                            content_type=content_type))  # fmt: skip
    for label, payload in (("first", data), ("same_file", data), ("broken", b"%PDF-1.4 kapot")):
        if label != "first":
            body, content_type = multipart([("title", label)], f"{label}.pdf", payload)
            raw_task = as_json(call("POST", "/api/documents/post_document/", token=admin,
                                    body=body, content_type=content_type))  # fmt: skip
        if not isinstance(raw_task, str):
            fact(f"raw_{label}_post", shape(raw_task))
            continue
        row = first_row(poll(admin, raw_task))
        fact(f"raw_{label}_task", {k: row.get(k) for k in ("status", "result_data",
             "related_document_ids", "task_type", "status_display")})  # fmt: skip
        v9 = first_row(as_json(call("GET", f"/api/tasks/?task_id={raw_task}", token=admin,
                                    version=9)))  # fmt: skip
        fact(f"raw_{label}_task_v9", {k: v9.get(k) for k in ("status", "result",
             "related_document", "duplicate_documents")})  # fmt: skip

    # --- Brievie's own client, end to end --------------------------------------------------
    client_proof(admin, tokens, pdf)

    print()
    print("FACTS-JSON " + json.dumps(facts, ensure_ascii=False, sort_keys=True))
    if problems:
        print(f"{len(problems)} problem(s)")
        sys.exit(1)


if __name__ == "__main__":
    main()
