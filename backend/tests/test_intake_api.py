"""Uploading a PDF or photo from a browser and downloading the original (intake plan
Task 6)."""

import json
import uuid
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.urls import resolve
from pytest_django import Settings

from apps import parser
from apps.documents import reading
from apps.documents.models import Document
from apps.intake import sandbox
from apps.intake import services as intake_services
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.documents_support import admin_of, bearer_for, jpeg, upload, upload_file
from tests.factories import UserFactory
from tests.helpers import post_json
from tests.intake_fixtures import make_encrypted_pdf, make_pdf


def _url(workspace_id: object) -> str:
    return f"/api/v1/workspaces/{workspace_id}/documents/files"


def _send(
    client: Client,
    workspace_id: object,
    data: bytes,
    *,
    name: str = "brief.pdf",
    client_id: uuid.UUID | None = None,
    headers: dict[str, str] | None = None,
    **fields: object,
) -> object:
    metadata = {"client_id": str(client_id or uuid.uuid4()), **fields}
    return client.post(
        _url(workspace_id),
        {
            "metadata": json.dumps(metadata),
            # The browser's type says nothing: the content decides.
            "file": SimpleUploadedFile(name, data, content_type="text/plain"),
        },
        headers=headers,
    )


def _count(ws: Workspace) -> int:
    with workspace_context(ws.id, actor=SYSTEM):
        return Document.objects.count()


def _files() -> list[Path]:
    root = Path(django_settings.BRIEVIE_STORAGE_ROOT)
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


def _client(user: object) -> Client:
    client = Client()
    client.force_login(user)  # type: ignore[arg-type]
    return client


def test_a_member_uploads_a_pdf(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    r = _send(_client(admin), ws_a.id, make_pdf(["Een brief"]), name="C:\\fakepath\\brief.pdf")
    assert r.status_code == 201, r.content  # type: ignore[attr-defined]
    body = r.json()  # type: ignore[attr-defined]
    assert body["source"] == "upload"
    assert body["has_original"] is True
    assert body["original_name"] == "brief.pdf"
    assert body["status"] == "processing"
    assert body["page_count"] == 0
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Document.objects.get(id=body["id"]).scanned_by == admin


def test_file_uploads_have_a_lower_limit_than_scans(ws_a: Workspace, settings: Settings) -> None:
    """Security review of PR #58, point 5: a file costs the shared worker rendering and OCR
    on top of what a scan costs, so files have their own, lower limit; scans from the app
    still go through."""
    settings.BRIEVIE_FILE_UPLOADS_PER_MEMBER = "2/10m"
    client = _client(admin_of(ws_a))

    codes = [upload_file(client, ws_a.id, make_pdf([f"Brief {n}"])).status_code for n in range(3)]

    assert codes == [201, 201, 429]
    assert upload(client, ws_a.id, [jpeg("een scan")]).status_code == 201


def test_a_workspace_has_a_file_limit_of_its_own(ws_a: Workspace, settings: Settings) -> None:
    settings.BRIEVIE_FILE_UPLOADS_PER_WORKSPACE = "1/1h"
    first = _client(admin_of(ws_a))
    other = UserFactory.create()
    Membership.objects.create(user=other, workspace=ws_a, role=Membership.Role.MEMBER)

    assert upload_file(first, ws_a.id, make_pdf(["Een"])).status_code == 201
    r = upload_file(_client(other), ws_a.id, make_pdf(["Twee"]))
    assert r.status_code == 429
    assert r.json()["code"] == "too_many_uploads"


def test_the_default_file_limits_are_below_the_scan_limits() -> None:
    from apps.common.throttling import CallerThrottle

    def per_hour(rate: str) -> float:
        count, seconds = CallerThrottle("x", rate).parse_rate(rate)
        assert count is not None
        assert seconds is not None
        return count * 3600 / seconds

    assert per_hour(django_settings.BRIEVIE_FILE_UPLOADS_PER_MEMBER) < per_hour(
        django_settings.BRIEVIE_UPLOADS_PER_MEMBER
    )
    assert per_hour(django_settings.BRIEVIE_FILE_UPLOADS_PER_WORKSPACE) < per_hour(
        django_settings.BRIEVIE_UPLOADS_PER_WORKSPACE
    )


def test_a_viewer_cannot_upload(ws_a: Workspace) -> None:
    viewer = UserFactory.create()
    Membership.objects.create(user=viewer, workspace=ws_a, role="viewer")
    r = _send(_client(viewer), ws_a.id, make_pdf(["Een brief"]))
    assert r.status_code == 403  # type: ignore[attr-defined]
    assert _count(ws_a) == 0


def test_a_device_token_is_refused(ws_a: Workspace) -> None:
    r = _send(Client(), ws_a.id, make_pdf(["Een brief"]), headers=bearer_for(admin_of(ws_a)))
    assert r.status_code == 401  # type: ignore[attr-defined]
    assert _count(ws_a) == 0


def test_a_session_without_csrf_is_refused(ws_a: Workspace) -> None:
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_of(ws_a))
    r = _send(client, ws_a.id, make_pdf(["Een brief"]))
    assert r.status_code == 403  # type: ignore[attr-defined]
    assert _count(ws_a) == 0


