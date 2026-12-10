"""The outbox (export-integration spec S 5.5, S 5.6): who a delivery runs as, what never goes,
the retries, and no transaction open during the call."""

import logging
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.documents.models import Document
from apps.integrations import deliveries, settings_service
from apps.integrations.deliveries import Outcome, Prepared, next_delay, run_delivery
from apps.integrations.models import Integration, OutboundDelivery
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership
from tests.documents_support import trashed
from tests.factories import UserFactory
from tests.integrations_support import SECRET, delivery, make_integration
from tests.visibility_support import Home, home, letter, private_letter


class Recorder:
    """A sender that records what it was given and answers `code`."""

    def __init__(self, code: str = "", remote_id: str = "") -> None:
        self.code = code
        self.remote_id = remote_id
        self.calls: list[Prepared] = []
        self.in_transaction: list[bool] = []

    def __call__(self, prepared: Prepared) -> Outcome:
        self.calls.append(prepared)
        self.in_transaction.append(connection.in_atomic_block)
        return Outcome(self.code, self.remote_id)


def senders(sender: Callable[[Prepared], Outcome]) -> dict[str, Callable[[Prepared], Outcome]]:
    return {"webhook": sender, "paperless": sender}


def queue(
    world: Home,
    integration: Integration,
    document: Document,
    *,
    by: UUID | None,
    private_confirmed: bool = False,
) -> OutboundDelivery:
    actor = by or world.anne.id
    with workspace_context(world.workspace.id, actor=actor):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=integration.kind,
            integration_id=integration.id,
            started_by=by,
            origin=OutboundDelivery.Origin.RULE if by is None else OutboundDelivery.Origin.MEMBER,
            private_confirmed=private_confirmed,
        )
    assert queued is not None
    return queued


