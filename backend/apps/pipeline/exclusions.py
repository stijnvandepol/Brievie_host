"""Which letters no AI service may read (AI privacy, PR A; AI and privacy, part B).

A letter kept from the AI is read as with AI off: plain reading, rules, known senders and
name matching, and nothing of the autopilot. The reasons, in this order:

- private (`Document.Visibility.RESTRICTED`): never to a service outside the own network;
  a local service may read it;
- marked "niet naar AI" (`Document.never_to_ai`): no service at all;
- a label marked "nooit naar AI" (`Label.never_to_ai`) on the letter: no service at all;
- what the rules would settle without the AI (`apps.pipeline.first_reading`): a label
  marked "nooit naar AI" (no service at all), or the letter made private (not outside);
- a choice of the workspace (`AIExclusion`, judged by `choice_rules`): no service at all.

The answer has two parts. `Kept.logged` goes to the send log, which admins read who may not
see the letter: a private letter kept back for any reason is logged as private, also one the
rules would make private, and a choice never says which. `Kept.reason` stands on the letter
itself, for whoever may read it: the kind of choice, only when a choice is what kept it.

The pipeline asks when the reading starts, under the letter's row lock, and once more just
before the request: who may see a letter, its labels and the choices can change in between.
When the choices cannot be read or judged this raises, and no letter leaves.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from apps.documents.models import Document, DocumentAddressee, DocumentLabel
from apps.people.matching import PersonNames
from apps.pipeline import first_reading
from apps.pipeline.choice_rules import Choices, LetterFacts, kept_by, named_persons
from apps.pipeline.models import AIExclusion, AIRequestLog
from apps.pipeline.persons import every_person
from apps.pipeline.subjects import SUBJECTS
from apps.workspaces.context import current_workspace_id

Outcome = AIRequestLog.Outcome


@dataclass(frozen=True)
class Kept:
    """Why a letter is kept from the AI: `logged` for the send log, `reason` for the letter
    itself (a code of `choice_rules.kept_by`, or "" when no choice kept it). `reason` never
    goes to a log: it is not in the repr either."""

    logged: Outcome
    reason: str = field(default="", repr=False)


class NameReader:
    """`choice_rules.named_persons`, remembering its last answer. That masks the letter, too
    slow to do under a row lock: the pipeline asks once before the lock, and the same text and
    persons cost nothing after that."""

    def __init__(self) -> None:
        self._asked: tuple[str, frozenset[PersonNames]] | None = None
        self._answer: frozenset[UUID] = frozenset()

    def named(self, text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
        # The database gives the persons in no fixed order.
        asked = (text, frozenset(persons))
        if asked != self._asked:
            self._answer = named_persons(text, persons)
            self._asked = asked
        return self._answer


def stored_choices(workspace_id: UUID) -> Choices:
    """What the workspace keeps from every AI: every row, whatever its `rule`. Needs the
    workspace's RLS context. Raises for a row it does not know: skipping one would let letters
    go."""
    # Under another context RLS shows no row at all, which would read as "no choices".
    if current_workspace_id() != workspace_id:
        raise RuntimeError("Reading the AI choices needs the workspace's context.")
    person_ids: set[UUID] = set()
    senders: list[str] = []
    subjects: set[str] = set()
    scan_folder = False
    rows = AIExclusion.objects.filter(workspace_id=workspace_id).order_by("created_at", "id")
    for row in rows:
        if row.kind == AIExclusion.Kind.PERSON and row.person_id is not None:
            person_ids.add(row.person_id)
        elif row.kind == AIExclusion.Kind.SENDER and row.sender:
            senders.append(row.sender)
        elif row.kind == AIExclusion.Kind.SUBJECT and row.code in SUBJECTS:
            subjects.add(row.code)
        elif row.kind == AIExclusion.Kind.SOURCE and row.code == AIExclusion.WATCH_FOLDER:
            scan_folder = True
        else:
            raise ValueError("A stored AI choice is of no known kind.")
    return Choices(frozenset(person_ids), tuple(senders), frozenset(subjects), scan_folder)


def exclusion(document: Document, *, outside: bool, names: NameReader) -> Kept | None:
    """Why `document` must not go to the AI service, or None when it may. `outside`: the
    service is not on the own network (`settings_service.send_state`). `names` reads whom the
    letter names. Reads the letter's labels and addressees and the workspace's rules, choices
    and persons: needs the workspace's RLS context, as the system (a label link the letter's
    readers cannot see still counts)."""
    restricted = document.visibility == Document.Visibility.RESTRICTED
    logged: Outcome | None = None
    if outside and restricted:
        logged = Outcome.EXCLUDED_PRIVATE
    elif document.never_to_ai:
        logged = Outcome.EXCLUDED_FLAG
    elif DocumentLabel.objects.filter(document_id=document.id, label__never_to_ai=True).exists():
        logged = Outcome.EXCLUDED_LABEL
    settled = first_reading.settle(document)
    if logged is None and outside and settled.private:
        logged = Outcome.EXCLUDED_PRIVATE
    elif logged is None and settled.never_to_ai:
        logged = Outcome.EXCLUDED_LABEL
    reason = ""
    if logged is None:
        reason = _choice(document, names)
        if not reason:
            return None
        logged = Outcome.EXCLUDED_CHOICE
    if restricted or settled.private:
        logged = Outcome.EXCLUDED_PRIVATE
    return Kept(logged, reason)


def _choice(document: Document, names: NameReader) -> str:
    """The choice of the workspace that holds for the letter, or ""."""
    choices = stored_choices(document.workspace_id)
    if choices == Choices():
        return ""
    facts = LetterFacts(
        text=document.ocr_text,
        from_scan_folder=document.source == Document.Source.WATCH_FOLDER,
        addressee_ids=frozenset(
            DocumentAddressee.objects.filter(document=document).values_list("person_id", flat=True)
        ),
        sender=document.sender if document.confirmed_at is not None else "",
    )
    return kept_by(facts, choices, lambda: names.named(document.ocr_text, every_person()))
