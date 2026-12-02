"""The image of the two-container form (S 3.1-3.3, 3.6), read as text.

What it does when it runs (capabilities, uids, the read-only root, the stop) is proven by the
CI job `two-proof` (.github/scripts/two-check.sh); these tests pin what that job relies on.
"""

import re
import shlex
from pathlib import Path

import pytest

from apps.common import ids

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "deploy" / "Dockerfile.brievie").read_text()
PROXY = (ROOT / "deploy" / "Dockerfile.proxy").read_text()
BACKEND_DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text()
BRIEVIE = ROOT / "deploy" / "brievie"
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
CHECK = (ROOT / ".github" / "scripts" / "two-check.sh").read_text()
S6_TARBALLS = ("noarch", "x86_64", "aarch64")


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def instructions(text: str) -> list[str]:
    """The Dockerfile's instructions, continuation lines joined, comments left out."""
    joined = re.sub(r"\\\n\s*", " ", text)
    return [line.strip() for line in joined.splitlines() if line.strip() and line[0] != "#"]


def read_ids() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (BRIEVIE / "ids").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        name, _, value = line.partition("=")
        assert re.fullmatch(r"[A-Z_]+", name), line
        assert re.fullmatch(r"[0-9,]*", value), line
        assert name not in values, name
        values[name] = value
    return values


# --- the image ---


def test_s6_overlay_is_pinned_by_version_and_checksum() -> None:
    version = re.search(r"ARG S6_OVERLAY_VERSION=(\d+\.\d+\.\d+\.\d+)\n", DOCKERFILE)
    assert version, "s6-overlay's version is pinned exactly"
    adds = [line for line in instructions(DOCKERFILE) if line.startswith("ADD ")]
    for tarball in S6_TARBALLS:
        matching = [line for line in adds if f"s6-overlay-{tarball}.tar.xz" in line]
        assert len(matching) == 1, tarball
        assert re.search(r"--checksum=sha256:[0-9a-f]{64} ", matching[0]), tarball
        assert "/releases/download/v${S6_OVERLAY_VERSION}/" in matching[0], tarball
    # s6-overlay-suexec ships setuid root; the container always starts as root and needs no
    # setuid binary, so the bit is removed (no-new-privileges ignores it as well).
    assert "chmod u-s" in DOCKERFILE


def test_caddy_comes_from_the_base_of_the_proxy_image() -> None:
    base = re.search(r"^FROM (caddy:[\d.]+@sha256:[0-9a-f]{64})$", PROXY, re.M)
    assert base
    assert f"COPY --from={base.group(1)} /usr/bin/caddy /usr/bin/caddy" in DOCKERFILE


def test_it_is_the_backend_image_of_the_same_commit_and_starts_as_root() -> None:
    lines = instructions(DOCKERFILE)
    assert "ARG BACKEND=brievie/backend:ci" in lines
    froms = [line for line in lines if line.startswith("FROM ")]
    assert froms[-1] == "FROM ${BACKEND}"
    final = lines[lines.index(froms[-1]) :]
    users = [line for line in final if line.startswith("USER ")]
    assert users == ["USER root"], users
    assert 'ENTRYPOINT ["/app/deploy/brievie/entry"]' in final


def test_it_sets_the_layout_and_the_supervisor_settings() -> None:
    env = " ".join(line for line in instructions(DOCKERFILE) if line.startswith("ENV "))
    for setting in (
        "BRIEVIE_LAYOUT=two",
        "S6_READ_ONLY_ROOT=1",
        "S6_BEHAVIOUR_IF_STAGE2_FAILS=0",
        "S6_SERVICES_GRACETIME=60000",
        "S6_KILL_GRACETIME=3000",
    ):
        assert setting in env.split(), setting


def test_the_backend_image_knows_nothing_of_the_layout() -> None:
    assert "BRIEVIE_LAYOUT" not in BACKEND_DOCKERFILE


def test_services_are_user_bundle_entries_not_the_deprecated_place() -> None:
    # rc.init of s6-overlay writes into /etc/s6-overlay/s6-rc.d/user when that exists, which
    # fails on a read-only root; user-bundles.d is read only.
    assert not (BRIEVIE / "s6-rc.d" / "user").exists()
    contents = BRIEVIE / "user-bundles.d" / "user" / "contents.d"
    services = sorted(p.name for p in (BRIEVIE / "s6-rc.d").iterdir())
    assert services
    assert sorted(p.name for p in contents.iterdir()) == services
    assert "COPY deploy/brievie/s6-rc.d/ /etc/s6-overlay/s6-rc.d/" in DOCKERFILE
    assert "COPY deploy/brievie/user-bundles.d/ /etc/s6-overlay/user-bundles.d/" in DOCKERFILE