@pytest.fixture(autouse=True)
def _inside_the_tests_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test here runs inside the suite's transaction; the guard against a call in a
    transaction is proven in test_integrations_no_transaction.py."""
    monkeypatch.setattr(deliveries, "check_no_transaction", lambda: None)


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def hook(world: Home) -> Integration:
    return make_integration(world.workspace, world.anne)


# --- retries --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("attempts", "minutes"),
    [(1, 1), (2, 5), (3, 15), (4, 60), (5, 240), (6, 720)],
)
def test_the_retry_delays(attempts: int, minutes: int) -> None:
    for code in ("unreachable", "timeout", "server_error", "rate_limited"):
        assert next_delay(attempts, code) == timedelta(minutes=minutes)


def test_after_six_retries_or_a_code_that_cannot_heal_it_gives_up() -> None:
    assert next_delay(7, "timeout") is None
    assert next_delay(0, "timeout") is None
    for code in (
        "refused_address",
        "unauthorized",
        "forbidden",
        "redirected",
        "too_large",
        "tls_failed",
        "rejected",
        "internal_error",
    ):
        assert next_delay(1, code) is None, code


# --- queueing ---------------------------------------------------------------------------------


def test_a_queued_delivery_has_its_job_in_the_same_transaction(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, by=world.bob.id)
    assert queued.state == OutboundDelivery.State.WAITING
    job = ProcrastinateJob.objects.get(task_name="deliver", args__delivery_id=str(queued.id))
    assert job.queue_name == "outbound"
    assert job.lock == f"delivery:{queued.id}"
    assert job.args == {"workspace_id": str(world.workspace.id), "delivery_id": str(queued.id)}


def test_a_rolled_back_cause_queues_nothing(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)

    def cause() -> None:
        with transaction.atomic():
            queue(world, hook, document, by=world.bob.id)
            raise RuntimeError("the cause failed")

    with pytest.raises(RuntimeError):
        cause()
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert not OutboundDelivery.objects.exists()
    assert not ProcrastinateJob.objects.filter(task_name="deliver").exists()


def test_the_same_letter_twice_is_queued_once_unless_asked_again(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    first = queue(world, hook, document, by=None)
    assert run_delivery(world.workspace.id, first.id, senders=senders(Recorder())) == "sent"
    with workspace_context(world.workspace.id, actor=world.anne.id):
        twice = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=None,
            origin=OutboundDelivery.Origin.RULE,
        )
        again = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=world.anne.id,
            origin=OutboundDelivery.Origin.MEMBER,
            again=True,
        )
    assert twice is None
    assert again is not None


def test_an_automatic_delivery_meets_a_full_queue(
    world: Home, hook: Integration, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deliveries, "QUEUE_FULL_AT", 2)
    letters = [letter(world.workspace) for _ in range(3)]
    for document in letters[:2]:
        queue(world, hook, document, by=None)
    full = queue(world, hook, letters[2], by=None)
    assert (full.state, full.failure_code) == ("gave_up", "queue_full")
    assert not ProcrastinateJob.objects.filter(args__delivery_id=str(full.id)).exists()
    assert deliveries.waiting_count(world.workspace.id, hook.id) == 2
    monkeypatch.setattr(deliveries, "THROTTLE_AT", 2)
    assert deliveries.should_wait(world.workspace.id, hook.id)


# --- one attempt ------------------------------------------------------------------------------


def test_a_sent_delivery(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, by=world.bob.id)
    sender = Recorder(remote_id="taak-1")
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == "sent"
    [prepared] = sender.calls
    assert prepared.runs_as == world.bob.id
    assert prepared.secret == SECRET
    assert SECRET not in repr(prepared)
    assert prepared.address == hook.address
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.attempts, row.remote_id, row.failure_code) == ("sent", 1, "taak-1", "")
    assert row.finished_at is not None
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert Integration.objects.get(id=hook.id).last_success_at is not None


def test_a_failure_that_can_heal_waits_for_the_next_attempt(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    before = timezone.now()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(Recorder("timeout"))) == (
        "waiting"
    )
    row = delivery(world.workspace, queued.id)
    assert (row.attempts, row.failure_code) == (1, "timeout")
    assert row.next_attempt_at is not None
    assert row.next_attempt_at - before >= timedelta(minutes=1)
    jobs = ProcrastinateJob.objects.filter(args__delivery_id=str(queued.id), status="todo")
    assert jobs.filter(scheduled_at__isnull=False).count() == 1
    # The early job (the first, unscheduled one given back) finds it not yet due.
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == ""
    assert sender.calls == []


def test_a_failure_that_cannot_heal_gives_up_at_once(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    sender = Recorder("unauthorized")
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == "gave_up"
    row = delivery(world.workspace, queued.id)
    assert (row.attempts, row.failure_code, row.next_attempt_at) == (1, "unauthorized", None)


def test_the_seventh_attempt_is_the_last(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=queued.id).update(attempts=6)
    sender = Recorder("server_error")
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == "gave_up"
    assert delivery(world.workspace, queued.id).attempts == 7


def test_a_sender_that_breaks_gives_up_and_logs_no_message(
    world: Home, hook: Integration, caplog: pytest.LogCaptureFixture
) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)

    def broken(prepared: Prepared) -> Outcome:
        raise ValueError(f"{prepared.address} {prepared.secret}")

    with caplog.at_level(logging.DEBUG):
        state = run_delivery(world.workspace.id, queued.id, senders=senders(broken))
    assert state == "gave_up"
    assert delivery(world.workspace, queued.id).failure_code == "internal_error"
    assert SECRET not in caplog.text
    assert "paperless.thuis.lan" not in caplog.text
    assert "ValueError" in caplog.text


def test_a_kind_without_a_sender_gives_up(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    assert run_delivery(world.workspace.id, queued.id, senders={}) == ""
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("gave_up", "unsupported")


# --- what never goes (S 5.6) -------------------------------------------------------------------


def skipped(world: Home, queued: OutboundDelivery) -> str:
    sender = Recorder()
    run_delivery(world.workspace.id, queued.id, senders=senders(sender))
    assert sender.calls == []
    row = delivery(world.workspace, queued.id)
    assert row.state == "skipped"
    assert row.finished_at is not None
    return row.failure_code


def test_a_letter_made_private_after_a_rule_queued_it_is_skipped(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, by=None)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(visibility="restricted")
    assert skipped(world, queued) == "no_longer_allowed"


def test_a_private_letter_by_hand_needs_the_second_sentence(world: Home, hook: Integration) -> None:
    document = private_letter(world.workspace, scanned_by=world.bob)
    unconfirmed = queue(world, hook, document, by=world.bob.id)
    assert skipped(world, unconfirmed) == "no_longer_allowed"
    confirmed = queue(world, hook, document, by=world.bob.id, private_confirmed=True)
    sender = Recorder()
    assert run_delivery(world.workspace.id, confirmed.id, senders=senders(sender)) == "sent"


def test_a_member_who_cannot_read_the_letter_sends_nothing(world: Home, hook: Integration) -> None:
    # Bob's private letter; Carla is not among its readers.
    document = private_letter(world.workspace, scanned_by=world.bob)
    queued = queue(world, hook, document, by=world.carla.id, private_confirmed=True)
    assert skipped(world, queued) == "no_longer_allowed"


def test_a_member_who_left_sends_nothing(world: Home, hook: Integration) -> None:
    stranger = UserFactory.create()
    queued = queue(world, hook, letter(world.workspace), by=stranger.id)
    assert skipped(world, queued) == "no_longer_allowed"


@pytest.mark.parametrize("status", ["processing", "failed"])
def test_an_unread_or_failed_letter_never_goes(world: Home, hook: Integration, status: str) -> None:
    queued = queue(world, hook, letter(world.workspace, status=status), by=world.bob.id)
    assert skipped(world, queued) == "no_longer_allowed"


def test_a_trashed_letter_never_goes(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, by=world.bob.id)
    trashed(document)
    assert skipped(world, queued) == "no_longer_allowed"


def test_an_own_document_never_goes_by_rule(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(kind="document")
    assert skipped(world, queue(world, hook, document, by=None)) == "no_longer_allowed"


def test_a_rule_runs_as_the_owner_and_a_demoted_owner_pauses_the_integration(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    first = queue(world, hook, document, by=None)
    sender = Recorder()
    assert run_delivery(world.workspace.id, first.id, senders=senders(sender)) == "sent"
    assert sender.calls[0].runs_as == world.anne.id
    Membership.objects.filter(workspace=world.workspace, user=world.anne).update(role="member")
    second = queue(world, hook, letter(world.workspace), by=None)
    assert skipped(world, second) == "integration_paused"
    with workspace_context(world.workspace.id, actor=SYSTEM):
        paused = Integration.objects.get(id=hook.id)
    assert (paused.state, paused.failure_code) == ("paused", "owner_not_admin")
    # Paused: also a member's own send waits for an administrator.
    third = queue(world, hook, letter(world.workspace), by=world.bob.id)
    assert skipped(world, third) == "integration_paused"


def test_a_consent_taken_back_stops_what_waits(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    with workspace_context(world.workspace.id, actor=world.anne.id):
        settings_service.withdraw(
            workspace_id=world.workspace.id,
            integration_id=hook.id,
            actor=settings_service.Actor(user_id=world.anne.id),
        )
    assert skipped(world, queued) == "no_longer_allowed"


def test_an_address_changed_in_the_table_is_no_consent(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=hook.id).update(address="https://evil.example/")
    assert skipped(world, queued) == "no_longer_allowed"


# --- the row follows its letter --------------------------------------------------------------


def test_a_delivery_is_seen_only_by_who_reads_its_letter(world: Home, hook: Integration) -> None:
    document = private_letter(world.workspace, scanned_by=world.bob)
    queued = queue(world, hook, document, by=world.bob.id, private_confirmed=True)
    with workspace_context(world.workspace.id, actor=world.bob.id):
        assert OutboundDelivery.objects.filter(id=queued.id).exists()
    with workspace_context(world.workspace.id, actor=world.carla.id):
        assert not OutboundDelivery.objects.filter(id=queued.id).exists()


def test_a_purged_letter_takes_its_deliveries(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, by=world.bob.id)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).delete()
        assert not OutboundDelivery.objects.filter(id=queued.id).exists()


def test_the_sweep_removes_what_finished_thirty_days_ago(world: Home, hook: Integration) -> None:
    now = timezone.now()
    old, recent, waiting = (
        queue(world, hook, letter(world.workspace), by=world.bob.id) for _ in range(3)
    )
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=old.id).update(
            state="sent", finished_at=now - timedelta(days=31)
        )
        OutboundDelivery.objects.filter(id=recent.id).update(
            state="gave_up", finished_at=now - timedelta(days=29)
        )
    assert deliveries.sweep_finished(now=now) == 1
    with workspace_context(world.workspace.id, actor=SYSTEM):
        left = set(OutboundDelivery.objects.values_list("id", flat=True))
    assert left == {recent.id, waiting.id}


# --- an attempt is counted before the call (review of PR #127, I1) ---------------------------


def test_an_attempt_is_counted_and_marked_before_the_call(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    seen: list[tuple[int, bool]] = []

    def sender(prepared: Prepared) -> Outcome:
        row = delivery(world.workspace, queued.id)
        seen.append((row.attempts, row.started_at is not None))
        return Outcome()

    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == "sent"
    assert seen == [(1, True)]
    row = delivery(world.workspace, queued.id)
    assert (row.attempts, row.started_at) == (1, None)


def test_a_process_killed_during_the_call_has_used_its_attempt(
    world: Home, hook: Integration
) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)

    def killed(prepared: Prepared) -> Outcome:
        raise SystemExit(137)  # what a kill looks like from here: nothing after it runs

    with pytest.raises(SystemExit):
        run_delivery(world.workspace.id, queued.id, senders=senders(killed))
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.attempts) == ("waiting", 1)
    assert row.started_at is not None
    # The stalled job given back: no second call now, the attempt is recorded as interrupted
    # and the next one waits its turn.
    before = timezone.now()
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == ""
    assert sender.calls == []
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.attempts, row.failure_code) == ("waiting", 1, "interrupted")
    assert row.started_at is None
    assert row.next_attempt_at is not None
    assert row.next_attempt_at - before >= timedelta(minutes=1)
    assert ProcrastinateJob.objects.filter(
        args__delivery_id=str(queued.id), scheduled_at__isnull=False
    ).exists()


def test_a_delivery_killed_every_time_gives_up_after_seven_attempts(
    world: Home, hook: Integration
) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    calls = 0
    # Each kill is found by the next job (recorded, not called), then the due job calls again.
    for _ in range(20):
        if deliveries.prepare(world.workspace.id, queued.id, senders=senders(Recorder())):
            calls += 1  # marked started; the process dies before `finish`
        with workspace_context(world.workspace.id, actor=SYSTEM):
            OutboundDelivery.objects.filter(id=queued.id, state="waiting").update(
                next_attempt_at=timezone.now() - timedelta(seconds=1)
            )
    row = delivery(world.workspace, queued.id)
    assert calls == 7
    assert (row.state, row.attempts, row.failure_code) == ("gave_up", 7, "interrupted")


# --- one waiting delivery per letter and way out (review of PR #127, I2) --------------------


def test_the_database_holds_one_waiting_delivery_per_letter_and_way_out(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    queue(world, hook, document, by=world.bob.id)
    with (
        workspace_context(world.workspace.id, actor=SYSTEM),
        pytest.raises(IntegrityError),
        transaction.atomic(),
    ):
        OutboundDelivery.objects.create(
            workspace_id=world.workspace.id,
            integration=hook,
            document=document,
            kind=hook.kind,
        )


def test_send_again_while_one_waits_queues_nothing(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)
    queue(world, hook, document, by=world.bob.id)
    with workspace_context(world.workspace.id, actor=world.bob.id):
        again = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=world.bob.id,
            origin=OutboundDelivery.Origin.MEMBER,
            again=True,
        )
    assert again is None
    assert ProcrastinateJob.objects.filter(task_name="deliver").count() == 1


# --- the autopilot's letters never go by a rule (S 5.6; review of PR #127, I3) ------------


def test_a_rule_never_sends_a_letter_the_autopilot_confirmed(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(confirmed_by_ai=True)
    assert skipped(world, queue(world, hook, document, by=None)) == "no_longer_allowed"
    # A member's own act (the button, a manual rule run) still sends it.
    by_hand = queue(world, hook, document, by=world.bob.id)
    assert run_delivery(world.workspace.id, by_hand.id, senders=senders(Recorder())) == "sent"


# --- a secret that no longer opens (review of PR #127, M1) -----------------------------------


def test_a_secret_that_no_longer_opens_sends_nothing(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=hook.id).update(sealed_secret=b"not-a-sealed-secret")
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == ""
    assert sender.calls == []
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code, row.attempts) == ("gave_up", "secret_missing", 0)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        broken = Integration.objects.get(id=hook.id)
    assert (broken.state, broken.failure_code) == ("broken", "secret_missing")


# --- a delivery whose job was lost gets a new one (re-review of PR #127, N1) ----------------


def jobs_of(queued: OutboundDelivery, *statuses: str) -> int:
    return ProcrastinateJob.objects.filter(
        task_name="deliver", args__delivery_id=str(queued.id), status__in=statuses
    ).count()


def lose_the_job(world: Home, queued: OutboundDelivery) -> None:
    """What a job that failed outside the call leaves: the row waiting, due long ago, and
    its job `failed`."""
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE procrastinate_jobs SET status = 'failed' "
            "WHERE task_name = 'deliver' AND args->>'delivery_id' = %s",
            [str(queued.id)],
        )
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=queued.id).update(
            next_attempt_at=timezone.now() - timedelta(hours=1)
        )


def test_a_waiting_delivery_without_a_job_gets_one(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    lose_the_job(world, queued)
    assert jobs_of(queued, "todo", "doing") == 0
    assert deliveries.requeue_lost() == 1
    assert jobs_of(queued, "todo") == 1
    # Twice is once: the new job is live.
    assert deliveries.requeue_lost() == 0
    assert run_delivery(world.workspace.id, queued.id, senders=senders(Recorder())) == "sent"


def test_a_lost_delivery_marked_started_is_interrupted_not_sent_again(
    world: Home, hook: Integration
) -> None:
    """`finish` failed after the receiver answered: the new job records the attempt as
    interrupted and calls nobody; the seven-attempt cap counts it."""
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    assert deliveries.prepare(world.workspace.id, queued.id, senders=senders(Recorder()))
    lose_the_job(world, queued)
    assert deliveries.requeue_lost() == 1
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == ""
    assert sender.calls == []
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.attempts, row.failure_code) == ("waiting", 1, "interrupted")


def test_a_delivery_with_a_live_job_is_left_alone(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), by=world.bob.id)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=queued.id).update(
            next_attempt_at=timezone.now() - timedelta(hours=1)
        )
    for status in ("todo", "doing"):
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE procrastinate_jobs SET status = %s "
                "WHERE task_name = 'deliver' AND args->>'delivery_id' = %s",
                [status, str(queued.id)],
            )
        assert deliveries.requeue_lost() == 0
        assert jobs_of(queued, "todo", "doing") == 1


def test_a_recent_or_finished_delivery_is_never_requeued(world: Home, hook: Integration) -> None:
    recent = queue(world, hook, letter(world.workspace), by=world.bob.id)
    sent, gave_up = (queue(world, hook, letter(world.workspace), by=world.bob.id) for _ in "ab")
    for row in (recent, sent, gave_up):
        lose_the_job(world, row)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=recent.id).update(next_attempt_at=timezone.now())
        OutboundDelivery.objects.filter(id=sent.id).update(state="sent")
        OutboundDelivery.objects.filter(id=gave_up.id).update(state="gave_up")
    assert deliveries.requeue_lost() == 0
    for row in (recent, sent, gave_up):
        assert jobs_of(row, "todo", "doing") == 0


def test_the_requeue_round_is_bounded(world: Home, hook: Integration) -> None:
    rows = [queue(world, hook, letter(world.workspace), by=world.bob.id) for _ in range(3)]
    for row in rows:
        lose_the_job(world, row)
    assert deliveries.requeue_lost(limit=2) == 2
    assert deliveries.requeue_lost(limit=2) == 1


# --- what "already queued" means (re-review of PR #127, N2, N3) ------------------------------


def test_only_the_one_waiting_index_reads_as_already_queued(
    world: Home, hook: Integration, monkeypatch: pytest.MonkeyPatch
) -> None:
    def other_failure(**kwargs: object) -> OutboundDelivery:
        raise IntegrityError("another constraint")

    monkeypatch.setattr(deliveries, "_create", other_failure)
    with pytest.raises(IntegrityError, match="another constraint"):
        queue(world, hook, letter(world.workspace), by=world.bob.id)


def test_a_delivery_is_queued_only_for_an_integration(world: Home) -> None:
    with pytest.raises(ValueError, match="for an integration"):
        deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=letter(world.workspace).id,
            kind="webhook",
            integration_id=None,  # type: ignore[arg-type]
            started_by=world.bob.id,
            origin=OutboundDelivery.Origin.MEMBER,
        )
