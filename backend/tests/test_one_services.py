"""The services of the brievie image (spec S 3.3, 3.8, 4; one container S 5, 6.4, 7), read as text.

Every run script is a few lines: a umask, the working directory and `run-as <process>`, which
replaces the environment by the process's own and takes its uid, gid and groups from
`apps.common.ids` (T3's `entry.become`, the plan's `env -i`). What they do when they run is
proven by the CI jobs `one-stack`, `one-oldest` and `two-scan`.
"""

import os
import re
import signal
import subprocess
import time
from pathlib import Path

import pytest

from apps.common import ids

ROOT = Path(__file__).resolve().parents[2]
BRIEVIE = ROOT / "deploy" / "brievie"
SERVICES = BRIEVIE / "s6-rc.d"
DOCKERFILE = (ROOT / "deploy" / "Dockerfile.brievie").read_text()
LONGRUNS = (
    "api",
    "worker",
    "intake",
    "courier",
    "keeper",
    "caddy",
    "publish",
    "parser",
    "postgres",
)
ONESHOTS = ("init-migrate",)
# A service whose process has another name (T7: the migrations are `init`'s).
PROCESS_OF = {"init-migrate": "init"}
# The processes that write or read the documents tree (spec S 3.3: umask 0007).
DATA_PROCESSES = ("api", "worker", "intake", "courier", "keeper")


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def run(name: str) -> str:
    return (SERVICES / name / "run").read_text()


def code(text: str) -> list[str]:
    return [line for line in text.splitlines() if line and not line.startswith("#")]


def depends(name: str) -> set[str]:
    return {p.name for p in (SERVICES / name / "dependencies.d").iterdir()}


def test_the_services_are_the_processes_and_the_probes_are_gone() -> None:
    assert sorted(p.name for p in SERVICES.iterdir()) == sorted((*LONGRUNS, *ONESHOTS))
    assert not (BRIEVIE / "probe").exists()
    contents = BRIEVIE / "user-bundles.d" / "user" / "contents.d"
    assert sorted(p.name for p in contents.iterdir()) == sorted((*LONGRUNS, *ONESHOTS))


@pytest.mark.parametrize("name", [*LONGRUNS, *ONESHOTS])
def test_every_service_has_a_type_and_a_short_run_script(name: str) -> None:
    kind = "oneshot" if name in ONESHOTS else "longrun"
    assert (SERVICES / name / "type").read_text() == f"{kind}\n"
    script = SERVICES / name / "run"
    assert script.stat().st_mode & 0o111, name
    assert run(name).startswith("#!/bin/sh -e\n"), name
    assert len(run(name).splitlines()) <= 25, name


@pytest.mark.parametrize("name", [*LONGRUNS, *ONESHOTS])
def test_every_run_script_becomes_its_process_and_names_no_number(name: str) -> None:
    lines = code(run(name))
    if name == "postgres":
        # Wrapped by s6-notifyoncheck, which comes first (see the tests of the postgres service).
        assert "run-as postgres " in lines[-1]
        return
    process = lines[-1].split()[2] if len(lines[-1].split()) > 2 else ""
    assert lines[-1].startswith(f"exec /app/deploy/brievie/run-as {process} "), name
    assert process in ids.PROCESSES, name
    assert process != "entry", name
    # publish is the caddy uid with the authority group: its own row of the table.
    assert process == PROCESS_OF.get(name, name), name
    # The uid, gid and groups come from apps.common.ids through run-as, never a literal here.
    assert not re.search(r"\b(999|100[01]\d)\b", "\n".join(lines)), name
    assert not re.search(r"(-u|-g|-G|--user|--group)\s+\d", "\n".join(lines)), name
    assert "s6-applyuidgid" not in run(name), name
    assert "s6-setuidgid" not in run(name), name


def test_a_oneshot_runs_its_run_script() -> None:
    for name in ONESHOTS:
        assert (SERVICES / name / "up").read_text() == f"/etc/s6-overlay/s6-rc.d/{name}/run\n"