def test_every_service_drops_to_its_own_uid_groups_and_environment() -> None:
    # run-as (apps.installer.entry.become) replaces the environment by the process's own and
    # execs s6-applyuidgid with the uid, gid and groups of apps.common.ids.
    for service in (BRIEVIE / "s6-rc.d").iterdir():
        assert (service / "type").read_text().strip() in ("longrun", "oneshot"), service.name
        run = service / "run"
        assert run.stat().st_mode & 0o111, f"{service.name}/run is executable"
        lines = [line for line in run.read_text().splitlines() if line and line[0] != "#"]
        # init-migrate (T7) is the process `init`; every other service is its own process.
        process = "init" if service.name == "init-migrate" else service.name
        assert run.read_text().startswith("#!/bin/sh -e\n"), service.name
        assert lines[-1].startswith(f"exec /app/deploy/brievie/run-as {process} "), service.name


def test_run_as_is_the_entry_module_under_python_minus_i() -> None:
    run_as = BRIEVIE / "run-as"
    assert run_as.stat().st_mode & 0o111
    text = run_as.read_text()
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert "from apps.installer.entry import become" in text
    assert "/command/s6-applyuidgid" in (ROOT / "backend/apps/installer/entry.py").read_text()


# --- the numbers ---


def test_the_ids_file_is_the_table_of_apps_common_ids() -> None:
    values = read_ids()
    expected: dict[str, str] = {}
    for name in (
        "KEEPER", "API", "WORKER", "INTAKE", "CADDY", "PARSER", "INIT",
        "DATA_GID", "WEB_GID", "PARSE_GID", "AUTHORITY_GID", "POSTGRES",
    ):  # fmt: skip
        expected[name] = str(getattr(ids, name))
    for process, row in ids.PROCESSES.items():
        expected.setdefault(process.upper(), str(row.uid))
        assert expected[process.upper()] == str(row.uid), process
        expected[f"{process.upper()}_GROUPS"] = ",".join(str(gid) for gid in row.groups)
    assert values == expected


def test_the_processes_are_the_rows_of_the_spec() -> None:
    rows = {name: (p.uid, p.gid, p.groups) for name, p in ids.PROCESSES.items()}
    assert rows == {
        "entry": (0, 0, ()),
        "keeper": (10001, 10001, (10010, 10013)),
        "api": (10002, 10002, (10010, 10012)),
        "worker": (10003, 10003, (10010, 10012)),
        "intake": (10004, 10004, (10010, 10012)),
        "caddy": (10005, 10005, (10011,)),
        "parser": (10006, 10006, ()),
        "init": (10007, 10007, ()),
        "publish": (10005, 10005, (10013,)),
    }
    assert ids.POSTGRES == 999
    # The keeper keeps the number of today's single uid (S 3.3).
    assert ids.KEEPER == 10001


# --- the CI job ---


