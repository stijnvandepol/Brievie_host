"""Text rules for deploy/brievie/docker-compose.yml, the one-container file a user pastes
(spec 2026-12-03 S 12.1). No YAML parser (none is a dependency): the rules read the file as
text.

What it does when it runs is proven by the CI jobs `one-stack`, `one-oldest` (Compose
2.20.2), `one-switch` and the others of S 13.1.
"""

import re
import tomllib
from pathlib import Path

import pytest

from apps.common import ids
from apps.installer import entry
from apps.updates.gate import ACCEPTED_REVISIONS

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "deploy" / "brievie" / "docker-compose.yml"
TEXT = FILE.read_text()
LINES = TEXT.splitlines()
OVERRIDE = (ROOT / "deploy" / "brievie" / "ci.override.yml").read_text()
SPEC = (ROOT / "docs" / "superpowers" / "specs" / "2026-12-03-een-container-design.md").read_text()
VERSION = re.compile(r"brievie:\d+\.\d+\.\d+$", re.M)
S6_RC = ROOT / "deploy" / "brievie" / "s6-rc.d"
DOCKERFILE = (ROOT / "deploy" / "Dockerfile.brievie").read_text()


def _stop_seconds() -> int:
    """The longest stop s6 can take (S 7): the services stop in parallel, `postgres` last, each
    bounded by its own `timeout-kill`; s6 then waits S6_KILL_GRACETIME. 60 + 25 + 3 = 88 s."""
    kill = {path.parent.name: int(path.read_text()) for path in S6_RC.glob("*/timeout-kill")}
    grace = re.search(r"S6_KILL_GRACETIME=(\d+)", DOCKERFILE)
    assert grace
    services = max(ms for name, ms in kill.items() if name != "postgres")
    return (services + kill["postgres"] + int(grace.group(1))) // 1000


S6_STOP_SECONDS = _stop_seconds()


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def spec_block() -> str:
    section = SPEC.split("### 12.1 `deploy/brievie/docker-compose.yml`", 1)[1]
    return section.split("```yaml\n", 1)[1].split("```", 1)[0]


def flow_list(key: str) -> list[str]:
    """The quoted items of a `key: [...]` flow list, also over continuation lines."""
    match = re.search(rf"^    {key}: \[(.*?)\]$", TEXT, re.M | re.S)
    assert match, key
    # Every item is quoted: nothing but commas and blanks lies between the quotes.
    assert not re.sub(r'"[^"]*"', "", match.group(1)).replace(",", "").split(), key
    return re.findall(r'"([^"]*)"', match.group(1))


def test_compose_file_is_s_12_1() -> None:
    """The block of S 12.1 byte for byte, but for the version: the spec names the release it
    ships in (0.7.0), the file carries the backend's version until then."""
    assert VERSION.sub("brievie:X", TEXT) == VERSION.sub("brievie:X", spec_block())


def test_21_lines_and_no_comment() -> None:
    assert len(LINES) == 21
    assert "#" not in TEXT
    assert TEXT.endswith("}\n")


def test_one_service_and_no_network() -> None:
    assert re.findall(r"^  ([\w-]+):$", TEXT, re.M) == ["brievie"]
    for word in ("  postgres:", "networks", "secrets-postgres", ":ro", "BRIEVIE_SCAN_GID", "8080"):
        assert word not in TEXT, word


def test_only_8443_is_published() -> None:
    assert flow_list("ports") == ["8443:8443"]
    assert TEXT.count("ports:") == 1
    assert '      BRIEVIE_HTTPS_PORT: "8443"\n' in TEXT


def test_a_file_without_the_port_line_still_matches() -> None:
    """S 12.1: entry's init default and the api's default are the file's 8443."""
    assert entry.DEFAULTS["init"]["BRIEVIE_HTTPS_PORT"] == "8443"
    assert "BRIEVIE_HTTP_PORT" not in entry.DEFAULTS["init"]
    settings_text = (ROOT / "backend" / "brievie" / "settings.py").read_text()
    assert 'env.int("BRIEVIE_HTTPS_PORT", default=8443)' in settings_text


def test_the_security_options_and_seven_capabilities() -> None:
    assert "    read_only: true\n" in TEXT
    assert "    cap_drop: [ALL]\n" in TEXT
    added = re.search(r"^    cap_add: \[(.*)\]$", TEXT, re.M)
    assert added
    # The six the start needs and SETPCAP, the second wall (S 12.1, ruling D1).
    named = [c.strip() for c in added.group(1).split(",")]
    assert named == ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL", "SETPCAP"]
    assert set(named) - {"SETPCAP"} == set(ids.CONTAINER_CAPABILITIES)
    assert entry.CAP_SETPCAP == 8
    assert '    security_opt: ["no-new-privileges:true"]\n' in TEXT
    assert "privileged" not in TEXT


def test_the_stop_grace_outlasts_the_supervisor() -> None:
    grace = re.search(r"^    stop_grace_period: (\d+)s$", TEXT, re.M)
    assert grace
    assert int(grace.group(1)) == 100
    assert S6_STOP_SECONDS == 88
    assert int(grace.group(1)) > S6_STOP_SECONDS


