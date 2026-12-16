"""The compact form in docs/SELFHOST.md (section 24b) stays the file with the parser container.

Documentation only: no release asset. That its services and volumes equal the long file's is
checked after Docker has processed both (`.github/scripts/compact-parity.py`, CI job
`one-parser`); here the parts that need no Docker.
"""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "compact_parity", ROOT / ".github" / "scripts" / "compact-parity.py"
)
assert spec is not None
assert spec.loader is not None
parity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parity)

BLOCK = parity.compact_block((ROOT / "docs" / "SELFHOST.md").read_text())
LONG = parity.PARSER_FILE.read_text()
IMAGE = re.compile(r"image: (?:&\S+ )?(ghcr\.io/[^/\s]+/brievie:\S+)")
REVISION = re.compile(r'BRIEVIE_COMPOSE_REVISION: "(\d+)"')


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_the_compact_form_has_the_same_image_and_revision_as_the_long_file() -> None:
    assert IMAGE.findall(BLOCK) == IMAGE.findall(LONG)[:1]
    assert REVISION.findall(BLOCK) == REVISION.findall(LONG)


def test_the_parser_follows_the_image_through_an_anchor() -> None:
    assert "image: &image " in BLOCK
    assert "image: *image" in BLOCK


def test_the_compact_form_is_not_a_release_asset() -> None:
    release = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "compact" not in release.lower()


def test_the_comparison_names_every_difference() -> None:
    same = {"services": {"a": {"x": 1}}, "volumes": {"v": None}}
    assert parity.differences(same, same) == []
    other = {"services": {"a": {"x": 2}, "b": {}}, "volumes": {"v": None}}
    assert len(parity.differences(same, other)) == 2
