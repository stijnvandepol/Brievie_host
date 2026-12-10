"""The outbox's jobs on the queues of the `courier` process (export-integration spec S 5.1,
S 5.5): a delivery per job, the 30-day sweep, and stalled jobs given back."""

import asyncio
from unittest import mock

from procrastinate.contrib.django import app as procrastinate_app
from procrastinate.jobs import Status

from apps.integrations import jobs


def periodic() -> dict[str, str]:
    return {
        entry.task.name: entry.cron
        for entry in procrastinate_app.periodic_registry.periodic_tasks.values()
    }


def test_the_delivery_job_is_on_the_outbound_queue() -> None:
    task = procrastinate_app.tasks["deliver"]
    assert task.queue == "outbound"
    assert jobs.COURIER_QUEUES == ("outbound", "mail")


def test_the_sweep_runs_daily_one_at_a_time() -> None:
    task = procrastinate_app.tasks["sweep_deliveries"]
    assert task.queue == "outbound"
    assert task.lock == "sweep_deliveries"
    assert task.queueing_lock == "sweep_deliveries"
    assert periodic()["sweep_deliveries"] == "53 4 * * *"


def test_lost_deliveries_get_a_job_every_quarter_hour_one_round_at_a_time() -> None:
    task = procrastinate_app.tasks["requeue_lost_deliveries"]
    assert task.queue == "outbound"
    assert task.lock == "requeue_lost_deliveries"
    assert task.queueing_lock == "requeue_lost_deliveries"
    assert periodic()["requeue_lost_deliveries"] == "*/15 * * * *"


def test_a_stalled_courier_job_is_given_back_and_a_stalled_sweep_closed() -> None:
    task = procrastinate_app.tasks["retry_stalled_courier_jobs"]
    assert task.queue == "outbound"
    assert task.lock is None
    assert periodic()["retry_stalled_courier_jobs"] == "*/5 * * * *"
    delivery = mock.Mock(task_name="deliver")
    sweep = mock.Mock(task_name="sweep_deliveries")
    requeue = mock.Mock(task_name="requeue_lost_deliveries")
    manager = mock.Mock()
    manager.get_stalled_jobs = mock.AsyncMock(side_effect=[[delivery, sweep], [requeue]])
    manager.retry_job = mock.AsyncMock()
    manager.finish_job = mock.AsyncMock()
    context = mock.Mock()
    context.app.job_manager = manager

    asyncio.run(jobs.retry_stalled_courier_jobs(context, timestamp=0))

    assert [c.kwargs for c in manager.get_stalled_jobs.await_args_list] == [
        {"queue": "outbound"},
        {"queue": "mail"},
    ]
    manager.retry_job.assert_awaited_once_with(delivery)
    assert [c.args for c in manager.finish_job.await_args_list] == [
        (sweep, Status.FAILED),
        (requeue, Status.FAILED),
    ]


def test_the_delivery_job_takes_ids_only() -> None:
    with mock.patch.object(jobs, "run_delivery") as run:
        jobs.deliver(
            workspace_id="00000000-0000-0000-0000-000000000001",
            delivery_id="00000000-0000-0000-0000-000000000002",
        )
    [call] = run.call_args_list
    assert [str(a) for a in call.args] == [
        "00000000-0000-0000-0000-000000000001",
        "00000000-0000-0000-0000-000000000002",
    ]
