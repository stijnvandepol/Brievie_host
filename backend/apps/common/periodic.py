"""Each worker queues only the periodic jobs of the queues it serves.

Every `procrastinate worker` runs a periodic deferrer, and by default it queues every
periodic job of the app. In the image each process serves its own queues (`worker`
pipeline, `keeper` backup, `courier` outbound and mail, `intake` the scan folder), and
`intake` idles when no scan folder is mounted. Its `scan_folders` job then waited forever,
and every minute each other deferrer hit the unique index of that job's queueing lock: a
PostgreSQL ERROR line in the container's log for something that is not an error.

`on_app_ready` (Procrastinate's `PROCRASTINATE_ON_APP_READY`) reads the worker's own
`--queues` and drops the periodic jobs of the other queues from this process's registry.
A worker on every queue (development) and every process that runs no deferrer keep them
all. Two workers on the same queue still share a periodic job without a doubled job:
Procrastinate's `procrastinate_periodic_defers` keeps one per tick.
"""

import sys
from collections.abc import Sequence

from procrastinate import App
from procrastinate.periodic import PeriodicRegistry

_QUEUES_FLAGS = ("--queues", "-q")


def served_queues(argv: Sequence[str]) -> frozenset[str] | None:
    """The queues a `procrastinate worker` command line names; None for any other process
    and for a worker on every queue (no or an empty `--queues`)."""
    args = list(argv)
    if "procrastinate" not in args or "worker" not in args:
        return None
    after = args[args.index("worker") + 1 :]
    for position, arg in enumerate(after):
        if arg in _QUEUES_FLAGS:
            if position + 1 >= len(after):
                return None
            value = after[position + 1]
        elif arg.startswith("--queues="):
            value = arg.removeprefix("--queues=")
        else:
            continue
        names = frozenset(name.strip() for name in value.split(",") if name.strip())
        return names or None
    return None


def keep_only(registry: PeriodicRegistry, queues: frozenset[str]) -> None:
    """Drop every periodic job whose task runs on another queue."""
    registry.periodic_tasks = {
        key: task for key, task in registry.periodic_tasks.items() if task.task.queue in queues
    }


def on_app_ready(app: App) -> None:
    queues = served_queues(sys.argv)
    if queues is not None:
        keep_only(app.periodic_registry, queues)


__all__ = ["keep_only", "on_app_ready", "served_queues"]
