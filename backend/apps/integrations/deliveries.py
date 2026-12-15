"""The outbox (export-integration spec S 5.5, S 5.6): queue a delivery with whatever caused it,
and send it from the `deliver` job.

A delivery is a row and a job, written in the caller's transaction, so nothing is sent for a
change that rolled back. The job has three steps:

1. `prepare`: a short transaction that locks the row as the system and checks what S 5.6
   asks: the consent in force, the letter still live and sendable, and the one the call
   runs as (the member who asked, or for a rule the integration's owner, still an
   administrator) still reading it, through `visibility.visible_documents`. What fails
   becomes `skipped` there and then. What passes is counted as an attempt and marked as
   started (`started_at`) before the transaction ends, so a process killed during the call
   has still used an attempt: the next job finds the mark and treats it as `interrupted`.
2. The call, by the kind's sender (slices 4-6 register them in `SENDERS`), with **no
   transaction open** (`run_delivery` asserts it): an external call never holds a row lock
   or a connection's snapshot.
3. `finish`: a short transaction that writes the outcome, and queues the next attempt for a
   failure that can heal (1, 5, 15, 60 and 240 minutes, then 12 hours).

Runs as the system to lock and write the row: a member who lost sight of the letter would not
see the delivery (it follows its letter), so it could not be marked `skipped` as them. Logs
carry ids and codes only, never an address, a secret or a body.
"""

import hashlib
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Final
from uuid import UUID

from django.db import IntegrityError, connection, transaction
from django.db.models import Count
from django.utils import timezone

from apps.accounts.models import User
from apps.common import outbound
from apps.documents import organise, visibility
from apps.documents.models import Document, DocumentEvent
from apps.documents.visibility import visible_documents
from apps.integrations import settings_service
from apps.integrations.models import Integration, OutboundDelivery
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace

logger = logging.getLogger(__name__)

# Spec S 5.5: one try, then a retry after each of these, for a failure that can heal.
RETRY_DELAYS: Final = (
    timedelta(minutes=1),
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(minutes=60),
    timedelta(minutes=240),
    timedelta(hours=12),
)
# Codes of this module (besides the call's own, `apps.common.outbound`).
NO_LONGER_ALLOWED: Final = "no_longer_allowed"
INTEGRATION_PAUSED: Final = "integration_paused"
QUEUE_FULL: Final = "queue_full"
OWNER_NOT_ADMIN: Final = "owner_not_admin"
UNSUPPORTED: Final = "unsupported"
INTERNAL_ERROR: Final = "internal_error"
# The process stopped (a stop, a kill, out of memory) after the attempt was marked started
# and before its outcome was written: the receiver may or may not have it.
INTERRUPTED: Final = "interrupted"
# A secret is stored but does not open for this integration and address: nothing goes
# without it (the integration is marked broken).
SECRET_MISSING: Final = "secret_missing"  # noqa: S105 - a failure code
# The stored key was sealed again while an attempt ran (same token or another): not a
# refusal. The attempt is retried and `prepare` then opens the key as it is now.
KEY_CHANGED: Final = "key_changed"

HEALABLE: Final = frozenset(
    {
        outbound.UNREACHABLE,
        outbound.TIMEOUT,
        outbound.SERVER_ERROR,
        outbound.RATE_LIMITED,
        outbound.ADDRESSES_UNKNOWN,
        INTERRUPTED,
        KEY_CHANGED,
    }
)
# A manual run waits (its next batch later) at this many waiting deliveries for one
# integration; an automatic delivery is refused at the second number (spec S 5.5).
THROTTLE_AT: Final = 200
# How long a manual run waits before it tries its batch again.
THROTTLE_WAIT: Final = timedelta(minutes=5)
QUEUE_FULL_AT: Final = 1000
# Finished deliveries are removed after this long (the sweep).
KEEP_FINISHED: Final = timedelta(days=30)
# A waiting delivery due this long ago with no job left to run it lost its job (a job that
# failed outside the call, e.g. `finish` during a database restart): it gets a new one.
LOST_AFTER: Final = timedelta(minutes=30)
# At most this many lost deliveries get a new job per round.
REQUEUE_BATCH: Final = 200

