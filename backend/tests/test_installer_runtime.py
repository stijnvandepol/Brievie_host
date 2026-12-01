"""The real wiring of `prepare_server` that needs no server: files, settings, the command."""

import secrets

import pytest
from django.core.management import call_command
from pytest_django import Settings

from apps.backup.envcopy import _leaks
from apps.installer import runtime
from apps.installer.settings_copy import settings_copy_text
from apps.updates.release import parse_release


def test_the_settings_copy_holds_no_secret_and_passes_the_leak_guard() -> None:
    environ = {
        "BRIEVIE_HOSTNAME": "mijnnas.local",
        "BRIEVIE_HTTPS_PORT": "8443",
        "BRIEVIE_MASTER_KEY": "ab" * 32,
        "DATABASE_PASSWORD": "hunter2-hunter2",
        "SECRET_KEY": "k" * 60,
        "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY": "s3-secret-value",
        "BRIEVIE_REQUIRE_SECOND_FACTOR": "everyone",
        "BRIEVIE_SECOND_FACTOR_GRACE_DAYS": "3",
    }
    text = settings_copy_text(environ)
    assert "BRIEVIE_HOSTNAME=mijnnas.local" in text
    # A restore on a new machine keeps the rule of two-step verification (review of #52).
    assert "BRIEVIE_REQUIRE_SECOND_FACTOR=everyone" in text
    assert "BRIEVIE_SECOND_FACTOR_GRACE_DAYS=3" in text
    assert "BRIEVIE_HTTPS_PORT=8443" in text
    for secret in ("ab" * 32, "hunter2", "k" * 60, "s3-secret-value"):
        assert secret not in text
    assert not any(_leaks(line) for line in text.splitlines())


def test_the_release_file_of_the_checkout_parses() -> None:
    release = parse_release(runtime.release_file().read_text("utf-8"))
    assert release.postgres_major >= 18


def test_the_command_refuses_to_run_as_another_role_than_the_owner(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The test run uses the owner's credentials but not the settings' owner alias itself.
    with pytest.raises(SystemExit) as caught:
        call_command("prepare_server")
    assert caught.value.code == 1
    assert "BRIEVIE_DB_ROLE=owner" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("layout", "accepted", "expected"),
    [
        ("two", frozenset({2}), "two"),
        ("", frozenset({1}), "services"),
        ("services", frozenset({1}), "services"),
        ("something-else", frozenset({1}), "services"),
    ],
)
def test_the_layout_and_its_revisions_come_from_the_image(
    settings: Settings, layout: str, accepted: frozenset[int], expected: str
) -> None:
    settings.DATABASE_SUPERUSER = {
        "USER": "postgres",
        # Made per run: no literal password in the repository (nothing connects here).
        "PASSWORD": secrets.token_hex(16),
        "HOST": "localhost",
        "PORT": "5432",
    }
    environ = {
        "BRIEVIE_COMPOSE_REVISION": "2",
        "DATABASE_OWNER_PASSWORD": secrets.token_hex(16),
        "DATABASE_PASSWORD": secrets.token_hex(16),
        "DATABASE_BACKUP_PASSWORD": secrets.token_hex(16),
    }
    if layout:
        environ["BRIEVIE_LAYOUT"] = layout
    deps = runtime.build_deps(environ, say=lambda _line: None, complain=lambda _line: None)
    assert deps.compose_revision == 2
    assert deps.accepted_revisions == accepted
    assert deps.layout == expected


def test_the_two_container_form_leaves_the_settings_copy_to_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """init runs as its own uid there and cannot write the keeper's back-up config; entry
    wrote the copy as root before any service started (apps.installer.entry)."""

    def refuse(text: str) -> None:
        raise AssertionError("written by init")

    monkeypatch.setattr(runtime, "store_env_copy", refuse)
    runtime.settings_copy_store("two", {"BRIEVIE_HOSTNAME": "mijnnas.local"})()
    written: list[str] = []
    monkeypatch.setattr(runtime, "store_env_copy", written.append)
    runtime.settings_copy_store("services", {"BRIEVIE_HOSTNAME": "mijnnas.local"})()
    assert "BRIEVIE_HOSTNAME=mijnnas.local" in written[0]
