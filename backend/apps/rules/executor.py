"""Carry out what the engine planned for one document (design 9.4).

The caller holds the workspace's RLS context and the document's row lock
(`select_for_update`) for the whole transaction, as `suggestions.propose` needs.
"""

from decimal import Decimal
from uuid import UUID

from django.db import transaction

from apps.audit.services import AuditActor
from apps.documents import organise, suggestions, visibility
from apps.documents.models import (
    Document,
    DocumentAddressee,
    DocumentEvent,
    DocumentLabel,
    DocumentSuggestion,
)
from apps.documents.organise import ADDRESSEES_MAX, LABELS_MAX
from apps.integrations import deliveries
from apps.integrations.models import Integration, OutboundDelivery
from apps.labels.models import Label
from apps.people.models import Person
from apps.rules.engine import MAKE_PRIVATE, SEND_TO, Evaluation, PlannedAction
from apps.rules.models import Rule, RuleRun

_ADD_LABEL = DocumentSuggestion.Action.ADD_LABEL
_ADD_ADDRESSEE = DocumentSuggestion.Action.ADD_ADDRESSEE

# A rule's proposal is certain: its conditions held.
RULE_CONFIDENCE = Decimal("1")


def execute(
    document: Document,
    evaluation: Evaluation,
    *,
    trigger: str,
    started_by: UUID | None = None,
) -> None:
    """Apply the `auto` actions and record the `propose` ones; one `RuleRun` per rule
    that changed or proposed something.

    A planned `send_to` becomes a delivery only on the `confirmed` trigger (as the
    integration's owner; never for a letter the autopilot confirmed) and in a manual run
    (as `started_by`, the member who ran it), never on `processed` and never for a private
    letter (export-integration spec S 8.1, S 5.6).

    A target that no longer exists or is archived is skipped, and so is a change the
    user dismissed on this document. When one target is both proposed and applied in
    the same evaluation, it is only applied. A change that would take the document
    over its limit of labels or addressees (applied, or once accepted) is skipped too.
    """
    planned = evaluation.planned
    if not planned:
        return
    with transaction.atomic(), visibility.addressee_scope(document):
        # Locked: a rule deleted meanwhile is skipped here, and cannot be deleted before
        # its run and events are written (that would break the commit). `no_key` blocks a
        # delete but not another run's foreign-key checks; id order avoids a deadlock
        # between two runs.
        rules = {
            rule.id: rule
            for rule in Rule.objects.select_for_update(no_key=True)
            .filter(workspace_id=document.workspace_id, id__in={p.rule_id for p in planned})
            .order_by("id")
        }
        # Filtered by workspace as well as by RLS: a stored id may name another workspace's row.
        workspace_id = document.workspace_id
        labels = Label.objects.filter(workspace_id=workspace_id).in_bulk(
            [p.target_id for p in planned if p.action == _ADD_LABEL and p.target_id]
        )
        persons = Person.objects.filter(workspace_id=workspace_id).in_bulk(
            [p.target_id for p in planned if p.action == _ADD_ADDRESSEE and p.target_id]
        )
        applied = {(p.action, p.target_id) for p in planned if p.mode == Rule.Mode.AUTO}
        room: dict[str, int] = {
            _ADD_LABEL: LABELS_MAX - DocumentLabel.objects.filter(document=document).count(),
            _ADD_ADDRESSEE: ADDRESSEES_MAX
            - DocumentAddressee.objects.filter(document=document).count(),
        }
        outcomes: dict[UUID, str] = {}
        # Last, after this run's own changes (a rule may make the letter private first).
        sends: list[tuple[PlannedAction, Rule]] = []
        for action in planned:
            rule = rules.get(action.rule_id)
            if rule is None:
                continue
            if action.action == SEND_TO:
                sends.append((action, rule))
                continue
            if action.action == MAKE_PRIVATE:
                # Ruling d: nobody to read it, nothing changes, so no run is recorded.
                if _make_private(document, rule):
                    outcomes[rule.id] = RuleRun.Outcome.APPLIED
                continue
            target = _target(action, labels, persons)
            if target is None or action.target_id is None or room[action.action] <= 0:
                continue
            if suggestions.is_dismissed(document, action.action, action.target_id):
                continue
            # On a private letter an addressee is only proposed: an automatic action never
            # widens its readers (PB T10). The letter may have become private in this run.
            auto = action.mode == Rule.Mode.AUTO and not (
                action.action == _ADD_ADDRESSEE
                and document.visibility == Document.Visibility.RESTRICTED
            )
            if auto:
                if _apply(document, action, target, rule):
                    room[action.action] -= 1
                    outcomes[rule.id] = RuleRun.Outcome.APPLIED
            elif (
                (action.action, action.target_id) not in applied or action.mode == Rule.Mode.AUTO
            ) and _propose(document, action, target, rule):
                outcomes.setdefault(rule.id, RuleRun.Outcome.PROPOSED)
        _run_sends(document, sends, outcomes, trigger=trigger, started_by=started_by)
        # A letter processed again had its open proposals cleared and made anew; the
        # rule proposed it before, so it counts once.
        proposed_before = set(
            RuleRun.objects.filter(
                document=document,
                rule_id__in=[r for r, o in outcomes.items() if o == RuleRun.Outcome.PROPOSED],
                outcome=RuleRun.Outcome.PROPOSED,
            ).values_list("rule_id", flat=True)
        )
        for rule_id, outcome in outcomes.items():
            if outcome == RuleRun.Outcome.PROPOSED and rule_id in proposed_before:
                continue
            RuleRun.objects.create(
                workspace_id=document.workspace_id,
                rule=rules[rule_id],
                document=document,
                trigger=trigger,
                outcome=outcome,
            )


