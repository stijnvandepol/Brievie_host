"""What reading a letter without AI would settle on it, known before the AI call (AI privacy,
PR B2).

A letter that is private, marked "niet naar AI" or carries a label marked "nooit naar AI"
stays away from the AI (`apps.pipeline.exclusions`). On a new letter the rules run only
after the reading, so a rule that puts such a label on it, or makes it private, came too
late for its first reading. This module asks the rules beforehand, on what is settled
without the AI:

- the letter's text (every word, as a rule's text condition reads it), its letterhead (a
  sender condition holds when its words stand there: plain reading finds a known sender
  in the letterhead too), its source, its labels and addressees; the sender and the type
  only once a person confirmed them (a retry of a reopened letter);
- every active rule, in order, chained: a label a rule would put on or propose counts for
  the next rule, as when the rules run (`apps.rules.engine.evaluate`), and also a rule that
  holds on settled facts alone (`holds_on_settled`, the autopilot's own test);
- a proposal counts as much as an automatic action (fail closed: the autopilot may apply
  it, and a never-to-AI label says the subject is sensitive); a label someone dismissed on
  the letter never counts, as the rules never plan it again;
- "Zorg" arriving makes a letter private where the workspace has `care_is_private`.

A rule that needs the AI's own reading (its document type, a sender only the AI names) is
not known beforehand: it stops later readings, not the first.

`judge` is pure; `settle` reads the facts, as the system, under the caller's row lock.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from apps.documents.models import Document, DocumentAddressee, DocumentLabel, DocumentSuggestion
from apps.documents.organise import ZORG
from apps.labels.models import Label
from apps.people.matching import PRESELECT_FROM, match_addressees
from apps.pipeline.persons import active_persons
from apps.rules.engine import MAKE_PRIVATE, DocumentFacts, RuleSpec, evaluate, holds_on_settled
from apps.rules.facts import active_specs
from apps.rules.models import Rule
from apps.workspaces.models import Workspace

_ADD_LABEL = "add_label"


@dataclass(frozen=True)
class Settled:
    """What the rules would do to a letter before any AI read it."""

    # A rule would make it private, or put "Zorg" on it where care is private.
    private: bool = False
    # A rule would put on (or propose) a label marked "nooit naar AI".
    never_to_ai: bool = False


def judge(
    facts: DocumentFacts,
    specs: Sequence[RuleSpec],
    *,
    never_to_ai: Collection[UUID],
    makes_private: Collection[UUID],
) -> Settled:
    """What `specs` would settle on a letter with `facts` (settled facts only: no hoped
    ids). `never_to_ai`: the labels marked "nooit naar AI"; `makes_private`: the labels
    whose arrival makes a letter private. Pure."""
    labels = set(facts.label_ids)
    added: set[UUID] = set()
    private = False
    # Each round adds at least one label or stops: at most one round per rule, and one more.
    for _round in range(len(specs) + 1):
        current = replace(facts, label_ids=frozenset(labels))
        found: set[UUID] = set()
        for planned in evaluate(current, specs).planned:
            if planned.action == MAKE_PRIVATE:
                private = True
            elif planned.action == _ADD_LABEL and planned.target_id is not None:
                found.add(planned.target_id)
        for spec in specs:
            if not holds_on_settled(spec, current):
                continue
            for action in spec.actions:
                if action.type == MAKE_PRIVATE and spec.mode == Rule.Mode.AUTO:
                    private = True
                elif action.type == _ADD_LABEL and action.target_id is not None:
                    found.add(action.target_id)
        found -= facts.dismissed_label_ids
        new = found - labels
        if not new:
            break
        labels |= new
        added |= new
    return Settled(
        private=private or bool(added & set(makes_private)),
        never_to_ai=bool(added & set(never_to_ai)),
    )


def settle(document: Document) -> Settled:
    """`judge` on the letter as it is now. Reads its labels, addressees and dismissed
    proposals and the workspace's rules and labels: needs the workspace's RLS context, as
    the system (a label link the letter's readers cannot see still counts)."""
    specs = active_specs(document.workspace_id)
    if not specs:
        return Settled()
    labels = Label.objects.filter(workspace_id=document.workspace_id)
    never_to_ai = set(labels.filter(never_to_ai=True).values_list("id", flat=True))
    makes_private: set[UUID] = set()
    if Workspace.objects.filter(id=document.workspace_id, care_is_private=True).exists():
        makes_private = set(labels.filter(system_key=ZORG).values_list("id", flat=True))
    if not never_to_ai and not makes_private and not _makes_private(specs):
        return Settled()
    confirmed = document.confirmed_at is not None
    facts = DocumentFacts(
        text=document.ocr_text,
        sender=document.sender if confirmed else "",
        document_type=document.document_type if confirmed else "",
        source=document.source,
        label_ids=frozenset(
            DocumentLabel.objects.filter(document=document).values_list("label_id", flat=True)
        ),
        # The persons name matching will find without AI count as addressees already: the
        # autopilot may apply them, and as proposals the rules hope for them (fail closed).
        addressee_ids=frozenset(
            DocumentAddressee.objects.filter(document=document).values_list("person_id", flat=True)
        )
        | _named(document.ocr_text),
        dismissed_label_ids=frozenset(
            DocumentSuggestion.objects.filter(
                document=document,
                state=DocumentSuggestion.State.DISMISSED,
                label__isnull=False,
            ).values_list("label_id", flat=True)
        ),
        restricted=document.visibility == Document.Visibility.RESTRICTED,
    )
    return judge(facts, specs, never_to_ai=never_to_ai, makes_private=makes_private)


def _named(text: str) -> frozenset[UUID]:
    """The persons the letter names strongly enough for name matching to preselect them."""
    return frozenset(
        match.person_id
        for match in match_addressees(text, active_persons())
        if match.confidence >= PRESELECT_FROM
    )


def _makes_private(specs: Sequence[RuleSpec]) -> bool:
    return any(action.type == MAKE_PRIVATE for spec in specs for action in spec.actions)
