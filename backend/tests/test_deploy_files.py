"""Text checks on deploy/: the development file, the image contents and Caddy's answers."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEV = (ROOT / "deploy" / "docker-compose.dev.yml").read_text()
DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text()
DOCKERIGNORE = (ROOT / ".dockerignore").read_text().splitlines()
CADDYFILE = (ROOT / "deploy" / "Caddyfile").read_text()
ENV_EXAMPLE = (ROOT / "deploy" / ".env.example").read_text()
PUBLISH_ROOT = (ROOT / "deploy" / "caddy-publish-root.sh").read_text()
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def test_env_example_needs_only_the_hostname() -> None:
    active = {
        line.split("=", 1)[0] for line in ENV_EXAMPLE.splitlines() if re.match(r"^[A-Z_]+=", line)
    }
    assert "BRIEVIE_HOSTNAME" in active
    assert "ALLOWED_HOSTS" not in active
    assert "BRIEVIE_PUBLIC_URLS" not in active


def test_runtime_image_has_no_uv_and_no_tests() -> None:
    runtime = DOCKERFILE.split("AS builder", 1)[1].split("FROM ", 1)[1]
    assert not re.search(r"\buv\b", runtime)
    assert "backend/tests" in DOCKERIGNORE


def test_runtime_image_takes_security_updates_and_drops_pip() -> None:
    # The base image lags behind Debian's security updates between its rebuilds, and its
    # pip (unused at run time) vendors packages with vulnerabilities of their own.
    runtime = DOCKERFILE.split("AS builder", 1)[1].split("FROM ", 1)[1]
    # One RUN instruction: from "RUN " up to the next instruction.
    blocks = re.split(r"\n(?=[A-Z]+ )", runtime)
    apt = next(block for block in blocks if "apt-get install" in block)
    assert apt.startswith("RUN ")
    assert "apt-get upgrade -y" in apt
    assert apt.index("apt-get upgrade") < apt.index("rm -rf /var/lib/apt/lists")
    assert "/usr/local/bin/python3 -m pip uninstall --yes pip" in apt


def test_caddy_sends_the_isolation_headers_and_switches_unused_features_off() -> None:
    snippet = re.search(r"\(security_headers\) \{(.*?)\n\}", CADDYFILE, re.DOTALL)
    assert snippet
    lines = snippet.group(1).splitlines()
    headers = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
    assert 'Cross-Origin-Resource-Policy "same-origin"' in headers
    assert 'Cross-Origin-Embedder-Policy "require-corp"' in headers
    policy = re.search(r'Permissions-Policy "([^"]+)"', headers)
    assert policy
    features = dict(part.split("=") for part in policy.group(1).split(", "))
    for feature in ("camera", "microphone", "geolocation", "payment", "usb"):
        assert features[feature] == "()", feature
    # The web app copies pairing details and links: the clipboard stays allowed.
    assert not any(feature.startswith("clipboard") for feature in features)
    # One place per header: Django sends Cross-Origin-Opener-Policy, Caddy does not.
    assert "Cross-Origin-Opener-Policy" not in headers


def test_caddy_compresses_with_zstd_and_gzip() -> None:
    assert re.search(r"^\tencode zstd gzip$", CADDYFILE, re.MULTILINE)


def test_error_responses_carry_the_security_headers() -> None:
    snippet = re.search(r"\(security_headers\) \{(.*?)\n\}", CADDYFILE, re.DOTALL)
    assert snippet
    for name in ("Strict-Transport-Security", "X-Content-Type-Options", "Content-Security-Policy"):
        assert name in snippet.group(1)
    # Defined once, used for normal responses and in every handle_errors block, all in
    # the one snippet that both listeners import.
    assert len(re.findall(r"import security_headers", CADDYFILE)) == 3
    assert CADDYFILE.count("handle_errors") == 2
    routes = CADDYFILE.split("(brievie_routes) {", 1)[1].split("\n}\n", 1)[0]
    assert len(re.findall(r"import security_headers", routes)) == 3
    assert routes.count("handle_errors") == 2


def test_api_server_survives_a_slow_upload() -> None:
    # Final review: sync workers with the default 30 s timeout are killed during a slow
    # upload (Caddy streams the body), and two slow uploads would block the whole API.
    dockerfile = (Path(__file__).resolve().parents[2] / "deploy" / "Dockerfile").read_text()
    command = next(line for line in dockerfile.splitlines() if line.startswith("CMD"))
    assert "--worker-class gthread" in command
    assert "--threads 4" in command
    assert "--timeout 120" in command


def test_restic_is_pinned() -> None:
    assert re.search(r"restic[:_/]v?\d+\.\d+\.\d+", DOCKERFILE)
    assert "latest" not in DOCKERFILE


def test_pg_client_major_matches_the_server() -> None:
    # pg_dump refuses a server newer than itself: client and server move together.
    # Every image reference counts; "@postgres:5432" in a URL is a host and port.
    # The development file and CI's backend jobs start a PostgreSQL image.
    image = r"(?<!@)\bpostgres:(\d+)"
    compose = re.findall(image, DEV)
    ci = re.findall(image, CI)
    client = re.findall(r"postgresql-client-(\d+)", DOCKERFILE)
    assert compose
    assert ci
    assert client
    assert len(set(compose + ci + client)) == 1, (compose, ci, client)


def test_only_the_development_file_publishes_postgresql() -> None:
    # The installation's PostgreSQL has no TCP port at all; the development file publishes
    # one on 127.0.0.1 for make test and make migrate.
    assert '"127.0.0.1:${POSTGRES_PORT:-5432}:5432"' in DEV
    assert "brievie/backend" not in DEV


def test_make_uses_the_development_file() -> None:
    makefile = (ROOT / "Makefile").read_text()
    assert "-f deploy/docker-compose.dev.yml" in makefile
    assert "docker-compose.yml" not in makefile.replace("docker-compose.dev.yml", "")


def test_image_has_the_backup_directories() -> None:
    # restic fails on a missing source path, so the authority copy directory exists even
    # while its volume is empty.
    runtime = DOCKERFILE.split("AS builder", 1)[1].split("FROM ", 1)[1]
    mkdir = next(line for line in runtime.splitlines() if "mkdir -p" in line)
    chown = next(line for line in runtime.splitlines() if "chown brievie:brievie" in line)
    for path in ("/data/documents", "/data/backup-config", "/data/authority", "/backup"):
        own_path = rf"\s{re.escape(path)}(\s|$)"
        assert re.search(own_path, mkdir), path
        assert re.search(own_path, chown), path


def test_make_passes_the_project_to_every_compose_call() -> None:
    makefile = (ROOT / "Makefile").read_text()
    assert "COMPOSE := docker compose -p $(PROJECT) --project-directory deploy" in makefile
    assert "$(COMPOSE_PROJECT_NAME)" in makefile
    assert "COMPOSE_PROJECT_NAME=//p' deploy/.env" in makefile
    # Every docker compose call goes through $(COMPOSE).
    assert makefile.count("docker compose") == 1


def test_the_env_example_documents_the_retention_and_session_limits() -> None:
    assert "# BRIEVIE_AUDIT_RETENTION_DAYS=365" in ENV_EXAMPLE
    assert "# BRIEVIE_SESSION_IDLE_DAYS=14" in ENV_EXAMPLE
    assert "# BRIEVIE_SESSION_MAX_DAYS=90" in ENV_EXAMPLE


def test_the_env_example_documents_the_database_time_limits() -> None:
    assert "# BRIEVIE_DB_LOCK_TIMEOUT=15s" in ENV_EXAMPLE
    assert "# BRIEVIE_DB_STATEMENT_TIMEOUT=120s" in ENV_EXAMPLE
    assert "# BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT=15min" in ENV_EXAMPLE


def make_project(tmp_path: Path, env_text: str | None) -> str:
    """The project `make` would pass, from a copy of the Makefile in tmp_path.

    `make -n` only prints the recipe (docker is never started); the env file is the
    copy's own deploy/.env.
    """
    shutil.copy(ROOT / "Makefile", tmp_path / "Makefile")
    if env_text is not None:
        (tmp_path / "deploy").mkdir()
        (tmp_path / "deploy" / ".env").write_text(env_text)
    done = subprocess.run(  # noqa: S603
        ["make", "-n", "-s", "-C", str(tmp_path), "down"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"},
    )
    match = re.search(r"docker compose -p (\S+) ", done.stdout)
    assert match, done.stdout
    return match.group(1)


@pytest.mark.parametrize(
    ("env_text", "project"),
    [
        ("COMPOSE_PROJECT_NAME=plain\n", "plain"),
        ("export COMPOSE_PROJECT_NAME=exported\n", "exported"),
        ("export  COMPOSE_PROJECT_NAME=spaces\n", "spaces"),
        ("COMPOSE_PROJECT_NAME=first\nexport COMPOSE_PROJECT_NAME=last\n", "last"),
        ("# COMPOSE_PROJECT_NAME=commented\n", "brievie-dev"),
        ("MY_COMPOSE_PROJECT_NAME=other\n", "brievie-dev"),
        (None, "brievie-dev"),
    ],
)
@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_make_reads_the_project_name_in_both_forms(
    tmp_path: Path, env_text: str | None, project: str
) -> None:
    assert make_project(tmp_path, env_text) == project


def _top_level_volumes(text: str) -> set[str]:
    """The names under the top-level `volumes:` of a compose file, block or flow style."""
    flow = re.search(r"^volumes:\s*\{(.*)\}\s*$", text, re.MULTILINE)
    if flow:
        return set(re.findall(r"([\w-]+):\s*\{\}", flow.group(1)))
    block = text.split("\nvolumes:\n", 1)[1]
    return set(re.findall(r"^  ([\w-]+):", block, re.MULTILINE))


def test_the_development_stack_never_shares_an_installs_project_or_volumes() -> None:
    """Final review I3: `make dev` on a machine with an install must not start a stock
    PostgreSQL on that install's database volume, nor recreate its database container."""
    install = (ROOT / "deploy" / "brievie" / "docker-compose.yml").read_text()

    def project(text: str) -> str:
        found = re.search(r"^name:\s*(\S+)\s*$", text, re.MULTILINE)
        assert found, text[:200]
        return found.group(1)

    assert project(install) == "brievie"
    assert project(DEV) == "brievie-dev"
    install_volumes = _top_level_volumes(install)
    dev_volumes = _top_level_volumes(DEV)
    assert "pgdata" in install_volumes
    assert dev_volumes == {"dev-pgdata"}
    assert not install_volumes & dev_volumes
    # As compose names them: <project>_<volume>.
    assert not {f"brievie_{v}" for v in install_volumes} & {f"brievie-dev_{v}" for v in dev_volumes}


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.parametrize("env_text", ["COMPOSE_PROJECT_NAME=brievie\n", None])
def test_make_refuses_the_installs_project_name(tmp_path: Path, env_text: str | None) -> None:
    shutil.copy(ROOT / "Makefile", tmp_path / "Makefile")
    environment = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    if env_text is None:
        environment["COMPOSE_PROJECT_NAME"] = "brievie"
    else:
        (tmp_path / "deploy").mkdir()
        (tmp_path / "deploy" / ".env").write_text(env_text)
    done = subprocess.run(  # noqa: S603
        ["make", "-n", "-s", "-C", str(tmp_path), "down"],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )
    assert done.returncode != 0
    assert "docker compose" not in done.stdout
    assert "brievie is an installation's" in done.stderr


