"""The worker's heartbeat file (`apps.common.heartbeat`); files in tmp_path only."""

import os
import threading
from pathlib import Path

import pytest

from apps.common import heartbeat


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_a_beat_makes_and_refreshes_the_file(tmp_path: Path) -> None:
    path = tmp_path / "heartbeat"
    assert heartbeat.beat(path) is True
    os.utime(path, (1000, 1000))
    assert heartbeat.beat(path) is True
    assert path.stat().st_mtime > 1000


def test_a_beat_without_its_directory_is_no_error(tmp_path: Path) -> None:
    assert heartbeat.beat(tmp_path / "missing" / "heartbeat") is False


def test_the_thread_beats_until_it_is_stopped(tmp_path: Path) -> None:
    path = tmp_path / "heartbeat"
    stop = threading.Event()
    thread = heartbeat.start(path, interval=0.01, stop=stop)
    assert thread.daemon
    for _ in range(300):
        if path.exists():
            break
        stop.wait(0.01)
    assert path.exists()
    stop.set()
    thread.join(timeout=5)
    assert not thread.is_alive()


@pytest.mark.parametrize("environ", [{}, {"BRIEVIE_WORKER_HEARTBEAT": "0"}, {"OTHER": "1"}])
def test_it_stays_off_unless_the_run_script_asks(environ: dict[str, str]) -> None:
    assert heartbeat.start_if_enabled(environ) is None


def test_it_starts_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[bool] = []
    sentinel = threading.Thread()

    def fake_start() -> threading.Thread:
        started.append(True)
        return sentinel

    monkeypatch.setattr(heartbeat, "start", fake_start)
    assert heartbeat.start_if_enabled({"BRIEVIE_WORKER_HEARTBEAT": "1"}) is sentinel
    assert started == [True]