_FINISHED: Final = (
    OutboundDelivery.State.SENT,
    OutboundDelivery.State.FAILED,
    OutboundDelivery.State.GAVE_UP,
    OutboundDelivery.State.SKIPPED,
)


@dataclass(frozen=True)
class Prepared:
    """What a sender needs, read in `prepare`'s transaction: ids, where to, and the secret
    (opened for this call only; never in a repr, a log or a row)."""

    delivery_id: UUID
    workspace_id: UUID
    document_id: UUID
    kind: str
    integration_id: UUID | None
    origin: str
    address: str
    plain_http: bool
    ca_pem: str
    # The member the call runs as: who asked, or the integration's owner for a rule.
    runs_as: UUID
    attempts: int
    secret: str = field(default="", repr=False)
    # The sealed key as stored when `secret` was opened (ciphertext, not the token): `recheck`
    # compares it instead of opening the key again, so the token is opened once per run.
    sealed_secret: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class Outcome:
    """A sender's answer: `code` "" when it went; Paperless's task id in `remote_id`.

    `skipped`: the sender's own last check (`recheck`, right before the call) found the
    letter may no longer go; nothing was sent and `code` says why. Written as `skipped`, not
    as a failure of the integration."""

    code: str = ""
    remote_id: str = ""
    skipped: bool = False


type Sender = Callable[[Prepared], Outcome]

# The kinds' senders (webhook: slice 4, Paperless: slice 5, mail: slice 6). A sender builds
# its payload from the letter as it is now, in its own short transaction, and calls out only
# through `apps.common.outbound`.
SENDERS: dict[str, Sender] = {}
# What a kind does once a delivery is `sent`, inside `finish`'s transaction (Paperless:
# queue the poll of its consumption task, so the job commits or rolls back with the row).
AFTER_SENT: dict[str, Callable[[OutboundDelivery], None]] = {}


def next_delay(attempts: int, code: str) -> timedelta | None:
    """How long until the next attempt after `attempts` attempts, the last failing with
    `code`; None to give up (a code that cannot heal, or every retry used)."""
    if code not in HEALABLE or attempts < 1 or attempts > len(RETRY_DELAYS):
        return None
    return RETRY_DELAYS[attempts - 1]


def waiting_count(workspace_id: UUID, integration_id: UUID) -> int:
    """Waiting deliveries of one integration (every letter: as the system)."""
    with workspace_context(workspace_id, actor=SYSTEM):
        return OutboundDelivery.objects.filter(
            integration_id=integration_id, state=OutboundDelivery.State.WAITING
        ).count()


def should_wait(workspace_id: UUID, integration_id: UUID) -> bool:
    """A manual rule run defers its next batch while this is true (spec S 5.5)."""
    return waiting_count(workspace_id, integration_id) >= THROTTLE_AT


def any_should_wait(workspace_id: UUID, integration_ids: Iterable[UUID]) -> bool:
    """Whether one of these integrations has `THROTTLE_AT` waiting deliveries (one query)."""
    wanted = set(integration_ids)
    if not wanted:
        return False
    with workspace_context(workspace_id, actor=SYSTEM):
        return (
            OutboundDelivery.objects.filter(
                integration_id__in=wanted, state=OutboundDelivery.State.WAITING
            )
            .values("integration_id")
            .annotate(waiting=Count("id"))
            .filter(waiting__gte=THROTTLE_AT)
            .exists()
        )


