"""The image's health check (`deploy/brievie/health`): what it says about the supervised
services (a dead Caddy, worker, keeper, intake or PostgreSQL) and about a long update
(audit ops #5, #9). The script is loaded as a module; nothing runs, no database is used.
"""

import os
import socket
import threading
from collections.abc import Callable
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType

import pytest

HEALTH = Path(__file__).resolve().parents[2] / "deploy" / "brievie" / "health"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def load() -> ModuleType:
    loader = SourceFileLoader("brievie_health", str(HEALTH))
    spec = spec_from_loader("brievie_health", loader)
    assert spec is not None
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


health = load()
UP = "up (pid 412) 300 seconds, ready 300 seconds"


def test_the_script_only_runs_as_a_script() -> None:
    assert 'if __name__ == "__main__":' in HEALTH.read_text()


@pytest.mark.parametrize("name", ["postgres", "caddy", "worker", "keeper", "intake"])
def test_every_supervised_service_is_judged(name: str) -> None:
    assert name in health.SERVICES


def test_a_running_service_is_fine() -> None:
    assert health.service_problem("caddy", UP) == ""
    # s6-svstat 2.x of s6-overlay 3.2 also prints the process group.
    assert health.service_problem("caddy", "up (pid 167 pgid 167) 288 seconds") == ""
    assert (
        health.service_problem("postgres", "up (pid 103 pgid 103) 298 seconds, ready 298 seconds")
        == ""
    )


@pytest.mark.parametrize(
    "text",
    ["down (exitcode 1) 2 seconds", "down (signal SIGKILL) 40 seconds, ready 0 seconds", "", "x"],
)
def test_a_service_that_is_down_is_a_problem(text: str) -> None:
    assert health.service_problem("worker", text) == "worker is down"


def test_a_service_that_just_restarted_is_a_problem() -> None:
    assert health.service_problem("keeper", "up (pid 9) 1 seconds, ready 1 seconds") == (
        "keeper keeps restarting"
    )
    assert health.service_problem("keeper", "up (pid 9) 5 seconds") == ""


def test_the_first_service_that_fails_is_named() -> None:
    answers = {name: UP for name in health.SERVICES}
    answers["caddy"] = "down (exitcode 2) 3 seconds"
    assert health.services_problem(answers.get) == "caddy is down"
    assert health.services_problem({name: UP for name in health.SERVICES}.get) == ""


def test_without_s6_svstat_nothing_is_judged() -> None:
    assert health.services_problem(lambda name: None) == ""


def test_a_start_that_is_going_on_is_not_judged_before_the_start_period_ends() -> None:
    assert health.progress_verdict("outcome:update", alive=True, age=60.0) == (1, health.STARTING)
    assert health.progress_verdict("", alive=True, age=60.0) == (1, health.STARTING)


def test_a_young_start_between_its_steps_is_still_starting() -> None:
    """0.9.7 test report: a normal first start showed "nothing works on it" for a moment."""
    assert health.progress_verdict("outcome:fresh", alive=False, age=20.0) == (1, health.STARTING)
    assert "wait a minute" in health.STARTING
    assert "nothing works" not in health.STARTING
    _, line = health.progress_verdict("outcome:fresh", alive=False, age=600.0)
    assert "nothing works on it any more" in line
    assert "docker compose logs brievie" in line


def test_a_long_update_stays_healthy_past_the_start_period() -> None:
    code, _ = health.progress_verdict("outcome:update", alive=True, age=3600.0)
    assert code == 0
    code, _ = health.progress_verdict("", alive=True, age=1800.0)
    assert code == 0


def test_an_update_nobody_works_on_is_unhealthy() -> None:
    """init-migrate failed: the state is still an outcome, but nothing is left running."""
    assert health.progress_verdict("outcome:update", alive=False, age=3600.0)[0] == 1
    assert health.progress_verdict("", alive=False, age=3600.0)[0] == 1


def test_an_update_that_takes_a_day_is_unhealthy() -> None:
    assert health.progress_verdict("outcome:update", alive=True, age=7 * 3600.0)[0] == 1


@pytest.mark.parametrize("state", ["refused:jump_too_large", "failed:backup", "failed:check"])
def test_a_refusal_or_a_failure_is_never_healthy(state: str) -> None:
    assert health.progress_verdict(state, alive=True, age=3600.0)[0] == 1


@pytest.mark.parametrize("state", ["refused:jump_too_large", "failed:backup", "failed:check"])
def test_a_refusal_or_a_failure_says_where_the_reason_is(state: str) -> None:
    """Found on a Synology (0.9.3): `brievie: failed:backup` alone sent nobody to the log."""
    _, line = health.progress_verdict(state, alive=True, age=3600.0)
    assert line.startswith(f"brievie: {state}")
    assert "docker compose logs brievie" in line


def test_a_failed_back_up_says_what_failed() -> None:
    _, line = health.progress_verdict("failed:backup", alive=False, age=60.0)
    assert "back-up before the update" in line
    assert "/backup" in line


def test_the_work_alive_is_the_entry_or_a_phase_of_prepare_server() -> None:
    entry = "/opt/venv/bin/python -I /app/deploy/brievie/entry"
    phase = "/opt/venv/bin/python /app/manage.py prepare_server --phase migrate"
    assert health.work_alive([(1, entry)])
    assert health.work_alive([(1, "/package/admin/s6/s6-svscan /run/service"), (88, phase)])
    assert not health.work_alive([(1, "/package/admin/s6/s6-svscan /run/service")])
    assert not health.work_alive([])


