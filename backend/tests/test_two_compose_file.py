"""Text rules for deploy/brievie/docker-compose.yml, the two-container file a user pastes
(spec S 8). No YAML parser (none is a dependency): the rules read the file as text.

What it does when it runs is proven by the CI jobs `two-stack`, `two-oldest` and `two-scan`.
"""

import re
import tomllib
from pathlib import Path

import pytest

from apps.common import ids
from apps.updates.gate import ACCEPTED_REVISIONS

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "deploy" / "brievie" / "docker-compose.yml"
TEXT = FILE.read_text()
LINES = TEXT.splitlines()
OVERRIDE = (ROOT / "deploy" / "brievie" / "ci.override.yml").read_text()
SPEC = (
    ROOT / "docs" / "superpowers" / "specs" / "2026-12-01-twee-containers-design.md"
).read_text()
# Docker stops a container after this; the services get S6_SERVICES_GRACETIME (60 s) and s6
# then waits S6_KILL_GRACETIME (3 s): the file must give more than both (T1's finding).
S6_STOP_SECONDS = 63


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def service(name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^\S|\Z)", TEXT, re.M | re.S)
    assert match, name
    return match.group(0)


def code(text: str) -> str:
    """The text without comments (a `#` after a value starts one)."""
    return "\n".join(
        line.split(" #", 1)[0] for line in text.splitlines() if line.strip()[:1] != "#"
    )


def test_it_is_the_block_of_the_spec_byte_for_byte() -> None:
    """The block of S 8, but for the version (the spec names the release it ships in; the
    file carries the backend's version until then)."""
    block = SPEC.split("## 8. The file a user pastes", 1)[1].split("```yaml\n", 1)[1]
    version = re.compile(r"brievie:\d+\.\d+\.\d+ ")
    assert version.sub("brievie:X ", TEXT) == version.sub("brievie:X ", block.split("```", 1)[0])


def test_two_services_and_at_most_41_lines() -> None:
    assert re.findall(
        r"^  ([\w-]+):\n", TEXT.split("\nservices:\n", 1)[1].split("\nnetworks:")[0], re.M
    ) == ["brievie", "postgres"]
    assert len(LINES) <= 41


def test_only_brievie_publishes_and_only_to_8080_and_8443() -> None:
    assert "ports:" not in service("postgres")
    ports = re.search(r"^    ports: \[(.*)\]", service("brievie"), re.M)
    assert ports
    inside = [p.strip().strip('"').rsplit(":", 1)[1] for p in ports.group(1).split(",")]
    assert inside == ["8080", "8443"]
    assert TEXT.count("ports:") == 1


def test_postgres_is_only_on_the_internal_network() -> None:
    assert "    networks: [db]\n" in service("postgres")
    assert "    networks: [default, db]\n" in service("brievie")
    assert "networks: { db: { internal: true } }" in TEXT


def test_the_security_options_and_no_other_capability() -> None:
    brievie = service("brievie")
    assert "    read_only: true\n" in brievie
    assert "    cap_drop: [ALL]\n" in brievie
    added = re.search(r"^    cap_add: \[(.*)\]$", brievie, re.M)
    assert added
    assert sorted(c.strip() for c in added.group(1).split(",")) == sorted(
        ids.CONTAINER_CAPABILITIES
    )
    assert sorted(ids.CONTAINER_CAPABILITIES) == sorted(
        ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL"]
    )
    assert '    security_opt: ["no-new-privileges:true"]\n' in brievie
    assert TEXT.count("cap_add") == 1
    assert "privileged" not in TEXT


def test_the_stop_grace_outlasts_the_supervisor() -> None:
    grace = re.search(r"^    stop_grace_period: (\d+)s(?: #|$)", service("brievie"), re.M)
    assert grace
    assert int(grace.group(1)) > S6_STOP_SECONDS


def test_no_variable_and_no_secret() -> None:
    assert "${" not in TEXT
    for line in code(TEXT).splitlines():
        assert not re.search(r"(PASSWORD|SECRET|TOKEN|MASTER_KEY|_KEY)\s*:\s*\S", line), line
        assert not re.search(r"[A-Za-z0-9+/]{32,}", line), line
    assert "POSTGRES_PASSWORD_FILE: /run/brievie/postgres_password" in TEXT


def test_the_seven_lines_to_change_are_marked() -> None:
    marked = [line for line in LINES[2:] if "<--" in line]
    assert len(marked) == 7, marked
    for needle in (
        "image: ghcr.io/stijnvandepol/brievie:",
        "BRIEVIE_HOSTNAME:",
        "BRIEVIE_HTTPS_PORT:",
        "BRIEVIE_SCAN_GID:",
        "ports:",
        ":/backup",
        ":/scan",
    ):
        assert sum(needle in line for line in marked) == 1, needle
    assert "<--" in LINES[0]


def test_the_revision_is_one_the_image_accepts() -> None:
    assert '      BRIEVIE_COMPOSE_REVISION: "2"\n' in service("brievie")
    assert 2 in ACCEPTED_REVISIONS["two"]
    assert 2 not in ACCEPTED_REVISIONS["services"]


