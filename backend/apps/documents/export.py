"""The export building block of Beheer 5: chosen documents as a streamed ZIP.

Part A uses it for a member's own export; the archive (spec S 9, version 2) adds a PDF per
document (`documents/<year>/<date>_<name>_<id8>.pdf`, our own writer, `apps.documents.pdf`),
own documents and their fields, the masked text and the history, and the admin's export of
everything they may read. Version 2 keeps every key of version 1. Version 3 (integration
spec S 6) keeps every key of version 2 and adds the original file (`originals/`, checked
against its SHA-256), a JSON Schema (`brievie-export.schema.json`), a CSV index
(`brievie-index.csv`), label and task ids and top-level `labels` and `people` lists, built
only from the exported letters. Three rules:

- Every read goes through `export_context`, the one place that decides which rows a
  reader may see (part B narrows it for private post). Nothing else in an export enters
  the workspace's context.
- `write_export` runs in short transactions, one per document, and never inside the
  caller's transaction or context: a page file is read from disk (and the ZIP written to
  its target) with no transaction open.
- Page files and originals are sealed on disk. They are opened one at a time, in memory,
  and written into the ZIP; no unsealed file is written anywhere but the export's own output.
"""

import csv
import hashlib
import io
import json
import logging
import re
import time
import unicodedata
import zipfile
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date
from io import RawIOBase
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from django.db.models import Sum
from django.db.models.functions import Length
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.common import crypto
from apps.documents.intake import original_aad, original_path, page_aad
from apps.documents.models import LIVE, Document, DocumentEvent, DocumentPage
from apps.documents.pdf import pdf_can_hold, write_pdf
from apps.documents.storage import default_storage
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.keys import workspace_key

logger = logging.getLogger(__name__)

EXPORT_VERSION = 3
DATA_FILE = "brievie-export.json"
README_FILE = "LEESMIJ.txt"
SCHEMA_FILE = "brievie-export.schema.json"
INDEX_FILE = "brievie-index.csv"
# The schema ships with the code; the same bytes are in every ZIP and in docs/api.
SCHEMA_SOURCE = Path(__file__).parent / "export_schema.json"
# The failure code of an export whose original file does not read back as it was stored.
ORIGINAL_DAMAGED = "original_damaged"
_ORIGINAL_EXTENSIONS = {"pdf": "pdf", "jpeg": "jpg", "png": "png"}


class OriginalDamagedError(Exception):
    """An original is gone from the disk, cannot be opened or no longer matches its
    SHA-256: the export fails (`original_damaged`) rather than hold a file that lies. The
    message holds no name and no text of a letter."""


def export_context(workspace_id: UUID, *, reader_id: UUID | None) -> AbstractContextManager[None]:
    """The context in which an export reads: the workspace's, as seen by `reader_id`.

    A member's export passes the member: row-level security then leaves out every letter
    they may not read, whatever the caller picked. `reader_id=None` reads as the system
    and is only for the server-side bookkeeping of exports and the full copy of the
    workspace (`workspace_full_export`, not built yet): never for what one member gets.
    """
    return workspace_context(workspace_id, actor=reader_id if reader_id is not None else SYSTEM)


@dataclass(frozen=True)
class ExportCounts:
    documents: int
    pages: int
    originals: int = 0


@dataclass(frozen=True)
class _PageRow:
    index: int
    storage_path: str


@dataclass(frozen=True)
class _OriginalRow:
    kind: str
    sha256: str
    path: str


@dataclass(frozen=True)
class _DocumentRead:
    """What one document's short transaction yields."""

    entry: dict[str, object]
    pages: list[_PageRow]
    key: bytes
    # The PDF's path in the ZIP.
    pdf: str
    # The uploaded file, when the document has one.
    original: _OriginalRow | None = None
    # `{id, name}` of its labels and `{id, name, kind}` of its people: the top-level lists
    # are made from these of the exported letters only.
    labels: tuple[dict[str, str], ...] = ()
    people: tuple[dict[str, str], ...] = ()
    # The CSV index cells that are known when it is read (all but the PDF path).
    index: dict[str, str] | None = None


