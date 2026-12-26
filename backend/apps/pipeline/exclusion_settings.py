"""The choices "Nooit naar AI" of a workspace: the one writer of `AIExclusion`, and what an
administrator reads of them (AI and privacy, part B).

Only administrators see who and what stands on the list; anybody else learns only that there
are exceptions (`any_set`). So no name of a person or sender goes into an audit row, a log line
or an error. What is asked is therefore checked before the database sees it: the error of a
constraint holds the values of the row, and is never passed on.

Lock order: the person, then the workspace's `AISettings` (`settings_service.locked_row`),
here and where a person is deleted (`people.services.delete_person`). Everything here needs
the workspace's RLS context.
"""

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import islice
from typing import Final
from uuid import UUID

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common.errors import ApiError
from apps.common.privacy import holds_bsn
from apps.people.models import Person
from apps.pipeline import settings_service
from apps.pipeline.choice_rules import share_a_name
from apps.pipeline.masking.lists import without_legal_form
from apps.pipeline.models import SENDER_MAX_LENGTH, AIExclusion
from apps.pipeline.settings_service import Actor
from apps.pipeline.steps import known_senders
from apps.pipeline.subjects import SUBJECTS, subject_words
from apps.workspaces.models import Membership

Kind = AIExclusion.Kind

# Every letter is compared with every sender on the list.
MAX_SENDERS: Final = 200
MAX_KNOWN_SENDERS: Final = 200
_SENDER_MIN: Final = 2


@dataclass(frozen=True)
class Target:
    """What a choice is about: `kind` and exactly the field of that kind."""

    kind: str
    person_id: UUID | None = None
    sender: str = field(default="", repr=False)
    code: str = ""


@dataclass(frozen=True)
class ListedPerson:
    id: UUID
    name: str = field(repr=False)


@dataclass(frozen=True)
class ListedSubject:
    """A subject, whether it stands on "Nooit", and the words it is recognised by: one of
    `words` is enough, one of `together` counts beside another, `ignored` do not count."""

    code: str
    never: bool
    words: tuple[str, ...]
    together: tuple[str, ...]
    ignored: tuple[str, ...]


@dataclass(frozen=True)
class Listed:
    """The choices, for an administrator."""

    persons: tuple[ListedPerson, ...]
    senders: tuple[str, ...] = field(repr=False)
    subjects: tuple[ListedSubject, ...]
    scan_folder: bool
    # Senders to choose from that are not on the list yet.
    known_senders: tuple[str, ...] = field(repr=False)


# --- reading ------------------------------------------------------------------------------


def any_set(workspace_id: UUID) -> bool:
    """Whether the workspace keeps anything from the AI: all that a member may know."""
    return AIExclusion.objects.filter(workspace_id=workspace_id).exists()


def holds_person(workspace_id: UUID, person_id: UUID) -> bool:
    """Whether the person stands on "Nooit naar AI": for administrators only."""
    return _rows(workspace_id, Target(Kind.PERSON, person_id=person_id)).exists()


def listed(membership: Membership) -> Listed:
    """The choices, for the administrator `membership`, who must be the actor of the context:
    the senders to choose from are only those of letters they may read."""
    rows = list(
        AIExclusion.objects.filter(workspace_id=membership.workspace_id).select_related("person")
    )
    persons = [ListedPerson(row.person.id, row.person.display_name) for row in rows if row.person]
    senders = {row.sender_key: row.sender for row in rows if row.kind == Kind.SENDER}
    codes = {row.code for row in rows}
    known = known_senders(membership.workspace_id, membership.user_id, today=timezone.localdate())
    free = (s for s in known if without_legal_form(s) not in senders and _is_sender(s))
    return Listed(
        persons=tuple(sorted(persons, key=lambda person: (person.name.casefold(), person.id))),
        senders=tuple(sender for _key, sender in sorted(senders.items())),
        subjects=tuple(_subject(code, never=code in codes) for code in SUBJECTS),
        scan_folder=AIExclusion.WATCH_FOLDER in codes,
        known_senders=tuple(islice(free, MAX_KNOWN_SENDERS)),
    )


