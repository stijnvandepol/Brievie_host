"""The optional settings judged at the start (0.9.6): a value no process can start with is
refused at once, with the rule and never the value; every value that works today still does."""

import re
import string
from pathlib import Path

import pytest
from django.utils import translation

from apps.installer import setting_values

ROOT = Path(__file__).resolve().parents[2]
SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()

# Rows of the table "Optional settings" with a check of their own, or none to make.
OWN_CHECK = {
    "BRIEVIE_TRUSTED_PROXIES",  # brievie.E003 stops the api at once
    "BRIEVIE_SCAN_GID",  # entry's own sentence; only the scan folder stops
    "BRIEVIE_PUBLIC_HOSTNAME",  # a name: the start writes what Caddy serves
    "BRIEVIE_VPN_HOSTNAME",
    "BRIEVIE_BACKUP_REPOSITORY",  # the back-up says what it cannot reach
}


def _names(environ: dict[str, str]) -> list[str]:
    return [rule.shown for rule in setting_values.wrong(environ)]


def test_no_line_is_the_default_and_holds() -> None:
    assert setting_values.wrong({}) == []


@pytest.mark.parametrize(
    ("variable", "good", "bad"),
    [
        ("BRIEVIE_BACKUP_HOUR", ["0", "3", "23", " 3 "], ["25", "-1", "", "drie", "3.5"]),
        ("BRIEVIE_HTTPS_PORT", ["1", "8443", "65535"], ["0", "65536", "", "poort"]),
        ("BRIEVIE_MAX_UPLOAD_BYTES", ["1", "100000000"], ["0", "-5", "", "32MB"]),
        ("BRIEVIE_AUDIT_RETENTION_DAYS", ["90", "365"], ["89", "", "jaar"]),
        (
            "BRIEVIE_PUBLIC_WEB",
            ["true", "TRUE", "yes", "1", "false", "off", "0", ""],
            ["ja", "aan"],
        ),
        ("BRIEVIE_TRUST_DOCKER_GATEWAY", ["true", "on", "", "false"], ["nee", "maybe"]),
        ("BRIEVIE_BACKUP_AUTO_INIT", ["true", "false", ""], ["ja"]),
        ("BRIEVIE_AI_AUTOPILOT_ALLOWED", ["true", "false"], ["nooit"]),
        ("BRIEVIE_REQUIRE_SECOND_FACTOR", ["none", "server_admins", "everyone"], ["all", ""]),
        # An example of any length is read as empty (0.9.8), so the bad value is an own code.
        ("BRIEVIE_SETUP_TOKEN", ["", "x" * 16, "x" * 15], [string.ascii_lowercase[:15]]),
    ],
)
def test_each_rule_is_the_one_the_process_applies(
    variable: str, good: list[str], bad: list[str]
) -> None:
    for value in good:
        assert setting_values.wrong({variable: value}) == [], value
    for value in bad:
        assert [rule.variable for rule in setting_values.wrong({variable: value})] == [variable], (
            value
        )


def test_the_port_is_named_as_the_file_names_it() -> None:
    assert _names({"BRIEVIE_HTTPS_PORT": "0"}) == ["BRIEVIE_PORT"]


@pytest.mark.parametrize("language", ["nl", "en"])
def test_the_sentence_names_the_rule_and_never_the_value(language: str) -> None:
    secret = "kort-geheim"
    environ = {
        "BRIEVIE_BACKUP_HOUR": "25",
        "BRIEVIE_SETUP_TOKEN": secret,
        "BRIEVIE_PUBLIC_WEB": "ja",
        "BRIEVIE_REQUIRE_SECOND_FACTOR": "all",
        "BRIEVIE_AUDIT_RETENTION_DAYS": "30",
    }
    with translation.override(language):
        lines = [setting_values.sentence(rule) for rule in setting_values.wrong(environ)]
    assert len(lines) == 5
    text = "\n".join(lines)
    for value in (secret, '"ja"', "all.", "25", "30"):
        assert value not in text
    assert "23" in lines[0]
    assert all("\n" not in line for line in lines)