# A file name part: ASCII letters, digits and dashes, at most this long.
_NAME_MAX = 60
_NOT_NAME = re.compile(r"[^a-z0-9]+")


def pdf_name(document: Document) -> str:
    """`documents/<year>/<date>_<name>_<id8>.pdf`: the document's own date (else its
    upload's), its title or sender as ASCII, and the first 8 characters of its id, which
    keep two names apart."""
    day = document.letter_date or timezone.localtime(document.created_at).date()
    source = document.title or document.sender or document.kind
    ascii_name = unicodedata.normalize("NFKD", source).encode("ascii", "ignore").decode()
    name = _NOT_NAME.sub("-", ascii_name.lower()).strip("-")[:_NAME_MAX].strip("-")
    return f"documents/{day.year}/{day.isoformat()}_{name or 'document'}_{str(document.id)[:8]}.pdf"


def write_export(
    *,
    workspace_id: UUID,
    reader_id: UUID | None,
    document_ids: Sequence[UUID],
    target: BinaryIO | RawIOBase,
    title: str,
) -> ExportCounts:
    """Write a ZIP of these documents to `target` (streamed: no seek, no temporary file).

    Holds `pagina's/<document id>/<n>.jpg` per page, `originals/<document id>.<ext>` per
    uploaded original, `brievie-export.json`, its schema, `brievie-index.csv` and
    `LEESMIJ.txt`. Raises `OriginalDamagedError` when an original does not read back as it
    was stored. Opens its own short `export_context` per document, so call it with no
    transaction open. A document that is gone by the time it is read, or that
    the reader may not see, is skipped.
    """
    entries: list[dict[str, object]] = []
    index_rows: list[dict[str, str]] = []
    labels: dict[str, dict[str, str]] = {}
    people: dict[str, dict[str, str]] = {}
    page_total = 0
    original_total = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for document_id in dict.fromkeys(document_ids):
            read = _read_document(workspace_id, reader_id, document_id)
            if read is None:
                continue
            written = _write_pages(archive, workspace_id, reader_id, document_id, read)
            if written is None:
                continue
            if read.original is not None and not _write_original(
                archive, workspace_id, reader_id, document_id, read
            ):
                continue
            page_total += len(written)
            original_total += 1 if read.original is not None else 0
            read.entry["pages"] = written
            entries.append(read.entry)
            index_rows.append({**(read.index or {}), "pdf": str(read.entry["pdf"] or "")})
            # Only what the exported letters carry: never a label or person of a letter the
            # reader may not read.
            labels.update({ref["id"]: ref for ref in read.labels})
            people.update({ref["id"]: ref for ref in read.people})
        counts = ExportCounts(documents=len(entries), pages=page_total, originals=original_total)
        data = {
            "version": EXPORT_VERSION,
            "labels": sorted(labels.values(), key=lambda ref: (ref["name"], ref["id"])),
            "people": sorted(people.values(), key=lambda ref: (ref["name"], ref["id"])),
            "documents": entries,
        }
        _add(archive, DATA_FILE, json.dumps(data, ensure_ascii=False, indent=2).encode())
        _add(archive, SCHEMA_FILE, SCHEMA_SOURCE.read_bytes())
        _add(archive, INDEX_FILE, _index_csv(index_rows))
        _add(archive, README_FILE, _readme(title, counts).encode())
    return counts