def test_the_version_is_the_one_of_the_backend() -> None:
    version = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())["project"]["version"]
    assert f"    image: ghcr.io/stijnvandepol/brievie:{version} " in service("brievie")


def test_nothing_an_old_compose_cannot_read() -> None:
    for word in ("include", "subpath", "configs", "container_name", "latest", "profiles"):
        assert word not in code(TEXT), word
    assert "    image: postgres:18\n" in service("postgres")


def test_the_volumes_the_start_needs_and_the_two_optional_folders() -> None:
    brievie = service("brievie")
    for mount in (
        "secrets:/vault",
        "secrets-postgres:/out/postgres",
        "documents:/data/documents",
        "backup-config:/data/backup-config",
        "caddy-data:/caddy-data",
        "caddy-authority:/data/authority",
        "update-backup:/update-backup",
        "pgdata:/var/lib/postgresql:ro",
    ):
        assert f"      - {mount}\n" in code(brievie) + "\n", mount
    assert "      # - /volume1/brievie-backup:/backup " in brievie
    assert "      # - /volume1/scans/brievie:/scan " in brievie
    # The scan group too is optional: without it intake takes 100 (test_two_quickstart).
    assert '      # BRIEVIE_SCAN_GID: "100" # <-- ' in brievie
    assert "SCAN_GID" not in code(brievie)
    # Both bounded: a parser child taken over by a file can write /tmp, and memory is the
    # host's (review of PR #74, runtime L1).
    assert 'tmpfs: ["/run:exec,mode=0755,size=2g", "/tmp:mode=1777,size=512m"]' in brievie
    # PostgreSQL reads only its own password file, never the vault.
    assert '"secrets-postgres:/run/brievie:ro"' in service("postgres")
    assert "secrets:" not in service("postgres")


def test_logs_rotate_and_restart_unless_stopped() -> None:
    assert TEXT.count('max-size: "10m"') == 2
    assert TEXT.count("restart: unless-stopped") == 2


def test_the_ci_override_changes_the_image_and_the_names_only() -> None:
    assert "image: brievie/brievie:${BRIEVIE_CI_TAG:-ci}" in OVERRIDE
    body = code(OVERRIDE)
    # Only the one service, its image and the names a CI job serves (the user's file holds
    # literal values; a job cannot pass them otherwise).
    assert re.findall(r"^  ([\w-]+):$", body, re.M) == ["brievie"]
    for line in body.splitlines():
        if line.startswith("      "):
            assert re.fullmatch(r"      BRIEVIE_[A-Z_]+: \$\{[A-Z_]+:-[^}]*\}", line), line
    assert "ports" not in body
    assert "cap_" not in body
    assert "volumes" not in body


# --- the file in SELFHOST (plan T12) -------------------------------------------------------

SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()
INSTALL = SELFHOST.split("\n## 24. ", 1)[1].split("\n## ", 1)[0]


def test_selfhost_shows_this_file_byte_for_byte() -> None:
    """Section 24 shows the file a user pastes, but for the version: the page names the
    release that carries the image, the file the backend's version until then (as the spec)."""
    blocks = [block[len("yaml\n") :] for block in INSTALL.split("```")[1::2]]
    blocks = [block for block in blocks if block.startswith("# Brievie. Paste this file")]
    version = re.compile(r"brievie:\d+\.\d+\.\d+ ")
    assert len(blocks) == 1, "section 24 shows the two-container file once, as ```yaml"
    assert version.sub("brievie:X ", blocks[0]) == version.sub("brievie:X ", TEXT), (
        "docs/SELFHOST.md section 24 must show deploy/brievie/docker-compose.yml as it is"
    )


def test_selfhost_names_the_two_container_file_first() -> None:
    # The new form is the way to install; the nine-service file is the legacy one.
    assert "deploy/brievie/docker-compose.yml" in INSTALL
    assert INSTALL.index("deploy/brievie/docker-compose.yml") < INSTALL.index(
        "deploy/compose/docker-compose.yml"
    )
    assert "BRIEVIE_HTTPS_PORT" in INSTALL
    assert "8443" in INSTALL
    assert "uid 10001" in INSTALL
    assert "BRIEVIE_SCAN_GID" in INSTALL
    assert "docker compose logs brievie" in INSTALL


def paragraphs(text: str) -> list[str]:
    """The prose of a section: fenced blocks left out, one string per paragraph or item."""
    prose = "".join(text.split("```")[0::2])
    return [part for part in re.split(r"\n\s*\n|\n(?=\s*[-|0-9]+[.)]? )", prose) if part.strip()]


def test_every_nas_line_of_the_install_says_it_was_not_tried() -> None:
    # Nobody has run Brievie on such hardware or such a screen yet (spec S 8, plan T12).
    moving = SELFHOST.split("\n## 24a. ", 1)[1].split("\n## ", 1)[0]
    for part in paragraphs(INSTALL) + paragraphs(moving):
        if re.search(r"synology|portainer|unraid|container manager|dsm\b", part, re.I):
            assert "Niet getest" in part, part
