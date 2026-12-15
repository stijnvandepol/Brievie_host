"""The trash: moving a letter to it and back, and reading it.

A letter in the trash keeps everything (status, labels, addressees, suggestions, tasks,
readers); only `trashed_at` and `trashed_by` say where it is, and every read leaves it
out (`visibility.visible_documents`, `models.LIVE`). These paths run as the caller: what
a member trashes, restores or lists starts from `visible_documents` or
`trashed_documents`, so a letter they may not see answers as a missing one.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common.errors import ApiError
from apps.documents import organise, retention, visibility
from apps.documents.jobs import defer_purge
from apps.documents.models import Document, DocumentEvent
from apps.documents.schemas import TrashedDocumentOut
from apps.documents.services import HEADLINE_PROPOSALS, SUGGESTIONS, document_summary_out
from apps.pipeline.jobs import defer_processing, has_live_job
from apps.workspaces.locks import lock_own_membership
from apps.workspaces.models import Membership

# How long a letter stays in the trash before it is purged (a constant, ruling 9).
TRASH_RETENTION: Final = timedelta(days=30)
# The most letters `listTrash` answers with, newest first.
TRASH_LIST_LIMIT = 500


def _not_found() -> ApiError:
    return ApiError(404, "document_not_found", _("We kunnen dit document niet vinden."))


# The history origin of a trash, by its audit `reason`.
_ORIGINS: Final = {
    "user": DocumentEvent.Origin.USER,
    "duplicate": DocumentEvent.Origin.MERGE,
}


def move_to_trash(
    document: Document,
    *,
    user: User | None,
    actor: AuditActor,
    reason: str = "user",
    related_document: Document | None = None,
) -> None:
    """Put a locked live letter in the trash: the two fields, a history line and an audit
    row with `reason`. Nothing else about the letter changes. The building block for
    every caller: a duplicate merge passes `reason="duplicate"` (history origin `merge`)
    and the kept letter as `related_document`.

    A person always does it: Brievie trashes nothing on its own, so `user=None` is refused
    (a `trashed` line would otherwise record nobody for what nobody did). A future system
    trash brings its own origin.
    """
    if user is None:
        raise ValueError("move_to_trash needs the person who trashes the letter.")
    if reason not in _ORIGINS:
        raise ValueError(f"Unknown trash reason {reason!r}.")
    with transaction.atomic():
        verdict = retention.check_removal(document, step="trash")
        if not verdict.allowed:
            raise retention.retained_error(verdict)
        document.trashed_at = timezone.now()
        document.trashed_by = user
        document.save(update_fields=["trashed_at", "trashed_by", "updated_at"])
        organise.record_trashed(
            document, actor=user, origin=_ORIGINS[reason], related_document=related_document
        )
        record(
            AuditCode.DOCUMENT_TRASHED,
            actor=actor,
            target=AuditTarget(TargetKind.DOCUMENT, document.id),
            workspace_id=document.workspace_id,
            values={"reason": reason},
        )


def trash_document(
    *, membership: Membership, user: User, actor: AuditActor, document_id: UUID
) -> Document:
    """Move a letter the member sees to the trash. One already in their trash is answered
    unchanged (a double click); anything else is not found."""
    with transaction.atomic():
        lock_own_membership(membership.workspace_id, user.id)
        document = (
            visibility.visible_documents(membership)
            .select_for_update(no_key=True)
            .filter(id=document_id)
            .first()
        )
        if document is None:
            already = (
                visibility.trashed_documents(membership)
                .select_related("trashed_by")
                .filter(id=document_id)
                .first()
            )
            if already is None:
                raise _not_found()
            return already
        visibility.require_not_through_grant(document)
        visibility.require_editable(document)
        move_to_trash(document, user=user, actor=actor)
    return document


def restore_document(
    *, membership: Membership, user: User, actor: AuditActor, document_id: UUID
) -> Document:
    """Put a letter back from the member's trash, as it was. One the member sees already
    is answered unchanged; one whose purge started, or that they may not see, is not
    found. A letter still `processing` without a job is queued again."""
    with transaction.atomic():
        lock_own_membership(membership.workspace_id, user.id)
        document = (
            visibility.trashed_documents(membership)
            .select_for_update(no_key=True)
            .filter(id=document_id)
            .first()
        )
        if document is None:
            live = visibility.visible_documents(membership).filter(id=document_id).first()
            if live is None:
                raise _not_found()
            return live
        # Emergency access reads a letter in the trash, never restores it; nor does a
        # grant (spec 2026-12-09 S 4.3: the trash is the person's).
        visibility.require_editable(document)
        visibility.require_not_through_grant(document)
        document.trashed_at = None
        document.trashed_by = None
        document.save(update_fields=["trashed_at", "trashed_by", "updated_at"])
        organise.record_restored(document, actor=user)
        record(
            AuditCode.DOCUMENT_RESTORED,
            actor=actor,
            target=AuditTarget(TargetKind.DOCUMENT, document.id),
            workspace_id=document.workspace_id,
        )
        if document.status == Document.Status.PROCESSING and not has_live_job(document.id):
            defer_processing(workspace_id=document.workspace_id, document_id=document.id)
    return document


def count_trash(membership: Membership) -> int:
    """How many letters the member's trash holds, beyond the listing's cap too."""
    return visibility.trashed_documents(membership).count()


def list_trash(membership: Membership) -> list[Document]:
    """The letters in the member's trash, the most recently trashed first (at most
    `TRASH_LIST_LIMIT`)."""
    return list(
        visibility.trashed_documents(membership)
        .select_related("trashed_by")
        .prefetch_related(
            "addressee_links",
            "label_links",
            SUGGESTIONS,
            HEADLINE_PROPOSALS,
        )
        .order_by("-trashed_at", "-id")[:TRASH_LIST_LIMIT]
    )


def trashed_out(document: Document, *, can_clear_retention: bool = False) -> TrashedDocumentOut:
    """A row of the trash: the summary, when and by whom, and when it is purged."""
    trashed_at = document.trashed_at
    if trashed_at is None:
        raise ValueError("Only a letter in the trash has a trash row.")
    by = document.trashed_by
    return TrashedDocumentOut(
        **document_summary_out(document).model_dump(),
        trashed_at=trashed_at,
        trashed_by_name=by.name if by is not None else "",
        purge_after=trashed_at + TRASH_RETENTION,
        can_clear_retention=can_clear_retention,
    )


def list_trash_out(membership: Membership) -> list[TrashedDocumentOut]:
    """The rows of the member's trash, each saying whether the member may take "Bewaren
    tot" away: an admin, or the person the document belongs to (security review of PR #54,
    point 3)."""
    admin = membership.role == Membership.Role.ADMIN
    own: set[UUID] = (
        set() if admin else visibility.own_person_ids(membership.workspace_id, membership.user_id)
    )
    return [
        trashed_out(
            document,
            can_clear_retention=admin
            or any(link.person_id in own for link in document.addressee_links.all()),
        )
        for document in list_trash(membership)
    ]


def mark_for_purge(document: Document, *, actor: AuditActor, reason: str) -> bool:
    """Take the purge decision on a locked letter in the trash: `purge_started_at` and an
    audit row with `reason`. From then on it cannot be restored and is listed nowhere; the
    purge job removes its files and rows. False (nothing changes) when the retention hook
    refuses it."""
    with transaction.atomic():
        if not retention.check_removal(document, step="purge").allowed:
            return False
        document.purge_started_at = timezone.now()
        document.save(update_fields=["purge_started_at", "updated_at"])
        record(
            AuditCode.DOCUMENT_PURGED,
            actor=actor,
            target=AuditTarget(TargetKind.DOCUMENT, document.id),
            workspace_id=document.workspace_id,
            values={"reason": reason},
        )
    return True


def purge_now(*, membership: Membership, actor: AuditActor, document_id: UUID) -> None:
    """Purge one letter of the admin's trash now (the role is checked by the endpoint).
    Only from the trash, and only a letter the admin sees: anything else is not found. The
    job is queued in this transaction, so a rollback takes it back too."""
    with transaction.atomic():
        lock_own_membership(membership.workspace_id, membership.user_id)
        document = (
            visibility.trashed_documents(membership)
            .select_for_update(no_key=True)
            .filter(id=document_id)
            .first()
        )
        if document is None:
            raise _not_found()
        visibility.require_not_through_grant(document)
        visibility.require_editable(document)
        verdict = retention.check_removal(document, step="purge")
        if not verdict.allowed:
            raise retention.retained_error(verdict)
        mark_for_purge(document, actor=actor, reason="admin")
        defer_purge(membership.workspace_id)


@dataclass(frozen=True)
class Emptied:
    # Letters now being purged.
    marked: int
    # Letters the retention hook kept in the trash ("Bewaren tot").
    retained: int


def empty_trash(*, membership: Membership, actor: AuditActor, up_to: datetime | None) -> Emptied:
    """Purge every letter of the admin's trash trashed at or before `up_to` (all when
    None): what the admin was shown, never a letter trashed meanwhile and never one the
    admin may not see. A letter the retention hook keeps is skipped and counted."""
    marked = retained = 0
    with transaction.atomic():
        lock_own_membership(membership.workspace_id, membership.user_id)
        documents = visibility.trashed_documents(membership).select_for_update(no_key=True)
        if up_to is not None:
            documents = documents.filter(trashed_at__lte=up_to)
        for document in documents.order_by("trashed_at", "id"):
            # A letter the admin sees only through emergency access stays: that access reads.
            if visibility.only_through_emergency(document):
                continue
            # Nor one seen only through someone's grant: a grant never purges.
            if visibility.only_through_grant(document):
                continue
            if mark_for_purge(document, actor=actor, reason="emptied"):
                marked += 1
            else:
                retained += 1
        if marked:
            defer_purge(membership.workspace_id)
    return Emptied(marked=marked, retained=retained)


def trash_warning(document: Document) -> str:
    """The sentence a move to the trash came with ("Bewaren tot ..."), empty when none:
    for an older client that did not ask first."""
    return retention.check_removal(document, step="trash").warning
