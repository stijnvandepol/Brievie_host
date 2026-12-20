"""Every member is told when this server does not read letters (owner decision E1)."""

import pytest
from django.test import Client

from apps import parser
from apps.access import reading
from apps.parser import client as parser_client
from tests.factories import TEST_PASSWORD, UserFactory
from tests.helpers import post_json


def sign_in(client: Client) -> None:
    UserFactory.create(email="jan@example.nl")
    answer = post_json(
        client, "/auth/login", {"email": "jan@example.nl", "password": TEST_PASSWORD}
    )
    assert answer.status_code == 200


def test_reading_works_by_default(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")
    monkeypatch.setattr(parser_client, "state", lambda *a, **k: parser.READY)
    sign_in(client)
    body = client.get("/api/v1/me").json()
    assert body["reading_available"] is True
    assert body["reading_unavailable_reason"] == ""


def test_a_member_is_told_when_the_parser_refuses(
    client: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")

    def state(path: str | None = None, **_: object) -> str:
        # No parser container: its state file does not exist.
        return "" if path == parser.EXTERNAL_STATE else parser.UNAVAILABLE

    monkeypatch.setattr(parser_client, "state", state)
    sign_in(client)
    body = client.get("/api/v1/me").json()
    assert body["reading_available"] is False
    assert "kernel" in body["reading_unavailable_reason"]
    # A PDF is refused here, so the reason does not promise it is kept (Synology test, B2).
    assert "Een PDF kan Brievie hier niet aannemen" in body["reading_unavailable_reason"]
    assert "brievie-compose-parser.yml" in body["reading_unavailable_reason"]


def test_without_a_filter_but_serving_reading_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")
    monkeypatch.setattr(parser_client, "state", lambda *a, **k: parser.UNFILTERED)
    assert reading.reading_unavailable() is False


def test_other_forms_say_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser_client, "state", lambda *a, **k: parser.UNAVAILABLE)
    for layout in ("two", "services", ""):
        monkeypatch.setenv("BRIEVIE_LAYOUT", layout)
        assert reading.reading_unavailable() is False
        assert reading.reading_unavailable_reason() == ""


def test_reading_works_through_the_parser_container(monkeypatch: pytest.MonkeyPatch) -> None:
    """Design 2026-12-15: the built-in parser refuses, the parser container serves."""
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")

    def state(path: str | None = None, **_: object) -> str:
        return parser.READY if path == parser.EXTERNAL_STATE else parser.UNAVAILABLE

    monkeypatch.setattr(parser_client, "state", state)
    assert reading.reading_unavailable() is False
    assert reading.reading_unavailable_reason() == ""


def test_a_stopped_parser_container_leaves_reading_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")

    def state(path: str | None = None, **_: object) -> str:
        return parser.UNAVAILABLE

    monkeypatch.setattr(parser_client, "state", state)
    assert reading.reading_unavailable() is True
    # Its own sentence, not the kernel's (K14 of the e2e test of 0.9.0).
    assert "parsercontainer" in reading.reading_unavailable_reason()
    assert "kernel" not in reading.reading_unavailable_reason()
