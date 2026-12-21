"""Every member is told when this server does not read letters (owner decision E1)."""

from pathlib import Path

import pytest
from django.test import Client

from apps import parser
from apps.access import reading
from apps.parser import client as parser_client
from tests.factories import TEST_PASSWORD, UserFactory
from tests.helpers import post_json
from tests.parser_state_support import ParserFiles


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
    client: Client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    files = ParserFiles(tmp_path, monkeypatch)
    # The refusal writes its word once; its age does not make it another cause.
    files.builtin(parser.UNAVAILABLE, age=3600)
    sign_in(client)
    body = client.get("/api/v1/me").json()
    assert body["reading_available"] is False
    assert "kernel" in body["reading_unavailable_reason"]
    # A PDF is refused here, so the reason does not promise it is kept (Synology test, B2).
    assert "Een PDF kan Brievie hier niet aannemen" in body["reading_unavailable_reason"]
    assert "brievie-compose-parser.yml" in body["reading_unavailable_reason"]
    assert reading.kernel_refuses()


def test_a_parser_container_that_starts_is_no_kernel_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of PR #180, B-2 (a): the container is mounted but has written no word yet."""
    from apps.common import mountpoint

    files = ParserFiles(tmp_path, monkeypatch)
    files.builtin(parser.UNAVAILABLE)
    files.external.mkdir()
    monkeypatch.setattr(mountpoint, "is_mount_point", lambda path: path == str(files.external))
    assert reading.reading_unavailable()
    assert not reading.kernel_refuses()
    assert "parsercontainer" in reading.reading_unavailable_reason()
    assert "kernel" not in reading.reading_unavailable_reason()


def test_a_built_in_parser_that_hangs_is_no_kernel_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review of PR #180, B-2 (b): its `ready` went stale on a kernel that has the filter."""
    files = ParserFiles(tmp_path, monkeypatch)
    files.builtin(parser.READY, age=parser.STALE + 60)
    assert reading.reading_unavailable()
    assert not reading.kernel_refuses()
    reason = reading.reading_unavailable_reason()
    assert "kernel" not in reason
    assert "zodra het weer werkt" in reason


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
