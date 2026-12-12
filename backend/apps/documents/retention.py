"""The one hook for a retention term: "Bewaren tot" (`Document.retain_until`, archive spec
S 7.2, Besluit B4), and the defaults that fill it in (spec S 9, Besluiten B1 to B3).

`check_removal` is asked in exactly four places, on the locked row and before anything
changes: `trash.move_to_trash` (step `trash`), and `trash.purge_now`, `trash.empty_trash`
and `purge.mark_expired` (step `purge`). Until the day has passed (Europe/Amsterdam) a
document may go to the trash, with a warning the clients ask first, but is never purged:
purge-now answers 409 `document_retained`, emptying the trash and the expiry leave it in
the trash. Clearing the date (`updateDocumentDetails`) allows the purge. The one exception is
a merged duplicate whose kept twin is retained at least as long (S 9.2). The sentences name
the date only, never the document's content.

The defaults (S 9.1) are advice, not law: Brievie does not know the law. A workspace may have
a default term in years (`Workspace.retention_years`) and a label its own (`Label.retention_years`);
`apply_default` gives a confirmed letter the date of the longest of them, and never shortens a
date that is there.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Final, Literal
from uuid import UUID

from django.utils import formats, timezone
from django.utils.translation import gettext as _

from apps.common.errors import ApiError
from apps.documents.models import LETTER_TYPES, Document, DocumentEvent, DocumentLabel
from apps.workspaces.models import Workspace

RemovalStep = Literal["trash", "purge"]

# The terms a person may choose: whole years (error `retention_years_invalid`).
YEARS_MIN: Final = 1
YEARS_MAX: Final = 30
# No default term for these types, from the workspace or a label (S 9.1): a date stops the
# 30-day purge of the trash, so a junk letter thrown away would sit there for years.
NO_DEFAULT_TYPES: Final = frozenset({Document.Type.INFORMATION, Document.Type.OTHER})
DEFAULT_TYPES: Final = LETTER_TYPES - NO_DEFAULT_TYPES


@dataclass(frozen=True)
class RemovalVerdict:
    allowed: bool = True
    # A sentence for the user (Dutch); empty when there is nothing to say.
    warning: str = ""


def check_removal(
    document: Document, *, step: RemovalStep, today: date | None = None
) -> RemovalVerdict:
    """Whether the document may go to the trash (`trash`: yes, with a warning while it is
    retained) or be purged (`purge`: not before its "Bewaren tot" has passed).

    A merged duplicate (its latest trash line has origin `merge` and names the kept letter)
    may be purged while the kept letter, alive, is retained at least as long: the twin keeps
    the record (S 9.2). Anything else about the twin (gone, in the trash, no date, an earlier
    date) keeps the duplicate: the hook fails closed. The twin is read as the system; who may
    see it is not checked (a merge already refuses letters seen by different people)."""
    until = document.retain_until
    if until is None or until < (today or timezone.localdate()):
        return RemovalVerdict()
    day = formats.date_format(until, "j F Y")
    if step == "trash":
        return RemovalVerdict(
            allowed=True, warning=_("Bewaren tot %(date)s. Weet je het zeker?") % {"date": day}
        )
    if covered_by_twin(until, _kept_twin_until(document)):
        return RemovalVerdict()
    return RemovalVerdict(
        allowed=False,
        warning=_(
            "Dit document moet bewaard worden tot %(date)s. Een beheerder kan de datum weghalen "
            "om het nu te wissen."
        )
        % {"date": day},
    )


def covered_by_twin(until: date, twin_until: date | None) -> bool:
    """Whether the kept twin's date holds the record at least as long as `until`."""
    return twin_until is not None and twin_until >= until


def _kept_twin_until(document: Document) -> date | None:
    """The "Bewaren tot" of the letter this one was merged into: from its latest trash line
    only (a letter restored and trashed again by hand has no twin), and only while that
    letter is alive."""
    event = (
        DocumentEvent.objects.filter(document_id=document.id, kind=DocumentEvent.Kind.TRASHED)
        .order_by("-created_at", "-id")
        .first()
    )
    if (
        event is None
        or event.origin != DocumentEvent.Origin.MERGE
        or event.related_document_id is None
    ):
        return None
    return (
        Document.objects.filter(
            id=event.related_document_id,
            workspace_id=document.workspace_id,
            trashed_at__isnull=True,
            purge_started_at__isnull=True,
        )
        .values_list("retain_until", flat=True)
        .first()
    )