def queue_delivery(
    *,
    workspace_id: UUID,
    document_id: UUID,
    kind: str,
    integration_id: UUID,
    origin: str,
    started_by: UUID | None,
    rule_id: UUID | None = None,
    rule_name: str = "",
    private_confirmed: bool = False,
    again: bool = False,
) -> OutboundDelivery | None:
    """Queue one letter for one way out, in the caller's transaction and RLS context (the
    row and its job commit or roll back with whatever caused them).

    `origin` says whom the call runs as (S 5.6): `member` and `rule_run` as `started_by`,
    `rule` (on confirm) as the integration's owner. None when the letter already went or
    waits for the same way out (a rule run twice sends nothing twice) unless `again`
    ("Opnieuw sturen"). A rule's delivery on confirm that meets `QUEUE_FULL_AT` waiting
    ones is kept as `gave_up` with `queue_full`, so the Koppelingen page can say so; it is
    never sent."""
    if origin not in OutboundDelivery.Origin.values:
        raise ValueError("Unknown delivery origin.")
    if origin != OutboundDelivery.Origin.RULE and started_by is None:
        raise ValueError("A member's delivery names the member.")
    if integration_id is None:
        # The column is nullable only for what an integration's removal leaves behind (and
        # the mail of slice 6, which brings its recipient into the key): the unique index
        # treats null as distinct, so a delivery without an integration is never queued.
        raise ValueError("A delivery is queued for an integration.")
    now = timezone.now()
    with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
        # Two queuings of the same letter for the same way out (a rule run and the confirm
        # trigger, two members, a double click) run one after the other: the second sees the
        # first's row once it commits. The partial unique index on waiting rows is the wall
        # behind it.
        _serialise(integration_id, document_id, kind)
        if not again:
            already = OutboundDelivery.objects.filter(
                integration_id=integration_id,
                document_id=document_id,
                kind=kind,
                state__in=(OutboundDelivery.State.WAITING, OutboundDelivery.State.SENT),
            )
            if already.exists():
                return None
        consent_id = (
            Integration.objects.filter(id=integration_id)
            .values_list("consent_id", flat=True)
            .first()
        )
        full = (
            origin == OutboundDelivery.Origin.RULE
            and OutboundDelivery.objects.filter(
                integration_id=integration_id, state=OutboundDelivery.State.WAITING
            ).count()
            >= QUEUE_FULL_AT
        )
        try:
            with transaction.atomic():
                delivery = _create(
                    workspace_id=workspace_id,
                    integration_id=integration_id,
                    document_id=document_id,
                    kind=kind,
                    origin=origin,
                    started_by=started_by,
                    rule_id=rule_id,
                    rule_name=rule_name,
                    consent_id=consent_id,
                    private_confirmed=private_confirmed,
                    full=full,
                    now=now,
                )
        except IntegrityError:
            # Only the one-waiting index means "already queued"; any other failure (the letter
            # purged meanwhile, a foreign key) is raised as it is.
            waiting = OutboundDelivery.objects.filter(
                integration_id=integration_id,
                document_id=document_id,
                kind=kind,
                state=OutboundDelivery.State.WAITING,
            )
            if not waiting.exists():
                raise
            return None  # one waits already for this way out ("Opnieuw sturen" included)
        if full:
            _note_failure(integration_id, QUEUE_FULL, now)
        else:
            _defer(workspace_id, delivery.id, None)
    return delivery


def _serialise(integration_id: UUID, document_id: UUID, kind: str) -> None:
    """Until the caller's transaction ends, one queuing per letter, way out and kind."""
    key = hashlib.sha256(f"delivery|{integration_id}|{document_id}|{kind}".encode()).digest()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(key[:8], "big", signed=True)]
        )


def _create(
    *,
    workspace_id: UUID,
    integration_id: UUID,
    document_id: UUID,
    kind: str,
    origin: str,
    started_by: UUID | None,
    rule_id: UUID | None,
    rule_name: str,
    consent_id: UUID | None,
    private_confirmed: bool,
    full: bool,
    now: datetime,
) -> OutboundDelivery:
    return OutboundDelivery.objects.create(
        workspace_id=workspace_id,
        integration_id=integration_id,
        document_id=document_id,
        kind=kind,
        origin=origin,
        started_by_id=started_by,
        rule_id=rule_id,
        rule_name=rule_name,
        consent_id=consent_id,
        private_confirmed=private_confirmed,
        state=OutboundDelivery.State.GAVE_UP if full else OutboundDelivery.State.WAITING,
        failure_code=QUEUE_FULL if full else "",
        finished_at=now if full else None,
        next_attempt_at=None if full else now,
    )


