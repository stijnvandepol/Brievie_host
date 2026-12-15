"""The open export, version 3 (integration spec S 6): the original file, a JSON Schema, a
CSV index, label and task ids, and the lists of labels and people of the exported letters."""

import copy
import csv
import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import cast
from uuid import UUID

import pytest
from django.conf import settings
from django.utils import timezone, translation

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.documents import export, member_export
from apps.documents.intake import original_path
from apps.documents.models import Document, MemberExport
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Workspace
from tests.archive_support import membership_of
from tests.documents_support import admin_of, make_person
from tests.export_support import export_documents, export_json, read_zip, sealed_document
from tests.export_v3_support import (
    KEYWORDS,
    as_object,
    as_objects,
    give_original,
    keywords_used,
    validate,
)
from tests.visibility_support import as_actor

PACKAGE_SCHEMA = Path(export.__file__).parent / "export_schema.json"
DOCS_SCHEMA = Path(settings.BASE_DIR).parent / "docs" / "api" / "brievie-export.schema.json"

# Every key a version 2 reader knows, per document.
V2_KEYS = {
    "id", "kind", "title", "status", "source", "sender", "document_type", "letter_date",
    "document_date", "expires_on", "retain_until", "summary", "summary_by_ai", "ocr_text",
    "created_at", "persons", "people", "labels", "tasks", "history", "pdf", "original", "pages",
}  # fmt: skip


def _zip(ws: Workspace, ids: list[UUID], reader: UUID | None = None) -> zipfile.ZipFile:
    target = io.BytesIO()
    export.write_export(
        workspace_id=ws.id, reader_id=reader, document_ids=ids, target=target, title="Archief"
    )
    return read_zip(target.getvalue())


def _schema() -> dict[str, object]:
    loaded: dict[str, object] = json.loads(PACKAGE_SCHEMA.read_text("utf-8"))
    return loaded


def _csv_rows(archive: zipfile.ZipFile) -> list[list[str]]:
    raw = archive.read("brievie-index.csv")
    assert raw.startswith(b"\xef\xbb\xbf")
    return list(csv.reader(io.StringIO(raw.decode("utf-8-sig")), delimiter=";"))


def _pdf(seed: str) -> bytes:
    return b"%PDF-1.4\n" + seed.encode() + b"\n%%EOF"


def _full_document(ws: Workspace, admin: User) -> tuple[Document, bytes]:
    oma = make_person(ws, "Oma")
    document, _pages = sealed_document(
        ws,
        admin,
        pages=1,
        persons=[oma],
        labels=["Belasting", "Auto"],
        tasks=[("pay", "Betaal de aanslag", timezone.now().date())],
        sender="Belastingdienst",
    )
    data = _pdf(f"original-{document.id}")
    give_original(ws, document, data)
    return document, data


