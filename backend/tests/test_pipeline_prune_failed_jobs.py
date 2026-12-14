"""The nightly removal of old failed Procrastinate jobs (audit ops #4)."""

import asyncio
from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock

from procrastinate import JobContext
from procrastinate.contrib.django import app as procrastinate_app

from apps.pipeline import jobs


def test_a_failed_job_is_kept_for_thirty_days() -> None:
    assert timedelta(days=30) == jobs.FAILED_JOB_RETENTION


def test_the_prune_asks_procrastinate_to_delete_old_failed_jobs_of_every_queue() -> None:
    manager = MagicMock()
    manager.delete_old_jobs = AsyncMock()
    context = MagicMock(spec=JobContext)
    context.app = MagicMock()
    context.app.job_manager = manager

    asyncio.run(jobs.prune_failed_jobs(context, 0))

    manager.delete_old_jobs.assert_awaited_once_with(nb_hours=30 * 24, include_failed=True)


def test_the_prune_is_nightly_with_a_queueing_lock() -> None:
    task = procrastinate_app.tasks["prune_failed_jobs"]
    assert task.queue == "pipeline"
    assert task.queueing_lock == "prune_failed_jobs"
    periodic = {
        entry.task.name: entry.cron
        for entry in procrastinate_app.periodic_registry.periodic_tasks.values()
    }
    assert periodic["prune_failed_jobs"] == "50 3 * * *"
