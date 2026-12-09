"""The outbox's jobs (Procrastinate, queue `outbound`): only the `courier` process serves
`outbound` and `mail` (export-integration spec S 5.1), so a receiver that does not answer for
60 seconds never holds up the letters of the `worker`."""

from uuid import UUID

from procrastinate import JobContext
from procrastinate.contrib.django import app
from procrastinate.jobs import Status

from apps.integrations.deliveries import run_delivery, sweep_finished

QUEUE = "outbound"
# The mail rounds (slice 7) get their own queue on the same process.
MAIL_QUEUE = "mail"
COURIER_QUEUES = (QUEUE, MAIL_QUEUE)


@app.task(name="deliver", queue=QUEUE)
def deliver(*, workspace_id: str, delivery_id: str) -> None:
    """One delivery's attempt (`apps.integrations.deliveries.run_delivery`). Ids only; the
    job enters the workspace itself. Its retries are its own rows' (`next_attempt_at`), not
    Procrastinate's: a failure is written and the next attempt queued in `finish`."""
    run_delivery(UUID(workspace_id), UUID(delivery_id))


@app.periodic(cron="53 4 * * *")
@app.task(
    name="sweep_deliveries", queue=QUEUE, queueing_lock="sweep_deliveries", lock="sweep_deliveries"
)
def sweep_deliveries(timestamp: int) -> None:
    """Deliveries finished more than 30 days ago are removed."""
    sweep_finished()


@app.periodic(cron="*/5 * * * *")
# Without a lock: it must run while a dead job still holds one. A stalled sweep is closed as
# failed, not retried (its queueing lock: the next one already waits, as for intake's
# round); a stalled delivery is given back, and its row says whether anything is left to do.
@app.task(
    name="retry_stalled_courier_jobs",
    queue=QUEUE,
    pass_context=True,
    queueing_lock="retry_stalled_courier_jobs",
)
async def retry_stalled_courier_jobs(context: JobContext, timestamp: int) -> None:
    manager = context.app.job_manager
    for queue in COURIER_QUEUES:
        for job in await manager.get_stalled_jobs(queue=queue):
            if job.task_name == "sweep_deliveries":
                await manager.finish_job(job, Status.FAILED, delete_job=False)
            else:
                await manager.retry_job(job)
