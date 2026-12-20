import secrets
import threading
from io import StringIO

import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client
from pytest_django import Settings

from apps.accounts.models import SetupToken, User
from apps.accounts.services import prepare_setup_token, sha256_hex
from apps.workspaces.models import Workspace
from tests.factories import UserFactory
from tests.helpers import post_json

BODY: dict[str, object] = {
    "email": "beheer@example.nl",
    "password": "een-lang-wachtwoord-2026",
    "name": "Anna de Vries",
    "workspace_name": "Thuis",
    "workspace_kind": "home",
}


@pytest.fixture(autouse=True)
def _no_env_token(settings: Settings) -> None:
    settings.BRIEVIE_SETUP_TOKEN = ""


def generated_token() -> str:
    out = StringIO()
    call_command("prepare_setup_token", stdout=out)
    lines = [line for line in out.getvalue().splitlines() if line.startswith("Setup code: ")]
    assert len(lines) == 1, out.getvalue()
    return lines[0].removeprefix("Setup code: ")


def test_correct_generated_token_sets_up_the_server() -> None:
    token = generated_token()

    r = post_json(Client(), "/setup", {**BODY, "setup_token": token})

    assert r.status_code == 201
    assert User.objects.count() == 1


def test_wrong_token_is_403_and_creates_nothing() -> None:
    generated_token()

    r = post_json(Client(), "/setup", {**BODY, "setup_token": "fout-token"})

    assert r.status_code == 403
    assert r.json()["code"] == "setup_token_invalid"
    # The log's own words, so the code can be found there (0.9.7 test report).
    assert '"Setup code:"' in r.json()["message"]
    assert User.objects.count() == 0
    assert Workspace.objects.count() == 0


@pytest.mark.parametrize("token", [None, ""])
def test_missing_or_empty_token_is_422_and_creates_nothing(token: str | None) -> None:
    generated_token()
    body = dict(BODY) if token is None else {**BODY, "setup_token": token}

    r = post_json(Client(), "/setup", body)

    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"
    assert User.objects.count() == 0


def test_setup_token_is_required_in_the_contract() -> None:
    from brievie.api import api

    schema = api.get_openapi_schema()["components"]["schemas"]["SetupIn"]
    assert "setup_token" in schema["required"]
    assert schema["properties"]["setup_token"]["minLength"] == 1


def test_token_is_deleted_and_unusable_after_setup() -> None:
    token = generated_token()
    assert post_json(Client(), "/setup", {**BODY, "setup_token": token}).status_code == 201

    assert SetupToken.objects.count() == 0
    r = post_json(Client(), "/setup", {**BODY, "email": "b@example.nl", "setup_token": token})
    assert r.status_code == 409
    assert User.objects.count() == 1


def test_env_token_is_used_and_nothing_is_generated(settings: Settings) -> None:
    settings.BRIEVIE_SETUP_TOKEN = "uit-de-omgeving-123"
    out = StringIO()
    call_command("prepare_setup_token", stdout=out)

    assert "Setup code: " not in out.getvalue()
    assert SetupToken.objects.count() == 0
    wrong = post_json(Client(), "/setup", {**BODY, "setup_token": "fout"})
    assert wrong.status_code == 403
    # The log prints no code then: the message points at the owner's own (0.9.8, K2).
    assert "BRIEVIE_SETUP_TOKEN" in wrong.json()["message"]
    assert "Setup code:" not in wrong.json()["message"]
    r = post_json(Client(), "/setup", {**BODY, "setup_token": "uit-de-omgeving-123"})
    assert r.status_code == 201


def test_generated_token_is_stored_only_as_a_hash() -> None:
    token = generated_token()

    stored = SetupToken.objects.get()
    assert stored.token_hash == sha256_hex(token)
    with connection.cursor() as c:
        for table in connection.introspection.table_names():
            c.execute(f'SELECT * FROM "{table}"')  # noqa: S608 - names from introspection
            for row in c.fetchall():
                assert not any(token in str(value) for value in row), table


def test_token_is_generated_once_and_printed_once() -> None:
    first = generated_token()
    out = StringIO()
    call_command("prepare_setup_token", stdout=out)

    assert first not in out.getvalue()
    assert "Setup code: " not in out.getvalue()
    assert SetupToken.objects.get().token_hash == sha256_hex(first)


def test_new_flag_replaces_the_token() -> None:
    first = generated_token()
    out = StringIO()
    call_command("prepare_setup_token", "--new", stdout=out)
    second = out.getvalue().split("Setup code: ")[1].split()[0]

    assert second != first
    assert post_json(Client(), "/setup", {**BODY, "setup_token": first}).status_code == 403
    assert post_json(Client(), "/setup", {**BODY, "setup_token": second}).status_code == 201


def test_nothing_is_generated_once_a_user_exists() -> None:
    UserFactory.create()
    out = StringIO()
    call_command("prepare_setup_token", stdout=out)

    assert "Setup code: " not in out.getvalue()
    assert SetupToken.objects.count() == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_preparation_creates_one_token() -> None:
    barrier = threading.Barrier(2)
    printed: list[str | None] = []

    def run() -> None:
        try:
            barrier.wait(timeout=10)
            printed.append(prepare_setup_token())
        finally:
            connection.close()

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(p is None for p in printed) == [False, True]
    assert SetupToken.objects.count() == 1


def test_setup_attempts_are_rate_limited() -> None:
    generated_token()
    client = Client(REMOTE_ADDR="198.51.100.20")
    for _ in range(10):
        assert post_json(client, "/setup", {**BODY, "setup_token": "fout"}).status_code == 403

    r = post_json(client, "/setup", {**BODY, "setup_token": "fout"})

    assert r.status_code == 429
    assert r.json()["code"] == "too_many_attempts"