def _read_document(
    workspace_id: UUID, reader_id: UUID | None, document_id: UUID
) -> _DocumentRead | None:
    """One document's data, its page rows and the workspace key, in one short transaction."""
    with export_context(workspace_id, reader_id=reader_id):
        document = (
            Document.objects.filter(LIVE).filter(workspace_id=workspace_id, id=document_id).first()
        )
        if document is None:
            return None
        pages = [
            _PageRow(index=p.index, storage_path=p.storage_path)
            for p in DocumentPage.objects.filter(document=document).order_by("index")
        ]
        people = sorted(
            document.addressee_links.values_list(
                "person__display_name", "person_id", "person__kind"
            ),
            key=lambda row: (row[0], str(row[1])),
        )
        pdf = pdf_name(document)
        label_refs = sorted(
            (
                {"id": str(label_id), "name": name}
                for label_id, name in document.label_links.values_list("label_id", "label__name")
            ),
            key=lambda ref: (ref["name"], ref["id"]),
        )
        people_refs = [
            {"id": str(person_id), "name": name, "kind": kind} for name, person_id, kind in people
        ]
        tasks = list(
            document.tasks.select_related("assigned_to").order_by("deadline", "created_at", "id")
        )
        original = _original_of(document)
        entry: dict[str, object] = {
            "id": str(document.id),
            "kind": document.kind,
            "title": document.title,
            "status": document.status,
            "source": document.source,
            "sender": document.sender,
            "document_type": document.document_type,
            "letter_date": _iso(document.letter_date),
            # The same day under its archive name: a document's own date.
            "document_date": _iso(document.letter_date),
            "expires_on": _iso(document.expires_on),
            "retain_until": _iso(document.retain_until),
            "summary": document.summary,
            "summary_by_ai": document.summary_by_ai,
            # Stored BSN-masked; the page images are not.
            "ocr_text": document.ocr_text,
            "created_at": document.created_at.isoformat(),
            "persons": [name for name, _id, _kind in people],
            "people": people_refs,
            "labels": sorted(document.label_links.values_list("label__name", flat=True)),
            # Version 3: the same labels with their ids.
            "label_refs": label_refs,
            "tasks": [
                {
                    # Version 3: the task's id and who it is given to (a name the reader
                    # sees on the letter anyway; empty when nobody).
                    "id": str(task.id),
                    "assigned_to": task.assigned_to.name if task.assigned_to is not None else "",
                    "type": task.type,
                    "description": task.description,
                    "deadline": _iso(task.deadline),
                    "status": task.status,
                    "completed_at": task.completed_at.isoformat() if task.completed_at else "",
                }
                for task in tasks
            ],
            # What happened and when; no names of others and no free text.
            "history": [
                {"kind": kind, "origin": origin, "date": created_at.isoformat()}
                for kind, origin, created_at in DocumentEvent.objects.filter(document=document)
                .order_by("created_at", "id")
                .values_list("kind", "origin", "created_at")
            ],
            "pdf": pdf,
            # The file as it came in (an upload or a scan folder file); none for an app scan.
            "original": (
                {
                    "path": original.path,
                    "kind": original.kind,
                    "sha256": original.sha256,
                    "size": document.original_size or 0,
                }
                if original is not None
                else None
            ),
        }
        open_tasks = [task for task in tasks if task.status == Task.Status.OPEN]
        deadlines = sorted(task.deadline for task in open_tasks if task.deadline is not None)
        index = {
            "id": str(document.id),
            "kind": document.kind,
            "date": _iso(document.letter_date or timezone.localtime(document.created_at).date()),
            "sender": document.sender,
            "title": document.title,
            "type": document.document_type,
            "labels": "|".join(ref["name"] for ref in label_refs),
            "people": "|".join(ref["name"] for ref in people_refs),
            "status": document.status,
            "open_tasks": str(len(open_tasks)),
            "first_deadline": _iso(deadlines[0]) if deadlines else "",
        }
        return _DocumentRead(
            entry=entry,
            pages=pages,
            key=workspace_key(workspace_id),
            pdf=pdf,
            original=original,
            labels=tuple(label_refs),
            people=tuple(people_refs),
            index=index,
        )