def test_every_row_of_the_table_is_judged_or_has_a_check_of_its_own() -> None:
    table = SELFHOST.split("\n### Optional settings\n", 1)[1].split("\n### ", 1)[0]
    # 0.9.7: the settings in the file are the table "What you fill in"; judged the same way.
    table += SELFHOST.split("\n### What you fill in\n", 1)[1].split("\n### ", 1)[0]
    rows = set(re.findall(r"^\| `(BRIEVIE_[A-Z_]+)` \|", table, re.M))
    rows -= {"BRIEVIE_HOSTNAME", "BRIEVIE_BACKUP_DIR"}  # a name check; the folder is a mount
    judged = {rule.shown for rule in setting_values.RULES}
    assert rows - OWN_CHECK <= judged
    assert rows >= OWN_CHECK


@pytest.mark.parametrize(
    "value",
    [
        "verander-mij-0123456789",
        "Change-Me-Please-0123",
        "changeme0123456789",
        "voorbeeld-installatiecode",
        "example-setup-code-1234",
        "your-own-code-goes-here",
        "aaaaaaaaaaaaaaaaaaaa",
        "1212121212121212",
    ],
)
def test_a_known_example_setup_token_is_not_used(value: str) -> None:
    assert setting_values.example_setup_token(value)


def test_an_own_setup_token_is_used_and_empty_is_not_set() -> None:
    import secrets

    assert not setting_values.example_setup_token(secrets.token_hex(12))
    assert not setting_values.example_setup_token("one-stack-planted-setup-token-0123")
    assert not setting_values.example_setup_token("")
    # Empty lines of the compose file are not set: nothing refuses the start.
    empty = {
        "BRIEVIE_SETUP_TOKEN": "",
        "BRIEVIE_PUBLIC_HOSTNAME": "",
        "BRIEVIE_PUBLIC_WEB": "false",
    }
    assert setting_values.wrong(empty) == []
    assert setting_values.wrong({"BRIEVIE_SETUP_TOKEN": "   "}) == []


@pytest.mark.parametrize("word", setting_values.EXAMPLE_WORDS)
def test_a_short_example_setup_token_does_not_refuse_the_start(word: str) -> None:
    """0.9.8 (review K1): an example of any length is not used (read as empty), so the
    start's own check lets it through; a short own code still refuses."""
    assert setting_values.example_setup_token(word)
    assert setting_values.wrong({"BRIEVIE_SETUP_TOKEN": word}) == []
    assert setting_values.wrong({"BRIEVIE_SETUP_TOKEN": "te-kort-123"}) != []


def test_a_short_setup_token_is_told_to_leave_the_value_empty() -> None:
    """The line is in the compose file (0.9.7), so the advice is to leave it empty."""
    (rule,) = setting_values.wrong({"BRIEVIE_SETUP_TOKEN": "te-kort-123"})
    with translation.override("en"):
        text = setting_values.sentence(rule)
    assert "or leave it empty" in text
    assert "remove the line" not in text


def test_a_server_name_loses_the_spaces_around_it() -> None:
    assert setting_values.server_name(" post.example.nl ") == "post.example.nl"
    assert setting_values.server_name("   ") == ""


@pytest.mark.parametrize(
    ("trust", "public", "said"),
    [
        ("true", "brievie.example.nl", True),
        ("yes", " brievie.example.nl ", True),
        ("false", "brievie.example.nl", False),
        ("true", "", False),
        ("true", "   ", False),
        ("", "brievie.example.nl", False),
    ],
)
def test_the_gateway_trusted_with_a_public_name_is_said_never_refused(
    trust: str, public: str, said: bool
) -> None:
    # Review of PR #179, B3: the start says it in the log; it does not refuse (a tunnel
    # forwards no port, and CI's one-stack runs this on purpose).
    environ = {"BRIEVIE_TRUST_DOCKER_GATEWAY": trust, "BRIEVIE_PUBLIC_HOSTNAME": public}
    assert setting_values.wrong(environ) == []
    lines = setting_values.risky(environ)
    assert bool(lines) is said
    for line in lines:
        assert "BRIEVIE_TRUST_DOCKER_GATEWAY" in line
        assert "brievie.example.nl" not in line
