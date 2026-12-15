"""The environment lists of the processes, frozen (review of Task 11, I4).

Until 0.7.0 each list in `deploy/brievie/env/<process>` was proven equal to the environment of
the matching service of the nine-service file. That file is gone, so the content proven at
the last commit that still had it (f51d344) is the oracle here, as literal data: dropping a
name from a list (the worker's nightly session sweep would then run on the defaults instead
of the configured limits), or adding one, fails a test and is a decision.
"""

from pathlib import Path

import pytest

from apps.installer import entry

LISTS = Path(__file__).resolve().parents[2] / "deploy" / "brievie" / "env"

FROZEN: dict[str, tuple[str, ...]] = {
    "api": (
        "ALLOWED_HOSTS",
        "BRIEVIE_AI_AUTOPILOT_ALLOWED",
        "BRIEVIE_BACKUP_DIR_HOST",
        "BRIEVIE_BACKUP_REPOSITORY",
        "BRIEVIE_COMPOSE_REVISION",
        "BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT",
        "BRIEVIE_DB_LOCK_TIMEOUT",
        "BRIEVIE_DB_STATEMENT_TIMEOUT",
        "BRIEVIE_HOSTNAME",
        "BRIEVIE_HSTS_SECONDS",
        "BRIEVIE_HTTPS_PORT",
        "BRIEVIE_MAX_BODY_BYTES",
        "BRIEVIE_MAX_UPLOAD_BYTES",
        "BRIEVIE_PUBLIC_HOSTNAME",
        "BRIEVIE_PUBLIC_URLS",
        "BRIEVIE_PUBLIC_WEB",
        "BRIEVIE_REQUIRE_SECOND_FACTOR",
        "BRIEVIE_SECOND_FACTOR_GRACE_DAYS",
        "BRIEVIE_SESSION_IDLE_DAYS",
        "BRIEVIE_SESSION_MAX_DAYS",
        "BRIEVIE_SETUP_TOKEN",
        "BRIEVIE_TRUSTED_PROXIES",
        "BRIEVIE_TRUSTED_PROXIES_WIDE",
        "BRIEVIE_TRUST_DOCKER_GATEWAY",
        "BRIEVIE_VPN_HOSTNAME",
        "CSRF_COOKIE_SECURE",
        "CSRF_TRUSTED_ORIGINS",
        "SESSION_COOKIE_SECURE",
    ),
    "caddy": (
        "BRIEVIE_HOSTNAME",
        "BRIEVIE_HSTS_SECONDS",
        "BRIEVIE_MAX_BODY_BYTES",
        "BRIEVIE_MAX_UPLOAD_BYTES",
        "BRIEVIE_PUBLIC_HOSTNAME",
        "BRIEVIE_TRUSTED_PROXIES",
        "BRIEVIE_VPN_HOSTNAME",
    ),
    "init": (
        "BRIEVIE_ADOPT_VERSION",
        "BRIEVIE_BACKUP_APPEND_ONLY",
        "BRIEVIE_BACKUP_AUTO_INIT",
        "BRIEVIE_BACKUP_REPOSITORY",
        "BRIEVIE_BACKUP_REST_USERNAME",
        "BRIEVIE_BACKUP_S3_ACCESS_KEY_ID",
        "BRIEVIE_COMPOSE_REVISION",
        "BRIEVIE_HOSTNAME",
        "BRIEVIE_HTTPS_PORT",
        "BRIEVIE_HTTP_PORT",
        "BRIEVIE_REQUIRE_SECOND_FACTOR",
        "BRIEVIE_SECOND_FACTOR_GRACE_DAYS",
        "BRIEVIE_VERSION",
    ),
    # Export-integration S 5.1 (2026-12, after the oracle): what the worker needs to open a
    # letter, nothing of the back-up; the server's names and port make the letter link a
    # webhook carries (S 7.3, slice 4).
    "courier": (
        "BRIEVIE_COMPOSE_REVISION",
        "BRIEVIE_HOSTNAME",
        "BRIEVIE_HTTPS_PORT",
        "BRIEVIE_PUBLIC_HOSTNAME",
        "BRIEVIE_PUBLIC_URLS",
        "BRIEVIE_PUBLIC_WEB",
        "BRIEVIE_VPN_HOSTNAME",
    ),
    "intake": (
        "BRIEVIE_COMPOSE_REVISION",
        "BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT",
        "BRIEVIE_DB_LOCK_TIMEOUT",
        "BRIEVIE_DB_STATEMENT_TIMEOUT",
        "BRIEVIE_HOSTNAME",
        "BRIEVIE_MAX_UPLOAD_BYTES",
    ),
    "keeper": (
        "BRIEVIE_BACKUP_APPEND_ONLY",
        "BRIEVIE_BACKUP_HOUR",
        "BRIEVIE_BACKUP_REPOSITORY",
        "BRIEVIE_BACKUP_REST_PASSWORD",
        "BRIEVIE_BACKUP_REST_PASSWORD_FILE",
        "BRIEVIE_BACKUP_REST_USERNAME",
        "BRIEVIE_BACKUP_S3_ACCESS_KEY_ID",
        "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY",
        "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY_FILE",
        "BRIEVIE_COMPOSE_REVISION",
        "BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT",
        "BRIEVIE_DB_LOCK_TIMEOUT",
        "BRIEVIE_DB_STATEMENT_TIMEOUT",
        "BRIEVIE_HOSTNAME",
    ),
    "parser": (
        "PATH",
        "LANG",
    ),
    "postgres": (
        "PATH",
        "LANG",
    ),
    "publish": (),
    "worker": (
        "BRIEVIE_AI_AUTOPILOT_ALLOWED",
        "BRIEVIE_AUDIT_RETENTION_DAYS",
        "BRIEVIE_COMPOSE_REVISION",
        "BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT",
        "BRIEVIE_DB_LOCK_TIMEOUT",
        "BRIEVIE_DB_STATEMENT_TIMEOUT",
        "BRIEVIE_HOSTNAME",
        "BRIEVIE_REQUIRE_SECOND_FACTOR",
        "BRIEVIE_SECOND_FACTOR_GRACE_DAYS",
        "BRIEVIE_SESSION_IDLE_DAYS",
        "BRIEVIE_SESSION_MAX_DAYS",
    ),
}

# The defaults the start gives a process whose variable the user's file leaves out (they
# equal what the nine-service file said, `${NAME:-default}`; S 12.1 notes the https port).
FROZEN_DEFAULTS: dict[str, dict[str, str]] = {
    "api": {"BRIEVIE_HSTS_SECONDS": "0"},
    "caddy": {
        "BRIEVIE_HSTS_SECONDS": "0",
        "BRIEVIE_MAX_BODY_BYTES": "2621440",
        "BRIEVIE_MAX_UPLOAD_BYTES": "33554432",
        "BRIEVIE_TRUSTED_PROXIES": "127.0.0.1/32",
    },
    "init": {"BRIEVIE_HTTPS_PORT": "8443"},
}


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_every_process_has_its_frozen_list_and_no_other_list_exists() -> None:
    assert sorted(path.name for path in LISTS.iterdir()) == sorted(FROZEN)


@pytest.mark.parametrize("process", sorted(FROZEN))
def test_a_list_holds_exactly_its_frozen_names(process: str) -> None:
    assert sorted(entry.load_list(process, LISTS)) == sorted(FROZEN[process])


def test_the_defaults_are_the_frozen_ones() -> None:
    assert entry.DEFAULTS == FROZEN_DEFAULTS