@pytest.mark.parametrize("name", DATA_PROCESSES)
def test_the_documents_writers_and_the_keeper_use_umask_0007(name: str) -> None:
    assert "umask 0007" in code(run(name))


def test_the_order_init_first_caddy_after_the_api() -> None:
    for name in LONGRUNS:
        if name == "postgres":
            continue
        assert {"base", "init-migrate"} <= depends(name), name
        assert "init" not in depends(name), name
    assert depends("postgres") == {"base"}
    assert depends("init-migrate") == {"base", "postgres"}
    assert "api" in depends("caddy")
    assert "caddy" in depends("publish")


def test_the_api_listens_on_its_socket_only() -> None:
    text = run("api")
    assert "--bind unix:/run/brievie/api/api.sock" in text
    assert "0.0.0.0" not in text  # noqa: S104 (the text must not bind it)
    assert ":8000" not in text
    # gunicorn chowns its socket to its own uid and gid after the bind, so the directory
    # (api:web 0750, made by entry) is what lets only Caddy in; the socket itself is 0666.
    assert "--umask 0o111" in text
    # As the image's CMD: the master key is checked and the setup token prepared first; a
    # new code at every start while nobody set Brievie up (a new container has an empty log).
    assert (
        "python manage.py check_master_key && python manage.py prepare_setup_token --at-start "
        "&& exec "
        "gunicorn --config python:brievie.gunicorn_config brievie.wsgi:application" in text
    )
    for option in ("--workers 2", "--worker-class gthread", "--threads 4", "--timeout 120"):
        assert option in text, option


@pytest.mark.parametrize(
    ("name", "queue", "checks_key"),
    [
        ("worker", "pipeline", True),
        ("intake", "intake", True),
        # Export-integration S 5.1: the outgoing calls and the mail rounds, off the worker.
        ("courier", "outbound,mail", True),
        ("keeper", "backup", False),
    ],
)
def test_each_queue_has_its_process(name: str, queue: str, checks_key: bool) -> None:
    text = run(name)
    assert f"python manage.py procrastinate worker --queues {queue}" in text
    assert ("python manage.py check_master_key" in text) is checks_key


def test_only_the_worker_beats_for_the_health_check() -> None:
    assert "exec env BRIEVIE_WORKER_HEARTBEAT=1 python manage.py procrastinate worker" in run(
        "worker"
    )
    for name in ("intake", "keeper", "api"):
        assert "BRIEVIE_WORKER_HEARTBEAT" not in run(name)


@pytest.mark.parametrize("name", ["worker", "intake", "keeper"])
def test_a_finished_job_is_deleted_and_a_failed_one_kept(name: str) -> None:
    """Audit ops #4: Procrastinate keeps every job row. `successful` drops the ones that
    ended well (the minute and five-minute periodic jobs would add ~800k rows a year); a
    failed job stays for diagnosis."""
    text = run(name)
    assert "--delete-jobs successful" in text
    assert "--delete-jobs always" not in text
    assert "--delete-jobs never" not in text


def test_caddy_runs_the_repositorys_caddyfile_as_itself() -> None:
    text = run("caddy")
    assert "/usr/bin/caddy run --config /etc/caddy/Caddyfile --adapter caddyfile" in text


def test_publish_runs_the_proxy_images_script() -> None:
    assert "/bin/sh /etc/caddy/publish-root.sh" in run("publish")
    assert "COPY deploy/caddy-publish-root.sh /etc/caddy/publish-root.sh" in DOCKERFILE


def test_init_migrate_runs_the_migrate_phase_only() -> None:
    """T7: entry ran the check (it waited for PostgreSQL) and the back-up; the one-shot
    migrates, records and thaws, and fails at once on a refused or failed start."""
    text = run("init-migrate")
    assert "pg_isready" not in text
    assert code(text)[-1] == (
        "exec /app/deploy/brievie/run-as init /opt/venv/bin/python manage.py prepare_server "
        "--phase migrate"
    )


