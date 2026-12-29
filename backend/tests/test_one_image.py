"""The brievie image, read as text: the process model (two-container spec S 3.1-3.3, 3.6) and
PostgreSQL in the image (one-container spec S 4, 5).

What the image does when it runs is proven by CI: the jobs `image`, `one-stack`, `one-gate`
and `one-scan` (.github/scripts/one-check.sh). These tests pin what those jobs rely on.
"""

import re
import shlex
from pathlib import Path

import pytest

from apps.common import ids

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = (ROOT / "deploy" / "Dockerfile.brievie").read_text()
BACKEND_DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text()
BRIEVIE = ROOT / "deploy" / "brievie"
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
ONE_CHECK = (ROOT / ".github" / "scripts" / "one-check.sh").read_text()
S6_TARBALLS = ("noarch", "x86_64", "aarch64")
PG_PIN = r"^ARG POSTGRES_PACKAGE_VERSION=(\d+\.\d+-\d+\.pgdg\d+\+\d+)$"
LIBPQ_PIN = r"^ARG POSTGRES_LIBPQ_VERSION=(\d+\.\d+-\d+\.pgdg\d+\+\d+)$"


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


def test_caddy_is_built_by_xcaddy_with_a_fixed_compress_on_a_builder_pinned_by_digest() -> None:
    assert re.search(
        r"^FROM caddy:2\.11\.\d+-builder@sha256:[0-9a-f]{64} AS caddy$", DOCKERFILE, re.M
    )
    build = re.search(
        r"^RUN xcaddy build v2\.11\.\d+ .*?--output /tmp/caddy \\\n"
        r".*?cat /tmp/caddy > /usr/bin/caddy \\\n    && chmod 0755 /usr/bin/caddy",
        DOCKERFILE,
        re.M | re.S,
    )
    assert build
    # klauspost/compress 1.20.1 (in the released Caddy binary) is CVE-2026-116591: 1.20.2 or later.
    version = re.search(
        r"--replace github\.com/klauspost/compress=github\.com/klauspost/compress@v1\.(\d+)\.(\d+)",
        build.group(0),
    )
    assert version
    assert (int(version.group(1)), int(version.group(2))) >= (20, 2)
    assert re.search(r"^COPY --from=caddy /usr/bin/caddy /usr/bin/caddy$", DOCKERFILE, re.M)


def test_it_is_the_backend_image_of_the_same_commit_and_starts_as_root() -> None:
    lines = instructions(DOCKERFILE)
    assert "ARG BACKEND=brievie/backend:ci" in lines
    froms = [line for line in lines if line.startswith("FROM ")]
    assert froms[-1] == "FROM ${BACKEND}"
    final = lines[lines.index(froms[-1]) :]
    users = [line for line in final if line.startswith("USER ")]
    assert users == ["USER root"], users
    assert 'ENTRYPOINT ["/app/deploy/brievie/entry"]' in final


def test_layout_one() -> None:
    env = " ".join(line for line in instructions(DOCKERFILE) if line.startswith("ENV "))
    for setting in (
        "BRIEVIE_LAYOUT=one",
        "S6_READ_ONLY_ROOT=1",
        "S6_BEHAVIOUR_IF_STAGE2_FAILS=0",
        "S6_KILL_GRACETIME=3000",
    ):
        assert setting in env.split(), setting
    # Measured in plan T1 (DECISIONS 2026-12): s6-overlay 3.2.3.2 reads this only for the
    # legacy /etc/services.d bundle, which Brievie has none of; the variable does nothing.
    assert "S6_SERVICES_GRACETIME" not in " ".join(instructions(DOCKERFILE))
    assert "BRIEVIE_LAYOUT=two" not in DOCKERFILE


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
        if service.name == "postgres":  # wrapped by s6-notifyoncheck (test_one_services)
            assert " /app/deploy/brievie/run-as postgres " in lines[-1]
            continue
        assert lines[-1].startswith(f"exec /app/deploy/brievie/run-as {process} "), service.name


def test_run_as_is_the_entry_module_under_python_minus_i() -> None:
    run_as = BRIEVIE / "run-as"
    assert run_as.stat().st_mode & 0o111
    text = run_as.read_text()
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert "from apps.installer.entry import become" in text
    assert "/command/s6-applyuidgid" in (ROOT / "backend/apps/installer/entry.py").read_text()


# --- the numbers ---