def job(name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^  # |\Z)", CI, re.M | re.S)
    assert match, name
    return match.group(0)


def test_the_proof_job_runs_only_on_code_and_on_a_github_runner() -> None:
    block = job("two-proof")
    header, steps = block.split("steps:", 1)
    assert "!= 'schedule'" in header
    assert "timeout-minutes:" in header
    assert "permissions:" not in header
    assert steps.index('test "$RUNNER_ENVIRONMENT" = github-hosted') < steps.index("docker")
    stop = block.rsplit("- name: Stop", 1)[1]
    assert "if: always()" in stop


def test_a_refusal_starts_the_image_with_the_options_of_the_compose_file() -> None:
    """two-proof keeps the starts that must refuse (T3); since T6 the running process model
    is proven on the compose stack (two-stack), whose options are the user's file."""
    block = job("two-proof")
    assert ".github/scripts/two-check.sh refusals brievie/brievie:ci" in block
    assert "two-check.sh proof" not in block
    stop = block.rsplit("- name: Stop", 1)[1]
    assert "two-refuse-pgdata" in stop
    start = CHECK.split("start_like_the_file() {", 1)[1].split("\n}\n", 1)[0]
    run = re.search(r"docker run --detach (.*?) \"\$@\"", start, re.S)
    assert run
    options = shlex.split(run.group(1).replace("\\\n", " "))
    assert sorted(options) == sorted(
        [
            "--name",
            "$name",
            "--read-only",
            "--tmpfs",
            "/run:exec,mode=0755",
            "--tmpfs",
            "/tmp:mode=1777",  # noqa: S108 (a mount option, not a file)
            "--cap-drop",
            "ALL",
            *[x for cap in ids.CONTAINER_CAPABILITIES for x in ("--cap-add", cap)],
            "--security-opt",
            "no-new-privileges:true",
            "--env",
            "BRIEVIE_COMPOSE_REVISION=2",
            "--volume",
            "$name-secrets:/vault",
            "--volume",
            "$name-secrets-postgres:/out/postgres",
            "--volume",
            "$name-documents:/data/documents",
            "--volume",
            "$name-backup-config:/data/backup-config",
        ]
    )


def test_the_stack_job_proves_the_process_model_on_the_real_services() -> None:
    block = job("two-stack")
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    for needle in (
        '.github/scripts/two-check.sh proof "$($COMPOSE ps -q brievie)"',
        '.github/scripts/two-check.sh stack "$($COMPOSE ps -q brievie)"',
        '.github/scripts/compose-secrets-check.sh two "$($COMPOSE ps -q brievie)"',
        ".github/scripts/recovery-sheet-check.sh 200",
        ".github/scripts/routes-check.sh caddy",
        ".github/scripts/routes-check.sh listeners",
        '.github/scripts/routes-check.sh session "$RUNNER_TEMP/jar"',
        ".github/scripts/routes-check.sh isolation-two",
        'CADDY_LISTEN: ":8443"',
        "/app/deploy/brievie/run-as caddy",
        "/app/deploy/brievie/run-as api",
        "PLANTED_TOKEN:",
        "PLANTED_REST_PASSWORD:",
        'test "$(digest)" = "$before"',
    ):
        assert needle in block, needle
    # The log holds the installation code: never shown whole.
    for step in block.split("- name: ")[1:]:
        if "logs" in step:
            assert "grep -v Installatiecode" in step, step[:60]


def test_the_scan_job_proves_the_share_is_intakes_alone() -> None:
    block = job("two-scan")
    assert '.github/scripts/two-check.sh scan "$($COMPOSE ps -q brievie)"' in block
    assert 'SCAN_GID: "100"' in block
    assert "sudo chown -R 20000:100" in block
    scan = CHECK.split("\nscan() {", 1)[1].split("\n}\n", 1)[0]
    for name in ("intake", "api", "worker", "caddy", "parser"):
        assert f'"{name}"' in scan, name
    assert "EACCES" in scan


def test_the_refusal_check_covers_a_database_without_keys_and_no_pgdata_mount() -> None:
    for needle in (
        "PG_VERSION",
        "data_without_keys",
        "pgdata_not_mounted",
        "/var/lib/postgresql:ro",
        "RestartCount",
        "ls -A /vault",
    ):
        assert needle in CHECK, needle


def test_the_check_asserts_what_task_3_promises() -> None:
    secrets_check = (ROOT / ".github" / "scripts" / "compose-secrets-check.sh").read_text()
    for needle in (
        "placement.PROCESS_FILES",
        "/proc/{pid}/environ",
        "/proc/1/environ",
        "/run/s6/container_environment",
        "allowed_names",
        "PLANTED_TOKEN",
        "vault_digest",
        "docker start",
        "compose-secrets-check.sh two",
    ):
        assert needle in CHECK, needle
    for needle in ("docker inspect", "docker logs", "/cmdline", "/run/brievie/env"):
        assert needle in secrets_check.split("two_check()", 1)[1], needle


def test_the_check_asserts_what_task_1_promises() -> None:
    for needle in (
        "CapEff",
        "CapPrm",
        "CapBnd",
        "NoNewPrivs",
        "Groups",
        "EROFS",
        "EACCES",
        "docker stop",
        "ExitCode",
    ):
        assert needle in CHECK, needle


# --- plan T5: the parser and the socket filter --------------------------------------------


def test_the_parser_is_a_service_under_its_own_uid() -> None:
    run = (BRIEVIE / "s6-rc.d" / "parser" / "run").read_text()
    assert (
        run.splitlines()[-1] == "exec /app/deploy/brievie/run-as parser /app/deploy/brievie/parser"
    )
    assert (BRIEVIE / "user-bundles.d" / "user" / "contents.d" / "parser").exists()
    assert ids.PROCESSES["parser"].groups == ()


def test_the_parser_starts_only_after_every_leftover_of_its_uid_is_gone() -> None:
    """Re-review of PR #74, N1: as root, before `run-as` drops, the run script ends every
    process of the parser's uid (a child that outlived its server); `-e` stops the start
    when one remains."""
    run = (BRIEVIE / "s6-rc.d" / "parser" / "run").read_text()
    lines = [line for line in run.splitlines() if line and line[0] != "#"]
    assert run.startswith("#!/bin/sh -e\n")
    assert lines == [
        "/app/deploy/brievie/parser-sweep",
        "exec /app/deploy/brievie/run-as parser /app/deploy/brievie/parser",
    ]
    sweeper = BRIEVIE / "parser-sweep"
    assert sweeper.stat().st_mode & 0o111
    text = sweeper.read_text()
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert "from apps.parser.sweep import main" in text


def test_the_parser_is_undumpable_before_it_imports_pdfium() -> None:
    text = (BRIEVIE / "parser").read_text()
    assert text.index("hardening.forbid_inspection()") < text.index("from apps.parser.server")


def test_tesseract_runs_but_cannot_be_read_by_the_services() -> None:
    """An exec of a file its uid cannot read leaves Tesseract undumpable (N1)."""
    assert "RUN chmod 0711 /usr/bin/tesseract" in DOCKERFILE


def test_the_parser_script_runs_the_server_under_python_minus_i() -> None:
    script = BRIEVIE / "parser"
    text = script.read_text()
    assert script.stat().st_mode & 0o111
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert 'sys.path.insert(0, "/app")' in text
    assert "from apps.parser.server import run" in text


def test_the_image_job_runs_the_filter_selftest_on_both_machines() -> None:
    selftest = "/opt/venv/bin/python -I /app/apps/common/nosocket.py --selftest"
    image = job("image")
    assert selftest in image
    assert "--user 10006:10006 --security-opt no-new-privileges:true" in image
    arm = job("two-filter-arm64")
    assert "runs-on: ubuntu-24.04-arm" in arm
    assert selftest in arm
    assert "!= 'schedule'" in arm.split("steps:", 1)[0]
    assert 'test "$RUNNER_ENVIRONMENT" = github-hosted' in arm


def test_the_check_asserts_what_task_5_promises() -> None:
    parser_check = CHECK.split("\nparser() {", 1)[1].split("\nkeys() {", 1)[0]
    for needle in (
        "nosocket.py --selftest",
        'st["Seccomp"]',
        "Seccomp_filters",
        "parser.READY",
        "0o2750",
        "0o660",
        "the parser's uid opening key files",
        '"EACCES"',
        'as_process("api"',
        'as_process("caddy"',
        "ParserUnavailableError",
        "read_text",
    ):
        assert needle in parser_check, needle
    assert '  parser "$container"' in CHECK.split("\nproof() {", 1)[1].split("\nparser() {")[0]


def test_the_check_reads_the_real_services_no_probe() -> None:
    proof = CHECK.split("\nproof() {", 1)[1].split("\nparser() {")[0]
    for needle in ("service_of", "in_supervisors_tree", "/run/brievie/keys/keeper/", "SCAN_GID"):
        assert needle in proof, needle
    assert "/app/deploy/brievie/probe" not in CHECK
    assert "probe_pids" not in CHECK


def test_isolation_two_tries_the_socket_as_a_peer_that_is_not_caddy() -> None:
    """The legacy `isolation` check's counterpart: a process that may open the api's socket
    (the api's own uid, root) and forges Caddy's headers is the public route."""
    routes = (ROOT / ".github" / "scripts" / "routes-check.sh").read_text()
    block = routes.split("check_isolation_two() {", 1)[1].split("\n}\n", 1)[0]
    for needle in (
        '"X-Brievie-Route": "private"',
        "pair_at_home",
        'forged(name) for name in ("api", "root")',
    ):
        assert needle in block, needle
