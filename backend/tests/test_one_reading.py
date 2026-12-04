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
        client, "/api/v1/auth/login", {"email": "jan@example.nl", "password": TEST_PASSWORD}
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
    monkeypatch.setattr(parser_client, "state", lambda *a, **k: parser.UNAVAILABLE)
    sign_in(client)
    body = client.get("/api/v1/me").json()
    assert body["reading_available"] is False
    assert "kernel" in body["reading_unavailable_reason"]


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
