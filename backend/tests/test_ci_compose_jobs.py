"""The CI jobs of the one-container install, read as text (they run only on a runner)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
SCRIPT = (ROOT / ".github" / "scripts" / "compose-secrets-check.sh").read_text()
JOBS = (
    "one-stack",
    "one-oldest",
    "one-restore",
    "one-update",
    "one-scan",
    "one-switch",
    "one-orphan",
    "one-adopt",
    "one-restart",
    "one-shutdown",
    "one-parser",
)
ONE_JOBS = ("one-stack", "one-oldest", "one-update", "one-scan", "one-restart", "one-shutdown")


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def job(name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^  # |\Z)", CI, re.M | re.S)
    assert match, name
    return match.group(0)


@pytest.mark.parametrize("name", JOBS)
def test_a_compose_job_runs_only_on_code_and_on_a_github_runner(name: str) -> None:
    block = job(name)
    header = block.split("steps:", 1)[0]
    assert "!= 'schedule'" in header
    assert "timeout-minutes:" in header
    assert "permissions:" not in header  # the workflow's contents: read
    first_step = block.split("steps:", 1)[1]
    assert first_step.index('test "$RUNNER_ENVIRONMENT" = github-hosted') < first_step.index(
        "docker"
    )


@pytest.mark.parametrize("name", JOBS)
def test_a_compose_job_always_removes_its_volumes_at_the_end(name: str) -> None:
    block = job(name)
    stop = block.rsplit("- name: Stop", 1)[1]
    assert "if: always()" in stop
    assert "down --volumes" in stop


@pytest.mark.parametrize("name", ONE_JOBS)
def test_the_one_container_jobs_start_from_the_users_file(name: str) -> None:
    """Task 9: the user's file of S 12.1 under ci.override.yml (the image of this commit, the
    names served); one service, the job waits for brievie's own health check."""
    block = job(name)
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    assert "ci.one.yml" not in block
    assert "deploy/compose/" not in block
    assert ".github/scripts/one-check.sh healthy" in block
    assert "--wait" not in block
    assert "two-check.sh" not in block


def test_one_stack_runs_the_files_own_port_end_to_end() -> None:
    """S 12.1 (review I3): a new install told 8443, asked at https://localhost:8443: the
    sign-in and the sheet with that origin, an origin without the port refused, the QR code,
    the routes. Constraint 8 (review M1): no peer failure for root in the log."""
    block = job("one-stack")
    step = block[block.index("- name: The file's own port 8443") :]
    assert 'BRIEVIE_HTTPS_PORT: "8443"' in step
    assert 'WEB_PORT: "8443"' in step
    assert "down --volumes" in step.split("recovery-sheet-check.sh", 1)[0]
    assert "https://localhost:8443/api/v1/health" in step
    assert "recovery-sheet-check.sh 200" in step
    assert 'test "$(pair https://localhost)" = 403' in step
    assert 'index("https://localhost:8443")' in step
    assert "routes-check.sh listeners" in step
    assert 'routes-check.sh session "$jar"' in step
    assert 'Peer authentication failed for user "root"' in block


def test_the_oldest_compose_runs_the_one_container_file_and_its_stop() -> None:
    block = job("one-oldest")
    assert "OLDEST_COMPOSE: v2.20.2" in block
    assert re.search(r"OLDEST_COMPOSE_SHA256: [0-9a-f]{64}", block)
    assert "sha256sum --check" in block
    assert "{{.Config.StopTimeout}}" in block
    assert 'ps -q brievie)")" = 100' in block
    # Unplanted here: the user reads the installation code from the log, once.
    assert 'grep -c Installatiecode)" = 1' in block
    # The user's file alone, as pasted, before the CI override is put over it.
    assert "docker compose -f deploy/brievie/docker-compose.yml config --quiet" in block


def test_no_job_writes_a_literal_secret() -> None:
    for name in JOBS:
        # An action pinned by commit and the checksum of the Compose binary are public.
        block = "\n".join(
            line
            for line in job(name).splitlines()
            if "uses:" not in line and "OLDEST_COMPOSE_SHA256" not in line
        )
        assert not re.search(r"[0-9a-f]{40,}", block), name
        assert not re.search(r"(PASSWORD|SECRET_KEY|MASTER_KEY)=[A-Za-z0-9+/]{12,}", block), name


