"""No transaction is open while a delivery calls out (export-integration spec S 5.5): the
call may wait 60 seconds and must never hold a row lock or a snapshot. Transactional tests:
the suite's ordinary ones run inside a transaction."""

import pytest
from django.db import connection, transaction

from apps.integrations import deliveries
from apps.integrations.deliveries import Outcome, Prepared, run_delivery
from apps.workspaces.context import workspace_context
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
            automatic=False,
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
            automatic=False,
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
