"""Background jobs of the back-up (Procrastinate queue `backup`, served by the keeper)."""

import time
from datetime import UTC, datetime
from uuid import UUID

from django.conf import settings
from django.utils import timezone
from procrastinate import JobContext
from procrastinate.contrib.django import app

from apps.backup import schedule, services

QUEUE = "backup"


# lock: one back-up job at a time. No retry: a failed back-up is a visible status,
# and the next one is requested by the schedule or the owner.
@app.task(name="run_backup", queue=QUEUE, lock="backup")
def run_backup(*, run_id: str, clean_up_run_ids: list[str] | None = None) -> None:
    """`clean_up_run_ids`: abandoned runs whose snapshots this run removes first."""
    services.perform_run(UUID(run_id), clean_up=[UUID(i) for i in clean_up_run_ids or ()])


@app.periodic(cron="*/5 * * * *")
# Only the worker of this queue defers it (apps.common.periodic); the queueing lock keeps at
# most one waiting.
@app.task(
    name="retry_stalled_backup_jobs",
    queue=QUEUE,
    pass_context=True,
    queueing_lock="retry_stalled_backup_jobs",
)
async def retry_stalled_backup_jobs(context: JobContext, timestamp: int) -> None:
    """Give jobs of a keeper that died back to the queue; the retry resumes the `running` run."""
    for job in await context.app.job_manager.get_stalled_jobs(queue=QUEUE):
        await context.app.job_manager.retry_job(job)


def is_backup_hour(timestamp: int, *, hour: int) -> bool:
    """Pure: whether the hourly tick at `timestamp` (seconds since the epoch, UTC) is the
    nightly back-up's, at `hour` in the server's time zone (TIME_ZONE). On the night the
    clock skips that hour (summer time starts) the first tick after the gap is it; on the
    night the hour comes twice, both ticks are, and the 20-hour rule of
    `schedule.request_nightly` keeps it to one back-up."""
    zone = timezone.get_default_timezone()
    now = datetime.fromtimestamp(timestamp, tz=zone)
    if now.hour == hour:
        return True
    before = datetime.fromtimestamp(timestamp - 3600, tz=zone)
    return before.date() == now.date() and before.hour < hour < now.hour


def backup_due(timestamp: int, *, now: int, hour: int) -> bool:
    """Pure: whether a tick deferred for `timestamp` and run at `now` asks for the night's
    back-up: when any hourly tick from `timestamp` up to `now` is the back-up's
    (`is_backup_hour`). A tick can run late (keeper busy or stopped), and while it waits its
    queueing lock keeps the later ticks out of the queue; the back-up hour among them must
    still count, as it did with one tick a night. At most two days are looked at: any day
    holds the hour."""
    tick = timestamp
    last = min(now, timestamp + 48 * 3600)
    while True:
        if is_backup_hour(tick, hour=hour):
            return True
        tick += 3600
        if tick > last:
            return False


def next_backup_tick(after: datetime, *, hour: int) -> datetime:
    """Pure: the first hourly tick (half past) after `after` that is the nightly back-up's."""
    tick = ((int(after.timestamp()) - 1800) // 3600 + 1) * 3600 + 1800
    while not is_backup_hour(tick, hour=hour):
        tick += 3600
    return datetime.fromtimestamp(tick, tz=UTC)


# Procrastinate reads a cron in UTC, and the hour is server time (audit, operations #7):
# a tick at half past every hour, and the job acts only in BRIEVIE_BACKUP_HOUR (default 2
# in the night).
@app.periodic(cron="30 * * * *")
# Only the worker of this queue defers it (apps.common.periodic); the queueing lock keeps at
# most one waiting.
@app.task(name="nightly_backup", queue=QUEUE, queueing_lock="nightly_backup")
def nightly_backup(timestamp: int) -> None:
    """Ask for the night's back-up in its hour: only with a destination, and not when one
    finished in the last 20 hours. The back-up itself is the same job `./brievie backup`
    queues."""
    if backup_due(timestamp, now=int(time.time()), hour=settings.BRIEVIE_BACKUP_HOUR):
        schedule.request_nightly()