def retained_error(verdict: RemovalVerdict) -> ApiError:
    """The answer of a request path the verdict refused."""
    return ApiError(
        409,
        "document_retained",
        verdict.warning or _("Deze brief moet nog bewaard worden. Je kunt hem nu niet wissen."),
    )


# --- the defaults (spec S 9.1) ------------------------------------------------------------


@dataclass(frozen=True)
class Term:
    """The term that wins for a letter: its years and where it comes from (`default`: the
    workspace's, `label`: a label's)."""

    years: int
    source: Literal["default", "label"]


def valid_years(years: int) -> bool:
    return YEARS_MIN <= years <= YEARS_MAX


def default_until(letter_date: date | None, confirmed_on: date, years: int) -> date:
    """31 December of (the year of the letter, else of the confirm) plus `years`.

    Fiscal terms count from the end of the year the record belongs to; the letter's year is
    an approximation (an annual statement of 2026 arrives in 2027), and the end of a year
    lets the letters of one year leave together. Unverified: for the bookkeeper."""
    return date((letter_date or confirmed_on).year + years, 12, 31)


def term_for(
    *, document_type: str, workspace_years: int | None, label_years: Iterable[int | None]
) -> Term | None:
    """The longest of the workspace's default and the letter's labels' terms, or None.

    Letters of `NO_DEFAULT_TYPES` and of an unknown type get none, from the workspace or a
    label. On a tie the workspace's default is named as the source."""
    if document_type not in DEFAULT_TYPES:
        return None
    workspace = workspace_years or None
    label = max((years for years in label_years if years), default=None)
    if label is not None and (workspace is None or label > workspace):
        return Term(label, "label")
    if workspace is not None:
        return Term(workspace, "default")
    return None


def automatic_allowed(workspace_id: UUID) -> bool:
    """Whether the autopilot may set a default date: the notice that says so was agreed to
    (`AUTOPILOT_NOTICE_VERSION` 3), a switch is on and the server allows it."""
    # Imported here: the pipeline imports the documents' services.
    from apps.pipeline import settings_service

    return settings_service.autopilot_in_force(workspace_id).retention


def wanted(
    document: Document,
    *,
    workspace_years: int | None,
    label_years: Iterable[int | None],
    today: date,
) -> tuple[date, Term] | None:
    """The date the document should get and the term behind it, or None when it keeps its
    date: not a confirmed, live letter; no term; the term already over; or its "Bewaren tot"
    is as late already (a default never shortens a date)."""
    if (
        document.kind != Document.Kind.LETTER
        or document.status != Document.Status.DONE
        or document.trashed_at is not None
        or document.confirmed_at is None
        # A person set or cleared the date: it stays as they left it.
        or document.retain_until_source == Document.RetainSource.MANUAL
    ):
        return None
    term = term_for(
        document_type=document.document_type,
        workspace_years=workspace_years,
        label_years=label_years,
    )
    if term is None:
        return None
    until = default_until(
        document.letter_date, timezone.localtime(document.confirmed_at).date(), term.years
    )
    if until < today or (document.retain_until is not None and until <= document.retain_until):
        return None
    return until, term


def apply_default(
    document: Document, *, automatic: bool = False, today: date | None = None
) -> bool:
    """Give a confirmed, live letter the date of its term, when that is later than its
    "Bewaren tot" (a default never shortens a date). True when the date changed.

    `automatic`: nobody did it (the autopilot confirmed the letter or applied a label); then
    only when the workspace agreed to the notice that says so (S 9.1). The caller holds the
    letter locked, in the workspace's RLS context. The history gets one `retention_changed`
    line with origin `system` and no actor; no audit row (that would be one per confirm). A
    date already past is not set: the term is over.
    """
    if document.kind != Document.Kind.LETTER or document.status != Document.Status.DONE:
        return False
    workspace_years = (
        Workspace.objects.filter(id=document.workspace_id)
        .values_list("retention_years", flat=True)
        .first()
    )
    label_years = DocumentLabel.objects.filter(
        document=document, label__retention_years__isnull=False
    ).values_list("label__retention_years", flat=True)
    found = wanted(
        document,
        workspace_years=workspace_years,
        label_years=label_years,
        today=today or timezone.localdate(),
    )
    if found is None or (automatic and not automatic_allowed(document.workspace_id)):
        return False
    until, term = found
    # Imported here: `organise` calls this module after a label is added.
    from apps.documents import organise

    document.retain_until = until
    document.retain_until_source = term.source
    document.save(update_fields=["retain_until", "retain_until_source", "updated_at"])
    organise.record_retention_default(document, until=until)
    return True