def test_the_same_file_again_and_another_file(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))
    client_id = uuid.uuid4()
    data = make_pdf(["Een brief"])
    first = _send(client, ws_a.id, data, client_id=client_id)
    again = _send(client, ws_a.id, data, client_id=client_id)
    other = _send(client, ws_a.id, make_pdf(["Iets anders"]), client_id=client_id)
    assert again.status_code == 200  # type: ignore[attr-defined]
    assert again.json()["id"] == first.json()["id"]  # type: ignore[attr-defined]
    assert other.status_code == 409  # type: ignore[attr-defined]
    assert other.json()["code"] == "document_conflict"  # type: ignore[attr-defined]


def test_a_gif_is_not_supported(ws_a: Workspace) -> None:
    r = _send(_client(admin_of(ws_a)), ws_a.id, b"GIF89a" + bytes(40), name="brief.pdf")
    assert r.status_code == 422  # type: ignore[attr-defined]
    assert r.json() == {  # type: ignore[attr-defined]
        "code": "file_type_not_supported",
        "message": "Dit bestand kan Brievie niet lezen. Gebruik een PDF, JPG of PNG.",
    }
    assert _count(ws_a) == 0
    assert _files() == []


def test_an_encrypted_pdf_is_refused(ws_a: Workspace) -> None:
    r = _send(_client(admin_of(ws_a)), ws_a.id, make_encrypted_pdf())
    assert r.status_code == 422  # type: ignore[attr-defined]
    assert r.json()["code"] == "file_encrypted"  # type: ignore[attr-defined]
    assert _count(ws_a) == 0
    assert _files() == []


def test_a_letter_with_archive_fields_is_refused(ws_a: Workspace) -> None:
    r = _send(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Een brief"]), title="Polis")
    assert r.status_code == 422  # type: ignore[attr-defined]
    assert _count(ws_a) == 0


def test_an_own_document_by_upload(ws_a: Workspace) -> None:
    r = _send(
        _client(admin_of(ws_a)),
        ws_a.id,
        make_pdf(["Polisblad"]),
        kind="document",
        title="Polis inboedel",
        document_type="policy",
    )
    assert r.status_code == 201, r.content  # type: ignore[attr-defined]
    with workspace_context(ws_a.id, actor=SYSTEM):
        document = Document.objects.get(id=r.json()["id"])  # type: ignore[attr-defined]
    assert document.kind == Document.Kind.DOCUMENT
    assert document.title == "Polis inboedel"


def test_download_returns_the_exact_file(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))
    data = make_pdf(["Een brief"])
    created = _send(client, ws_a.id, data, name="aanslag 2026.pdf").json()  # type: ignore[attr-defined]
    r = client.get(f"/api/v1/workspaces/{ws_a.id}/documents/{created['id']}/original")
    assert r.status_code == 200
    assert r.content == data
    assert r["Content-Type"] == "application/pdf"
    assert r["Cache-Control"] == "private, no-store"
    assert r["Content-Disposition"].startswith("attachment;")
    assert "aanslag" in r["Content-Disposition"]


