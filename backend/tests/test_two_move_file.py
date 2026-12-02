"""Text rules for deploy/brievie/docker-compose.move.yml, the moving variant (spec S 7.1, 7.2,
S 8): the user's two-container file plus four lines that mount the nine-service form's old
role volumes, so `entry` can wipe their key copies. No YAML parser (none is a dependency).

What it does when it runs is proven by the CI job `two-switch`.
"""

import re
from pathlib import Path

import pytest

from apps.installer import legacy_keys

ROOT = Path(__file__).resolve().parents[2]
USERS = (ROOT / "deploy" / "brievie" / "docker-compose.yml").read_text()
MOVE = (ROOT / "deploy" / "brievie" / "docker-compose.move.yml").read_text()
NINE = (ROOT / "deploy" / "compose" / "docker-compose.yml").read_text()
MOUNTS = [f"      - secrets-{role}:/legacy-keys/{role}" for role in legacy_keys.ROLES]
NAMES = [f"secrets-{role}" for role in legacy_keys.ROLES]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def without_the_move(text: str) -> str:
    lines = [line for line in text.splitlines(keepends=True) if "/legacy-keys/" not in line]
    result = "".join(lines)
    for name in NAMES:
        result = result.replace(f", {name}: {{}}", "")
    return result


def test_it_is_the_users_file_plus_the_four_old_role_volumes() -> None:
    assert without_the_move(MOVE) == USERS
    assert MOVE != USERS


def test_each_old_role_volume_is_mounted_where_entry_wipes_it() -> None:
    lines = MOVE.splitlines()
    found = [line.split(" #", 1)[0].rstrip() for line in lines if "/legacy-keys/" in line]
    assert found == MOUNTS
    # Written to (the wipe), so never read-only; and only into brievie.
    assert not [line for line in found if line.endswith(":ro")]
    assert MOVE.index("/legacy-keys/") < MOVE.index("\n  postgres:\n")


def test_the_volume_names_are_those_of_the_nine_service_file() -> None:
    """The same project name (`brievie`) and the same names, so Docker hands over the old
    volumes and makes no new empty ones."""
    assert re.search(r"^name: brievie$", MOVE, re.M)
    assert re.search(r"^name: brievie$", NINE, re.M)
    volumes = MOVE.rsplit("\nvolumes: ", 1)[1]
    for name in NAMES:
        assert f" {name}: {{}}" in volumes
        assert re.search(rf"^  {re.escape(name)}:\s*$", NINE, re.M), name
    assert "external" not in MOVE


def test_the_old_role_names_are_entrys() -> None:
    assert legacy_keys.ROLES == ("api", "keeper", "init", "intake")
    assert Path("/legacy-keys") == legacy_keys.ROOT


# --- moving, as SELFHOST tells it (plan T12) -----------------------------------------------

SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()
MOVING = SELFHOST.split("\n## 24a. ", 1)[1].split("\n## ", 1)[0]


def test_selfhost_shows_the_four_lines_of_the_moving_variant() -> None:
    assert "deploy/brievie/docker-compose.move.yml" in MOVING
    for line in MOVE.splitlines():
        if "/legacy-keys/" in line:
            assert line in MOVING, line
    # And the volume names, or Compose refuses the four lines.
    volumes = next(line for line in MOVE.splitlines() if line.startswith("volumes: "))
    assert volumes in MOVING


def test_selfhost_moves_a_nine_service_install_without_losing_data() -> None:
    assert "**never `-v`**" in MOVING
    # Both ways: the old containers are orphans of the new file, and the reverse.
    assert MOVING.count("--remove-orphans") >= 2
    assert "docker compose run --rm brievie ownership --legacy" in MOVING
    assert MOVING.index("ownership --legacy") < MOVING.rindex("--remove-orphans")
    removal = "docker volume rm " + " ".join(f"brievie_{name}" for name in NAMES)
    assert removal in MOVING


def test_selfhost_moves_a_wrapper_install() -> None:
    for words in (
        "./brievie move",
        "./brievie stop",
        "brievie import-keys /import/env",
        "BRIEVIE_ADOPT_VERSION",
        "pre-adopt-",
        "BRIEVIE_BACKUP_REPOSITORY",
        "BRIEVIE_PUBLIC_HOSTNAME",
    ):
        assert words in MOVING, words


WRAPPER_WAY_BACK = [
    "docker compose -f deploy/.move/docker-compose.yml stop brievie",
    "docker compose -f deploy/.move/docker-compose.yml run --rm brievie ownership --legacy",
    "docker compose -f deploy/.move/docker-compose.yml down",
    "./brievie start",
]


def test_selfhost_writes_the_way_back_of_a_wrapper_install() -> None:
    """After the first start of the new file the documents belong to the new users, so
    `./brievie start` alone cannot serve them (review of PR #74, lifecycle L4). The lines
    are one fenced block, as the job two-adopt types them."""
    wrapper = MOVING.split("### From a `./brievie` install", 1)[1]
    blocks = [
        "\n".join(line.strip() for line in b.strip().splitlines())
        for b in wrapper.split("```")[1::2]
    ]
    assert "\n".join(WRAPPER_WAY_BACK) in blocks
    job = (ROOT / ".github" / "workflows" / "ci.yml").read_text().split("\n  two-adopt:\n", 1)[1]
    job = job.split("\n  # ", 1)[0]
    for line in WRAPPER_WAY_BACK:
        typed = line.replace("docker compose -f deploy/.move/docker-compose.yml", "$COMPOSE")
        assert typed in job, typed
