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