def test_the_download_name_follows_the_content_not_the_sender(ws_a: Workspace) -> None:
    # Security review of PR #58: a PDF sent as "brief.exe" downloads as "brief.pdf".
    client = _client(admin_of(ws_a))
    created = upload_file(client, ws_a.id, make_pdf(["Een brief"]), name="brief.exe").json()

    r = client.get(f"/api/v1/workspaces/{ws_a.id}/documents/{created['id']}/original")

    assert r.status_code == 200
    assert 'filename="brief.pdf"' in r["Content-Disposition"]


def _original_file(ws: Workspace, document_id: str) -> Path:
    return Path(django_settings.BRIEVIE_STORAGE_ROOT) / str(ws.id) / document_id / "original"


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_a_missing_or_damaged_original_answers_cleanly(ws_a: Workspace, damage: str) -> None:
    client = _client(admin_of(ws_a))
    created = upload_file(client, ws_a.id, make_pdf(["Een brief"])).json()
    stored = _original_file(ws_a, created["id"])
    if damage == "missing":
        stored.unlink()
    else:
        # Flip the last byte: the sealed file ends in a random byte, and writing a fixed one
        # left it as it was in 1 run of 256.
        data = stored.read_bytes()
        stored.write_bytes(data[:-1] + bytes([data[-1] ^ 0xFF]))

    r = client.get(f"/api/v1/workspaces/{ws_a.id}/documents/{created['id']}/original")

    assert r.status_code == 404
    assert r.json() == {
        "code": "original_unreadable",
        "message": "Het originele bestand van deze brief is niet te lezen.",
    }


