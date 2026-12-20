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
CODE = "\n".join(line for line in LINES if not line.lstrip().startswith("#"))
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


def block_list(key: str) -> list[str]:
    """The items of a service's `key:` block list (`      - item`), comments left out; a
    quote around an item is dropped. Nothing but list items may follow the key."""
    match = re.search(rf"^    {key}:\n((?:      - .*\n)+)", CODE + "\n", re.M)
    assert match, key
    return [line[len("      - ") :].strip('"') for line in match.group(1).splitlines()]


def hardening_list(key: str) -> list[str]:
    """The items of a key of the shared hardening (`x-hardening: &hardening`, 0.9.5), which
    every service takes over with `<<: *hardening`."""
    block = CODE.split("x-hardening: &hardening\n", 1)[1].split("\n\n", 1)[0]
    match = re.search(rf"^  {key}:\n((?:    - .*\n)+)", block + "\n", re.M)
    assert match, key
    return [line[len("    - ") :].strip('"') for line in match.group(1).splitlines()]


def test_compose_file_is_s_12_1() -> None:
    """The block of S 12.1 byte for byte, but for the version: the spec names the release it
    ships in (0.7.0), the file carries the backend's version until then."""
    assert VERSION.sub("brievie:X", TEXT) == VERSION.sub("brievie:X", spec_block())


def test_short_commented_and_no_trailing_comment() -> None:
    """The file explains itself in comment lines of their own. A line of code never ends in a
    comment: the release scripts anchor on the image and the revision line."""
    # 0.9.5: the explanation and the optional settings are in SELFHOST (section 24), the
    # hardening is one shared block; the file holds only the few comments that matter.
    # 0.9.7: five fill-in lines and one comment more (the settings almost everyone changes).
    # 0.9.9: the Docker Desktop switch and its one comment (browser test of 0.9.8, B1).
    assert len(LINES) <= 67
    assert sum(1 for line in LINES if line.lstrip().startswith("#")) <= 7
    assert TEXT.startswith("name: brievie\n")
    assert TEXT.endswith("\n")
    assert "#" in TEXT
    for line in CODE.splitlines():
        assert " #" not in line, line


def test_one_service_and_no_network() -> None:
    # The services block only: the shared x-hardening block above it holds no service.
    services = CODE.split("\nservices:\n", 1)[1].split("\nvolumes:\n")[0]
    assert re.findall(r"^  ([\w-]+):$", services, re.M) == ["brievie"]
    assert re.findall(r"^([\w-]+):", CODE, re.M) == ["name", "x-hardening", "services", "volumes"]
    for word in ("  postgres:", "networks", "secrets-postgres", ":ro", "BRIEVIE_SCAN_GID", "8080"):
        assert word not in CODE, word


def test_only_8443_is_published_by_default() -> None:
    assert block_list("ports") == ["${BRIEVIE_PORT:-8443}:8443"]
    assert CODE.count("ports:") == 1
    assert '      BRIEVIE_HTTPS_PORT: "${BRIEVIE_PORT:-8443}"\n' in TEXT


def test_a_file_without_the_port_line_still_matches() -> None:
    """S 12.1: entry's init default and the api's default are the file's 8443."""
    assert entry.DEFAULTS["init"]["BRIEVIE_HTTPS_PORT"] == "8443"
    assert "BRIEVIE_HTTP_PORT" not in entry.DEFAULTS["init"]
    settings_text = (ROOT / "backend" / "brievie" / "settings.py").read_text()
    assert 'env.int("BRIEVIE_HTTPS_PORT", default=8443)' in settings_text