def _defer(workspace_id: UUID, delivery_id: UUID, at: datetime | None) -> None:
    # Late: the job module imports this one.
    from apps.integrations.jobs import deliver

    # One job of a delivery at a time: a stalled one given back cannot overlap its retry.
    deferrer = deliver.configure(lock=f"delivery:{delivery_id}", schedule_at=at)
    deferrer.defer(workspace_id=str(workspace_id), delivery_id=str(delivery_id))


def _skip(delivery: OutboundDelivery, code: str, now: datetime) -> None:
    delivery.state = OutboundDelivery.State.SKIPPED
    delivery.failure_code = code
    delivery.finished_at = now
    delivery.next_attempt_at = None
    delivery.started_at = None
    delivery.save(
        update_fields=[
            "state",
            "failure_code",
            "finished_at",
            "next_attempt_at",
            "started_at",
            "updated_at",
        ]
    )


def _membership(workspace_id: UUID, user_id: UUID | None) -> Membership | None:
    if user_id is None:
        return None
    return Membership.objects.filter(workspace_id=workspace_id, user_id=user_id).first()


def _may_send_as(membership: Membership, document_id: UUID) -> bool:
    """Whether the delivery may still run as `membership`'s user now (S 5.6; review of PR
    #131, I1 and I2): the account is switched on, the role is at least member (a member made
    viewer sends nothing more; a rule's owner is checked as admin by the caller), and they
    read the letter through the one seam, as them, other than only through an hour of
    emergency access (`visibility.require_editable`: such access is never kept) or only
    through someone's grant (spec 2026-12-09 S 4.3: what a grant opens is never passed on,
    by the button nor by a rule; security review of 0.9.0, B1). Every origin fails closed
    here, at `prepare` and at `recheck`."""
    if not membership.has_role(Membership.Role.MEMBER):
        return False
    if not User.objects.filter(id=membership.user_id, is_active=True).exists():
        return False
    with workspace_context(membership.workspace_id, actor=membership.user_id):
        document = visible_documents(membership).filter(id=document_id).first()
        return (
            document is not None
            and not visibility.only_through_emergency(document)
            and not visibility.only_through_grant(document)
        )


def _sendable(document: Document | None, *, origin: str, private_confirmed: bool) -> bool:
    """S 5.6: never a trashed, unread (`processing`) or failed letter; never a private letter
    or an own document by a rule (on confirm or run by hand); a private letter by hand only
    after the second sentence.

    A rule (on confirm or run by hand) sends only a confirmed (`done`) letter.

    A rule's delivery on confirm (origin `rule`) never sends a letter the autopilot
    confirmed (`confirmed_by_ai`): nothing leaves the server unless a person looked at the
    letter or a member ran the rule, so the autopilot notice promises nothing new (S 5.6,
    `AUTOPILOT_NOTICE_VERSION` unchanged)."""
    if document is None or document.trashed_at is not None:
        return False
    if document.status in (Document.Status.PROCESSING, Document.Status.FAILED):
        return False
    private = document.visibility == Document.Visibility.RESTRICTED
    # A rule sends a confirmed letter only (review of PR #129, N6 and N12): one reopened
    # since its confirm waits for the next, and a manual run skips a letter nobody checked
    # yet (the confirm trigger sends it once a person confirms it).
    if origin in (OutboundDelivery.Origin.RULE, OutboundDelivery.Origin.RULE_RUN) and (
        private or document.kind != Document.Kind.LETTER or document.status != Document.Status.DONE
    ):
        return False
    if origin == OutboundDelivery.Origin.RULE:
        return not document.confirmed_by_ai
    if origin == OutboundDelivery.Origin.RULE_RUN:
        return True
    return not private or private_confirmed