def test_get_setup_reveals_nothing_about_the_token() -> None:
    generated_token()
    assert Client().get("/api/v1/setup").json() == {"needs_setup": True}


def test_surrounding_whitespace_is_ignored_for_a_generated_token() -> None:
    token = generated_token()

    r = post_json(Client(), "/setup", {**BODY, "setup_token": f"  {token}\n"})

    assert r.status_code == 201


def test_surrounding_whitespace_is_ignored_for_a_configured_token(settings: Settings) -> None:
    settings.BRIEVIE_SETUP_TOKEN = "eigen-installatiecode-2026"

    r = post_json(Client(), "/setup", {**BODY, "setup_token": " eigen-installatiecode-2026 "})

    assert r.status_code == 201


# --- a code that survives a new container (0.9.3, found on a Synology) ----------------------


# Made at run time: a literal would look like a secret to a scanner.
OWN_CODE = secrets.token_urlsafe(16)


def started_token() -> str:
    """The code as the api's start prints it (`deploy/brievie/s6-rc.d/api/run`)."""
    out = StringIO()
    call_command("prepare_setup_token", "--at-start", stdout=out)
    lines = [line for line in out.getvalue().splitlines() if line.startswith("Setup code: ")]
    assert len(lines) == 1, out.getvalue()
    return lines[0].removeprefix("Setup code: ")


def test_every_start_before_the_setup_prints_a_working_code() -> None:
    """`docker compose up -d --force-recreate` makes a new container with an empty log: the
    next start prints a code again, and only the newest one works."""
    first = started_token()
    second = started_token()

    assert second != first
    assert SetupToken.objects.get().token_hash == sha256_hex(second)
    assert post_json(Client(), "/setup", {**BODY, "setup_token": first}).status_code == 403
    assert post_json(Client(), "/setup", {**BODY, "setup_token": second}).status_code == 201


def test_a_start_after_the_setup_prints_nothing() -> None:
    UserFactory.create()
    out = StringIO()
    call_command("prepare_setup_token", "--at-start", stdout=out)

    assert out.getvalue() == ""
    assert SetupToken.objects.count() == 0


def test_a_start_with_an_own_code_prints_nothing(settings: Settings) -> None:
    settings.BRIEVIE_SETUP_TOKEN = OWN_CODE
    out = StringIO()
    call_command("prepare_setup_token", "--at-start", stdout=out)

    assert out.getvalue() == ""
    assert OWN_CODE not in out.getvalue()


def test_the_printed_code_says_how_to_get_a_new_one_on_a_running_server() -> None:
    out = StringIO()
    call_command("prepare_setup_token", "--at-start", stdout=out)

    assert "brievie-manage prepare_setup_token --new" in out.getvalue()


@pytest.mark.parametrize(
    ("given", "says"),
    [
        ("user", "al ingesteld"),
        ("env", "BRIEVIE_SETUP_TOKEN"),
        ("code", "--new"),
    ],
)
def test_by_hand_it_says_why_no_code_was_printed(settings: Settings, given: str, says: str) -> None:
    if given == "user":
        UserFactory.create()
    elif given == "env":
        settings.BRIEVIE_SETUP_TOKEN = OWN_CODE
    else:
        generated_token()
    out = StringIO()
    call_command("prepare_setup_token", stdout=out)

    assert "Setup code: " not in out.getvalue()
    assert says in out.getvalue()
    assert OWN_CODE not in out.getvalue()


def test_the_command_runs_on_a_running_server_as_the_api() -> None:
    from apps.installer import manage_exec

    assert manage_exec.COMMANDS["prepare_setup_token"] == "api"


def test_an_example_token_is_not_used_and_the_log_says_so(settings: Settings) -> None:
    """0.9.7: `brievie.settings` reads a known example value as empty (the value is gone)
    and marks it; the start then prints a code and one line why, never the value."""
    settings.BRIEVIE_SETUP_TOKEN_IS_EXAMPLE = True
    from django.utils import translation

    out = StringIO()
    with translation.override("en"):
        call_command("prepare_setup_token", "--at-start", stdout=out)
    text = out.getvalue()
    assert "BRIEVIE_SETUP_TOKEN is an example code and is not used" in text
    assert "openssl rand -hex 12" in text
    assert sum(line.startswith("Setup code: ") for line in text.splitlines()) == 1
    UserFactory.create()
    out = StringIO()
    call_command("prepare_setup_token", "--at-start", stdout=out)
    assert out.getvalue() == ""


def test_the_example_line_says_below_only_when_a_code_follows(settings: Settings) -> None:
    """0.9.8 (review K3): without --new and with a code already made, no code follows."""
    settings.BRIEVIE_SETUP_TOKEN_IS_EXAMPLE = True
    from django.utils import translation

    call_command("prepare_setup_token", "--at-start", stdout=StringIO())
    out = StringIO()
    with translation.override("en"):
        call_command("prepare_setup_token", stdout=out)
    text = out.getvalue()
    assert "BRIEVIE_SETUP_TOKEN is an example code and is not used" in text
    assert "openssl rand -hex 12" in text
    assert "below" not in text
    assert "Setup code: " not in text
    out = StringIO()
    with translation.override("en"):
        call_command("prepare_setup_token", "--new", stdout=out)
    lines = out.getvalue().splitlines()
    assert "the code below does work" in lines[0]
    assert lines[1].startswith("Setup code: ")