def test_no_variable_and_no_secret() -> None:
    assert "${" not in TEXT
    for line in LINES:
        assert not re.search(r"(PASSWORD|SECRET|TOKEN|MASTER_KEY|_KEY)\s*:\s*\S", line), line
        assert not re.search(r"[A-Za-z0-9+/]{32,}", line), line


def test_the_revision_is_the_one_of_form_one() -> None:
    assert '      BRIEVIE_COMPOSE_REVISION: "3"\n' in TEXT
    assert ACCEPTED_REVISIONS["one"] == frozenset({3})
    assert 3 not in ACCEPTED_REVISIONS["two"] | ACCEPTED_REVISIONS["services"]


def test_the_version_is_the_one_of_the_backend() -> None:
    version = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())["project"]["version"]
    assert f"    image: ghcr.io/stijnvandepol/brievie:{version}\n" in TEXT


def test_nothing_compose_2_20_2_cannot_read() -> None:
    """`one-oldest` runs `config` with Compose 2.20.2; these came later or are not ours."""
    for word in (
        "include",
        "subpath",
        "configs",
        "container_name",
        "latest",
        "profiles",
        "!override",
        "!reset",
        "develop",
        "build",
    ):
        assert word not in TEXT, word
    # A `:` inside an unquoted flow item reads differently in YAML 1.1 (flow_list asserts
    # every item is quoted).
    for key in ("ports", "volumes", "tmpfs", "security_opt"):
        assert flow_list(key), key


def test_the_volumes_the_start_needs() -> None:
    assert flow_list("volumes") == [
        "secrets:/vault",
        "pgdata:/var/lib/postgresql",
        "documents:/data/documents",
        "backup-config:/data/backup-config",
        "caddy-data:/caddy-data",
        "caddy-authority:/data/authority",
        "update-backup:/update-backup",
    ]
    names = re.search(r"^volumes: \{ (.*) \}$", TEXT, re.M)
    assert names
    assert [part.split(":")[0] for part in names.group(1).split(", ")] == [
        mount.split(":")[0] for mount in flow_list("volumes")
    ]
    # Both bounded: a parser child taken over by a file can write /tmp, and memory is the
    # host's.
    tmpfs = ["/run:exec,mode=0755,size=2g", "/tmp:mode=1777,size=512m"]  # noqa: S108
    assert flow_list("tmpfs") == tmpfs


def test_logs_rotate_and_restart_unless_stopped() -> None:
    assert 'max-size: "10m"' in TEXT
    assert 'max-file: "3"' in TEXT
    assert TEXT.count("restart: unless-stopped") == 1


def test_the_ci_override_changes_the_image_the_names_and_the_route_port_only() -> None:
    assert "image: brievie/brievie:${BRIEVIE_CI_TAG:-ci}" in OVERRIDE
    body = "\n".join(
        line.split(" #", 1)[0] for line in OVERRIDE.splitlines() if line.strip()[:1] != "#"
    )
    # Only the one service, its image, the names a CI job serves (the user's file holds
    # literal values; a job cannot pass them otherwise) and port 443 next to the file's 8443:
    # the route checks speak to https://localhost.
    assert re.findall(r"^  ([\w-]+):$", body, re.M) == ["brievie"]
    for line in body.splitlines():
        if line.startswith("      "):
            assert re.fullmatch(r"      BRIEVIE_[A-Z_]+: \$\{[A-Z_]+:-[^}]*\}", line), line
    assert '    ports: ["443:8443"]' in body
    assert "BRIEVIE_HTTPS_PORT: ${BRIEVIE_HTTPS_PORT:-443}" in body
    assert "cap_" not in body
    assert "volumes" not in body
    assert "BRIEVIE_COMPOSE_REVISION" not in body


# --- the file in SELFHOST (plan T12) -------------------------------------------------------

SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()
INSTALL = SELFHOST.split("\n## 24. ", 1)[1].split("\n## ", 1)[0]


@pytest.mark.xfail(
    strict=True,
    reason="SELFHOST section 24 still shows the 0.6.0 two-container file; plan Task 12 "
    "rewrites it to this file (spec S 12.2)",
)
def test_selfhost_shows_this_file_byte_for_byte() -> None:
    blocks = [block[len("yaml\n") :] for block in INSTALL.split("```")[1::2]]
    blocks = [block for block in blocks if block.startswith("name: brievie\n")]
    assert len(blocks) == 1, "section 24 shows the one-container file once, as ```yaml"
    assert VERSION.sub("brievie:X", blocks[0]) == VERSION.sub("brievie:X", TEXT)


def paragraphs(text: str) -> list[str]:
    """The prose of a section: fenced blocks left out, one string per paragraph or item."""
    prose = "".join(text.split("```")[0::2])
    return [part for part in re.split(r"\n\s*\n|\n(?=\s*[-|0-9]+[.)]? )", prose) if part.strip()]


def test_every_nas_line_of_the_install_says_it_was_not_tried() -> None:
    # Nobody has run Brievie on such hardware or such a screen yet (spec S 12.2).
    moving = SELFHOST.split("\n## 24a. ", 1)[1].split("\n## ", 1)[0]
    for part in paragraphs(INSTALL) + paragraphs(moving):
        if re.search(r"synology|portainer|unraid|container manager|dsm\b", part, re.I):
            assert "Niet getest" in part, part