def prepare(
    workspace_id: UUID, delivery_id: UUID, *, senders: Mapping[str, Sender] | None = None
) -> Prepared | None:
    """Step 1: lock the row, check S 5.6, open the secret. None when there is nothing to
    send now (the row is gone, finished, not yet due, or was just marked `skipped`)."""
    senders = SENDERS if senders is None else senders
    now = timezone.now()
    with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
        delivery = (
            OutboundDelivery.objects.select_for_update()
            .filter(id=delivery_id, state=OutboundDelivery.State.WAITING)
            .first()
        )
        if delivery is None:
            return None
        if delivery.next_attempt_at is not None and delivery.next_attempt_at > now:
            return None  # an early job (a stalled one given back): the due one comes later
        if delivery.started_at is not None:
            # The last attempt was counted and started, and its outcome never written.
            _record_failure(workspace_id, delivery, INTERRUPTED, now)
            delivery.save()
            return None
        if delivery.kind not in senders:
            _give_up(delivery, UNSUPPORTED, now)
            return None
        integration = (
            Integration.objects.select_for_update().filter(id=delivery.integration_id).first()
            if delivery.integration_id is not None
            else None
        )
        if integration is None or not settings_service.consent_in_force(integration):
            _skip(delivery, NO_LONGER_ALLOWED, now)
            return None
        if delivery.consent_id != integration.consent_id:
            # Queued under another consent (the address changed meanwhile, or the consent
            # was taken back and given again): it does not follow to the new address.
            _skip(delivery, NO_LONGER_ALLOWED, now)
            return None
        if integration.state == Integration.State.PAUSED:
            _skip(delivery, INTEGRATION_PAUSED, now)
            return None
        document = Document.objects.filter(id=delivery.document_id).first()
        if not _sendable(
            document, origin=delivery.origin, private_confirmed=delivery.private_confirmed
        ):
            _skip(delivery, NO_LONGER_ALLOWED, now)
            return None
        if delivery.origin == OutboundDelivery.Origin.RULE:
            # A rule's delivery runs as the owner, the administrator who gave the consent.
            member = _membership(workspace_id, integration.owner_id)
            if member is None or member.role != Membership.Role.ADMIN:
                settings_service.pause(integration, OWNER_NOT_ADMIN)
                _skip(delivery, INTEGRATION_PAUSED, now)
                return None
        else:
            member = _membership(workspace_id, delivery.started_by_id)
            if member is None:
                _skip(delivery, NO_LONGER_ALLOWED, now)
                return None
        if not _may_send_as(member, delivery.document_id):
            _skip(delivery, NO_LONGER_ALLOWED, now)
            return None
        secret = settings_service.open_secret(integration)
        if secret is None and integration.sealed_secret is not None:
            settings_service.mark_broken(integration, SECRET_MISSING)
            _give_up(delivery, SECRET_MISSING, now)
            return None
        # Counted before the call, in this transaction: a kill during the call still uses
        # an attempt, so the retries stay bounded.
        delivery.attempts += 1
        delivery.started_at = now
        delivery.save(update_fields=["attempts", "started_at", "updated_at"])
        return Prepared(
            delivery_id=delivery.id,
            workspace_id=workspace_id,
            document_id=delivery.document_id,
            kind=delivery.kind,
            integration_id=integration.id,
            origin=delivery.origin,
            address=integration.address,
            plain_http=integration.plain_http,
            ca_pem=integration.ca_pem,
            runs_as=member.user_id,
            attempts=delivery.attempts,
            secret=secret or "",
            sealed_secret=bytes(integration.sealed_secret or b""),
        )


