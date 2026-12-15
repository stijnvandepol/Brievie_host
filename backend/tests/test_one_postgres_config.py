"""The PostgreSQL configuration of the image (S 5.3-5.5), read as text.

`deploy/brievie/postgres/` becomes `/etc/brievie/postgres/` in the image and is the only
configuration the server reads (S 5.4: `config_file`, `hba_file` and `ident_file` point there,
and the volume's own files are never read). That PostgreSQL accepts these files, and what the
connections get from them, is proven by the CI job `image` (`one-check.sh image-postgres`).
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
POSTGRES = ROOT / "deploy" / "brievie" / "postgres"

# S 5.5, row for row: (system user, database role). The order is the table's.
IDENT_TABLE = [
    ("api", "brievie_app"),
    ("worker", "brievie_app"),
    ("intake", "brievie_app"),
    ("courier", "brievie_app"),
    ("keeper", "brievie_app"),
    ("keeper", "brievie_backup"),
    ("init", "brievie_owner"),
    ("init", "brievie_backup"),
    ("init", "postgres"),
    ("root", "postgres"),
    ("root", "brievie_owner"),
    ("root", "brievie_app"),
    ("root", "brievie_backup"),
    ("postgres", "postgres"),
]

# S 5.4's table; the settings of S 5.3 are command-line flags (they beat every file), so they
# are not here.
SETTINGS = {
    "max_connections": "50",
    "shared_buffers": "128MB",
    "effective_cache_size": "512MB",
    "work_mem": "8MB",
    "maintenance_work_mem": "64MB",
    "max_parallel_workers_per_gather": "0",
    "max_parallel_maintenance_workers": "0",
    "max_wal_size": "1GB",
    "jit": "off",
    "log_destination": "stderr",
    "logging_collector": "off",
    "log_line_prefix": "'postgres %m [%p] '",
    "log_min_error_statement": "panic",
    "log_error_verbosity": "terse",
    "log_connections": "off",
    "log_disconnections": "off",
}


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def lines_of(name: str) -> list[str]:
    """The lines of a configuration file that are not comments or empty, whitespace folded."""
    return [
        " ".join(line.split())
        for line in (POSTGRES / name).read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def test_hba_is_one_peer_line() -> None:
    # No `host` line: even a mistaken `listen_addresses` would accept nobody over TCP.
    assert lines_of("pg_hba.conf") == ["local all all peer map=brievie"]
    assert (POSTGRES / "pg_hba.conf").read_text().count("\n") == 1


def test_ident_map_is_s_5_5() -> None:
    rows = [line.split() for line in lines_of("pg_ident.conf")]
    assert all(len(row) == 3 and row[0] == "brievie" for row in rows), rows
    assert [(row[1], row[2]) for row in rows] == IDENT_TABLE
    # No regular expression and no catch-all: a name is a plain system user.
    assert not [row for row in rows if row[1].startswith("/") or "\\" in row[1] or row[1] == "all"]


def test_conf_has_the_s_5_4_values() -> None:
    found: dict[str, str] = {}
    for line in lines_of("postgresql.conf"):
        match = re.fullmatch(r"([a-z_]+) ?= ?(.+?)( #.*)?", line)
        assert match, line
        assert match.group(1) not in found, f"{match.group(1)} twice"
        found[match.group(1)] = match.group(2)
    for name, value in SETTINGS.items():
        assert found.get(name) == value, name
    # Nothing but S 5.4: the security settings are command-line flags, and a file that also
    # set them could only disagree. No password or path of the volume either.
    assert set(found) == set(SETTINGS)


def test_claimed_is_one_comment_line() -> None:
    text = (POSTGRES / "claimed").read_text()
    assert text.startswith("# ")
    assert text.count("\n") == 1
    assert text.endswith("\n")