def test_ids_equal() -> None:
    values = read_ids()
    expected: dict[str, str] = {}
    for name in (
        "KEEPER", "API", "WORKER", "INTAKE", "CADDY", "PARSER", "INIT", "COURIER",
        "DATA_GID", "WEB_GID", "PARSE_GID", "AUTHORITY_GID", "DB_GID", "POSTGRES",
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
        "keeper": (10001, 10001, (10010, 10013, 10014)),
        "api": (10002, 10002, (10010, 10012, 10014)),
        "worker": (10003, 10003, (10010, 10012, 10014)),
        "intake": (10004, 10004, (10010, 10012, 10014)),
        "caddy": (10005, 10005, (10011,)),
        "parser": (10006, 10006, ()),
        "init": (10007, 10007, (10014,)),
        "courier": (10008, 10008, (10010, 10012, 10014)),
        "publish": (10005, 10005, (10013,)),
        "postgres": (999, 999, ()),
    }
    assert ids.POSTGRES == 999
    assert ids.DB_GID == 10014
    # The keeper keeps the number of today's single uid (S 3.3).
    assert ids.KEEPER == 10001
    # S 5.1: exactly these may open the socket; postgres itself, caddy, publish and the
    # parser are not in `db`.
    members = {name for name, row in ids.PROCESSES.items() if ids.DB_GID in row.groups}
    assert members == {"keeper", "api", "worker", "intake", "init", "courier"}


# --- PostgreSQL in the image (plan T2, S 4) ---


def last_stage(text: str) -> str:
    return text[text.rindex("\nFROM ") :]


def test_postgres_pinned_in_both_dockerfiles() -> None:
    versions = []
    for name, text in (
        ("deploy/Dockerfile", BACKEND_DOCKERFILE),
        ("Dockerfile.brievie", DOCKERFILE),
    ):
        found = re.findall(PG_PIN, text, re.M)
        assert len(found) == 1, name
        versions.append(found[0])
        # The ARG sits in the stage that installs: one before the first FROM is not visible.
        assert f"ARG POSTGRES_PACKAGE_VERSION={found[0]}" in last_stage(text), name
    assert versions[0] == versions[1], versions
    # Server and pg_dump are the same build: the pin names both packages.
    assert '"postgresql-18=${POSTGRES_PACKAGE_VERSION}"' in "\n".join(instructions(DOCKERFILE))
    backend = "\n".join(instructions(BACKEND_DOCKERFILE))
    assert '"postgresql-client-18=${POSTGRES_PACKAGE_VERSION}"' in backend
    assert not re.search(r"postgresql-client-18(?!=)", backend)
    # The client library too: libpq5 has build numbers of its own (the unpinned one is
    # PostgreSQL 19's), so it has its own ARG, equal in both files and used in both installs.
    libpq = []
    for name, text in (
        ("deploy/Dockerfile", BACKEND_DOCKERFILE),
        ("Dockerfile.brievie", DOCKERFILE),
    ):
        found = re.findall(LIBPQ_PIN, text, re.M)
        assert len(found) == 1, name
        libpq.append(found[0])
        assert f"ARG POSTGRES_LIBPQ_VERSION={found[0]}" in last_stage(text), name
        assert '"libpq5=${POSTGRES_LIBPQ_VERSION}"' in "\n".join(instructions(text)), name
        assert not re.search(r"libpq5(?!=)", "\n".join(instructions(text))), name
    assert libpq[0] == libpq[1], libpq
    assert libpq[0].startswith(versions[0].split("-")[0] + "-"), (
        "libpq5 is of the same 18.N sources"
    )


def test_apt_archive_is_a_second_source() -> None:
    # apt.postgresql.org lists only the newest build of a package: without the archive an
    # exact pin stops resolving the day PGDG publishes the next minor (orchestrator ruling D6).
    lines = [line for line in instructions(BACKEND_DOCKERFILE) if "pgdg" in line and "echo" in line]
    text = "\n".join(lines)
    assert "https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" in text
    assert (
        "https://apt-archive.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg-archive main"
        in text
    )
    assert text.count("[signed-by=/usr/share/keyrings/pgdg.asc]") == 2
    key = next(
        line
        for line in instructions(BACKEND_DOCKERFILE)
        if line.startswith("ADD ") and "pgdg.asc" in line
    )
    assert re.search(r"--checksum=sha256:[0-9a-f]{64} ", key)
    assert "ACCC4CF8.asc /usr/share/keyrings/pgdg.asc" in key
    # The pin is a Debian 13 build and the sources follow the base's codename, so a base that
    # moves to another release fails loudly instead of installing another release's package.
    assert "pgdg13+" in re.findall(PG_PIN, BACKEND_DOCKERFILE, re.M)[0]


