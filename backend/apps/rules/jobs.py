"""Background job: apply one rule to a workspace's existing documents (design 9.4)."""

import logging
from datetime import datetime
from uuid import UUID

from django.utils import timezone
from procrastinate.contrib.django import app

from apps.common.queueing import defer_once
from apps.documents.models import LIVE, Document
from apps.integrations import deliveries
from apps.pipeline.jobs import QUEUE
from apps.rules.definition import to_spec
from apps.rules.engine import SEND_TO, RuleSpec, evaluate
from apps.rules.executor import execute
from apps.rules.facts import facts_for, plannable
from apps.rules.models import Rule, RuleRun
from apps.workspaces.context import workspace_context
from apps.workspaces.models import Membership

logger = logging.getLogger(__name__)

BATCH_SIZE = 50
# A batch queues its deliveries in its one transaction, each under an advisory lock that
# lasts until the transaction ends (`deliveries.queue_delivery`): a rule that sends to
# several integrations walks fewer letters per batch, so a batch holds at most this many.
SEND_LOCKS_PER_BATCH = 50

# The queue has one worker. Procrastinate 3 fetches the waiting job with the highest
# priority first (`ORDER BY priority DESC, id ASC` in `procrastinate_fetch_job`), and
# `process_document` has the default 0. Below it, a letter that arrives while a rule
# walks the existing documents is processed before the walk's next batch.
RULE_RUN_PRIORITY = -1


@app.task(name="apply_rule_to_existing", queue=QUEUE, priority=RULE_RUN_PRIORITY)
def apply_rule_to_existing(
    *, workspace_id: str, rule_id: str, after: str = "", user_id: str = ""
) -> None:
    if not user_id:
        # Queued before runs named their starter (P5): fail closed, the admin starts it again.
        logger.info("Rule run skipped: started before the update")
        return
    apply_rule_batch(
        UUID(workspace_id),
        UUID(rule_id),
        user_id=UUID(user_id),
        after=UUID(after) if after else None,
    )


def defer_rule_run(
    workspace_id: UUID,
    rule_id: UUID,
    *,
    user_id: UUID,
    after: UUID | None = None,
    at: datetime | None = None,
) -> bool:
    """Queue a run of the rule from the document after `after` (from the start when None),
    inside the caller's transaction, as the member `user_id` who started it (R7). False
    when a run of this rule is waiting already.

    One waiting run per rule (the queueing lock covers waiting jobs only): a second click
    while the first waits is the same ask, and a running job can queue its next batch.
    `at` starts it later (the throttle).
    """
    arguments = {
        "workspace_id": str(workspace_id),
        "rule_id": str(rule_id),
        "user_id": str(user_id),
    }
    if after is not None:
        arguments["after"] = str(after)
    lock = f"rule-{rule_id}"
    return defer_once(
        lock,
        lambda: apply_rule_to_existing.configure(queueing_lock=lock, schedule_at=at).defer(
            **arguments
        ),
    )


def sending_targets(spec: RuleSpec) -> frozenset[UUID]:
    """The integrations the rule's `send_to` actions name."""
    return frozenset(
        action.target_id
        for action in spec.actions
        if action.type == SEND_TO and action.target_id is not None
    )