def recheck(prepared: Prepared) -> str:
    """The last wall before a sender's call (review of PR #129, N7): in its own short
    transaction, the same checks as `prepare`, against the letter and the integration as
    they are now. "" when the letter may still go; else the code to skip it with.

    A sender that reads the letter or calls more than once (Paperless looks names up
    first) runs this right before the call that hands the letter over, so a letter made
    private, put in the trash or hidden from the one the call runs as between `prepare`
    and that call never leaves. Only the call itself can still race it (seconds)."""
    with transaction.atomic(), workspace_context(prepared.workspace_id, actor=SYSTEM):
        delivery = OutboundDelivery.objects.filter(
            id=prepared.delivery_id, state=OutboundDelivery.State.WAITING
        ).first()
        if delivery is None or delivery.started_at is None:
            # Finished meanwhile (the integration was removed: `skip_waiting`).
            return NO_LONGER_ALLOWED
        integration = (
            Integration.objects.filter(id=delivery.integration_id).first()
            if delivery.integration_id is not None
            else None
        )
        if (
            integration is None
            or not settings_service.consent_in_force(integration)
            or integration.consent_id != delivery.consent_id
            or integration.address != prepared.address
            # M5 (review of PR #131): the transport settings and the key the call would use
            # are still the ones the administrator has now.
            or integration.plain_http != prepared.plain_http
            or integration.ca_pem != prepared.ca_pem
        ):
            return NO_LONGER_ALLOWED
        key_changed = bytes(integration.sealed_secret or b"") != prepared.sealed_secret
        if integration.state == Integration.State.PAUSED:
            return INTEGRATION_PAUSED
        document = Document.objects.filter(id=delivery.document_id).first()
        if not _sendable(
            document, origin=delivery.origin, private_confirmed=delivery.private_confirmed
        ):
            return NO_LONGER_ALLOWED
        member = _membership(prepared.workspace_id, prepared.runs_as)
        if member is None:
            return NO_LONGER_ALLOWED
        if delivery.origin == OutboundDelivery.Origin.RULE and member.role != Membership.Role.ADMIN:
            return INTEGRATION_PAUSED
        if not _may_send_as(member, delivery.document_id):
            return NO_LONGER_ALLOWED
    # Only now: a key that was sealed again counts only when nothing else stops the letter.
    return KEY_CHANGED if key_changed else ""


def _give_up(delivery: OutboundDelivery, code: str, now: datetime) -> None:
    delivery.state = OutboundDelivery.State.GAVE_UP
    delivery.failure_code = code
    delivery.finished_at = now
    delivery.next_attempt_at = None
    delivery.save(
        update_fields=["state", "failure_code", "finished_at", "next_attempt_at", "updated_at"]
    )


def finish(prepared: Prepared, outcome: Outcome) -> str:
    """Step 3: write the outcome; returns the delivery's new state ("" when the row went
    meanwhile). A failure that can heal waits for its next attempt, queued here."""
    now = timezone.now()
    with transaction.atomic(), workspace_context(prepared.workspace_id, actor=SYSTEM):
        delivery = (
            OutboundDelivery.objects.select_for_update()
            .filter(id=prepared.delivery_id, state=OutboundDelivery.State.WAITING)
            .first()
        )
        if delivery is None:
            return ""
        delivery.started_at = None
        if outcome.skipped:
            # Nothing went: the sender's last check refused (the attempt stays counted).
            _skip(delivery, outcome.code or NO_LONGER_ALLOWED, now)
            return delivery.state
        if outcome.code == "":
            delivery.state = OutboundDelivery.State.SENT
            delivery.failure_code = ""
            delivery.remote_id = outcome.remote_id[:100]
            delivery.finished_at = now
            delivery.next_attempt_at = None
            if prepared.integration_id is not None:
                integration = (
                    Integration.objects.select_for_update()
                    .filter(id=prepared.integration_id)
                    .first()
                )
                if integration is not None:
                    settings_service.mark_success(integration)
            _record_sent(delivery)
            after = AFTER_SENT.get(delivery.kind)
            if after is not None:
                after(delivery)
        else:
            _record_failure(prepared.workspace_id, delivery, outcome.code, now)
            if delivery.integration_id is not None:
                _note_failure(delivery.integration_id, outcome.code, now)
        delivery.save()
        return delivery.state


def _record_sent(delivery: OutboundDelivery) -> None:
    """The letter's history line `sent_to` (S 8.1): a rule's without an actor."""
    by_member = delivery.origin == OutboundDelivery.Origin.MEMBER
    name = (
        Integration.objects.filter(id=delivery.integration_id)
        .values_list("name", flat=True)
        .first()
        if delivery.integration_id is not None
        else None
    )
    organise.record_sent_to(
        delivery.document_id,
        delivery.workspace_id,
        origin=DocumentEvent.Origin.USER if by_member else DocumentEvent.Origin.RULE,
        actor_id=delivery.started_by_id if by_member else None,
        rule_id=None if by_member else delivery.rule_id,
        rule_name="" if by_member else delivery.rule_name,
        integration_name=name or "",
    )