def test_the_security_options_and_seven_capabilities() -> None:
    assert "  read_only: true\n" in CODE.split("\nservices:\n", 1)[0]
    assert "    <<: *hardening\n" in CODE
    assert hardening_list("cap_drop") == ["ALL"]
    named = block_list("cap_add")
    # The six the start needs and SETPCAP, the second wall (S 12.1, ruling D1).
    assert named == ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID", "KILL", "SETPCAP"]
    assert set(named) - {"SETPCAP"} == set(ids.CONTAINER_CAPABILITIES)
    assert entry.CAP_SETPCAP == 8
    assert hardening_list("security_opt") == ["no-new-privileges:true"]
    assert "privileged" not in CODE


def test_the_stop_grace_outlasts_the_supervisor() -> None:
    grace = re.search(r"^    stop_grace_period: (\d+)s$", TEXT, re.M)
    assert grace
    assert int(grace.group(1)) == 100
    assert S6_STOP_SECONDS == 88
    assert int(grace.group(1)) > S6_STOP_SECONDS


def test_the_fill_in_variables_have_a_default_and_no_secret() -> None:
    """A pasted stack has no `.env`: every `${...}` carries its default after `:-`. The image
    and the revision stay literal (the release scripts and the start gate read them), and a
    `:?` would fail a paste. The setup token's default is empty (0.9.7): never a built-in
    code, empty is not set."""
    found = re.findall(r"\$\{([^}]*)\}", CODE)
    assert found == [
        "BRIEVIE_PORT:-8443",
        "BRIEVIE_HOSTNAME:-verander-mij.local",
        "BRIEVIE_PORT:-8443",
        "BRIEVIE_SETUP_TOKEN:-",
        "BRIEVIE_PUBLIC_HOSTNAME:-",
        "BRIEVIE_PUBLIC_WEB:-false",
        "BRIEVIE_TRUST_DOCKER_GATEWAY:-false",
    ]
    assert ":?" not in CODE
    for line in CODE.splitlines():
        if line.lstrip().startswith(("image:", "BRIEVIE_COMPOSE_REVISION:")):
            assert "$" not in line, line
        if line.strip() == 'BRIEVIE_SETUP_TOKEN: "${BRIEVIE_SETUP_TOKEN:-}"':
            continue
        assert not re.search(r"(PASSWORD|SECRET|TOKEN|MASTER_KEY|_KEY)\s*:\s*\S", line), line
        assert not re.search(r"[A-Za-z0-9+/]{32,}", line), line


# The lines almost everyone changes (0.9.7), at the top of `environment:` and in the volumes;
# SELFHOST's table "What you fill in" names exactly these.
FILL_IN = (
    "BRIEVIE_HOSTNAME",
    "BRIEVIE_PORT",
    "BRIEVIE_SETUP_TOKEN",
    "BRIEVIE_PUBLIC_HOSTNAME",
    "BRIEVIE_PUBLIC_WEB",
    "BRIEVIE_TRUST_DOCKER_GATEWAY",
    "BRIEVIE_BACKUP_AUTO_INIT",
    "BRIEVIE_BACKUP_DIR",
)


def test_the_fill_in_block() -> None:
    environment = CODE.split("    environment:\n", 1)[1].split("    volumes:\n", 1)[0]
    assert environment.splitlines() == [
        '      BRIEVIE_HOSTNAME: "${BRIEVIE_HOSTNAME:-verander-mij.local}"',
        '      BRIEVIE_HTTPS_PORT: "${BRIEVIE_PORT:-8443}"',
        '      BRIEVIE_SETUP_TOKEN: "${BRIEVIE_SETUP_TOKEN:-}"',
        '      BRIEVIE_PUBLIC_HOSTNAME: "${BRIEVIE_PUBLIC_HOSTNAME:-}"',
        '      BRIEVIE_PUBLIC_WEB: "${BRIEVIE_PUBLIC_WEB:-false}"',
        '      BRIEVIE_TRUST_DOCKER_GATEWAY: "${BRIEVIE_TRUST_DOCKER_GATEWAY:-false}"',
        '      BRIEVIE_BACKUP_AUTO_INIT: "true"',
        '      BRIEVIE_COMPOSE_REVISION: "3"',
    ]
    # Docker Desktop's switch is in the file (browser test of 0.9.8, B1: a Mac user found it
    # only deep in SELFHOST), off: with a public name Docker's gateway would count as home.
    comment = TEXT.split('      BRIEVIE_TRUST_DOCKER_GATEWAY: "', 1)[0].splitlines()[-1]
    assert "Docker Desktop" in comment
    assert "never with a public name" in comment
    # The back-up line is ready but off: a folder on the disk of the data is refused, and a
    # mounted folder that is not prepared stops every update (DECISIONS 2026-12-18).
    assert "      # - ${BRIEVIE_BACKUP_DIR:-/volumeUSB1/usbshare/brievie}:/backup\n" in TEXT
    named = set(re.findall(r"\b(BRIEVIE_[A-Z_]+)", TEXT)) - {"BRIEVIE_HTTPS_PORT"}
    assert named - {"BRIEVIE_COMPOSE_REVISION"} == set(FILL_IN)