def _original_of(document: Document) -> _OriginalRow | None:
    kind = document.original_kind
    if kind not in _ORIGINAL_EXTENSIONS:
        return None
    return _OriginalRow(
        kind=kind,
        sha256=document.original_sha256,
        path=f"originals/{document.id}.{_ORIGINAL_EXTENSIONS[kind]}",
    )


def _write_pages(
    archive: zipfile.ZipFile,
    workspace_id: UUID,
    reader_id: UUID | None,
    document_id: UUID,
    read: _DocumentRead,
) -> list[str] | None:
    """Open the document's page files one at a time into the ZIP; the page paths in it.

    No transaction is open here. None when the document vanished while its files were
    read (a file missing for a document that still exists is an error).
    """
    names: list[str] = []
    holdable = True
    for page in read.pages:
        try:
            data = _open_page(workspace_id, document_id, page.index, page.storage_path, read.key)
        except FileNotFoundError:
            if _exists(workspace_id, reader_id, document_id):
                raise
            logger.info("A document was removed while it was exported; skipped.")
            return None
        name = f"pagina's/{document_id}/{page.index}.jpg"
        # JPEG data does not compress; storing it saves the time.
        _add(archive, name, data, compress=False)
        names.append(name)
        holdable = holdable and pdf_can_hold(data)
    # A page a PDF cannot hold as it is (no whole JPEG of 1, 3 or 4 colours) leaves the
    # document without a PDF; its pictures are there.
    if not holdable:
        read.entry["pdf"] = None
        return names

    def pages_again() -> Iterator[bytes]:
        # Opened once more, one at a time: only one page of a document is in memory
        # (security review of PR #54, point 2), and nothing unsealed touches the disk.
        for page in read.pages:
            yield _open_page(workspace_id, document_id, page.index, page.storage_path, read.key)

    info = zipfile.ZipInfo(read.pdf, date_time=time.localtime()[:6])
    info.compress_type = zipfile.ZIP_STORED
    info.external_attr = 0o644 << 16
    with archive.open(info, "w", force_zip64=True) as target:
        write_pdf(pages_again(), target)
    return names


def _write_original(
    archive: zipfile.ZipFile,
    workspace_id: UUID,
    reader_id: UUID | None,
    document_id: UUID,
    read: _DocumentRead,
) -> bool:
    """Open the document's original, check its SHA-256 and add it to the ZIP; False when
    the document vanished while it was read. No transaction is open here.

    A file that is gone (for a document that still exists), cannot be opened or no longer
    matches its checksum raises `OriginalDamagedError`: an export must not hold a file
    that is not what was stored.
    """
    original = read.original
    assert original is not None  # noqa: S101 - the caller checked
    try:
        data = crypto.open_sealed(
            read.key,
            default_storage().read(original_path(workspace_id, document_id)),
            aad=original_aad(workspace_id, document_id),
        )
    except FileNotFoundError:
        if not _exists(workspace_id, reader_id, document_id):
            logger.info("A document was removed while it was exported; skipped.")
            return False
        raise OriginalDamagedError from None
    except (OSError, crypto.DecryptionError):
        raise OriginalDamagedError from None
    if hashlib.sha256(data).hexdigest() != original.sha256:
        raise OriginalDamagedError
    # A PDF or a photo does not compress much further; storing it saves the time.
    _add(archive, original.path, data, compress=False)
    return True


def _open_page(
    workspace_id: UUID, document_id: UUID, index: int, storage_path: str, key: bytes
) -> bytes:
    sealed = default_storage().read(storage_path)
    return crypto.open_sealed(key, sealed, aad=page_aad(workspace_id, document_id, index))


def _exists(workspace_id: UUID, reader_id: UUID | None, document_id: UUID) -> bool:
    with export_context(workspace_id, reader_id=reader_id):
        return (
            Document.objects.filter(LIVE).filter(workspace_id=workspace_id, id=document_id).exists()
        )


