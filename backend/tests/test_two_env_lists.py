"""The environment per process (S 3.5): closed lists, compared with today's services.

`deploy/brievie/env/<process>` names what each process gets from the container's
environment; `entry.fixed_environment` writes the rest. The comparator that once checked the
lists against the nine-service file (removed in 0.7.0) is tested on small inputs.
"""

import re
from collections.abc import Mapping
from pathlib import Path

import pytest

from apps.common import ids
from apps.installer import entry, placement
from apps.installer.init_secrets import IMPORT_KEYS

ROOT = Path(__file__).resolve().parents[2]
LISTS = ROOT / "deploy" / "brievie" / "env"
COMPARED = ("api", "worker", "intake", "keeper", "init", "caddy")

# Written by the start, never taken from the container (the plan's list for T3).
FIXED = frozenset(
    {
        "DATABASE_URL",
        "BRIEVIE_PROXY_COUNT",
        "BRIEVIE_BEHIND_CADDY",
        "BRIEVIE_COMPOSE_INSTALL",
        "BRIEVIE_STRICT_SECRET_FILES",
        "BRIEVIE_DB_ROLE",
        "BRIEVIE_INIT_WRITABLE",
        "BRIEVIE_PUBLIC_HOST_MATCH",
    }
)
_DIR_SET = re.compile(r"BRIEVIE_[A-Z]+_DIR_SET")
# Named exception: the other literal database URLs (owner, back-up, superuser) are as fixed
# as DATABASE_URL; the run scripts write them (T6, T7).
_DATABASE_URL = re.compile(r"DATABASE_[A-Z]+_URL")
# Named exception: init loses the secrets of a remote back-up destination, plain and as a
# file, because the emergency back-up runs as the keeper (S 6.2). Only the keeper has them.
BACKUP_DESTINATION_SECRETS = frozenset(
    {
        "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY",
        "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY_FILE",
        "BRIEVIE_BACKUP_REST_PASSWORD",
        "BRIEVIE_BACKUP_REST_PASSWORD_FILE",
    }
)
REMOVED_FROM = {"init": BACKUP_DESTINATION_SECRETS}
# Named exception: init keeps no back-up password (S 3.4). It keeps the back-up role's
# database password: it sets that role's password, as the superuser it already is (T6).
KEY_FILES_REMOVED_FROM = {"init": {"BRIEVIE_BACKUP_PASSWORD_FILE"}}
DATABASE_PASSWORD_VARIABLES = frozenset(
    {
        "DATABASE_PASSWORD_FILE",
        "DATABASE_OWNER_PASSWORD_FILE",
        "DATABASE_BACKUP_PASSWORD_FILE",
        "DATABASE_SUPERUSER_PASSWORD_FILE",
    }
)


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def is_fixed(name: str, value: str) -> bool:
    """A variable the start writes itself. A `_FILE` is fixed only where the file names a
    key Brievie places (`/run/brievie/...`); the two a user sets for a remote back-up
    destination (`${...}`, a file in BRIEVIE_BACKUP_SECRETS_DIR) are the user's and stay in
    the keeper's list (named exception)."""
    return (
        name in FIXED
        or _DIR_SET.fullmatch(name) is not None
        or _DATABASE_URL.fullmatch(name) is not None
        or (name.endswith("_FILE") and value.startswith("/run/brievie/"))
    )


def expected_list(process: str, service_environment: Mapping[str, str]) -> set[str]:
    return {
        name
        for name, value in service_environment.items()
        if not is_fixed(name, value) and name not in REMOVED_FROM.get(process, set())
    }


def key_file_names(process: str, service_environment: Mapping[str, str]) -> set[str]:
    named = {
        name
        for name, value in service_environment.items()
        if name.endswith("_FILE") and value.startswith("/run/brievie/")
    }
    return named - KEY_FILES_REMOVED_FROM.get(process, set()) - DATABASE_PASSWORD_VARIABLES


def listed(process: str) -> set[str]:
    return set(entry.load_list(process, LISTS))


# --- the lists as such ------------------------------------------------------------------


def test_every_process_has_a_key_list_and_an_env_list() -> None:
    processes = set(ids.PROCESSES) - {"entry"}
    assert set(placement.PROCESS_FILES) == processes - {"postgres"}  # S 5.2: no key
    assert {p.name for p in LISTS.iterdir()} == processes