def test_the_one_restore_job_restores_both_forms_of_0_6_0_with_the_printed_lines() -> None:
    """Plan Task 7: a 0.6.0 two-container back-up (the published image and its file) and a
    nine-service one (built from the tag) restore onto the one-container form."""
    from apps.installer.restore_install import RELEASE_COMMAND, restore_commands

    block = job("one-restore")
    assert "made-by: [nine-service, two-0.6.0]" in block
    # Constraint 8 (review M1): the `manage backup_status` one-off's output is read.
    assert 'manage backup_status > "$RUNNER_TEMP/backup-status.log" 2>&1' in block
    assert 'Peer authentication failed for user "root"' in block
    assert 'git worktree add -q "$source" v0.6.0' in block
    assert "/deploy/compose/docker-compose.yml" in block
    assert "--profile admin run --rm admin python manage.py backup" in block
    assert "docker pull ghcr.io/stijnvandepol/brievie:0.6.0" in block
    assert "git show v0.6.0:deploy/brievie/docker-compose.yml" in block
    assert "run-as keeper python manage.py backup_init --allow-same-disk" in block
    # The one-container form, from its own file; the sheet's key is imported first, and no
    # PostgreSQL is started by hand: the restore runs its own server (initdb on a new volume).
    assert "COMPOSE_FILE=deploy/brievie/docker-compose.yml:deploy/brievie/ci.override.yml" in block
    assert "brievie import-keys /import/env" in block
    assert block.index("import-keys") < block.index("restore_install")
    assert "up -d postgres" not in block
    assert "a new database cluster is made" in block
    assert "database-initialised" in block
    # The lines SELFHOST prints, as typed (COMPOSE_FILE names the files).
    for line in restore_commands("", "", layout="one"):
        assert line in block, line
    assert RELEASE_COMMAND in block
    # Same pages, devices and authority after every restore; owners inside every tree.
    assert block.count(".github/scripts/restore-check.sh") >= 4
    assert "! -user 10002" in block
    assert "! -user 10005" in block
    assert "wrong pgdata" in block
    # The keeper backs up again by itself; a restore over a running brievie is refused.
    assert "run-as keeper python manage.py backup" in block
    assert "brievie-manage backup_status" in block
    # The `manage` one-off with its own server, Brievie stopped (SELFHOST's way for it).
    stopped = block[block.index("Restore over the data with the three lines") :]
    manage = stopped.index("docker compose run --rm brievie manage backup_status")
    assert stopped.index("docker compose stop brievie") < manage < stopped.index("up -d")
    assert "draait nog" in block
    assert ".github/scripts/one-check.sh healthy" in block
    assert "two-check.sh" not in block


# --- the secrets check ---


def test_the_secrets_check_has_its_own_selftest_and_never_prints_a_value() -> None:
    assert "selftest" in SCRIPT
    assert 'echo "::add-mask::$value"' in SCRIPT
    assert re.search(r"selftest\) selftest", SCRIPT)
    # Values go into a file of this run and are removed; no `echo "$value"` anywhere.
    assert 'echo "$value"' not in SCRIPT
    assert "trap 'rm -rf" in SCRIPT


def test_the_secrets_check_looks_where_a_secret_could_leak() -> None:
    for place in ("config.txt", "inspect.txt", "processes.txt", "log.txt", "environments.txt"):
        assert place in SCRIPT
    for command in ("$COMPOSE config", "docker inspect", "docker logs", "/cmdline"):
        assert command in SCRIPT


def test_the_secrets_check_keeps_only_the_modes_of_form_one() -> None:
    """Final review I4 cut 1: the nine-service modes went with that form."""
    modes = set(re.findall(r"^([a-z]+)\) ", SCRIPT.split("case ${1:-} in", 1)[1], re.M))
    assert modes == {"one", "selftest"}
    assert "secrets-postgres" not in SCRIPT
    assert "compose-secrets-check.sh two" not in CI


# --- one container S 13.1 (plan Task 9) ---


def test_the_switch_job_moves_both_0_6_0_forms_and_takes_the_printed_way_back() -> None:
    block = job("one-switch")
    assert "from: [two-0.6.0, nine-service]" in block
    assert "docker pull ghcr.io/stijnvandepol/brievie:0.6.0" in block
    # Both legs start from the published 0.6.0 images, never a rebuild of the tag (review I1).
    assert "docker pull ghcr.io/stijnvandepol/brievie-backend:0.6.0" in block
    assert "docker pull ghcr.io/stijnvandepol/brievie-proxy:0.6.0" in block
    assert "Dockerfile.proxy" not in block
    setup = block.split("- name: The 0.6.0 form", 1)[1].split("- name:", 1)[0]
    assert "ci.override.yml" not in setup
    assert "as-version.py 0.7.0" in block
    assert "refused:jump_too_large" in block
    assert "failed:migrate" in block
    moving = block.rsplit("- name: Stop", 1)[0]
    assert "--volumes" not in moving
    back = block[block.index("Take that way back") :]
    assert back.index("database --release") < back.index("$OLD up -d postgres")
    assert back.index("$OLD up -d postgres") < back.index("restore_install pre-update-0.7.0")
    assert "ownership --legacy" in back
    assert "BRIEVIE_BACKUP_DIR=update-backup $OLD --profile admin run --rm admin" in back
    for needle in (
        "no-database-process",
        "brievie: one container",
        "secrets-(postgres|api|keeper|init|intake)",
        '"999:999 700"',
        'Peer authentication failed for user "root"',
        ".github/scripts/restore-check.sh",
        "Was je vorige bestand het bestand met negen diensten",
    ):
        assert needle in block, needle