def batch_size(spec: RuleSpec) -> int:
    """Letters per batch: `BATCH_SIZE`, fewer for a rule that sends to several integrations
    (at most `SEND_LOCKS_PER_BATCH` deliveries queued in one transaction)."""
    sends = len(sending_targets(spec))
    if not sends:
        return BATCH_SIZE
    return max(1, min(BATCH_SIZE, SEND_LOCKS_PER_BATCH // sends))


def throttled(workspace_id: UUID, spec: RuleSpec) -> bool:
    """Whether a manual run of `spec` waits: an integration it sends to has
    `deliveries.THROTTLE_AT` waiting deliveries (spec S 5.5). Every job that walks letters
    for a manual run asks this before its batch (`tests/test_rules_throttle_callers.py`)."""
    return deliveries.any_should_wait(workspace_id, sending_targets(spec))


def apply_rule_batch(
    workspace_id: UUID, rule_id: UUID, *, user_id: UUID, after: UUID | None
) -> None:
    """One batch of the documents that are not `processing`, in id order after `after`, in
    one transaction; a full batch queues the next one as a new job, so a waiting letter
    goes first.

    The batch runs as the member who started the run (R7): it reaches only the letters
    that member may see. A member who left meanwhile stops the walk. The rule is read
    again for every batch: once it is deleted or switched off, the walk stops. A document
    someone else is editing right now is waited for, never skipped.
    """
    if not Membership.objects.filter(workspace_id=workspace_id, user_id=user_id).exists():
        logger.info("Rule run skipped: the member left")
        return
    with workspace_context(workspace_id, actor=user_id):
        spec = _active_spec(workspace_id, rule_id)
        if spec is None:
            return
        if throttled(workspace_id, spec):
            # A throttle, not a cap: this batch tries again later, from the same letter,
            # so "send the whole archive" drains at the receiver's pace.
            defer_rule_run(
                workspace_id,
                rule_id,
                user_id=user_id,
                after=after,
                at=timezone.now() + deliveries.THROTTLE_WAIT,
            )
            logger.info("Rule run waits: an integration it sends to has a full queue")
            return
        size = batch_size(spec)
        # Letters only: no rule runs on an own document (archive spec S 6.2).
        documents = Document.objects.filter(
            LIVE, workspace_id=workspace_id, kind=Document.Kind.LETTER
        ).exclude(status=Document.Status.PROCESSING)
        if after is not None:
            documents = documents.filter(id__gt=after)
        ids = list(documents.order_by("id").values_list("id", flat=True)[:size])
        if not ids:
            return
        locked = (
            Document.objects.filter(LIVE, id__in=ids, kind=Document.Kind.LETTER)
            .exclude(status=Document.Status.PROCESSING)
            .select_for_update(no_key=True)
            .order_by("id")
        )
        for document in locked:
            execute(
                document,
                evaluate(facts_for(document), [spec]),
                trigger=RuleRun.Trigger.MANUAL,
                started_by=user_id,
            )
        if len(ids) == size:
            # Refused when the rule was run again meanwhile: that run starts from the
            # beginning and covers the rest.
            defer_rule_run(workspace_id, rule_id, user_id=user_id, after=ids[-1])


@app.task(name="apply_rule_to_documents", queue=QUEUE, priority=RULE_RUN_PRIORITY)
def apply_rule_to_documents(
    *, workspace_id: str, rule_id: str, user_id: str, document_ids: list[str]
) -> None:
    apply_rule_to_chosen_batch(
        UUID(workspace_id),
        UUID(rule_id),
        user_id=UUID(user_id),
        document_ids=[UUID(value) for value in document_ids],
    )


def defer_rule_on_documents(
    workspace_id: UUID,
    rule_id: UUID,
    *,
    user_id: UUID,
    document_ids: list[UUID],
    at: datetime | None = None,
) -> None:
    """Queue applying the rule to the chosen letters, inside the caller's transaction, as
    the member `user_id` who chose them. No queueing lock: two choices are two asks. `at`
    starts it later (the throttle)."""
    apply_rule_to_documents.configure(schedule_at=at).defer(
        workspace_id=str(workspace_id),
        rule_id=str(rule_id),
        user_id=str(user_id),
        document_ids=[str(value) for value in document_ids],
    )


def apply_rule_to_chosen_batch(
    workspace_id: UUID, rule_id: UUID, *, user_id: UUID, document_ids: list[UUID]
) -> None:
    """The first `batch_size` of the chosen letters in one transaction; the rest is queued
    as a new job, so a waiting letter goes first. A rule that sends to an integration with a
    full queue waits and tries the same letters again later (the throttle, spec S 5.5).

    As the walk over all letters: the batch runs as the member who chose (R7), so an id
    they may not see is simply not found; the rule is read again, and once it is deleted or
    switched off the rest stops; own documents, trashed letters and letters being
    processed are skipped.
    """
    if not document_ids:
        return
    if not Membership.objects.filter(workspace_id=workspace_id, user_id=user_id).exists():
        logger.info("Rule run skipped: the member left")
        return
    with workspace_context(workspace_id, actor=user_id):
        spec = _active_spec(workspace_id, rule_id)
        if spec is None:
            return
        if throttled(workspace_id, spec):
            defer_rule_on_documents(
                workspace_id,
                rule_id,
                user_id=user_id,
                document_ids=document_ids,
                at=timezone.now() + deliveries.THROTTLE_WAIT,
            )
            logger.info("Rule run waits: an integration it sends to has a full queue")
            return
        size = batch_size(spec)
        batch, rest = document_ids[:size], document_ids[size:]
        locked = (
            Document.objects.filter(
                LIVE, workspace_id=workspace_id, id__in=batch, kind=Document.Kind.LETTER
            )
            .exclude(status=Document.Status.PROCESSING)
            .select_for_update(no_key=True)
            .order_by("id")
        )
        for document in locked:
            execute(
                document,
                evaluate(facts_for(document), [spec]),
                trigger=RuleRun.Trigger.MANUAL,
                started_by=user_id,
            )
        if rest:
            defer_rule_on_documents(workspace_id, rule_id, user_id=user_id, document_ids=rest)


def _active_spec(workspace_id: UUID, rule_id: UUID) -> RuleSpec | None:
    rule = Rule.objects.filter(workspace_id=workspace_id, id=rule_id, active=True).first()
    spec = to_spec(rule) if rule is not None else None
    return plannable(workspace_id, [spec])[0] if spec is not None else None
