"""A job under a queueing lock is deferred without a failing INSERT (one container S 11):
PostgreSQL would log the unique violation as an ERROR line in Brievie's own log."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.common import queueing
from apps.documents import jobs


def defer(lock: str) -> bool:
    return queueing.defer_once(
        lock,
        lambda: jobs.purge_workspace_trash.configure(queueing_lock=lock).defer(workspace_id="a"),
    )


def waiting(lock: str) -> int:
    return ProcrastinateJob.objects.filter(status="todo", queueing_lock=lock).count()


def test_a_second_job_under_the_same_lock_is_not_inserted() -> None:
    lock = "purge-trash-one-container-test"
    assert defer(lock)
    with CaptureQueriesContext(connection) as queries:
        queued = defer(lock)
    assert queued is False
    assert waiting(lock) == 1
    # Only the question was asked: no INSERT, so no unique violation in the server's log.
    assert not any("procrastinate_defer" in q["sql"] or "INSERT" in q["sql"] for q in queries)


def test_a_lock_that_was_taken_between_the_question_and_the_insert_is_still_caught(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = "purge-trash-race-test"
    assert defer(lock)
    monkeypatch.setattr(queueing, "lock_is_waiting", lambda _lock: False)
    assert defer(lock) is False
    assert waiting(lock) == 1


def test_the_purge_deferral_uses_it() -> None:
    from uuid import uuid4

    workspace_id = uuid4()
    jobs.defer_purge(workspace_id)
    with CaptureQueriesContext(connection) as queries:
        jobs.defer_purge(workspace_id)
    assert not any("INSERT" in q["sql"] for q in queries)
