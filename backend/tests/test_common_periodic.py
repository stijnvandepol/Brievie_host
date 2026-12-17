"""Each worker queues only the periodic jobs of the queues it serves (apps.common.periodic).

Every `procrastinate worker` runs a periodic deferrer. Before, each deferred every periodic
job, also those of the `intake` queue, whose worker idles when no scan folder is mounted: the
first `scan_folders` job then waited forever, and every minute each deferrer hit the unique
index of its queueing lock (a PostgreSQL ERROR line in the container's log).
"""

import re
from pathlib import Path

import pytest
from procrastinate.contrib.django import app

from apps.common import periodic

ROOT = Path(__file__).resolve().parents[2]
S6 = ROOT / "deploy" / "brievie" / "s6-rc.d"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: no database is used here."""


@pytest.mark.parametrize(
    ("argv", "queues"),
    [
        (["manage.py", "procrastinate", "worker", "--queues", "pipeline"], {"pipeline"}),
        (
            ["manage.py", "procrastinate", "worker", "--queues", "outbound,mail"],
            {"outbound", "mail"},
        ),
        (["manage.py", "procrastinate", "worker", "--queues=backup", "--delete-jobs"], {"backup"}),
        (["manage.py", "procrastinate", "worker", "-q", " intake , "], {"intake"}),
    ],
)
def test_the_queues_of_a_worker_are_read_from_its_command_line(
    argv: list[str], queues: set[str]
) -> None:
    assert periodic.served_queues(argv) == frozenset(queues)


@pytest.mark.parametrize(
    "argv",
    [
        ["manage.py", "procrastinate", "worker"],
        ["manage.py", "procrastinate", "worker", "--queues", ""],
        ["manage.py", "procrastinate", "worker", "--queues"],
        ["manage.py", "runserver"],
        ["gunicorn", "brievie.wsgi:application"],
        ["manage.py", "procrastinate", "defer", "scan_folders"],
        [],
    ],
)
def test_every_other_process_keeps_every_periodic_job(argv: list[str]) -> None:
    """A worker on every queue (development) and a process that runs no deferrer change
    nothing."""
    assert periodic.served_queues(argv) is None


def test_only_the_periodic_jobs_of_the_served_queues_stay() -> None:
    registry = app.periodic_registry
    before = dict(registry.periodic_tasks)
    try:
        periodic.keep_only(registry, frozenset({"pipeline"}))
        kept = {task.task.queue for task in registry.periodic_tasks.values()}
        assert kept == {"pipeline"}
        assert len(registry.periodic_tasks) < len(before)
    finally:
        registry.periodic_tasks = before


def test_scan_folders_is_queued_by_the_intake_worker_only() -> None:
    tasks = app.periodic_registry.periodic_tasks.values()
    queues = {task.task.name: task.task.queue for task in tasks}
    assert queues["scan_folders"] == "intake"
    assert queues["retry_stalled_intake_jobs"] == "intake"


def test_every_periodic_job_has_a_worker_in_the_image() -> None:
    """Each queue of a periodic job is served by one of the image's workers, so pruning never
    leaves a periodic job without the process that queues it."""
    served: set[str] = set()
    for run in S6.glob("*/run"):
        found = re.search(r"procrastinate worker --queues ([\w,]+)", run.read_text())
        if found:
            served |= set(found.group(1).split(","))
    queues = {task.task.queue for task in app.periodic_registry.periodic_tasks.values()}
    assert queues <= served, queues - served


def test_the_hook_is_procrastinates() -> None:
    from django.conf import settings

    assert settings.PROCRASTINATE_ON_APP_READY == "apps.common.periodic.on_app_ready"


def test_the_registration_lines_are_quiet() -> None:
    """Each Python process logged one INFO line per periodic job at import (hundreds per start);
    the worker's own job lines stay."""
    from brievie.settings import LOGGING

    loggers = LOGGING["loggers"]
    assert isinstance(loggers, dict)
    assert loggers["procrastinate.periodic"]["level"] == "WARNING"
    assert loggers["procrastinate.blueprints"]["level"] == "WARNING"
    assert "procrastinate.worker" not in loggers