def _subject(code: str, *, never: bool) -> ListedSubject:
    words = subject_words(code)
    return ListedSubject(code, never, words.alone, words.together, words.ignored)


# --- writing ------------------------------------------------------------------------------


def set_exclusion(
    *, workspace_id: UUID, target: Target, never: bool, confirmed: bool, actor: Actor
) -> None:
    """Put `target` on "Nooit naar AI" (`never`) or back on "Naar AI", which lets new letters
    go again and so needs `confirmed` (409 `ai_exclusion_confirm_needed`). What is so already
    stays, asks nothing and leaves no audit row. Administrators only, checked by the caller.

    422 `ai_exclusion_invalid`, 404 `person_not_found`, 409 `ai_exclusions_full`."""
    target = checked(target)
    with transaction.atomic():
        if target.person_id is not None:
            _lock_person(workspace_id, target.person_id)
        settings_service.locked_row(workspace_id)
        rows = _rows(workspace_id, target)
        if rows.exists() == never:
            return
        if never:
            _add(workspace_id, target)
        elif confirmed:
            rows.delete()
        else:
            raise ApiError(
                409,
                "ai_exclusion_confirm_needed",
                _("Nieuwe brieven die hierdoor thuisbleven, gaan dan weer naar de AI."),
            )
        _record(workspace_id, settings_service.audit_actor(actor), target, never=never)


def forget_person(workspace_id: UUID, person_id: UUID, *, actor: AuditActor) -> None:
    """The choice about a person who is about to be deleted goes too, with its audit row. The
    caller holds the lock on the person, so nobody can make the choice at the same moment."""
    if not holds_person(workspace_id, person_id):
        return
    target = Target(Kind.PERSON, person_id=person_id)
    with transaction.atomic():
        settings_service.locked_row(workspace_id)
        _rows(workspace_id, target).delete()
        _record(workspace_id, actor, target, never=False)


def note_names(
    workspace_id: UUID, person: Person, *, before: Sequence[str] = (), actor: AuditActor
) -> None:
    """One audit row when `person`, just saved, got other names (`names_of`; `before` is empty
    for a new person) and that changes what counts for somebody on "Nooit naar AI": it is their
    own name, or `person` has a name of theirs (also when they shared one before). For whoever
    made the change nothing is different: no lock is taken, and nothing of it is in an answer.
    Every writer of a person's names calls this (`people.services`)."""
    now = names_of(person)
    if frozenset(before) == frozenset(now):
        return
    rows = AIExclusion.objects.filter(workspace_id=workspace_id, kind=Kind.PERSON)
    listed_names = {
        row.person.id: names_of(row.person)
        for row in rows.select_related("person")
        if row.person is not None
    }
    if person.id in listed_names:
        reason = "renamed"
    elif any(share_a_name(now, names) for names in listed_names.values()):
        reason = "namesake"
    else:
        return
    record(
        AuditCode.AI_EXCLUSION_NAMES_CHANGED,
        actor=actor,
        target=AuditTarget(TargetKind.WORKSPACE, workspace_id),
        workspace_id=workspace_id,
        values={"reason": reason},
    )


def names_of(person: Person) -> tuple[str, ...]:
    """Every way the person's name is written, for `note_names`."""
    return (person.display_name, *person.name_variants)