def _run_sends(
    document: Document,
    sends: list[tuple[PlannedAction, Rule]],
    outcomes: dict[UUID, str],
    *,
    trigger: str,
    started_by: UUID | None,
) -> None:
    """Queue the deliveries of the planned `send_to` actions, after the run's own changes."""
    for action, rule in sends:
        if _send(document, action, rule, trigger=trigger, started_by=started_by):
            outcomes[rule.id] = RuleRun.Outcome.APPLIED


def _send(
    document: Document,
    action: PlannedAction,
    rule: Rule,
    *,
    trigger: str,
    started_by: UUID | None,
) -> bool:
    """Queue the delivery of a planned `send_to`; whether one was queued."""
    if trigger == RuleRun.Trigger.CONFIRMED:
        # A confirm by the autopilot sends nothing: no person looked at the letter.
        if document.confirmed_by_ai:
            return False
        origin, starter = OutboundDelivery.Origin.RULE, None
    elif trigger == RuleRun.Trigger.MANUAL and started_by is not None:
        # A manual run sends only a confirmed letter (review of PR #129, N12): one nobody
        # checked yet goes by the confirm trigger once a person confirms it.
        if document.status != Document.Status.DONE:
            return False
        origin, starter = OutboundDelivery.Origin.RULE_RUN, started_by
    else:
        return False
    if (
        action.target_id is None
        or document.kind != Document.Kind.LETTER
        or document.visibility == Document.Visibility.RESTRICTED
    ):
        return False
    kind = (
        Integration.objects.filter(
            workspace_id=document.workspace_id,
            id=action.target_id,
            state=Integration.State.ACTIVE,
        )
        .values_list("kind", flat=True)
        .first()
    )
    if kind is None:
        return False
    queued = deliveries.queue_delivery(
        workspace_id=document.workspace_id,
        document_id=document.id,
        kind=kind,
        integration_id=action.target_id,
        origin=origin,
        started_by=starter,
        rule_id=rule.id,
        rule_name=rule.name,
    )
    return queued is not None and queued.state == OutboundDelivery.State.WAITING


def _make_private(document: Document, rule: Rule) -> bool:
    """The rule action "privé maken", as the system (a request's user still gets a share:
    `make_private` takes the current actor). False when nothing changed."""
    result = visibility.make_private(
        document, actor=AuditActor.system(), origin=DocumentEvent.Origin.RULE, rule=rule
    )
    return result == "made_private"


def _target(
    action: PlannedAction, labels: dict[UUID, Label], persons: dict[UUID, Person]
) -> Label | Person | None:
    if action.target_id is None:
        return None
    if action.action == _ADD_LABEL:
        return labels.get(action.target_id)
    person = persons.get(action.target_id)
    if person is None or person.archived_at is not None:
        return None
    return person


def _apply(document: Document, action: PlannedAction, target: Label | Person, rule: Rule) -> bool:
    origin = DocumentEvent.Origin.RULE
    if isinstance(target, Label):
        added = organise.add_label(document, target, actor=None, origin=origin, rule=rule)
    else:
        added = organise.add_addressee(document, target, actor=None, origin=origin, rule=rule)
    if added and action.target_id is not None:
        suggestions.mark_accepted(document, action.action, action.target_id)
    return added


def _propose(document: Document, action: PlannedAction, target: Label | Person, rule: Rule) -> bool:
    """Whether the proposal is new: a new open row, or an open row this rule took over.

    Re-proposing what the rule already proposed is no new proposal, so it adds no run.
    """
    if action.target_id is None:
        return False
    before = suggestions.open_row(document, action.action, action.target_id)
    row = suggestions.propose(
        document,
        action=action.action,
        label=target if isinstance(target, Label) else None,
        person=target if isinstance(target, Person) else None,
        origin=DocumentSuggestion.Origin.RULE,
        quote=action.quote,
        confidence=RULE_CONFIDENCE,
        rule_name=action.rule_name,
        rule=rule,
    )
    if row is None:
        return False
    return before is None or (before.origin, before.rule_id) != (row.origin, row.rule_id)