def test_no_service_sleeps_as_a_one_shot() -> None:
    """A refused start: the one-shot ends at once (`become`), so s6 and `docker stop` are
    never held up by it; the supervisor alone keeps the container up (no CMD)."""
    assert "sleep" not in run("init-migrate")
    assert "S6_BEHAVIOUR_IF_STAGE2_FAILS=0" in DOCKERFILE
    assert "CMD []" in DOCKERFILE


def test_the_image_has_a_health_check_through_the_socket() -> None:
    assert (
        "HEALTHCHECK --interval=15s --timeout=10m --retries=2 "
        'CMD ["/app/deploy/brievie/health", "--wait"]' in re.sub(r"\\\n\s*", "", DOCKERFILE)
    )
    # The port Brievie serves on, not the old 8000 of the api (Synology test of 0.9.8).
    assert "EXPOSE 8443" in DOCKERFILE
    health = BRIEVIE / "health"
    assert health.stat().st_mode & 0o111
    text = health.read_text()
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert "/api/v1/health" in text
    assert "/run/brievie/api/api.sock" in text
    # Caddy's uid asks, as Caddy would; root only reads the api's Host first.
    assert "ids.CADDY" in text
    assert "ids.WEB_GID" in text
    assert "read_state" in text
    # Healthy only once init-migrate wrote `ready` (T7): an outcome is a start still going.
    assert "READY" in text
    assert "STATE_OK" not in text
    # Audit ops #5: the supervised services too (the behaviour is in test_one_health.py).
    assert "s6-svstat" in text


def test_the_supervisor_waits_for_the_services_without_a_time_limit() -> None:
    # s6-overlay gives up starting services after S6_CMD_WAIT_FOR_SERVICES_MAXTIME; the
    # migrations of `init` may take longer than any fixed time.
    env = " ".join(line for line in DOCKERFILE.splitlines() if "S6_CMD_WAIT" in line)
    assert "S6_CMD_WAIT_FOR_SERVICES_MAXTIME=0" in env


def test_fresh_volumes_get_each_processs_owner_from_the_image() -> None:
    """A named volume starts as a copy of the image's directory. Until the ownership pass
    (T4) runs, a first start must already find these owners (the same as its PLAN)."""
    text = re.sub(r"\\\n\s*", " ", DOCKERFILE)
    for path, owner, mode in (
        ("/vault", "0:0", "0700"),
        ("/var/lib/postgresql", "$POSTGRES:$POSTGRES", "0700"),
        ("/caddy-data", "$CADDY:$CADDY", "0700"),
        ("/data/authority", "$CADDY:$AUTHORITY_GID", "2750"),
        ("/data/backup-config", "$KEEPER:$KEEPER", "0700"),
        ("/update-backup", "$KEEPER:$KEEPER", "0700"),
        ("/data/documents", "$API:$DATA_GID", "2770"),
    ):
        assert f"own {path} {owner} {mode}" in text, path


def test_publish_copies_the_root_for_the_api_and_the_authority_for_the_keeper(
    tmp_path: Path,
) -> None:
    """The real script, as the two-container image runs it (no Caddy of its own), on
    directories under tmp_path with the test's own uid and gid as the owner."""
    pki = tmp_path / "pki"
    pki.mkdir()
    for name in ("root.crt", "root.key", "intermediate.crt", "intermediate.key"):
        (pki / name).write_text(f"{name}\n")
    (tmp_path / "ca").mkdir()
    publish = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "BRIEVIE_PUBLISH_PKI": str(pki),
        "BRIEVIE_PUBLISH_CA": str(tmp_path / "ca"),
        "BRIEVIE_PUBLISH_AUTHORITY": str(tmp_path / "authority"),
        "BRIEVIE_PUBLISH_OWNER": f"{os.getuid()}:{os.getgid()}",
        "BRIEVIE_PUBLISH_FILE_MODE": "0640",
        "BRIEVIE_PUBLISH_DIRECTORY_MODE": "0750",
        "BRIEVIE_PUBLISH_RUN_CADDY": "false",
    }
    script = ROOT / "deploy" / "caddy-publish-root.sh"
    process = subprocess.Popen(["/bin/sh", str(script)], env=publish)  # noqa: S603
    try:
        deadline = time.monotonic() + 20
        last = tmp_path / "authority" / "intermediate.key"
        while time.monotonic() < deadline and not (
            last.exists() and (tmp_path / "ca" / "root.crt").exists()
        ):
            time.sleep(0.2)
    finally:
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 0
    assert (tmp_path / "ca" / "root.crt").read_text() == "root.crt\n"
    assert (tmp_path / "ca" / "root.crt").stat().st_mode & 0o777 == 0o644
    assert not (tmp_path / "ca" / "root.key").exists()
    authority = tmp_path / "authority"
    assert authority.stat().st_mode & 0o7777 == 0o750
    for name in ("root.crt", "root.key", "intermediate.crt", "intermediate.key"):
        assert (authority / name).read_text() == f"{name}\n"
        assert (authority / name).stat().st_mode & 0o777 == 0o640, name
    assert not list(authority.glob("*.tmp"))