def test_postgres_uid_is_999_before_install() -> None:
    lines = instructions(DOCKERFILE)
    users = next(i for i, line in enumerate(lines) if 'groupadd --gid "$POSTGRES" postgres' in line)
    first_install = next(i for i, line in enumerate(lines) if "apt-get install" in line)
    assert users < first_install
    block = lines[users]
    assert block.index('groupadd --gid "$POSTGRES" postgres') < block.index(
        'useradd --uid "$POSTGRES"'
    )
    assert '--gid "$POSTGRES"' in block
    # Task 1, measured: the keeper's group is gid 999 in the backend image; it moves to the
    # keeper's own number first, and the build refuses when anything still holds 999.
    assert block.index('groupmod --gid "$KEEPER" keeper') < block.index("groupadd --gid")
    assert block.index('usermod --gid "$KEEPER" keeper') < block.index("groupadd --gid")
    assert 'test "$(id -g keeper)" = "$KEEPER"' in block
    assert 'getent passwd "$POSTGRES"' in block
    assert 'getent group "$POSTGRES"' in block
    assert 'groupadd --system --gid "$DB_GID" db' in block
    assert (
        "for user in keeper api worker intake init courier; do usermod --append --groups db"
        in block
    )
    # No package makes a cluster: the server's own configuration is the image's.
    install = "\n".join(lines)
    assert (
        'echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf' in install
    )
    assert install.index("create_main_cluster = false") < install.index('"postgresql-18=')
    # After the install, nothing else holds 999 (the maintainer scripts reused the account).
    assert 'test "$(id -u postgres)" = "$POSTGRES"' in install
    assert "--no-install-recommends" in next(line for line in lines if "postgresql-18=" in line)


def test_the_package_side_effects_are_undone() -> None:
    """postgresql-common puts postgres in group ssl-cert and ssl-cert makes a key (S 5.2)."""
    text = "\n".join(instructions(DOCKERFILE))
    install = next(line for line in instructions(DOCKERFILE) if '"postgresql-18=' in line)
    assert "gpasswd -d postgres ssl-cert" in install
    assert "rm -f /etc/ssl/private/ssl-cert-snakeoil.key" in install
    assert 'test "$(id -nG postgres)" = postgres' in text
    assert "test ! -e /etc/ssl/private/ssl-cert-snakeoil.key" in text


def test_only_en_us_locale() -> None:
    text = "\n".join(instructions(DOCKERFILE))
    assert "locales-all" not in text
    assert 'echo "en_US.UTF-8 UTF-8" > /etc/locale.gen' in text
    assert text.count("> /etc/locale.gen") == 1
    assert ">> /etc/locale.gen" not in text
    assert text.index("locale-gen") > text.index(
        "apt-get install -y --no-install-recommends locales"
    )
    assert "locale-gen" in text
    # Generated once: the tables behind it are not carried in the layer (6.4 MiB, measured).
    assert "rm -rf /usr/share/i18n/locales /usr/share/i18n/charmaps" in text


def test_no_setuid_left() -> None:
    lines = instructions(DOCKERFILE)
    strip = next(i for i, line in enumerate(lines) if "chmod ug-s" in line)
    block = lines[strip]
    assert "find / -xdev -type f -perm /6000 -exec chmod ug-s {} +" in block
    # The build fails when one is left. Files only: the documents and authority directories
    # carry set-group-id on purpose (S 5.3, S 12.1's owners).
    assert 'test -z "$(find / -xdev -type f -perm /6000)"' in block
    assert block.index("chmod ug-s") < block.index("test -z")
    # It runs after every step that puts files in the image.
    assert not [line for line in lines[strip + 1 :] if line.startswith(("RUN ", "COPY ", "ADD "))]


def test_node_stage_pinned_by_digest() -> None:
    assert re.search(
        r"^FROM node:\d+\.\d+-slim@sha256:[0-9a-f]{64} AS web$", BACKEND_DOCKERFILE, re.M
    )
    for line in BACKEND_DOCKERFILE.splitlines():
        if line.startswith("FROM "):
            assert "@sha256:" in line, line


def test_the_configuration_is_the_images() -> None:
    assert "COPY deploy/brievie/postgres/ /etc/brievie/postgres/" in DOCKERFILE
    for name in ("postgresql.conf", "pg_hba.conf", "pg_ident.conf", "claimed"):
        assert (BRIEVIE / "postgres" / name).is_file(), name
    assert (BRIEVIE / "env" / "postgres").read_text().splitlines()[-2:] == ["PATH", "LANG"]