def test_the_age_of_the_container_comes_from_pid_1() -> None:
    fields = ["S"] + ["0"] * 18 + ["50000"] + ["0"] * 5
    line = "1 (entry (x)) " + " ".join(fields)
    assert health.container_age(line, uptime=1000.0, ticks=100) == 500.0
    assert health.container_age("", uptime=1000.0, ticks=100) == 0.0


def test_a_worker_without_a_recent_heartbeat_is_a_problem() -> None:
    old = "up (pid 9 pgid 9) 900 seconds, ready 900 seconds"
    assert health.heartbeat_problem(old, 20.0) == ""
    assert health.heartbeat_problem(old, 300.0) == ""
    assert health.heartbeat_problem(old, 301.0) == "the worker's heartbeat is 5 minutes old"
    assert health.heartbeat_problem(old, None) == "the worker has written no heartbeat"


def test_a_young_worker_has_had_no_time_to_beat() -> None:
    young = "up (pid 9) 120 seconds, ready 120 seconds"
    assert health.heartbeat_problem(young, None) == ""
    assert health.heartbeat_problem(young, 9999.0) == ""


def test_a_down_worker_is_left_to_the_service_check() -> None:
    assert health.heartbeat_problem("down (exitcode 1) 2 seconds", None) == ""


def test_the_age_of_the_heartbeat_comes_from_the_file(tmp_path: Path) -> None:
    path = tmp_path / "heartbeat"
    assert health.heartbeat_age(path, now=1000.0) is None
    path.touch()
    os.utime(path, (400, 400))
    assert health.heartbeat_age(path, now=1000.0) == 600.0
    assert health.heartbeat_age(path, now=100.0) == 0.0


def test_caddy_that_does_not_listen_is_a_problem() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    assert health.tls_answers("localhost", port, timeout=1.0) is False


def test_a_listener_that_does_not_speak_tls_is_not_caddy() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)

        def hang_up() -> None:
            connection, _ = server.accept()
            connection.close()

        thread = threading.Thread(target=hang_up, daemon=True)
        thread.start()
        assert health.tls_answers("localhost", server.getsockname()[1], timeout=2.0) is False
        thread.join(timeout=5)


def test_caddys_own_port_is_the_one_inside_the_container() -> None:
    assert health.CADDY_TLS_PORT == 8443


# --- --wait: the image's HEALTHCHECK (0.9.4) ----------------------------------------------


class Clock:
    """A clock that moves only when the check pauses."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def pause(self, seconds: float) -> None:
        self.now += seconds


def looks(*answers: tuple[int, str, str]) -> Callable[[], tuple[int, str, str]]:
    """The answers in turn, the last one for ever."""
    queue = list(answers)

    def look() -> tuple[int, str, str]:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return look


GOING = (1, health.STARTING, health.GOING)
STOPPED = (1, "brievie: failed:backup: ...", health.STOPPED)
DONE = (0, "", health.OK)
NO_API = (1, "brievie: the api does not answer (FileNotFoundError)", health.TROUBLE)


def test_a_start_that_failed_for_good_is_answered_at_once() -> None:
    """Seen on a Synology: `failed:backup` stayed "starting" for ten minutes."""
    clock = Clock()
    assert health.wait(looks(STOPPED), lambda: "", clock, clock.pause) == (1, STOPPED[1])
    assert clock.now == 0.0


def test_a_start_that_works_is_waited_for_and_then_healthy() -> None:
    clock = Clock()
    assert health.wait(looks(GOING, GOING, GOING, DONE), lambda: "", clock, clock.pause) == (0, "")
    assert clock.now == 3.0


def test_a_start_that_works_and_then_fails_is_answered_when_it_fails() -> None:
    clock = Clock()
    code, line = health.wait(looks(GOING, GOING, STOPPED), lambda: "", clock, clock.pause)
    assert (code, line) == (1, STOPPED[1])


def test_the_wait_for_a_start_ends_below_the_timeout_of_the_check() -> None:
    clock = Clock()
    assert health.wait(looks(GOING), lambda: "", clock, clock.pause)[0] == 1
    assert clock.now <= health.GOING_LIMIT_SECONDS + 1
    # The HEALTHCHECK's --timeout (10 minutes) is above the longest wait.
    assert health.GOING_LIMIT_SECONDS + health.TROUBLE_LIMIT_SECONDS < 600


def test_an_api_that_boots_is_waited_for() -> None:
    clock = Clock()
    answers = looks(NO_API, NO_API, NO_API, NO_API, DONE)
    assert health.wait(answers, lambda: "41", clock, clock.pause) == (0, "")


def test_trouble_that_lasts_is_unhealthy_after_the_limit() -> None:
    clock = Clock()
    code, line = health.wait(looks(NO_API), lambda: "41", clock, clock.pause)
    assert (code, line) == NO_API[:2]
    assert health.TROUBLE_LIMIT_SECONDS <= clock.now <= health.TROUBLE_LIMIT_SECONDS + 1


def test_an_api_that_keeps_restarting_is_answered_within_seconds() -> None:
    """Seen in the simulation: an api refusing its settings (brievie.E003) restarted every few
    seconds, and the container said "starting" for ten minutes."""
    clock = Clock()
    pids = iter(["41", "41", "", "57", "57", "", "63"])
    code, line = health.wait(looks(NO_API), lambda: next(pids, "70"), clock, clock.pause)
    assert code == 1
    assert "the api keeps restarting" in line
    assert "docker compose logs brievie" in line
    assert clock.now < 10


def test_the_pid_of_the_api_comes_from_s6_svstat() -> None:
    answers = {"api": "up (pid 412 pgid 412) 3 seconds, ready 3 seconds"}
    assert health.api_pid(answers.get) == "412"
    assert health.api_pid({"api": "down (exitcode 1) 0 seconds"}.get) == ""
    assert health.api_pid(lambda name: None) == ""