TIMEOUTS = {
    "worker": 60000,
    "keeper": 60000,
    "postgres": 25000,
    "api": 10000,
    "intake": 10000,
    "courier": 10000,
    "parser": 10000,
    "caddy": 10000,
    "publish": 10000,
}


@pytest.mark.parametrize("name", LONGRUNS)
def test_every_service_has_timeout_kill(name: str) -> None:
    """S 7 (ruling D10): s6-supervise's SIGKILL comes from `timeout-kill`, in ms."""
    assert (SERVICES / name / "timeout-kill").read_text() == f"{TIMEOUTS[name]}\n"
    assert set(TIMEOUTS) == set(LONGRUNS)
    assert not (SERVICES / "init-migrate" / "timeout-kill").exists()


def test_postgres_down_signal_is_sigint() -> None:
    assert (SERVICES / "postgres" / "down-signal").read_text().strip() == "SIGINT"
    for name in LONGRUNS:
        if name != "postgres":
            assert not (SERVICES / name / "down-signal").exists(), name


@pytest.mark.parametrize("name", ["init-migrate", "api", "worker", "intake", "courier", "keeper"])
def test_db_clients_depend_on_postgres(name: str) -> None:
    assert "postgres" in depends(name)


@pytest.mark.parametrize("name", ["parser", "caddy", "publish"])
def test_the_others_reach_postgres_only_through_init_migrate(name: str) -> None:
    assert "postgres" not in depends(name)
    assert "init-migrate" in depends(name)


def test_postgres_is_in_the_user_bundle_and_the_image_has_no_proof_tree() -> None:
    contents = BRIEVIE / "user-bundles.d" / "user" / "contents.d"
    assert (contents / "postgres").exists()
    assert not (BRIEVIE / "proof").exists()


def test_postgres_readiness_is_a_check_as_uid_999() -> None:
    assert (SERVICES / "postgres" / "notification-fd").read_text().strip() == "3"
    check = SERVICES / "postgres" / "data" / "check"
    assert check.stat().st_mode & 0o111
    text = check.read_text()
    assert 's6-applyuidgid -u "$POSTGRES" -g "$POSTGRES" -G "$POSTGRES"' in text
    assert ". /app/deploy/brievie/ids" in text
    assert "999" not in text
    assert "pg_isready -q -h /run/postgresql" in text
    # An idle start (refused, failed) is ready at once, so init-migrate can end it.
    assert "exit 0" in text
    assert "outcome:* | ready" in text


def test_postgres_run_execs_postmaster() -> None:
    """notifyoncheck first (as root, so the checker never holds the lock), then run-as,
    which becomes uid 999, takes the lock and execs the postmaster (entry.exec_database)."""
    lines = code(run("postgres"))
    assert len(lines) == 1
    words = lines[0].split()
    assert words[:2] == ["exec", "/command/s6-notifyoncheck"]
    assert words.index("/app/deploy/brievie/run-as") > words.index("-d")
    assert words[words.index("-n") + 1] == "0"  # unlimited tries
    assert words[words.index("/app/deploy/brievie/run-as") + 1] == "postgres"
    assert "cd " not in run("postgres")  # notifyoncheck reads ./notification-fd and ./data/check