def test_the_image_job_judges_the_postgres_layer() -> None:
    block = job("image")
    for needle in (
        ".github/scripts/one-check.sh image-postgres brievie/brievie:scan",
        ".github/scripts/one-check.sh image-size amd64 "
        "ghcr.io/stijnvandepol/brievie:0.6.0 brievie/brievie:scan",
    ):
        assert needle in block, needle
    check = (ROOT / ".github" / "scripts" / "one-check.sh").read_text()
    body = check.split("\nimage_postgres() {", 1)[1].split("\nimage_size() {", 1)[0]
    for needle in (
        "pw_uid == 999",
        'os.getgrouplist("postgres", 999) == [999]',
        "ssl-cert-snakeoil.key",
        "10001",
        "no other account or group has 999",
        "en_US.utf8",
        "/6000",
        "initdb",
        'CONF = "/etc/brievie/postgres"',
        "config_file={CONF}/postgresql.conf",
        "unix_socket_permissions=0770",
        "0o2750",
        "psql",
        "brievie_backup",
        "require_backup_role",
        "require_client_for",
        "libpq_env",
        "pg_dump",
    ):
        assert needle in body, needle
    size = check.split("\nimage_size() {", 1)[1].split("\nproof_one() {", 1)[0]
    assert "100 * 1024 * 1024" in size


# --- the CI job ---


def job(name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^  # |\Z)", CI, re.M | re.S)
    assert match, name
    return match.group(0)


def test_the_gate_job_runs_the_refusals_of_the_key_step_on_a_github_runner() -> None:
    block = job("one-gate")
    header, steps = block.split("steps:", 1)
    assert "!= 'schedule'" in header
    assert "timeout-minutes:" in header
    assert "permissions:" not in header
    assert steps.index('test "$RUNNER_ENVIRONMENT" = github-hosted') < steps.index("docker")
    assert ".github/scripts/one-check.sh refusals brievie/brievie:ci" in block


def test_a_refusal_starts_the_image_with_the_options_of_the_compose_file() -> None:
    """The starts that must refuse (one-gate) use the options of the user's file."""
    start = ONE_CHECK.split("start_like_the_file() {", 1)[1].split("\n}\n", 1)[0]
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
            "--cap-add",
            "SETPCAP",  # the seventh: the start step drops it once the services run
            "--security-opt",
            "no-new-privileges:true",
            "--env",
            "BRIEVIE_COMPOSE_REVISION=3",
            "--env",
            "BRIEVIE_HOSTNAME=localhost",
            "--volume",
            "$name-secrets:/vault",
            "--volume",
            "$name-documents:/data/documents",
            "--volume",
            "$name-backup-config:/data/backup-config",
        ]
    )


def test_the_stack_job_proves_the_process_model_on_the_real_services() -> None:
    block = job("one-stack")
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    for needle in (
        '.github/scripts/one-check.sh proof "$($COMPOSE ps -q brievie)"',
        '.github/scripts/one-check.sh stack "$($COMPOSE ps -q brievie)"',
        '.github/scripts/compose-secrets-check.sh one "$($COMPOSE ps -q brievie)"',
        ".github/scripts/recovery-sheet-check.sh 200",
        ".github/scripts/routes-check.sh caddy",
        ".github/scripts/routes-check.sh listeners",
        '.github/scripts/routes-check.sh slow "$RUNNER_TEMP/jar"',
        '.github/scripts/routes-check.sh session "$RUNNER_TEMP/jar"',
        ".github/scripts/routes-check.sh isolation-one",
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
            assert "grep -Ev 'Setup code:|Installatiecode'" in step, step[:60]


def test_the_stack_check_asks_the_running_database_what_s_13_1_lists() -> None:
    """S 13.1, one-stack: no TCP but 8080 and 8443, SHOW listen_addresses empty, EACCES for
    parser, caddy and publish, the peer matrix of S 5.5, the capability masks, the modes of
    S 16.2 and the durability settings."""
    stack = ONE_CHECK.split("\ndatabase() {", 1)[1].split("\nstack() {", 1)[0]
    for needle in (
        "[8080, 8443]",
        '("listen_addresses", "")',
        '("fsync", "on")',
        '("full_page_writes", "on")',
        '("data_checksums", "on")',
        '("allow_alter_system", "off")',
        '("parser", "caddy", "publish")',
        '"EACCES"',
        '"keeper": {"brievie_app", "brievie_backup"}',
        '"init": {"brievie_owner", "brievie_backup", "postgres"}',
        "00000000000000e0",
        "00000000000001eb",
        "0o2750",
        "brievie.lock",
    ):
        assert needle in stack, needle
    assert 'database "$container"' in ONE_CHECK.split("\nstack() {", 1)[1]


def test_the_proof_tree_and_its_job_are_gone() -> None:
    assert not (ROOT / "deploy" / "brievie" / "proof").exists()
    assert not re.search(r"^  one-proof:", CI, re.M)
    assert "proof-one" not in ONE_CHECK
    assert "S6_SERVICES_GRACETIME=" not in DOCKERFILE


def test_the_scan_job_proves_the_share_is_intakes_alone() -> None:
    block = job("one-scan")
    assert '.github/scripts/one-check.sh scan "$($COMPOSE ps -q brievie)"' in block
    assert 'SCAN_GID: "100"' in block
    assert "sudo chown -R 20000:100" in block
    scan = ONE_CHECK.split("\nscan() {", 1)[1].split("\n}\n", 1)[0]
    for name in ("intake", "api", "worker", "courier", "caddy", "parser"):
        assert f'"{name}"' in scan, name
    assert "EACCES" in scan


def test_the_refusal_check_covers_a_database_without_keys_and_no_pgdata_mount() -> None:
    for needle in (
        "PG_VERSION",
        "data_without_keys",
        "pgdata_not_mounted",
        "RestartCount",
        "ls -A /vault",
    ):
        assert needle in ONE_CHECK, needle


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
        "compose-secrets-check.sh one",
    ):
        assert needle in ONE_CHECK, needle
    for needle in ("docker inspect", "docker logs", "/cmdline", "/run/brievie/env"):
        assert needle in secrets_check.split("vault_check()", 1)[1], needle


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
        assert needle in ONE_CHECK, needle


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
    arm = job("one-filter-arm64")
    assert "runs-on: ubuntu-24.04-arm" in arm
    assert selftest in arm
    assert "!= 'schedule'" in arm.split("steps:", 1)[0]
    assert 'test "$RUNNER_ENVIRONMENT" = github-hosted' in arm


