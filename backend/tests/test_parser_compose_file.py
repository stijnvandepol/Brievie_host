"""Text rules for deploy/brievie/docker-compose.parser.yml, the user's file with the optional
parser container (design 2026-12-15). No YAML parser (none is a dependency). What it does when
it runs is proven by the CI job `one-parser`.

The file is the standard file (tests/test_one_compose_file.py) plus exactly the parser's
additions, so a change to the standard file must be made here too.
"""

import re
import tomllib
from pathlib import Path

import pytest

from apps import parser
from apps.common import ids

ROOT = Path(__file__).resolve().parents[2]
STANDARD = (ROOT / "deploy" / "brievie" / "docker-compose.yml").read_text()
FILE = ROOT / "deploy" / "brievie" / "docker-compose.parser.yml"
TEXT = FILE.read_text()
CODE = "\n".join(line for line in TEXT.splitlines() if not line.lstrip().startswith("#"))
SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()

# The standard file's one header line, and the parser file's in its place (0.9.5: the
# explanation is in docs/SELFHOST.md, not in the file).
HEADER_STANDARD = (
    "# Explained in docs/SELFHOST.md, section 24; a Synology (DSM 7) uses "
    "brievie-compose-parser.yml.\n"
)
HEADER = (
    "# Explained in docs/SELFHOST.md, section 24b: with the parser container (Synology DSM 7).\n"
)
IMAGE = "    image: ghcr.io/stijnvandepol/brievie:"
ANCHORED = "    image: &brievie-image ghcr.io/stijnvandepol/brievie:"
MOUNT_AFTER = "      - update-backup:/update-backup\n"
MOUNT = "      - parser-io:/parser-io:ro\n"
SERVICE = f"""
  # The parser container: do not change (section 24b).
  parser:
    image: *brievie-image
    entrypoint: ["/app/deploy/brievie/parser-external"]
    user: "0:{ids.PARSE_GID}"
    network_mode: none
    volumes:
      - parser-io:{parser.EXTERNAL}
    <<: *hardening
    tmpfs:
      - /tmp:mode=1777,size=512m
    cap_add:
      - SETUID
      - SETGID
      - KILL
    healthcheck:
      test: ["CMD", "/app/deploy/brievie/parser-external", "--health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 1m
"""
VOLUME = f"""  parser-io:
    driver_opts:
      type: tmpfs
      device: tmpfs
      o: "size=1m,nr_inodes=64,uid=0,gid={ids.PARSE_GID},mode=0750"
"""
# The hardening both services share (`x-hardening`, taken over with `<<: *hardening`).
HARDENING = (
    (ROOT / "deploy" / "brievie" / "docker-compose.yml")
    .read_text()
    .split("x-hardening: &hardening\n", 1)[1]
    .split("\n\n", 1)[0]
)


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def with_parser(standard: str) -> str:
    """The standard file with the parser's additions, each in exactly one place."""
    for once in (HEADER_STANDARD, IMAGE, MOUNT_AFTER, "\nvolumes:\n"):
        assert standard.count(once) == 1, once
    text = standard.replace(HEADER_STANDARD, HEADER)
    text = text.replace(IMAGE, ANCHORED)
    text = text.replace(MOUNT_AFTER, MOUNT_AFTER + MOUNT)
    text = text.replace("\nvolumes:\n", SERVICE + "\nvolumes:\n")
    return text + VOLUME


def test_the_file_is_the_standard_file_plus_the_parser() -> None:
    assert with_parser(STANDARD) == TEXT


def test_two_services_and_the_parser_has_no_network() -> None:
    # The services block only: the shared x-hardening block above it holds no service.
    services = CODE.split("\nservices:\n", 1)[1].split("\nvolumes:\n")[0]
    assert re.findall(r"^([\w-]+):", CODE, re.M) == ["name", "x-hardening", "services", "volumes"]
    assert re.findall(r"^  ([\w-]+):$", services, re.M) == ["brievie", "parser"]
    block = services.split("\n  parser:\n", 1)[1]
    assert "    network_mode: none\n" in block
    for word in ("ports", "environment", "privileged", "networks", "depends_on", "CHOWN"):
        assert word not in block, word
    # Only the socket's volume: no document, key, database or back-up of Brievie's.
    assert re.findall(r"^      - (.+)$", block.split("    volumes:\n", 1)[1], re.M)[0] == (
        f"parser-io:{parser.EXTERNAL}"
    )
    assert block.count(":/") == 1  # the volume, nothing else


def test_the_parser_server_is_root_with_three_capabilities_and_no_more() -> None:
    """Threat model (design S 4): the server must make each child another user, so it is
    root of the container with SETUID, SETGID and KILL only (`external.CAPABILITIES`)."""
    from apps.parser import external

    block = CODE.split("\n  parser:\n", 1)[1].split("\nvolumes:\n", 1)[0]
    assert f'    user: "0:{ids.PARSE_GID}"\n' in block
    # read_only, cap_drop ALL and no-new-privileges come from the shared hardening.
    assert "    <<: *hardening\n" in block
    assert "  read_only: true" in HARDENING
    assert "  cap_drop:\n    - ALL" in HARDENING
    assert "    - no-new-privileges:true" in HARDENING
    assert "    cap_add:\n      - SETUID\n      - SETGID\n      - KILL\n" in block
    assert external.CAPABILITIES == (1 << 5) | (1 << 6) | (1 << 7)
    assert external.CHILD_IDS == (ids.PARSER, ids.PARSER)
    assert '    entrypoint: ["/app/deploy/brievie/parser-external"]\n' in block
    assert ids.PROCESSES["api"].groups.count(ids.PARSE_GID) == 1
    assert ids.PROCESSES["worker"].groups.count(ids.PARSE_GID) == 1


def test_the_image_is_named_once_and_the_parser_follows_it() -> None:
    version = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())["project"]["version"]
    assert f"{ANCHORED}{version}\n" in TEXT
    assert len(re.findall(r"/brievie:", TEXT)) == 1
    assert "    image: *brievie-image\n" in TEXT


def test_the_brievie_container_mounts_the_socket_read_only() -> None:
    assert f"      - parser-io:{parser.EXTERNAL}:ro\n" in TEXT


def test_the_socket_volume_is_a_small_tmpfs_of_the_parser() -> None:
    assert TEXT.endswith(VOLUME)
    assert "type: tmpfs" in VOLUME


def test_the_revision_is_the_standard_files() -> None:
    assert TEXT.count('      BRIEVIE_COMPOSE_REVISION: "3"\n') == 1


def test_nothing_compose_2_20_2_cannot_read() -> None:
    for word in ("include", "extends", "configs", "container_name", "latest", "profiles", "!"):
        assert word not in CODE, word


def test_selfhost_explains_the_parser_container() -> None:
    section = SELFHOST.split("\n## 24b. ", 1)[1].split("\n## ", 1)[0]
    for needle in (
        "`brievie-compose-parser.yml`",
        "deploy/brievie/docker-compose.parser.yml",
        "Niet getest",
        "network_mode: none",
        "Brieven lezen",
    ):
        assert needle in section, needle
