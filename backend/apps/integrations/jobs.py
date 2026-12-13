"""The outbox's jobs (Procrastinate, queue `outbound`): only the `courier` process serves
`outbound` and `mail` (export-integration spec S 5.1), so a receiver that does not answer for
60 seconds never holds up the letters of the `worker`."""

from uuid import UUID

from procrastinate import JobContext
from procrastinate.contrib.django import app
from procrastinate.jobs import Status

from apps.integrations import paperless, webhook
from apps.integrations.deliveries import (
    SECRET_MISSING,
    CheckTarget,
    check_connection,
    requeue_lost,
    run_delivery,
    sweep_finished,
)
from apps.integrations.models import Integration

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


def _checker(target: CheckTarget) -> str:
    """One kind's test call: a signed `test` event, or one authenticated read of Paperless."""
    if target.kind == Integration.Kind.PAPERLESS:
        return paperless.check_connection(target)
    if target.kind == Integration.Kind.WEBHOOK:
        # Never signed with an empty key (review of PR #129, N8), as `webhook.send`.
        if not target.secret:
            return SECRET_MISSING
        return webhook.send_test(
            address=target.address,
            secret=target.secret,
            workspace_id=target.workspace_id,
            plain_http=target.plain_http,
            ca_pem=target.ca_pem,
        )
    return "unsupported"


@app.task(name="confirm_paperless", queue=QUEUE)
def confirm_paperless(*, workspace_id: str, delivery_id: str, round_number: int) -> None:
    """Which document a handed-over letter became in Paperless (30 s, 2 and 10 minutes after
    the hand-over; `apps.integrations.paperless.confirm`). Ids only."""
    paperless.confirm(UUID(workspace_id), UUID(delivery_id), round_number)


@app.task(name="check_integration", queue=QUEUE)
def check_integration(*, workspace_id: str, integration_id: str) -> None:
    """ "Verbinding testen" (an administrator's button, 10 an hour): the code lands on the
    integration's row for the Koppelingen page."""
    check_connection(UUID(workspace_id), UUID(integration_id), checker=_checker)


@app.periodic(cron="53 4 * * *")
@app.task(
    name="sweep_deliveries", queue=QUEUE, queueing_lock="sweep_deliveries", lock="sweep_deliveries"
)
def sweep_deliveries(timestamp: int) -> None:
    """Deliveries finished more than 30 days ago are removed."""
    sweep_finished()


@app.periodic(cron="*/15 * * * *")
@app.task(
    name="requeue_lost_deliveries",
    queue=QUEUE,
    queueing_lock="requeue_lost_deliveries",
    lock="requeue_lost_deliveries",
)
def requeue_lost_deliveries(timestamp: int) -> None:
    """Waiting deliveries whose job failed outside the call (no live job left) get a new one;
    the stalled jobs below are Procrastinate's, this is the row's side (review of PR #127, N1)."""
    requeue_lost()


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
            if job.task_name in ("sweep_deliveries", "requeue_lost_deliveries"):
                await manager.finish_job(job, Status.FAILED, delete_job=False)
            else:
                await manager.retry_job(job)