def test_selfhost_fill_in_table_is_the_file() -> None:
    """Every fill-in line is a row of SELFHOST's table "What you fill in" with its default,
    when to change it and what it does; no other row."""
    table = SELFHOST.split("### What you fill in", 1)[1].split("\n### ", 1)[0]
    rows = re.findall(r"^\| `(BRIEVIE_[A-Z_]+)` \| (.+?) \| (.+?) \| (.+?) \|$", table, re.M)
    assert [row[0] for row in rows] == list(FILL_IN)
    defaults = dict(re.findall(r"\$\{(BRIEVIE_[A-Z_]+):-([^}]*)\}", TEXT))
    defaults["BRIEVIE_BACKUP_AUTO_INIT"] = "true"
    for name, default, _what, _when in rows:
        shown = defaults[name]
        assert (f"`{shown}`" in default) if shown else ("empty" in default), (name, default)


OPTIONAL = (
    "BRIEVIE_TRUSTED_PROXIES",
    "BRIEVIE_VPN_HOSTNAME",
    "BRIEVIE_MAX_UPLOAD_BYTES",
    "BRIEVIE_BACKUP_HOUR",
    "BRIEVIE_BACKUP_REPOSITORY",
    "BRIEVIE_REQUIRE_SECOND_FACTOR",
    "BRIEVIE_AI_AUTOPILOT_ALLOWED",
    "BRIEVIE_AUDIT_RETENTION_DAYS",
    "BRIEVIE_SCAN_GID",
)
# Read by `entry` itself, not passed on through a process's list.
READ_BY_ENTRY = ("BRIEVIE_BACKUP_AUTO_INIT", "BRIEVIE_SCAN_GID")


def test_no_optional_setting_is_in_the_file_only_the_two_example_folders() -> None:
    """0.9.5: the file holds what runs; the optional settings are SELFHOST's table (0.9.7:
    but for the fill-in lines)."""
    for name in OPTIONAL:
        assert name not in TEXT, name
    assert re.search(r"^      # - \S+:/backup$", TEXT, re.M)
    assert re.search(r"^      # - [^\s:]+:/scan$", TEXT, re.M)
    assert ":/backup" not in CODE
    assert ":/scan" not in CODE


