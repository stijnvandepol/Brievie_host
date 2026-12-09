"""The outbox (export-integration spec S 5.5, S 5.6): who a delivery runs as, what never goes,
the retries, and no transaction open during the call."""

import logging
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

import pytest
from django.db import connection, transaction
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
    automatic: bool = False,
) -> OutboundDelivery:
    actor = by or world.anne.id
    with workspace_context(world.workspace.id, actor=actor):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=integration.kind,
            integration_id=integration.id,
            started_by=by,
            automatic=automatic,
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
    queue(world, hook, document, by=None)
    with workspace_context(world.workspace.id, actor=world.anne.id):
        twice = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=None,
            automatic=True,
        )
        again = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=world.anne.id,
            automatic=False,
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
        queue(world, hook, document, by=None, automatic=True)
    full = queue(world, hook, letters[2], by=None, automatic=True)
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