def _add(archive: zipfile.ZipFile, name: str, data: bytes, *, compress: bool = True) -> None:
    info = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
    info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def _index_cell(value: str) -> str:
    """A CSV cell safe to open in a spreadsheet: one that would start a formula gets a
    leading apostrophe."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


_INDEX_COLUMNS = (
    "id",
    "kind",
    "date",
    "sender",
    "title",
    "type",
    "labels",
    "people",
    "status",
    "open_tasks",
    "first_deadline",
    "pdf",
)


def _index_csv(rows: Sequence[dict[str, str]]) -> bytes:
    """`brievie-index.csv`: UTF-8 with a byte order mark and `;` between cells, as Dutch
    Excel opens it; one row per exported letter."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\r\n")
    writer.writerow(_INDEX_COLUMNS)
    for row in rows:
        writer.writerow([_index_cell(row.get(column, "")) for column in _INDEX_COLUMNS])
    return out.getvalue().encode("utf-8-sig")


def _iso(value: date | None) -> str:
    return value.isoformat() if value is not None else ""


def _readme(title: str, counts: ExportCounts) -> str:
    made = timezone.localtime().strftime("%d-%m-%Y %H:%M")
    return "\n".join(
        [
            title,
            _("Gemaakt op %(date)s met Brievie.") % {"date": made},
            "",
            _("Aantal brieven: %(documents)d") % {"documents": counts.documents},
            _("Aantal pagina's: %(pages)d") % {"pages": counts.pages},
            "",
            _("De map documents: elke brief en elk eigen document als PDF, per jaar."),
            _("De map pagina's: elke brief heeft een eigen map met een foto per pagina."),
            _(
                "De map originals: het bestand zoals het is binnengekomen (PDF of foto), "
                "voor elke brief die er een heeft."
            ),
            _(
                "brievie-export.json: de gegevens van elke brief, zoals afzender, "
                "samenvatting, labels, personen en taken."
            ),
            _(
                "brievie-export.schema.json: beschrijft precies welke gegevens in "
                "brievie-export.json staan, voor wie er een programma voor schrijft."
            ),
            _("brievie-index.csv: één regel per brief, om te openen in Excel of LibreOffice."),
            _(
                "Je opent brievie-export.json in een rekenblad (zoals Excel of LibreOffice) of "
                "geeft het aan een ander programma, samen met de PDF's."
            ),
            _("Dit is geen back-up: terugzetten doe je met de back-up van Brievie."),
            "",
            _(
                "Let op: in de tekst en de gegevens is het BSN weggehaald. Op de foto's van "
                "de pagina's en in de originele bestanden is het BSN wel te lezen."
            ),
            _(
                "Dit bestand is niet versleuteld zodra je het hebt gedownload. Bewaar het "
                "op een veilige plek en verwijder het als je het niet meer nodig hebt."
            ),
            "",
        ]
    )


# The ZIP holds every page twice (the picture and inside the PDF), the original files once,
# plus the data file.
_PER_DOCUMENT = 8192
_DATA_FILE = 1024 * 1024


def estimate_bytes(workspace_id: UUID, reader_id: UUID | None, document_ids: Sequence[UUID]) -> int:
    """About how large the export of these documents becomes, read as the reader: twice
    their pages, their text and a little per document (security review of PR #54, point 2).
    Over rather than under: it decides whether there is room."""
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        return _DATA_FILE
    with export_context(workspace_id, reader_id=reader_id):
        pages = DocumentPage.objects.filter(document_id__in=ids).aggregate(total=Sum("size"))
        text = (
            Document.objects.filter(id__in=ids)
            .filter(LIVE)
            .aggregate(total=Sum(Length("ocr_text")), originals=Sum("original_size"))
        )
    return (
        2 * int(pages["total"] or 0)
        + int(text["originals"] or 0)
        + int(text["total"] or 0)
        + _PER_DOCUMENT * len(ids)
        + _DATA_FILE
    )