def _note_failure(integration_id: UUID, code: str, now: datetime) -> None:
    """The integration's last failure, for its line on the Koppelingen page (a code only)."""
    Integration.objects.filter(id=integration_id).update(
        last_failure_code=code, last_failure_at=now, updated_at=now
    )


def _record_failure(
    workspace_id: UUID, delivery: OutboundDelivery, code: str, now: datetime
) -> None:
    """A failed attempt (already counted): the next one queued, or given up. The caller
    saves the row."""
    delay = next_delay(delivery.attempts, code)
    delivery.failure_code = code
    delivery.started_at = None
    if delay is None:
        delivery.state = OutboundDelivery.State.GAVE_UP
        delivery.finished_at = now
        delivery.next_attempt_at = None
    else:
        delivery.next_attempt_at = now + delay
        _defer(workspace_id, delivery.id, delivery.next_attempt_at)


def check_no_transaction() -> None:
    """An outgoing call may wait 60 seconds: never with a row locked or a snapshot held.
    (The suite's ordinary tests run inside a transaction and replace this; the
    transactional tests keep it.)"""
    if connection.in_atomic_block:
        raise RuntimeError("An outgoing call may not run inside a transaction.")


def run_delivery(
    workspace_id: UUID, delivery_id: UUID, *, senders: Mapping[str, Sender] | None = None
) -> str:
    """The `deliver` job: prepare, call with no transaction open, finish. Returns the new
    state, or "" when there was nothing to send."""
    senders = SENDERS if senders is None else senders
    prepared = prepare(workspace_id, delivery_id, senders=senders)
    if prepared is None:
        return ""
    check_no_transaction()
    try:
        outcome = senders[prepared.kind](prepared)
    except Exception as exc:  # noqa: BLE001 - any failure must end in a written outcome
        # The type only: a message could quote an address or a body.
        logger.error("Delivery %s failed with %s", delivery_id, type(exc).__name__)
        outcome = Outcome(INTERNAL_ERROR)
    state = finish(prepared, outcome)
    if outcome.code:
        logger.info("Delivery %s: %s (%s)", delivery_id, outcome.code, state or "gone")
    return state


def skip_waiting(integration_id: UUID, code: str) -> int:
    """Mark every waiting delivery of an integration `skipped` (it is being removed). The
    caller runs as the system in the workspace: a delivery follows its letter."""
    now = timezone.now()
    return OutboundDelivery.objects.filter(
        integration_id=integration_id, state=OutboundDelivery.State.WAITING
    ).update(
        state=OutboundDelivery.State.SKIPPED,
        failure_code=code,
        finished_at=now,
        next_attempt_at=None,
        started_at=None,
        updated_at=now,
    )


@dataclass(frozen=True)
class CheckTarget:
    """What "Verbinding testen" calls (the secret for this call only)."""

    workspace_id: UUID
    integration_id: UUID
    kind: str
    address: str
    plain_http: bool
    ca_pem: str
    secret: str = field(default="", repr=False)


type Checker = Callable[[CheckTarget], str]


def check_connection(workspace_id: UUID, integration_id: UUID, *, checker: Checker) -> str:
    """The `check_integration` job: read the integration in a short transaction, call with
    no transaction open, write the code on the row ("" = it answered). Only with the consent
    in force and a secret that opens; nothing about a letter goes."""
    with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
        integration = Integration.objects.filter(id=integration_id).first()
        if integration is None:
            return ""
        secret: str | None = None
        if not settings_service.consent_in_force(integration):
            code = NO_LONGER_ALLOWED
        elif integration.state == Integration.State.PAUSED:
            code = INTEGRATION_PAUSED
        else:
            secret = settings_service.open_secret(integration)
            code = SECRET_MISSING if integration.sealed_secret is not None and not secret else ""
        if code:
            _note_test(integration_id, code)
            return code
        target = CheckTarget(
            workspace_id=workspace_id,
            integration_id=integration.id,
            kind=integration.kind,
            address=integration.address,
            plain_http=integration.plain_http,
            ca_pem=integration.ca_pem,
            secret=secret or "",
        )
    check_no_transaction()
    try:
        code = checker(target)
    except Exception as exc:  # noqa: BLE001 - a test always ends in a written code
        logger.error("Integration check %s failed with %s", integration_id, type(exc).__name__)
        code = INTERNAL_ERROR
    with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
        _note_test(integration_id, code)
    return code