def test_an_upload_is_refused_when_the_disk_is_almost_full(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(intake_services, "free_bytes", lambda: 10 * 1024 * 1024)

    r = upload_file(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 507
    assert r.json()["code"] == "storage_full"
    assert _count(ws_a) == 0
    assert _files() == []


def test_a_trashed_letter_keeps_its_original_until_the_purge(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))
    data = make_pdf(["Een brief"])
    created = upload_file(client, ws_a.id, data).json()
    path = f"/workspaces/{ws_a.id}/documents/{created['id']}"
    url = f"/api/v1{path}"

    assert post_json(client, f"{path}/trash").status_code == 200
    assert _original_file(ws_a, created["id"]).is_file()
    hidden = client.get(f"{url}/original")
    # The trash's own answer for who put it there; the file is still on disk.
    assert (hidden.status_code, hidden.json()["code"]) == (404, "document_in_trash")

    assert post_json(client, f"{path}/restore").status_code == 200
    restored = client.get(f"{url}/original")
    assert (restored.status_code, restored.content) == (200, data)


def test_download_is_for_who_sees_the_letter(ws_a: Workspace, ws_b: Workspace) -> None:
    created = _send(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Brief"])).json()  # type: ignore[attr-defined]
    stranger = _client(admin_of(ws_b))
    r = stranger.get(f"/api/v1/workspaces/{ws_a.id}/documents/{created['id']}/original")
    assert r.status_code == 404


def test_download_of_an_app_scan_is_404(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))
    scanned = upload(client, ws_a.id, [jpeg()]).json()
    r = client.get(f"/api/v1/workspaces/{ws_a.id}/documents/{scanned['id']}/original")
    assert r.status_code == 404
    assert r.json()["code"] == "original_not_found"
    assert scanned["has_original"] is False
    assert scanned["source"] == "scan"


def test_json_body_is_refused_like_create_document(ws_a: Workspace) -> None:
    r = _client(admin_of(ws_a)).post(_url(ws_a.id), {"a": 1}, content_type="application/json")
    assert r.status_code == 415
    assert _count(ws_a) == 0


def test_a_parser_that_is_away_answers_503_not_unreadable(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two-container form (spec S 5.1): a PDF's pages are counted by the parser process.
    def away(data: bytes, *, timeout: float) -> int:
        raise sandbox.ParserUnavailableError

    monkeypatch.setattr(sandbox, "count_pdf_pages", away)

    r = _send(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 503  # type: ignore[attr-defined]
    assert r.json() == {  # type: ignore[attr-defined]
        "code": "parser_unavailable",
        "message": "Brievie kan nu geen bestanden lezen. Probeer het later opnieuw.",
    }
    assert _count(ws_a) == 0
    assert _files() == []


def test_a_server_that_cannot_read_at_all_says_so_and_names_the_parser_file(
    ws_a: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Synology test of 0.9.8 (B2): the one container on a kernel without a filter and no
    parser container. "Try again later" never passes; the answer says what to do. The real
    check: the built-in parser's own refusal word, and no parser container."""
    from tests.parser_state_support import ParserFiles

    def away(data: bytes, *, timeout: float) -> int:
        raise sandbox.ParserUnavailableError

    monkeypatch.setattr(sandbox, "count_pdf_pages", away)
    ParserFiles(tmp_path, monkeypatch).builtin(parser.UNAVAILABLE)

    r = _send(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 503  # type: ignore[attr-defined]
    body = r.json()  # type: ignore[attr-defined]
    assert body["code"] == "reading_unavailable"
    assert "brievie-compose-parser.yml" in body["message"]
    assert "niet bewaard" in body["message"]
    assert "later" not in body["message"]
    assert _count(ws_a) == 0


@pytest.mark.parametrize("cause", ["container_starting", "container_stopped", "builtin_hangs"])
def test_a_parser_that_will_be_back_says_try_again_later(
    ws_a: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    """Review of PR #180, B-2: not the kernel's sentence while the parser container starts or
    stopped, or the built-in parser hangs."""
    from apps.common import mountpoint
    from tests.parser_state_support import ParserFiles

    def away(data: bytes, *, timeout: float) -> int:
        raise sandbox.ParserUnavailableError

    monkeypatch.setattr(sandbox, "count_pdf_pages", away)
    files = ParserFiles(tmp_path, monkeypatch)
    if cause == "builtin_hangs":
        files.builtin(parser.READY, age=parser.STALE + 60)
    else:
        files.builtin(parser.UNAVAILABLE)
        files.external.mkdir()
        monkeypatch.setattr(mountpoint, "is_mount_point", lambda path: path == str(files.external))
        if cause == "container_stopped":
            files.container(parser.UNAVAILABLE)

    r = _send(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 503  # type: ignore[attr-defined]
    assert r.json() == {  # type: ignore[attr-defined]
        "code": "parser_unavailable",
        "message": "Brievie kan nu geen bestanden lezen. Probeer het later opnieuw.",
    }


# --- no request transaction while the file is checked (audit, architecture #2) ---


def _spy_on_the_pdf_check(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The depth of open transactions each time PDFium is asked to count pages."""
    depths: list[int] = []
    real = sandbox.count_pdf_pages

    def counting(data: bytes, *, timeout: float) -> int:
        depths.append(len(connection.atomic_blocks))
        return real(data, timeout=timeout)

    monkeypatch.setattr(sandbox, "count_pdf_pages", counting)
    return depths


def test_the_upload_view_is_out_of_the_request_transaction() -> None:
    func = resolve(_url(uuid.uuid4())).func
    assert func._non_atomic_requests == {"default"}  # type: ignore[attr-defined]


def test_the_pdf_check_runs_with_no_transaction_of_the_request_open(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The PDF check takes up to 5 s in a child process: no connection may sit idle in a
    transaction (and hold its locks and snapshot) meanwhile. The test's own transaction is
    the only one open while PDFium counts."""
    client = _client(admin_of(ws_a))
    depths = _spy_on_the_pdf_check(monkeypatch)
    outside = len(connection.atomic_blocks)

    r = _send(client, ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 201, r.content  # type: ignore[attr-defined]
    assert depths == [outside]
    assert _count(ws_a) == 1


def test_somebody_outside_the_workspace_never_reaches_the_pdf_check(
    ws_a: Workspace, ws_b: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    depths = _spy_on_the_pdf_check(monkeypatch)

    r = _send(_client(admin_of(ws_b)), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 404  # type: ignore[attr-defined]
    assert depths == []
    assert _count(ws_a) == 0


def test_a_viewer_never_reaches_the_pdf_check(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = UserFactory.create()
    Membership.objects.create(user=viewer, workspace=ws_a, role="viewer")
    depths = _spy_on_the_pdf_check(monkeypatch)

    r = _send(_client(viewer), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 403  # type: ignore[attr-defined]
    assert depths == []


def test_a_member_removed_during_the_check_stores_nothing(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The membership is read again in the transaction that stores the letter."""
    member = UserFactory.create()
    membership = Membership.objects.create(user=member, workspace=ws_a, role="member")
    real = sandbox.count_pdf_pages

    def removed_meanwhile(data: bytes, *, timeout: float) -> int:
        Membership.objects.filter(id=membership.id).delete()
        return real(data, timeout=timeout)

    monkeypatch.setattr(sandbox, "count_pdf_pages", removed_meanwhile)

    r = _send(_client(member), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 404  # type: ignore[attr-defined]
    assert _count(ws_a) == 0
    assert _files() == []


def test_refused_files_still_count_against_the_limit(ws_a: Workspace, settings: Settings) -> None:
    """The limit is counted outside every transaction a refusal rolls back: a stream of
    broken files costs the sender its uploads, as before."""
    settings.BRIEVIE_FILE_UPLOADS_PER_MEMBER = "2/10m"
    client = _client(admin_of(ws_a))

    codes = [_send(client, ws_a.id, b"GIF89a" + bytes(40)).status_code for _ in range(2)]  # type: ignore[attr-defined]
    last = _send(client, ws_a.id, make_pdf(["Een brief"]))

    assert codes == [422, 422]
    assert last.status_code == 429  # type: ignore[attr-defined]


def test_a_server_error_while_storing_answers_500_and_stores_nothing(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(document: object, user: object) -> None:
        raise RuntimeError("kapot")

    monkeypatch.setattr(reading, "mark_scanned", broken)

    r = _send(_client(admin_of(ws_a)), ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 500  # type: ignore[attr-defined]
    assert r.json()["code"] == "internal_error"  # type: ignore[attr-defined]
    # The test's own transaction is still usable: the error handler marked no transaction
    # of somebody else's for rollback.
    assert _count(ws_a) == 0
    assert _files() == []


@pytest.mark.django_db(transaction=True)
def test_a_real_upload_checks_with_no_transaction_and_commits_the_letter(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No test transaction around it: the real autocommit path. Nothing is open while
    PDFium counts, the letter is committed, and the connection no longer carries the
    workspace afterwards."""
    client = _client(admin_of(ws_a))
    open_during_check: list[bool] = []
    real = sandbox.count_pdf_pages

    def counting(data: bytes, *, timeout: float) -> int:
        open_during_check.append(connection.in_atomic_block)
        return real(data, timeout=timeout)

    monkeypatch.setattr(sandbox, "count_pdf_pages", counting)

    r = _send(client, ws_a.id, make_pdf(["Een brief"]))

    assert r.status_code == 201, r.content  # type: ignore[attr-defined]
    assert open_during_check == [False]
    assert _count(ws_a) == 1
    with connection.cursor() as c:
        c.execute("SELECT current_setting('brievie.workspace_id', true)")
        row = c.fetchone()
    assert row is not None
    assert row[0] in (None, "")


# --- rights before anything else (no 422/413 for who may not upload) ---


def test_somebody_outside_the_workspace_with_broken_metadata_gets_404(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    r = _client(admin_of(ws_b)).post(
        _url(ws_a.id),
        {
            "metadata": "geen json",
            "file": SimpleUploadedFile("brief.pdf", make_pdf(["x"]), content_type="text/plain"),
        },
    )
    assert r.status_code == 404
    assert r.json()["code"] == "workspace_not_found"


def test_a_viewer_with_broken_metadata_gets_403(ws_a: Workspace) -> None:
    viewer = UserFactory.create()
    Membership.objects.create(user=viewer, workspace=ws_a, role="viewer")
    r = _client(viewer).post(
        _url(ws_a.id),
        {
            "metadata": "geen json",
            "file": SimpleUploadedFile("brief.pdf", make_pdf(["x"]), content_type="text/plain"),
        },
    )
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


def test_broken_metadata_from_a_member_counts_against_the_limit(
    ws_a: Workspace, settings: Settings
) -> None:
    """The order of before the audit fix: rights, limits, then the metadata."""
    settings.BRIEVIE_FILE_UPLOADS_PER_MEMBER = "1/10m"
    client = _client(admin_of(ws_a))
    first = client.post(
        _url(ws_a.id),
        {
            "metadata": "geen json",
            "file": SimpleUploadedFile("brief.pdf", make_pdf(["x"]), content_type="text/plain"),
        },
    )
    assert first.status_code == 422
    assert _send(client, ws_a.id, make_pdf(["Een brief"])).status_code == 429  # type: ignore[attr-defined]