def test_the_check_asserts_what_task_5_promises() -> None:
    parser_check = ONE_CHECK.split("\nparser() {", 1)[1].split("\nkeys() {", 1)[0]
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
    assert '  parser "$container"' in ONE_CHECK.split("\nproof() {", 1)[1].split("\nparser() {")[0]


def test_the_check_reads_the_real_services_no_probe() -> None:
    proof = ONE_CHECK.split("\nproof() {", 1)[1].split("\nparser() {")[0]
    for needle in ("service_of", "in_supervisors_tree", "/run/brievie/keys/keeper/", "SCAN_GID"):
        assert needle in proof, needle
    assert "/app/deploy/brievie/probe" not in ONE_CHECK
    assert "probe_pids" not in ONE_CHECK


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


def test_the_stack_checks_stop_lock_and_refusal_guard_of_the_review() -> None:
    assert "received fast shutdown request" in ONE_CHECK
    assert 'if [ "$elapsed" -le 30 ]' in ONE_CHECK or '[ "$elapsed" -le 30 ]' in ONE_CHECK
    assert 'flock", "-n"' in ONE_CHECK
    assert "/proc/locks" in ONE_CHECK
    assert "no_database_process() {" in ONE_CHECK
    assert "no-database-process)" in ONE_CHECK
    secrets = (ROOT / ".github" / "scripts" / "compose-secrets-check.sh").read_text()
    assert "The vault has no $need." in secrets


def test_the_build_images_and_pnpm_are_pinned_by_digest_or_checksum() -> None:
    """Audit security: the uv image is pinned by digest like every other image, and pnpm is
    fetched as a tarball whose sha256 the build checks (an `npm install pnpm@x` trusts the
    registry's answer at build time)."""
    text = "\n".join(instructions(BACKEND_DOCKERFILE))
    uv = re.search(r"^COPY --from=(ghcr\.io/astral-sh/uv:\S+) ", text, re.M)
    assert uv is not None
    assert re.fullmatch(r"ghcr\.io/astral-sh/uv:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", uv[1])
    assert re.search(
        r"^ADD --checksum=sha256:[0-9a-f]{64}\s+https://registry\.npmjs\.org/pnpm/-/pnpm-"
        r"(\d+\.\d+\.\d+)\.tgz /tmp/pnpm\.tgz$",
        text,
        re.M,
    )
    assert "npm install --global pnpm@" not in text
    assert "npm install --global /tmp/pnpm.tgz" in text


def test_the_pnpm_in_the_dockerfile_is_the_one_of_web_package_json() -> None:
    found = re.search(r"/pnpm-(\d+\.\d+\.\d+)\.tgz", BACKEND_DOCKERFILE)
    assert found is not None
    package = (ROOT / "web" / "package.json").read_text()
    assert f'"packageManager": "pnpm@{found[1]}"' in package
