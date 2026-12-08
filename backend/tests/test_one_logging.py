"""Quiet logs in the one-container form (spec S 11): no gunicorn control socket, and
PostgreSQL's log carries no statement and no DETAIL, CONTEXT or QUERY line."""

import re
from pathlib import Path

from brievie import gunicorn_config

REPOSITORY = Path(__file__).resolve().parents[2]
POSTGRES_CONF = REPOSITORY / "deploy" / "brievie" / "postgres" / "postgresql.conf"


def test_gunicorn_control_socket_disabled() -> None:
    # gunicorn 25.1+ starts a control socket for `gunicornc` at $HOME/.gunicorn; the api's
    # home is /nonexistent on a read-only root ("Control server error: [Errno 30]").
    assert gunicorn_config.control_socket_disable is True


def _setting(name: str) -> str:
    for line in POSTGRES_CONF.read_text().splitlines():
        match = re.fullmatch(rf"{name}\s*=\s*('[^']*'|\S+)\s*(#.*)?", line)
        if match:
            return match.group(1).strip("'")
    return ""


def test_postgres_logs_no_statement_and_no_detail_lines() -> None:
    assert _setting("log_min_error_statement") == "panic"
    assert _setting("log_error_verbosity") == "terse"
    assert _setting("log_statement") in ("", "none")


def test_postgres_lines_are_told_apart_from_brievies() -> None:
    assert _setting("log_line_prefix").startswith("postgres ")


def test_privacy_says_which_messages_may_still_quote_a_value() -> None:
    text = (REPOSITORY / "docs" / "PRIVACY.md").read_text()
    assert "log_error_verbosity" in text
    assert "invalid input syntax" in text
    assert "docker compose logs brievie" in text
    # The old claim (a failing statement is logged by default, in another container) is gone.
    assert "log_min_error_statement = error" not in text
    # The exception in CLAUDE.md stays, worded as the configuration has it.
    claude = (REPOSITORY / "CLAUDE.md").read_text()
    assert "PostgreSQL logs no failing statement" in claude
    assert "can hold a failing statement" not in claude


def test_the_one_line_that_stays_is_named_in_privacy() -> None:
    text = (REPOSITORY / "docs" / "PRIVACY.md").read_text()
    assert "procrastinate_jobs_queueing_lock_idx_v1" in text
    # The check lets exactly that constraint's ERROR through, and the log check exists.
    script = (REPOSITORY / ".github" / "scripts" / "one-check.sh").read_text()
    assert "procrastinate_jobs_queueing_lock_idx_v1" in script
    assert "Control server error" in script
