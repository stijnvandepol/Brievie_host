"""Defer a job under a queueing lock without a failing INSERT (one container S 11).

Procrastinate refuses a second waiting job with the same `queueing_lock` by letting a
unique index fail, and PostgreSQL writes that failure to its log as an ERROR line. In the
one-container form that is Brievie's own log, so the places that defer under a lock ask
first whether one is waiting. A job queued between the question and the INSERT still ends
in `AlreadyEnqueued`, which is caught as before (and then logs one line, rarely).
"""

from collections.abc import Callable

from django.db import transaction
from procrastinate.contrib.django.models import ProcrastinateJob
from procrastinate.exceptions import AlreadyEnqueued


def lock_is_waiting(queueing_lock: str) -> bool:
    return ProcrastinateJob.objects.filter(status="todo", queueing_lock=queueing_lock).exists()


def defer_once(queueing_lock: str, defer: Callable[[], object]) -> bool:
    """True when `defer` queued the job, False when one with this lock already waits.
    `defer` is the whole call, for instance `lambda: task.configure(queueing_lock=lock).defer(
    ...)`. The savepoint keeps a refused insert from aborting the caller's transaction."""
    if lock_is_waiting(queueing_lock):
        return False
    try:
        with transaction.atomic():
            defer()
    except AlreadyEnqueued:
        return False
    return True


__all__ = ["defer_once", "lock_is_waiting"]