def test_the_image_marks_itself_as_the_container() -> None:
    # The destructive commands refuse to run without it (a Linux host with a real
    # /data/documents would otherwise pass the fixed allow-list).
    runtime = DOCKERFILE.split("AS builder", 1)[1].split("FROM ", 1)[1]
    assert re.search(r"^\s*BRIEVIE_IN_CONTAINER=1\b", runtime, re.MULTILINE), runtime


def test_every_action_in_the_workflows_is_pinned_to_a_commit() -> None:
    # A tag can be moved to other code; a full commit SHA cannot. The version goes in a
    # trailing comment, which Dependabot keeps up to date.
    workflows = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
    assert workflows
    for workflow in workflows:
        for line in workflow.read_text().splitlines():
            match = re.match(r"^\s*(?:- )?uses: (\S+)(.*)$", line)
            if not match or match.group(1).startswith("./"):
                continue
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", match.group(1)), line
            assert re.fullmatch(r" # v\d+(\.\d+)*", match.group(2)), line


def test_ci_runs_the_real_restic_tests_with_the_images_restic() -> None:
    pinned = re.search(r"restic/restic:[0-9.]+@sha256:[0-9a-f]{64}", DOCKERFILE)
    assert pinned
    backend = CI.split("\n  backend-tests:\n", 1)[1].split("\n  backend-static:\n", 1)[0]
    assert pinned.group(0) in backend
    assert backend.index(pinned.group(0)) < backend.index("run: uv run pytest")
    assert "restic version" in backend


def test_the_audit_retention_default_is_the_one_the_settings_use() -> None:
    from django.conf import settings

    assert settings.BRIEVIE_AUDIT_RETENTION_DAYS == 365


def test_the_image_reads_dutch_with_tesseract() -> None:
    # Intake (DECISIONS 2026-11-25): the runtime stage, the one both installs run, has
    # Tesseract and its Dutch language data, in the layer that installs the PG client.
    runtime = DOCKERFILE.rsplit("\nFROM ", 1)[1]
    install = next(line for line in runtime.splitlines() if "apt-get install" in line)
    assert "tesseract-ocr " in install
    assert "tesseract-ocr-nld" in install