def test_the_orphan_job_refuses_beside_the_old_postgres_which_then_stops_on_the_claim() -> None:
    block = job("one-orphan")
    assert "refused:old_database_running" in block
    assert "no-database-process" in block
    assert block.index("refused:old_database_running") < block.index("$OLD stop postgres")
    assert 'docker start "$OLDPG"' in block
    assert "FATAL" in block
    assert "/etc/brievie/postgres/claimed" in block


def test_the_adopt_job_refuses_without_keys_and_without_the_version() -> None:
    block = job("one-adopt")
    assert block.index("refused:data_without_keys") < block.index("import-keys /import/env")
    assert block.index("import-keys /import/env") < block.index("refused:adopt_needed")
    assert 'BRIEVIE_ADOPT_VERSION: "0.7.0"' in block
    assert "pre-adopt-0.7.0" in block
    assert "--branch v0.6.0" in block


def test_the_restart_and_shutdown_jobs_cover_their_rows() -> None:
    restart = job("one-restart")
    for needle in ("docker kill", "kill -9", "one-check.sh pollers", "RestartCount", "ci_killed"):
        assert needle in restart, needle
    shutdown = job("one-shutdown")
    for needle in (
        "received fast shutdown request",
        "pre-update-0.7.0",
        "docker.initdb-",
        "Het herstel is onderbroken",
        "{{.State.ExitCode}}",
        # Review I4: the job is seen `doing` at the stop and `succeeded` after; the thaw is
        # read offline between the stop and the next start.
        'test "$status" = doing',
        'test "$status" = succeeded',
        "one-check.sh offline-sql brievie/brievie:ci brievie_pgdata",
        'test "$frozen" = 0',
        'test "$took" -lt 20',
    ):
        assert needle in shutdown, needle


def test_dast_runs_on_the_one_container_stack() -> None:
    block = CI.split("\n  dast:\n", 1)[1].split("\n  # ", 1)[0]
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    assert "init-env.sh" not in block
    assert "deploy/docker-compose.yml" not in block.replace("deploy/brievie/docker-compose.yml", "")


def test_the_moving_jobs_compare_contents_and_loosen_only_the_vault() -> None:
    """Review M2: every file's sha256 is compared in every leg; from the nine-service form only
    the vault's owner and mode (the key step, DECISIONS) and update-backup's root may change."""
    lib = (ROOT / ".github" / "scripts" / "one-move-lib.sh").read_text()
    body = lib[lib.index("volumes_list() {") :].split("\n}\n", 1)[0]
    assert "xargs -0 -r sha256sum" in body
    assert "brievie_secrets) loose=vault" in body
    assert "brievie_update-backup) loose=root" in body
    assert "%P %s" not in body
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text()
    assert "The key step re-owns a nine-service vault before the gate" in decisions


def test_one_gate_digests_every_volume_and_proves_it_sees_a_change() -> None:
    """Review C1: no unquoted glob, no pipe hiding `find`'s failure, a digest that hashed no
    file outside PGDATA fails, and a self-test sees an added document and a changed mode."""
    gate = (ROOT / ".github" / "scripts" / "one-gate.py").read_text()
    assert "-path ./pgdata/18/docker/* " not in gate
    assert "-path './pgdata/18/docker/*'" in gate
    assert "| sort\n" not in gate.split("def files_digest", 1)[1].split("\ndef ", 1)[0]
    assert "the digest hashed no file outside PGDATA" in gate
    assert "digest_self_test(image)" in gate


# A stand-in for docker: `volume ls` prints $FAKE_VOLUMES (one name per word), `run` prints
# one listing line unless the volume is named in $FAKE_EMPTY.
_FAKE_DOCKER = """#!/bin/sh
if [ "$1" = volume ]; then
  for v in $FAKE_VOLUMES; do echo "$v"; done
  exit 0
fi
for word in "$@"; do
  case $word in
    *:/v:ro) volume=${word%%:/v:ro} ;;
  esac
done
cat > /dev/null
case " $FAKE_EMPTY " in
  *" $volume "*) exit 0 ;;
esac
echo "|0:0|755|4096"
"""


