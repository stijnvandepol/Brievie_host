"""Background jobs (Procrastinate). Thin: arguments are ids, the work is in `steps`."""

import logging
from collections.abc import Callable
from datetime import timedelta
from uuid import UUID

from django.utils import timezone
from procrastinate import JobContext, RetryStrategy
from procrastinate.contrib.django import app
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.documents.models import LIVE, Document
from apps.pipeline import send_log
from apps.pipeline.errors import PermanentError, PostponedError, RetryableError
from apps.pipeline.steps import mark_failed, run_pipeline
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace

logger = logging.getLogger(__name__)

QUEUE = "pipeline"
MAX_ATTEMPTS = 3
# Longer than a job with all its retries can take: an uploaded file takes up to
# BRIEVIE_FILE_PROCESSING_SECONDS (10 minutes) for rendering and OCR before the AI call.
ABANDONED_AFTER = timedelta(minutes=45)
# The workers delete a finished job at once (`--delete-jobs successful`); a failed one stays
# for diagnosis this long, then `prune_failed_jobs` removes it (audit ops #4).
FAILED_JOB_RETENTION = timedelta(days=30)

Runner = Callable[[UUID, UUID], None]


def process(workspace_id: UUID, document_id: UUID) -> None:
    """An uploaded file gets its pages first (`apps.intake.prepare`, a no-op for an app
    scan and for a retry after the pages exist), then the pipeline."""
    # Late: apps.intake imports apps.documents.intake, which queues through this module.
    from apps.intake.prepare import prepare_document

    prepare_document(workspace_id, document_id)
    run_pipeline(workspace_id, document_id)


def run_job(workspace_id: UUID, document_id: UUID, *, attempts: int, run: Runner = process) -> None:
    """Run the pipeline and make sure the document never stays in `processing`.

    `attempts` is the number of earlier attempts. A retryable error is raised again
    (the queue retries) until the last attempt; then, and for any other failure, the
    document is marked failed with a code. A postponed one (the parser is away) leaves
    the document `processing` on the last attempt, for `requeue_abandoned_documents`.
    """
    try:
        run(workspace_id, document_id)
    except PostponedError as exc:
        if attempts + 1 < MAX_ATTEMPTS:
            raise
        # Not the letter's fault: it stays `processing` and is queued again later.
        logger.warning("Processing of %s postponed: %s", document_id, exc.code)
    except RetryableError as exc:
        if attempts + 1 < MAX_ATTEMPTS:
            raise
        mark_failed(workspace_id, document_id, exc.code)
    except PermanentError as exc:
        mark_failed(workspace_id, document_id, exc.code)
    except Exception as exc:  # noqa: BLE001 - any failure must end in a visible status
        # The type only: an exception message may quote the document.
        logger.error("Unexpected %s while processing %s", type(exc).__name__, document_id)
        mark_failed(workspace_id, document_id, "internal_error")


@app.task(
    name="process_document",
    queue=QUEUE,
    pass_context=True,
    # Waits 10 s, then 100 s.
    retry=RetryStrategy(
        max_attempts=MAX_ATTEMPTS, exponential_wait=10, retry_exceptions=[RetryableError]
    ),
)
def process_document(context: JobContext, *, workspace_id: str, document_id: str) -> None:
    run_job(UUID(workspace_id), UUID(document_id), attempts=context.job.attempts)


def defer_processing(*, workspace_id: UUID, document_id: UUID) -> None:
    """Queue the pipeline for a document, inside the caller's transaction."""
    process_document.defer(workspace_id=str(workspace_id), document_id=str(document_id))


@app.periodic(cron="*/5 * * * *")
@app.task(name="retry_stalled_jobs", queue=QUEUE, pass_context=True)
async def retry_stalled_jobs(context: JobContext, timestamp: int) -> None:
    """Give jobs of a worker that died back to the queue, so no document hangs."""
    for job in await context.app.job_manager.get_stalled_jobs(queue=QUEUE):
        await context.app.job_manager.retry_job(job)


def requeue_abandoned_documents() -> int:
    """Queue documents again that are `processing` without a waiting or running job.

    That happens when recording a failure itself failed (the database went away):
    the job is over and nothing else would ever move the document. Returns how many
    were queued.
    """
    stale_before = timezone.now() - ABANDONED_AFTER
    queued = 0
    for workspace_id in Workspace.objects.values_list("id", flat=True):
        with workspace_context(workspace_id, actor=SYSTEM):
            stale = Document.objects.filter(
                LIVE, status=Document.Status.PROCESSING, updated_at__lt=stale_before
            ).values_list("id", flat=True)
            for document_id in stale:
                if has_live_job(document_id):
                    continue
                defer_processing(workspace_id=workspace_id, document_id=document_id)
                queued += 1
    if queued:
        logger.warning("Queued %d abandoned documents again", queued)
    return queued


def has_live_job(document_id: UUID) -> bool:
    """A `process_document` job for the letter waits or runs."""
    return ProcrastinateJob.objects.filter(
        task_name="process_document",
        status__in=["todo", "doing"],
        args__document_id=str(document_id),
    ).exists()


@app.periodic(cron="*/5 * * * *")
@app.task(name="requeue_abandoned_documents", queue=QUEUE)
def requeue_abandoned_documents_job(timestamp: int) -> None:
    requeue_abandoned_documents()


@app.periodic(cron="50 3 * * *")
# Only the worker of this queue defers it (apps.common.periodic); the queueing lock keeps at
# most one waiting.
@app.task(
    name="prune_failed_jobs",
    queue=QUEUE,
    pass_context=True,
    queueing_lock="prune_failed_jobs",
)
async def prune_failed_jobs(context: JobContext, timestamp: int) -> None:
    """Remove failed jobs (of every queue) that failed more than `FAILED_JOB_RETENTION` ago,
    through Procrastinate's own deletion; finished and waiting jobs are not touched."""
    await context.app.job_manager.delete_old_jobs(
        nb_hours=int(FAILED_JOB_RETENTION.total_seconds() // 3600), include_failed=True
    )


@app.periodic(cron="27 3 * * *")
# Only the worker of this queue defers it (apps.common.periodic); the queueing lock keeps at
# most one waiting.
@app.task(name="purge_ai_request_log", queue=QUEUE, queueing_lock="purge_ai_request_log")
def purge_ai_request_log(timestamp: int) -> None:
    """Remove the AI send log's rows older than `send_log.RETENTION_DAYS`."""
    send_log.purge_expired()
