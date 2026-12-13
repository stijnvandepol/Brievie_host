"""No transaction is open while a delivery calls out (export-integration spec S 5.5): the
call may wait 60 seconds and must never hold a row lock or a snapshot. Transactional tests:
the suite's ordinary ones run inside a transaction."""

import threading

import pytest
from django.db import connection, transaction
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.integrations import deliveries
from apps.integrations.deliveries import Outcome, Prepared, run_delivery
from apps.integrations.models import OutboundDelivery
from apps.workspaces.context import SYSTEM, workspace_context
from tests.integrations_support import make_integration
from tests.visibility_support import home, letter


@pytest.mark.django_db(transaction=True)
def test_no_transaction_is_open_during_the_call() -> None:
    world = home()
    hook = make_integration(world.workspace, world.anne)
    with transaction.atomic(), workspace_context(world.workspace.id, actor=world.bob.id):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=letter(world.workspace).id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=world.bob.id,
            origin=OutboundDelivery.Origin.MEMBER,
        )
    assert queued is not None
    seen: list[bool] = []

    def sender(prepared: Prepared) -> Outcome:
        seen.append(connection.in_atomic_block)
        return Outcome()

    assert run_delivery(world.workspace.id, queued.id, senders={hook.kind: sender}) == "sent"
    assert seen == [False]


@pytest.mark.django_db(transaction=True)
def test_a_call_inside_a_transaction_is_refused() -> None:
    world = home()
    hook = make_integration(world.workspace, world.anne)
    with transaction.atomic(), workspace_context(world.workspace.id, actor=world.bob.id):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=letter(world.workspace).id,
            kind=hook.kind,
            integration_id=hook.id,
            started_by=world.bob.id,
            origin=OutboundDelivery.Origin.MEMBER,
        )
    assert queued is not None
    calls: list[Prepared] = []

    def sender(prepared: Prepared) -> Outcome:
        calls.append(prepared)
        return Outcome()

    with (
        pytest.raises(RuntimeError, match="inside a transaction"),
        transaction.atomic(),
    ):
        run_delivery(world.workspace.id, queued.id, senders={hook.kind: sender})
    assert calls == []


@pytest.mark.django_db(transaction=True)
def test_two_queuings_at_once_make_one_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Review of PR #127, I2: both callers check at the same moment; one delivery, one job."""
    world = home()
    hook = make_integration(world.workspace, world.anne)
    document = letter(world.workspace)
    barrier = threading.Barrier(2)
    original = deliveries._serialise

    def both_checked_first(*args: object) -> None:
        barrier.wait(timeout=10)
        original(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(deliveries, "_serialise", both_checked_first)
    results: list[bool] = []

    def run() -> None:
        try:
            queued = deliveries.queue_delivery(
                workspace_id=world.workspace.id,
                document_id=document.id,
                kind=hook.kind,
                integration_id=hook.id,
                started_by=None,
                origin=OutboundDelivery.Origin.RULE,
            )
            results.append(queued is not None)
        finally:
            connection.close()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(results) == [False, True]
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert OutboundDelivery.objects.filter(document_id=document.id).count() == 1
    # Procrastinate's table is not flushed between transactional tests: count this one's.
    jobs = ProcrastinateJob.objects.filter(
        task_name="deliver", args__workspace_id=str(world.workspace.id)
    )
    assert jobs.count() == 1
