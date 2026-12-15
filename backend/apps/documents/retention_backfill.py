""" "Ook toepassen op bestaande brieven" (spec S 9.1, Besluit B3): the one run that gives the
letters confirmed before the default existed their "Bewaren tot".

Nothing changes by itself when the default is switched on or a label gets years; an admin
asks for this run. It is a job (`apply_retention_defaults`, ids only) in batches of short
transactions, as the system: it reaches every letter of the workspace, also those the admin
may not read (a term is workspace-wide, and a date only ever lengthens). It writes the same
`retention_changed` history line as a confirm (origin `system`, no actor) per letter and
one audit row for the whole run (`retention_backfill_run`, the count). The admin's preview
counts only the letters the admin sees (`preview_count`): the count is not an oracle of the
rest.
"""

import logging
from collections.abc import Iterable, Iterator, Sequence
from datetime import date
from uuid import UUID

from django.db import transaction
from django.db.models import Max, QuerySet
from django.utils import timezone

from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.documents import retention, visibility
from apps.documents.models import LIVE, Document
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace

logger = logging.getLogger(__name__)

BATCH = 200
# Every field `retention.wanted` reads, so the preview counts what the run changes (a date a
# person set stays; security review of 0.9.0, K11).
_ROW = (
    "id",
    "kind",
    "status",
    "document_type",
    "letter_date",
    "confirmed_at",
    "retain_until",
    "retain_until_source",
)


def _letters(documents: QuerySet[Document]) -> QuerySet[Document]:
    return documents.filter(
        LIVE,
        kind=Document.Kind.LETTER,
        status=Document.Status.DONE,
        confirmed_at__isnull=False,
    )


def _would_change(documents: QuerySet[Document], workspace_id: UUID, today: date) -> Iterator[UUID]:
    """The ids of the letters in `documents` whose date the default would lengthen."""
    workspace_years = (
        Workspace.objects.filter(id=workspace_id).values_list("retention_years", flat=True).first()
    )
    if (
        workspace_years is None
        and not Label.objects.filter(
            workspace_id=workspace_id, retention_years__isnull=False
        ).exists()
    ):
        return
    rows = (
        _letters(documents)
        .annotate(label_years=Max("label_links__label__retention_years"))
        .values_list(*_ROW, "label_years")
        .order_by("id")
    )
    for (
        id_,
        kind,
        status,
        doc_type,
        letter_date,
        confirmed_at,
        retain_until,
        source,
        label_years,
    ) in rows:
        probe = Document(
            id=id_,
            kind=kind,
            status=status,
            document_type=doc_type,
            letter_date=letter_date,
            confirmed_at=confirmed_at,
            retain_until=retain_until,
            retain_until_source=source,
        )
        if retention.wanted(
            probe, workspace_years=workspace_years, label_years=[label_years], today=today
        ):
            yield id_


def preview_count(membership: Membership) -> int:
    """How many letters the member sees that "Ook toepassen" would give a later date."""
    today = timezone.localdate()
    return sum(
        1
        for _id in _would_change(
            visibility.visible_documents(membership), membership.workspace_id, today
        )
    )


def _batches(ids: Sequence[UUID]) -> Iterable[Sequence[UUID]]:
    for start in range(0, len(ids), BATCH):
        yield ids[start : start + BATCH]


def run(workspace_id: UUID) -> int:
    """Give every letter of the workspace its default date; returns how many changed.

    Each batch is its own short transaction; a letter is looked at again under its row lock,
    so one that changed meanwhile (trashed, a later date set by hand) is judged as it is now.
    One audit row at the end, with the count, also when it is 0."""
    today = timezone.localdate()
    with workspace_context(workspace_id, actor=SYSTEM):
        ids = list(
            _would_change(Document.objects.filter(workspace_id=workspace_id), workspace_id, today)
        )
    changed = 0
    for batch in _batches(ids):
        with workspace_context(workspace_id, actor=SYSTEM), transaction.atomic():
            for document in (
                Document.objects.select_for_update(no_key=True)
                .filter(LIVE, workspace_id=workspace_id, id__in=batch)
                .order_by("id")
            ):
                if retention.apply_default(document, today=today):
                    changed += 1
    record(
        AuditCode.RETENTION_BACKFILL_RUN,
        actor=AuditActor.system(),
        target=AuditTarget(TargetKind.WORKSPACE, workspace_id),
        workspace_id=workspace_id,
        values={"count": changed},
    )
    logger.info("Retention defaults applied to %d letters of workspace %s", changed, workspace_id)
    return changed