def checked(target: Target) -> Target:
    """`target` with a tidied sender, or 422 `ai_exclusion_invalid`. No database.

    The spelling stays (a short name counts only as typed or in capitals), but not the format
    characters nobody sees, which come along with pasted text (a soft hyphen, a zero-width
    space, a direction mark): a letter is compared without them too (`common.text`)."""
    seen = "".join(char for char in target.sender if unicodedata.category(char) != "Cf")
    sender = unicodedata.normalize("NFC", " ".join(seen.split()))
    if target.kind == Kind.SENDER:
        fits = target.person_id is None and target.code == ""
        if fits and not _is_sender(sender):
            raise _invalid(
                _(
                    "Een afzender is 2 tot 200 tekens lang, met minstens twee letters of cijfers "
                    "en zonder BSN."
                )
            )
    elif target.kind == Kind.PERSON:
        fits = target.person_id is not None and sender == "" and target.code == ""
    else:
        codes = {Kind.SUBJECT.value: SUBJECTS, Kind.SOURCE.value: (AIExclusion.WATCH_FOLDER,)}
        fits = (
            target.person_id is None and sender == "" and target.code in codes.get(target.kind, ())
        )
    if not fits:
        raise _invalid(_("Deze keuze voor de AI bestaat niet."))
    return Target(target.kind, target.person_id, sender, target.code)


def _is_sender(sender: str) -> bool:
    """Whether a sender can stand on the list. The name without its legal form counts: "A B.V."
    would keep every letter with a loose A. Not printable: a control character, or half a
    character, which the database refuses."""
    if (
        not _SENDER_MIN <= len(sender) <= SENDER_MAX_LENGTH
        or not sender.isprintable()
        or holds_bsn(sender)
    ):
        return False
    key = without_legal_form(sender)
    # Folding can make a name longer ("ß" becomes "ss").
    return len(key) <= SENDER_MAX_LENGTH and sum(char.isalnum() for char in key) >= _SENDER_MIN


def _invalid(message: str) -> ApiError:
    return ApiError(422, "ai_exclusion_invalid", message)


def _lock_person(workspace_id: UUID, person_id: UUID) -> None:
    person = (
        Person.objects.select_for_update(no_key=True)
        .filter(workspace_id=workspace_id, id=person_id)
        .first()
    )
    if person is None:
        raise ApiError(404, "person_not_found", _("We kunnen deze persoon niet vinden."))


def _rows(workspace_id: UUID, target: Target) -> QuerySet[AIExclusion]:
    """The row about `target`, if there is one: a sender by its key, so "Vattenfall" and
    "Vattenfall N.V." are one."""
    rows = AIExclusion.objects.filter(
        workspace_id=workspace_id,
        kind=target.kind,
        sender_key=without_legal_form(target.sender),
        code=target.code,
    )
    return rows if target.person_id is None else rows.filter(person_id=target.person_id)


def _add(workspace_id: UUID, target: Target) -> None:
    if (
        target.kind == Kind.SENDER
        and AIExclusion.objects.filter(workspace_id=workspace_id, kind=Kind.SENDER).count()
        >= MAX_SENDERS
    ):
        raise ApiError(
            409,
            "ai_exclusions_full",
            _('Er staan al %(max)d afzenders op "Nooit naar AI". Haal er eerst een af.')
            % {"max": MAX_SENDERS},
        )
    stored = False
    try:
        with transaction.atomic():
            AIExclusion.objects.create(
                workspace_id=workspace_id,
                kind=target.kind,
                person_id=target.person_id,
                sender=target.sender,
                code=target.code,
            )
        stored = True
    except IntegrityError:
        # Checked and locked above, so not expected. Its text holds the name: dropped here, and
        # raised only after this block, or the new error would still carry it.
        pass
    if not stored:
        raise ApiError(
            409,
            "try_again",
            _("Dit lukte niet door een andere wijziging. Probeer het opnieuw."),
        )


def _record(workspace_id: UUID, actor: AuditActor, target: Target, *, never: bool) -> None:
    """One row per change: for a person or sender only the kind."""
    values: dict[str, str | bool] = {"kind": target.kind, "on": never}
    if target.code:
        values["code"] = target.code
    record(
        AuditCode.AI_EXCLUSION_CHANGED,
        actor=actor,
        target=AuditTarget(TargetKind.WORKSPACE, workspace_id),
        workspace_id=workspace_id,
        values=values,
    )
