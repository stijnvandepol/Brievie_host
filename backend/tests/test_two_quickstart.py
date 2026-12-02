"""deploy/brievie/quickstart.yml, the compact two-container file without comments (the
website's quickstart), may never drift from deploy/brievie/docker-compose.yml, the explained
file: read as YAML both are the same data. The only lines the explained file may have beyond
the quickstart are comments: its explanation, and the optional back-up folder, scan folder
and scan group, which stay commented out there.
"""

import re
from pathlib import Path

import pytest

from apps.installer import entry
from tests.compose_yaml import Value, load, strip_comment

ROOT = Path(__file__).resolve().parents[2]
EXPLAINED_FILE = ROOT / "deploy" / "brievie" / "docker-compose.yml"
QUICK_FILE = ROOT / "deploy" / "brievie" / "quickstart.yml"
EXPLAINED = EXPLAINED_FILE.read_text()
QUICK = QUICK_FILE.read_text()
# The optional lines, commented out in the explained file and absent from the quickstart.
OPTIONAL = (
    re.compile(r"      # BRIEVIE_SCAN_GID: \"\d+\" # <-- .*"),
    re.compile(r"      # - /\S+:/backup # <-- .*"),
    re.compile(r"      # - /\S+:/scan # <-- .*"),
)


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def at(data: Value, *path: str) -> Value:
    """The value under `path`, each step a mapping."""
    for key in path:
        assert isinstance(data, dict), key
        data = data[key]
    return data


def test_both_files_are_the_same_data() -> None:
    assert load(QUICK) == load(EXPLAINED)


def test_the_quickstart_is_compact_and_has_no_comment() -> None:
    assert "#" not in QUICK
    assert QUICK.endswith("\n")
    assert len(QUICK.splitlines()) <= 36
    # Each line of the quickstart is a line of the explained file without its comment.
    explained = [strip_comment(line) for line in EXPLAINED.splitlines()]
    for line in QUICK.splitlines():
        assert line in explained, line


def test_the_explained_file_differs_only_in_comments_and_the_optional_lines() -> None:
    quick = QUICK.splitlines()
    rest = [line for line in EXPLAINED.splitlines() if strip_comment(line) not in quick]
    for line in rest:
        # A whole-line comment: the header, or one of the three optional lines.
        assert line.lstrip().startswith("#"), line
        looks_like_yaml = re.match(r"\s+# (- |[A-Z_]+: )", line)
        if looks_like_yaml:
            assert any(p.fullmatch(line) for p in OPTIONAL), line
    for pattern in OPTIONAL:
        assert sum(bool(pattern.fullmatch(line)) for line in rest) == 1, pattern.pattern


def test_neither_file_sets_the_scan_group_or_a_folder() -> None:
    """Without `BRIEVIE_SCAN_GID` intake takes the image's default group 100 (`users`)."""
    for data in (load(QUICK), load(EXPLAINED)):
        environment = at(data, "services", "brievie", "environment")
        assert isinstance(environment, dict)
        assert "BRIEVIE_SCAN_GID" not in environment
        volumes = at(data, "services", "brievie", "volumes")
        assert isinstance(volumes, list)
        assert not [v for v in volumes if str(v).endswith((":/backup", ":/scan"))]
    assert entry.SCAN_GID_DEFAULT == "100"
    assert entry.derived_environment("intake", {}) == {entry.SCAN_GID: "100"}
    assert entry.scan_group({}) == 100


def test_logs_are_bounded_in_both_files() -> None:
    """Docker's json-file log has no limit of its own; an image cannot set one."""
    bounded = {"driver": "json-file", "options": {"max-size": "10m", "max-file": "3"}}
    for data in (load(QUICK), load(EXPLAINED)):
        for name in ("brievie", "postgres"):
            assert at(data, "services", name, "logging") == bounded


def test_the_quickstart_uses_the_placeholder_and_the_default_ports() -> None:
    brievie = at(load(QUICK), "services", "brievie")
    assert at(brievie, "environment", "BRIEVIE_HOSTNAME") == "verander-mij.local"
    assert at(brievie, "environment", "BRIEVIE_HTTPS_PORT") == "443"
    assert at(brievie, "environment", "BRIEVIE_COMPOSE_REVISION") == "2"
    assert at(brievie, "ports") == ["80:8080", "443:8443"]


# --- the reader itself: it sees a change, and refuses what it does not know ---------------


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"443:8443"]', '"8443:8443"]'),
        ('BRIEVIE_HTTPS_PORT: "443"', "BRIEVIE_HTTPS_PORT: 443"),
        ("      - documents:/data/documents\n", ""),
        ("read_only: true", "read_only: false"),
        ('max-file: "3"', 'max-file: "4"'),
        ("KILL]", "KILL, NET_ADMIN]"),
        ("update-backup: {} }", "update-backup: {}, extra: {} }"),
        ("    networks: [db]\n", "    networks: [default, db]\n"),
    ],
)
def test_a_change_to_the_quickstart_is_drift(old: str, new: str) -> None:
    assert old in QUICK
    assert load(QUICK.replace(old, new, 1)) != load(EXPLAINED)


def test_an_uncommented_optional_line_is_drift() -> None:
    line = next(x for x in EXPLAINED.splitlines() if x.startswith("      # - ") and ":/scan" in x)
    assert load(EXPLAINED.replace(line, line.replace("# - ", "- ", 1))) != load(QUICK)


@pytest.mark.parametrize(
    "text",
    [
        "a: &x 1\n",
        "a: 'b'\n",
        "a: |\n  b\n",
        "a:\n\tb: 1\n",
        "a:\n   b: 1\n",
        "a: 1\na: 2\n",
        "a: [1, 2\n",
        'a: "b\n',
        "a:b\n",
        "- a\n",
    ],
)
def test_the_reader_refuses_what_is_not_in_its_subset(text: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        load(text)


def test_the_reader_reads_the_subset() -> None:
    text = (
        "# a comment\n"
        "name: x # another\n"
        "s:\n"
        "  a:\n"
        '    e: { K: "1", L: /p/q, M: { n: "2" } }\n'
        "    v:\n"
        "      - a:/b\n"
        '      - "c:/d:ro"\n'
        '    p: ["80:8080", x]\n'
        "    t: true\n"
        "    g: 70s\n"
        "    i: 7\n"
    )
    assert load(text) == {
        "name": "x",
        "s": {
            "a": {
                "e": {"K": "1", "L": "/p/q", "M": {"n": "2"}},
                "v": ["a:/b", "c:/d:ro"],
                "p": ["80:8080", "x"],
                "t": True,
                "g": "70s",
                "i": 7,
            }
        },
    }
