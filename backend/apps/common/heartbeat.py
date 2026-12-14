"""The worker's heartbeat: a file whose modification time says the worker process lives.

The image's health check (`deploy/brievie/health`, audit ops #5) reads it. A thread of the
worker process touches it, not a Procrastinate job: the worker runs one job at a time, and a
letter's OCR may take ten minutes, during which a queued heartbeat job would wait and the
container would look dead. It is on only where the run script asks for it
(`BRIEVIE_WORKER_HEARTBEAT=1`), so tests and the api never start it.
"""

import threading
from collections.abc import Mapping
from pathlib import Path

# A directory of the worker's own (`entry.RUN_DIRECTORIES`); root, the health check, reads it.
HEARTBEAT_FILE = Path("/run/brievie/worker-state/heartbeat")
INTERVAL_SECONDS = 30.0
ENABLE_VARIABLE = "BRIEVIE_WORKER_HEARTBEAT"


def beat(path: Path = HEARTBEAT_FILE) -> bool:
    """Touch the file; False when it cannot be (no directory: not in the container)."""
    try:
        path.touch(mode=0o600)
    except OSError:
        return False
    return True


def start(
    path: Path = HEARTBEAT_FILE,
    interval: float = INTERVAL_SECONDS,
    stop: threading.Event | None = None,
) -> threading.Thread:
    """Beat now and then every `interval` seconds, in a daemon thread, until `stop` is set."""
    done = stop if stop is not None else threading.Event()

    def loop() -> None:
        while True:
            beat(path)
            if done.wait(interval):
                return

    thread = threading.Thread(target=loop, name="worker-heartbeat", daemon=True)
    thread.start()
    return thread


def start_if_enabled(environ: Mapping[str, str]) -> threading.Thread | None:
    if environ.get(ENABLE_VARIABLE) != "1":
        return None
    return start()