def _volumes_list(
    tmp_path: Path, volumes: list[str], empty: str = ""
) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "bin"
    fake.mkdir(parents=True)
    (fake / "docker").write_text(_FAKE_DOCKER)
    (fake / "docker").chmod(0o755)
    lib = ROOT / ".github" / "scripts" / "one-move-lib.sh"
    bash = shutil.which("bash")
    assert bash is not None
    return subprocess.run(  # noqa: S603
        [bash, "-c", f'set -euo pipefail; source "{lib}"; volumes_list'],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": f"{fake}:/usr/bin:/bin",
            "FAKE_VOLUMES": " ".join(volumes),
            "FAKE_EMPTY": empty,
        },
    )


def test_volumes_list_lists_every_volume_of_a_full_project(tmp_path: Path) -> None:
    names = [f"brievie_v{number}" for number in range(8)]
    done = _volumes_list(tmp_path, names)
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("== brievie_v") == len(names)


def test_volumes_list_fails_on_too_few_volumes(tmp_path: Path) -> None:
    """Final review triage: "a refusal changes nothing" must not pass on two empty lists."""
    done = _volumes_list(tmp_path, [])
    assert done.returncode != 0
    assert "fewer than 7" in done.stderr
    assert _volumes_list(tmp_path / "six", [f"brievie_v{n}" for n in range(6)]).returncode != 0


def test_volumes_list_fails_on_a_volume_that_lists_nothing(tmp_path: Path) -> None:
    names = [f"brievie_v{number}" for number in range(8)]
    done = _volumes_list(tmp_path, names, empty="brievie_v3")
    assert done.returncode != 0
    assert "brievie_v3 listed nothing" in done.stderr


# --- Docker's gateway is not home, except where a job says so ---------------------------


def test_the_jobs_trust_the_gateway_and_one_step_proves_it_is_not_home_otherwise() -> None:
    """The runner reaches https://localhost through Docker's gateway. The user's file leaves
    the gateway out of home, so every CI form of it trusts the gateway (the override's default,
    the file the move jobs derive), and one step of one-stack turns that off and asserts the
    public route."""
    override = (ROOT / "deploy" / "brievie" / "ci.override.yml").read_text()
    assert "BRIEVIE_TRUST_DOCKER_GATEWAY: ${BRIEVIE_TRUST_DOCKER_GATEWAY:-true}" in override
    moves = (ROOT / ".github" / "scripts" / "one-move-lib.sh").read_text()
    assert 'BRIEVIE_TRUST_DOCKER_GATEWAY: "true"' in moves
    stack = job("one-stack")
    header = stack.split("steps:", 1)[0]
    assert 'BRIEVIE_TRUST_DOCKER_GATEWAY: "true"' in header
    step = stack[stack.index("- name: With BRIEVIE_TRUST_DOCKER_GATEWAY off") :].split(
        "\n      - name:", 1
    )[0]
    assert 'BRIEVIE_TRUST_DOCKER_GATEWAY: "false"' in step
    assert "routes-check.sh gateway public" in step
    assert "routes-check.sh gateway home" in step
    assert step.index("gateway public") < step.index("gateway home")
    routes = (ROOT / ".github" / "scripts" / "routes-check.sh").read_text()
    assert 'gateway) check_gateway "${2:-}" ;;' in routes
    assert "pair_at_home" in routes.split("check_gateway() {", 1)[1].split("\n}\n", 1)[0]


def test_the_parser_job_reads_through_the_parser_container_on_a_kernel_without_filters() -> None:
    """Design 2026-12-15: the file with the parser container, both services under a profile
    that refuses a seccomp filter; the worker reads a PDF through the parser container, the
    status page says so, the container is bare, and the image refuses a network."""
    block = job("one-parser")
    assert "-f deploy/brievie/docker-compose.parser.yml -f deploy/brievie/ci.override.yml" in block
    assert "docker compose -f deploy/brievie/docker-compose.parser.yml config --quiet" in block
    for needle in (
        ".github/scripts/no-filter-profile.py",
        ".github/scripts/parser-container-check.py",
        "seccomp=$RUNNER_TEMP/no-filter.json",
        "codes ['reading_external']",
        "{{.HostConfig.NetworkMode}}",
        "/parser-io false;",
        "the container has a network",
        "Seccomp_filters",
        ".github/scripts/one-check.sh healthy",
        # Threat model (design S 4): the server root with three capabilities, every child
        # uid parser, and uid parser kept out of the socket's directory.
        "= 0:10012",
        "^CapEff:\\s+0+e0$",
        "'0:10012 750'",
        "docker exec -u 10006:10006",
        # B1 (e2e test of 0.9.0): the kernel's fallback devices, down, do not stop it.
        "sudo modprobe -a ipip sit ip_gre",
        "grep -qx tunl0",
        # K1 (review of 0.9.0): /tmp closed to every child.
        "stat -c '%u:%g %a' /tmp)\" = '0:0 700'",
        "touch /tmp/x",
        "--cap-add SETUID --cap-add SETGID --cap-add KILL",
        "SETUID, SETGID and KILL",
    ):
        assert needle in block, needle
