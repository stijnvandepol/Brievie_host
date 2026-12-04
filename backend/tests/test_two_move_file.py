"""How SELFHOST section 24a moves a 0.6.0 install (plan T12 of 2C). The moving variant
deploy/brievie/docker-compose.move.yml is gone with the one-container file (Task 9 of
2026-12-03, spec S 8.4: its four lines are not offered again; the nine-service leg of
`one-switch` moves without them). SELFHOST is rewritten in Task 12. No YAML parser.
"""

from pathlib import Path

import pytest

from apps.installer import legacy_keys

ROOT = Path(__file__).resolve().parents[2]
NAMES = [f"secrets-{role}" for role in legacy_keys.ROLES]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_the_old_role_names_are_entrys() -> None:
    assert legacy_keys.ROLES == ("api", "keeper", "init", "intake")
    assert Path("/legacy-keys") == legacy_keys.ROOT


# --- moving, as SELFHOST tells it (plan T12) -----------------------------------------------

SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()
MOVING = SELFHOST.split("\n## 24a. ", 1)[1].split("\n## ", 1)[0]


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