def _note_test(integration_id: UUID, code: str) -> None:
    now = timezone.now()
    Integration.objects.filter(id=integration_id).update(
        last_test_code=code, last_test_at=now, updated_at=now
    )


def requeue_lost(*, now: datetime | None = None, limit: int = REQUEUE_BATCH) -> int:
    """Give a new job to waiting deliveries that have none left (review of PR #127, N1).

    A row is lost when it is `waiting`, was due more than `LOST_AFTER` ago and no `deliver`
    job for it is `todo` or `doing`. The new job goes through `prepare` like any other: a row
    still marked `started_at` is recorded as `interrupted` (an attempt used, nothing sent), so
    the seven-attempt cap holds and nothing is sent twice by this sweep. A row being prepared
    right now is skipped (`skip_locked`); one short transaction per workspace."""
    from procrastinate.contrib.django.models import ProcrastinateJob

    cutoff = (now or timezone.now()) - LOST_AFTER
    requeued = 0
    for workspace_id in Workspace.objects.values_list("id", flat=True):
        if requeued >= limit:
            break
        with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
            # Ids only (a waiting queue is at most `QUEUE_FULL_AT` per integration), oldest
            # first; those with a live job are left out before the round's limit applies.
            overdue = [
                str(i)
                for i in OutboundDelivery.objects.filter(
                    state=OutboundDelivery.State.WAITING, next_attempt_at__lt=cutoff
                )
                .order_by("next_attempt_at", "id")
                .values_list("id", flat=True)
            ]
            lost: list[str] = []
            for start in range(0, len(overdue), 500):
                chunk = overdue[start : start + 500]
                live = set(
                    ProcrastinateJob.objects.filter(
                        task_name="deliver",
                        status__in=("todo", "doing"),
                        args__delivery_id__in=chunk,
                    ).values_list("args__delivery_id", flat=True)
                )
                lost += [i for i in chunk if i not in live]
                if len(lost) >= limit - requeued:
                    break
            chosen = (
                OutboundDelivery.objects.select_for_update(skip_locked=True)
                .filter(
                    id__in=lost[: limit - requeued],
                    state=OutboundDelivery.State.WAITING,
                    next_attempt_at__lt=cutoff,
                )
                .values_list("id", flat=True)
            )
            for delivery_id in chosen:
                _defer(workspace_id, delivery_id, None)
                requeued += 1
    if requeued:
        logger.warning("Gave %s waiting deliveries a new job.", requeued)
    return requeued


def sweep_finished(*, now: datetime | None = None) -> int:
    """Remove deliveries finished more than 30 days ago, in every workspace (as the system:
    the purge of letters takes theirs with them)."""
    before = (now or timezone.now()) - KEEP_FINISHED
    removed = 0
    for workspace_id in Workspace.objects.values_list("id", flat=True):
        with workspace_context(workspace_id, actor=SYSTEM):
            count, _ = OutboundDelivery.objects.filter(
                state__in=_FINISHED, finished_at__lt=before
            ).delete()
            removed += count
    return removed


__all__ = [
    "AFTER_SENT",
    "HEALABLE",
    "QUEUE_FULL_AT",
    "RETRY_DELAYS",
    "SENDERS",
    "THROTTLE_AT",
    "THROTTLE_WAIT",
    "Outcome",
    "Prepared",
    "Sender",
    "any_should_wait",
    "check_connection",
    "finish",
    "next_delay",
    "prepare",
    "queue_delivery",
    "recheck",
    "requeue_lost",
    "run_delivery",
    "should_wait",
    "skip_waiting",
    "sweep_finished",
    "waiting_count",
]