def test_selfhost_lists_every_optional_setting_with_its_default_and_each_reaches_a_process() -> (
    None
):
    """Every optional setting the file used to list is a row of SELFHOST's table "Optional
    settings" (name, default, one line); each names a setting some process reads (its
    environment list, or `entry` for the two it reads itself); none is made up."""
    table = SELFHOST.split("### Optional settings", 1)[1].split("\n### ", 1)[0]
    rows = re.findall(r"^\| `(BRIEVIE_[A-Z_]+)` \|", table, re.M)
    assert set(OPTIONAL) <= set(rows), set(OPTIONAL) - set(rows)
    fill_in = SELFHOST.split("### What you fill in", 1)[1].split("\n### ", 1)[0]
    rows += [
        name
        for name in re.findall(r"^\| `(BRIEVIE_[A-Z_]+)` \|", fill_in, re.M)
        if name not in ("BRIEVIE_HOSTNAME", "BRIEVIE_PORT", "BRIEVIE_BACKUP_DIR")
    ]
    env_lists = ROOT / "deploy" / "brievie" / "env"
    passed = {
        line.strip()
        for path in env_lists.iterdir()
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    entry_text = (ROOT / "backend" / "apps" / "installer" / "entry.py").read_text()
    for name in rows:
        if name in READ_BY_ENTRY:
            assert name in entry_text, name
        else:
            assert name in passed, name
    # Each is in the table of every variable (SELFHOST section 25) too.
    every = SELFHOST.split("### Every variable of `deploy/.env.example`", 1)[1]
    named = ("BRIEVIE_SETUP_TOKEN", "BRIEVIE_PUBLIC_HOSTNAME", "BRIEVIE_PUBLIC_WEB")
    for name in (*OPTIONAL, *named, "BRIEVIE_TRUST_DOCKER_GATEWAY"):
        assert f"`{name}`" in every, name


def test_the_few_comments_say_the_name_and_the_back_up_folder() -> None:
    comments = [line.strip() for line in LINES if line.lstrip().startswith("#")]
    assert any("fixed IP address" in line for line in comments)
    assert any("Back-ups on another disk" in line for line in comments)
    assert any(line.startswith("# Empty = not set") for line in comments)
    assert any("docs/SELFHOST.md, section 24" in line for line in comments)


def test_the_file_sends_a_synology_to_the_file_with_the_parser() -> None:
    assert "brievie-compose-parser.yml" in TEXT.split("\nservices:\n", 1)[0]


def test_the_revision_is_the_one_of_form_one() -> None:
    assert '      BRIEVIE_COMPOSE_REVISION: "3"\n' in TEXT
    assert ACCEPTED_REVISIONS["one"] == frozenset({3})
    assert set(ACCEPTED_REVISIONS) == {"one"}


def test_the_version_is_the_one_of_the_backend() -> None:
    version = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())["project"]["version"]
    assert f"    image: ghcr.io/stijnvandepol/brievie:{version}\n" in TEXT


def test_nothing_compose_2_20_2_cannot_read() -> None:
    """`one-oldest` runs `config` with Compose 2.20.2; these came later or are not ours."""
    for word in (
        "include",
        "extends",
        "subpath",
        "configs",
        "container_name",
        "latest",
        "profiles",
        "!override",
        "!reset",
        "develop",
        "build",
        "cloudflared",
    ):
        assert word not in CODE, word
    for key in ("ports", "volumes", "tmpfs", "cap_add"):
        assert block_list(key), key
    assert hardening_list("security_opt")


def test_the_volumes_the_start_needs() -> None:
    mounts = [
        "secrets:/vault",
        "pgdata:/var/lib/postgresql",
        "documents:/data/documents",
        "backup-config:/data/backup-config",
        "caddy-data:/caddy-data",
        "caddy-authority:/data/authority",
        "update-backup:/update-backup",
    ]
    assert block_list("volumes") == mounts
    names = re.search(r"^volumes:\n((?:  [\w-]+:\n)+)", CODE + "\n", re.M)
    assert names
    assert [line.strip().rstrip(":") for line in names.group(1).splitlines()] == [
        mount.split(":")[0] for mount in mounts
    ]
    # Both bounded: a parser child taken over by a file can write /tmp, and memory is the
    # host's.
    tmpfs = ["/run:exec,mode=0755,size=2g", "/tmp:mode=1777,size=512m"]  # noqa: S108
    assert block_list("tmpfs") == tmpfs


def test_logs_rotate_and_restart_unless_stopped() -> None:
    assert 'max-size: "10m"' in TEXT
    assert 'max-file: "3"' in TEXT
    assert "driver: json-file" in TEXT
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
