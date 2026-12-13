"""Time limits on the app's database connections (audit, architecture #3; DECISIONS
2026-12 "Database time limits"). Settings are read in a fresh interpreter."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.db import connection

BACKEND = Path(__file__).resolve().parent.parent
_SCRIPT = (
    'from django.conf import settings\nprint(settings.DATABASES["default"]["OPTIONS"]["options"])'
)
_BASE = {"SECRET_KEY": "k" * 60, "DATABASE_URL": "postgres://u:p@h:5432/d"}


def options(**environ: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", _SCRIPT],
        cwd=BACKEND,
        env={
            "PATH": os.environ.get("PATH", ""),
            "DJANGO_SETTINGS_MODULE": "brievie.settings",
            **_BASE,
            **environ,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_app_connections_get_the_three_limits_by_default() -> None:
    result = options()
    assert result.returncode == 0, result.stderr
    assert "-c jit=off" in result.stdout
    assert "-c lock_timeout=15s" in result.stdout
    assert "-c statement_timeout=120s" in result.stdout
    assert "-c idle_in_transaction_session_timeout=15min" in result.stdout


def test_each_limit_can_be_changed_or_switched_off() -> None:
    result = options(
        BRIEVIE_DB_LOCK_TIMEOUT="5s",
        BRIEVIE_DB_STATEMENT_TIMEOUT="10min",
        BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT="0",
    )
    assert result.returncode == 0, result.stderr
    assert "-c lock_timeout=5s" in result.stdout
    assert "-c statement_timeout=10min" in result.stdout
    assert "-c idle_in_transaction_session_timeout=0" in result.stdout


@pytest.mark.parametrize(
    "value", ["15 s", "15s -c default_transaction_read_only=off", "-1", "soon", "15h", ""]
)
def test_a_limit_that_is_not_a_plain_duration_is_refused(value: str) -> None:
    """The value lands in libpq's `options`: anything but a number with a unit could carry
    another setting along."""
    result = options(BRIEVIE_DB_LOCK_TIMEOUT=value)
    assert result.returncode != 0
    assert "BRIEVIE_DB_LOCK_TIMEOUT" in result.stderr
    assert "default_transaction_read_only" not in result.stdout


def test_migrations_and_init_run_without_the_limits() -> None:
    """The owner role migrates (`init`, `make migrate`): a migration may lock and rewrite a
    big table for longer than a request may. `init`'s writable sessions (the update's
    back-up phase) are exempt as well."""
    owner = options(BRIEVIE_DB_ROLE="owner", DATABASE_OWNER_URL="postgres://o:p@h:5432/d")
    writable = options(BRIEVIE_INIT_WRITABLE="true")
    for result in (owner, writable):
        assert result.returncode == 0, result.stderr
        assert "-c jit=off" in result.stdout
        assert "lock_timeout" not in result.stdout
        assert "statement_timeout" not in result.stdout
        assert "idle_in_transaction_session_timeout" not in result.stdout


def test_the_test_connection_runs_with_the_limits() -> None:
    # The test run uses the app's settings (only the role differs), so every test runs
    # under the limits a request gets.
    assert "-c lock_timeout=15s" in str(settings.DATABASES["default"]["OPTIONS"]["options"])  # type: ignore[index]
    with connection.cursor() as c:
        c.execute("SHOW lock_timeout")
        lock = c.fetchone()
        c.execute("SHOW statement_timeout")
        statement = c.fetchone()
        c.execute("SHOW idle_in_transaction_session_timeout")
        idle = c.fetchone()
    assert lock == ("15s",)
    assert statement == ("2min",)
    assert idle == ("15min",)
