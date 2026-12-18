"""The compose file holds the fill-in lines empty (0.9.7): an empty value is not set, for the
server and for the start's checks. None turns the public route or a warning on, and a known
example setup token is never used."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
FILLED_EMPTY = {
    "BRIEVIE_HOSTNAME": "nas.local",
    "BRIEVIE_HTTPS_PORT": "8443",
    "BRIEVIE_SETUP_TOKEN": "",
    "BRIEVIE_PUBLIC_HOSTNAME": "",
    "BRIEVIE_PUBLIC_WEB": "false",
    "BRIEVIE_BACKUP_AUTO_INIT": "true",
}


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: the settings run in a child process."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def _server(environ: dict[str, str]) -> dict[str, object]:
    script = (
        "import json, django; from django.conf import settings; django.setup();"
        "from apps.common import checks;"
        "found = checks.check_public_urls(None) + checks.check_names(None)"
        " + checks.check_external_access(None) + checks.check_trusted_proxies(None);"
        "print(json.dumps({'public': settings.BRIEVIE_PUBLIC_HOSTNAME,"
        " 'urls': settings.BRIEVIE_PUBLIC_URLS, 'web': settings.BRIEVIE_PUBLIC_WEB,"
        " 'token': bool(settings.BRIEVIE_SETUP_TOKEN),"
        " 'example': settings.BRIEVIE_SETUP_TOKEN_IS_EXAMPLE,"
        " 'checks': sorted(m.id for m in found)}))"
    )
    done = subprocess.run(  # noqa: S603 (our interpreter, a fixed program)
        [sys.executable, "-c", script],
        cwd=BACKEND,
        env={
            "PATH": os.environ.get("PATH", ""),
            "DJANGO_SETTINGS_MODULE": "brievie.settings",
            "SECRET_KEY": "k" * 60,
            "DATABASE_URL": "postgres://u:p@h:5432/d",
            **environ,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    loaded = json.loads(done.stdout.strip().splitlines()[-1])
    assert isinstance(loaded, dict)
    return loaded


def test_empty_lines_are_not_set_and_warn_about_nothing() -> None:
    found = _server(FILLED_EMPTY)
    assert found["public"] == ""
    assert found["urls"] == ["https://nas.local:8443"]
    assert found["web"] is False
    assert found["token"] is False
    assert found["example"] is False
    assert found["checks"] == []


def test_a_known_example_setup_token_is_not_used() -> None:
    example = "-".join(("verander", "mij", "0123456789"))  # made here: no literal code
    found = _server({**FILLED_EMPTY, "BRIEVIE_SETUP_TOKEN": example})
    assert found["token"] is False
    assert found["example"] is True


def test_the_start_judges_the_empty_lines_as_not_set() -> None:
    from apps.installer import banner, entry, setting_values

    assert setting_values.wrong(FILLED_EMPTY) == []
    # The derived names Caddy matches: an empty public name is the unset one.
    assert (
        entry.derived_environment("caddy", FILLED_EMPTY)["BRIEVIE_PUBLIC_HOST_MATCH"]
        == entry.PUBLIC_NAME_UNSET
    )
    text = "\n".join(
        banner.lines(FILLED_EMPTY, version="0.9.7", how="container", folder=None, set_up=False)
    )
    assert "Van buiten" not in text
    assert "De installatiecode staat in dit log." in text