def test_postgres_gets_path_and_lang_and_nothing_else() -> None:
    """S 5.7: no Brievie setting and no `PG*` variable from the container reaches the server."""
    assert entry.load_list("postgres", LISTS) == ("PATH", "LANG")
    container = {"PATH": "/bin", "LANG": "C", "PGPASSWORD": "x", "PGOPTIONS": "-c fsync=off"}
    assert entry.fixed_environment("postgres", container) == {}
    assert entry.allowed_names("postgres", lists=LISTS) == {"PATH", "LANG"}
    assert entry.environment_for("postgres", container, lists=LISTS) == {
        "PATH": "/bin",
        "LANG": "C",
    }


def test_each_list_is_one_name_per_line() -> None:
    for path in LISTS.iterdir():
        for line in path.read_text().splitlines():
            assert not line or line.startswith("# ") or re.fullmatch(r"[A-Z][A-Z0-9_]*", line), (
                path.name,
                line,
            )
        entry.load_list(path.name, LISTS)  # parses, no name twice


def test_a_bad_list_is_refused(tmp_path: Path) -> None:
    (tmp_path / "api").write_text("GOOD\nnot-a-name\n")
    with pytest.raises(entry.EnvironmentListError):
        entry.load_list("api", tmp_path)
    (tmp_path / "api").write_text("TWICE\nTWICE\n")
    with pytest.raises(entry.EnvironmentListError):
        entry.load_list("api", tmp_path)


def test_the_parser_gets_path_and_lang_and_nothing_else() -> None:
    assert entry.load_list("parser", LISTS) == ("PATH", "LANG")
    assert entry.fixed_environment("parser", {"PATH": "/bin", "SECRET": "x"}) == {}
    assert entry.allowed_names("parser", lists=LISTS) == {"PATH", "LANG"}


def test_the_setup_token_reaches_only_the_api() -> None:
    holders = {p for p in placement.PROCESS_FILES if "BRIEVIE_SETUP_TOKEN" in listed(p)}
    assert holders == {"api"}


def test_the_plain_back_up_secrets_reach_only_the_keeper() -> None:
    for name in BACKUP_DESTINATION_SECRETS:
        holders = {p for p in placement.PROCESS_FILES if name in listed(p)}
        assert holders == {"keeper"}, name


def test_no_list_holds_a_key() -> None:
    plain_keys = {
        *IMPORT_KEYS,
        *placement.FILE_VARIABLES.values(),
        "DATABASE_PASSWORD",
        "DATABASE_OWNER_PASSWORD",
        "DATABASE_BACKUP_PASSWORD",
        "DATABASE_SUPERUSER_PASSWORD",
        "BRIEVIE_MASTER_KEY",
    }
    for process in placement.PROCESS_FILES:
        assert not listed(process) & plain_keys, process


def test_no_list_holds_a_fixed_name() -> None:
    for process in placement.PROCESS_FILES:
        for name in listed(process):
            assert not is_fixed(name, ""), (process, name)
        assert not listed(process) & {entry.STRICT_FLAG}, process
        if process != "parser":
            assert not listed(process) & set(entry.IMAGE_NAMES), process


# --- the comparator ---------------------------------------------------------------------


def test_the_comparator_drops_fixed_names_and_keeps_the_users_files() -> None:
    service = {
        "DATABASE_URL": "postgres://x",
        "DATABASE_OWNER_URL": "postgres://y",
        "SECRET_KEY_FILE": "/run/brievie/secret_key",
        "BRIEVIE_BACKUP_DIR_SET": "",
        "BRIEVIE_BACKUP_REST_PASSWORD_FILE": "",
        "BRIEVIE_BACKUP_REST_PASSWORD": "",
        "DEBUG": "false",
    }
    assert expected_list("keeper", service) == {
        "BRIEVIE_BACKUP_REST_PASSWORD_FILE",
        "BRIEVIE_BACKUP_REST_PASSWORD",
        "DEBUG",
    }
    assert expected_list("init", service) == {"DEBUG"}
    assert key_file_names("api", service) == {"SECRET_KEY_FILE"}


def test_the_comparator_finds_a_dropped_variable() -> None:
    service = {"DEBUG": "false", "BRIEVIE_NEW_SETTING": "1"}
    assert expected_list("api", service) != {"DEBUG"}