def test_a_written_export_validates_against_its_schema(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    with_original, _data = _full_document(ws_a, admin)
    without, _pages = sealed_document(ws_a, admin, pages=1)

    archive = _zip(ws_a, [with_original.id, without.id])

    document = export_json(archive)
    assert validate(document, _schema()) == []
    originals = {e["id"]: e["original"] for e in export_documents(archive)}
    assert originals[str(without.id)] is None
    assert isinstance(originals[str(with_original.id)], dict)
    assert document["version"] == 3


def test_the_walker_rejects_what_does_not_fit(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _data = _full_document(ws_a, admin)
    good = export_json(_zip(ws_a, [document.id]))
    assert validate(good, _schema()) == []

    missing = copy.deepcopy(good)
    del missing["labels"]
    assert validate(missing, _schema())

    wrong = copy.deepcopy(good)
    as_objects(as_objects(wrong["documents"])[0]["tasks"])[0]["id"] = 5
    assert validate(wrong, _schema())

    # A JSON `true` is no integer.
    wrong = copy.deepcopy(good)
    wrong["version"] = True
    assert validate(wrong, _schema())

    wrong = copy.deepcopy(good)
    as_objects(wrong["documents"])[0]["original"] = "originals/x.pdf"
    assert validate(wrong, _schema())


def test_the_schema_uses_only_the_keywords_the_walker_knows() -> None:
    schema = _schema()
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert keywords_used(schema) <= KEYWORDS | {"$schema", "title", "description"}
    # The check reads sub-schemas too, not only the top.
    assert "required" in keywords_used(schema)
    assert keywords_used({"type": "object", "properties": {"a": {"oneOf": []}}}) >= {"oneOf"}


def test_the_schema_requires_every_version_2_key_and_the_new_ones() -> None:
    schema = _schema()
    documents = as_object(as_object(schema["properties"])["documents"])
    item = as_object(documents["items"])
    required = set(cast("list[str]", item["required"]))
    assert required >= V2_KEYS
    assert "label_refs" in required
    tasks = as_object(as_object(item["properties"])["tasks"])
    task_required = set(cast("list[str]", as_object(tasks["items"])["required"]))
    assert task_required >= {"id", "assigned_to", "type", "completed_at"}
    assert set(cast("list[str]", schema["required"])) == {
        "version",
        "labels",
        "people",
        "documents",
    }


def test_the_schema_is_the_same_file_in_the_zip_the_package_and_the_docs(
    ws_a: Workspace,
) -> None:
    admin = admin_of(ws_a)
    document, _pages = sealed_document(ws_a, admin, pages=1)
    in_zip = _zip(ws_a, [document.id]).read("brievie-export.schema.json")
    assert in_zip == PACKAGE_SCHEMA.read_bytes() == DOCS_SCHEMA.read_bytes()


def test_the_original_is_in_the_zip_with_its_checksum(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, data = _full_document(ws_a, admin)

    archive = _zip(ws_a, [document.id])

    [entry] = export_documents(archive)
    path = f"originals/{document.id}.pdf"
    assert entry["original"] == {
        "path": path,
        "kind": "pdf",
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
    }
    assert archive.read(path) == data


def test_a_photo_original_gets_the_jpg_extension(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _pages = sealed_document(ws_a, admin, pages=1)
    give_original(ws_a, document, b"\xff\xd8\xff" + b"photo", kind="jpeg")
    [entry] = export_documents(_zip(ws_a, [document.id]))
    assert as_object(entry["original"])["path"] == f"originals/{document.id}.jpg"


def test_an_original_that_no_longer_matches_its_checksum_fails_the_export(
    ws_a: Workspace,
) -> None:
    admin = admin_of(ws_a)
    document, _pages = sealed_document(ws_a, admin, pages=1)
    give_original(ws_a, document, _pdf("stored"), sha256=hashlib.sha256(b"other").hexdigest())
    with pytest.raises(export.OriginalDamagedError):
        _zip(ws_a, [document.id])


def test_an_original_gone_from_the_disk_fails_the_export(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _data = _full_document(ws_a, admin)
    # The storage root of the tests is a temporary folder.
    (Path(settings.BRIEVIE_STORAGE_ROOT) / original_path(ws_a.id, document.id)).unlink()
    with pytest.raises(export.OriginalDamagedError):
        _zip(ws_a, [document.id])


def test_a_built_export_with_a_damaged_original_fails_with_its_code(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _pages = sealed_document(ws_a, admin, pages=1)
    give_original(ws_a, document, _pdf("stored"), sha256=hashlib.sha256(b"other").hexdigest())
    member = membership_of(ws_a, admin)
    with as_actor(ws_a, admin.id):
        row = member_export.create_my_export(
            membership=member, actor=AuditActor.for_user(admin), scope="all"
        )

    member_export.build_export(ws_a.id, row.id)

    with as_actor(ws_a, SYSTEM):
        stored = MemberExport.objects.get(id=row.id)
    assert stored.status == MemberExport.Status.FAILED
    assert stored.failure_code == "original_damaged"
    assert not (Path(settings.BRIEVIE_STORAGE_ROOT) / stored.storage_path).exists()


def test_the_estimate_adds_the_original_size(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _pages = sealed_document(ws_a, admin, pages=1)
    before = export.estimate_bytes(ws_a.id, None, [document.id])
    give_original(ws_a, document, b"%PDF-" + b"x" * 5000)
    assert export.estimate_bytes(ws_a.id, None, [document.id]) == before + 5005


def test_version_3_keeps_version_2_keys_and_adds_ids(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _data = _full_document(ws_a, admin)
    with as_actor(ws_a, SYSTEM):
        Task.objects.filter(document=document).update(assigned_to=admin)
        task_id = Task.objects.get(document=document).id

    archive = _zip(ws_a, [document.id])

    [entry] = export_documents(archive)
    assert set(entry) >= V2_KEYS
    assert entry["labels"] == ["Auto", "Belasting"]
    assert [r["name"] for r in as_objects(entry["label_refs"])] == ["Auto", "Belasting"]
    [task] = as_objects(entry["tasks"])
    assert task["id"] == str(task_id)
    assert task["assigned_to"] == admin.name


def test_a_task_nobody_has_has_an_empty_assignee(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _data = _full_document(ws_a, admin)
    [entry] = export_documents(_zip(ws_a, [document.id]))
    assert as_objects(entry["tasks"])[0]["assigned_to"] == ""


def test_the_top_level_lists_hold_only_the_exported_letters_labels_and_people(
    ws_a: Workspace,
) -> None:
    admin = admin_of(ws_a)
    shown, _data = _full_document(ws_a, admin)
    other = make_person(ws_a, "Niet getoond")
    hidden, _pages = sealed_document(
        ws_a, admin, pages=1, persons=[other], labels=["Alleen verborgen"]
    )

    data = export_json(_zip(ws_a, [shown.id]))

    assert [r["name"] for r in as_objects(data["labels"])] == ["Auto", "Belasting"]
    assert [r["name"] for r in as_objects(data["people"])] == ["Oma"]
    assert str(hidden.id) not in json.dumps(data)


def test_the_csv_index_has_a_bom_semicolons_and_a_row_per_letter(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _data = _full_document(ws_a, admin)
    plain, _pages = sealed_document(ws_a, admin, pages=1, sender="Gemeente")

    rows = _csv_rows(_zip(ws_a, [document.id, plain.id]))

    assert rows[0] == [
        "id", "kind", "date", "sender", "title", "type", "labels", "people", "status",
        "open_tasks", "first_deadline", "pdf",
    ]  # fmt: skip
    by_id = {row[0]: row for row in rows[1:]}
    row = by_id[str(document.id)]
    assert (row[1], row[3], row[6], row[7], row[8]) == (
        "letter",
        "Belastingdienst",
        "Auto|Belasting",
        "Oma",
        "done",
    )
    assert (row[9], row[10]) == ("1", timezone.now().date().isoformat())
    assert row[11].startswith("documents/")
    assert row[11].endswith(".pdf")
    assert by_id[str(plain.id)][9:11] == ["0", ""]


def test_the_csv_index_escapes_cells_that_would_start_a_formula(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document, _pages = sealed_document(
        ws_a, admin, pages=1, labels=["=1+1", "Gewoon"], sender="@bank"
    )
    with as_actor(ws_a, SYSTEM):
        Document.objects.filter(id=document.id).update(title="-2+3", document_type="\tx")

    [_header, row] = _csv_rows(_zip(ws_a, [document.id]))

    assert row[3] == "'@bank"
    assert row[4] == "'-2+3"
    assert row[5] == "'\tx"
    # The joined cell starts with the first label.
    assert row[6] == "'=1+1|Gewoon"


def test_the_leesmij_names_the_new_files_and_says_the_originals_hold_the_bsn(
    ws_a: Workspace,
) -> None:
    admin = admin_of(ws_a)
    document, _data = _full_document(ws_a, admin)
    with translation.override("nl"):
        text = _zip(ws_a, [document.id]).read("LEESMIJ.txt").decode()
    for name in ("originals", "brievie-export.schema.json", "brievie-index.csv"):
        assert name in text
    assert "originele bestanden" in text
    with translation.override("en"):
        english = _zip(ws_a, [document.id]).read("LEESMIJ.txt").decode()
    assert "original files" in english
