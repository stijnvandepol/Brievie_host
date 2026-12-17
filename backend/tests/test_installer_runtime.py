"""The real wiring of `prepare_server` that needs no server: files, settings, the command."""

import secrets

import pytest
from django.core.management import call_command
from pytest_django import Settings

from apps.backup import services as backup_services
from apps.backup.envcopy import _leaks
from apps.backup.errors import BackupError
from apps.installer import runtime
from apps.installer.prepare import Phase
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
        ("two", frozenset({3}), "two"),
        ("", frozenset({3}), "services"),
        ("services", frozenset({3}), "services"),
        ("something-else", frozenset({3}), "services"),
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
        "BRIEVIE_COMPOSE_REVISION": "3",
        "DATABASE_OWNER_PASSWORD": secrets.token_hex(16),
        "DATABASE_PASSWORD": secrets.token_hex(16),
        "DATABASE_BACKUP_PASSWORD": secrets.token_hex(16),
    }
    if layout:
        environ["BRIEVIE_LAYOUT"] = layout
    deps = runtime.build_deps(environ, say=lambda _line: None, complain=lambda _line: None)
    assert deps.compose_revision == 3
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


# --- the phases of the two-container form (plan T7) ----------------------------------------


def init_environ() -> dict[str, str]:
    """What `init` reads: its three database passwords, never a back-up password."""
    return {
        "BRIEVIE_LAYOUT": "two",
        "BRIEVIE_COMPOSE_REVISION": "3",
        "DATABASE_OWNER_PASSWORD": secrets.token_hex(16),
        "DATABASE_PASSWORD": secrets.token_hex(16),
        "DATABASE_BACKUP_PASSWORD": secrets.token_hex(16),
    }


@pytest.mark.parametrize("phase", ["check", "migrate"])
def test_the_phases_of_init_are_built_from_inits_files_and_make_no_back_up(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, phase: Phase
) -> None:
    settings.DATABASE_SUPERUSER = {
        "USER": "postgres",
        "PASSWORD": secrets.token_hex(16),
        "HOST": "localhost",
        "PORT": "5432",
    }
    settings.BRIEVIE_BACKUP_AUTO_INIT = True

    def touched(*args: object, **kwargs: object) -> None:
        raise AssertionError("init made a back-up")

    for name in ("run_update_safety", "run_update_fallback", "initialise_destination"):
        monkeypatch.setattr(backup_services, name, touched)
    deps = runtime.build_deps(init_environ(), lambda _l: None, lambda _l: None, phase=phase)
    # init has no restic password and may not write the keeper's back-up folder: the
    # back-up and the folder's preparation are the keeper's phase.
    assert deps.backup("pre-update-0.5.0").ok is False
    assert deps.auto_init() == ""
    assert deps.database_wait == (runtime.DATABASE_WAIT if phase == "check" else 0)


def test_the_keepers_phase_is_built_without_a_superuser_or_owner_password(
    settings: Settings,
) -> None:
    settings.DATABASE_SUPERUSER = None
    environ = {"BRIEVIE_LAYOUT": "two", "BRIEVIE_COMPOSE_REVISION": "2"}
    deps = runtime.build_deps(environ, lambda _l: None, lambda _l: None, phase="backup")
    assert deps.migrating_mark is not None
    with pytest.raises(runtime.ConfigurationError):
        deps.connect("postgres")


@pytest.mark.parametrize(
    ("layout", "mount"),
    [("two", "/update-backup"), ("one", "/update-backup"), ("services", "/backup")],
)
def test_the_fallback_of_an_update_goes_to_the_volume_of_its_layout(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, layout: str, mount: str
) -> None:
    """Without a back-up folder or a remote place: the two-container form has the volume
    `update-backup` at /update-backup (the nine-service admin container mounts it at
    /backup)."""
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = ""
    settings.BRIEVIE_BACKUP_MOUNT = "/backup"
    seen: list[tuple[str, bool]] = []

    def initialise(*, allow_same_disk: bool, fallback: bool = False) -> str:
        seen.append((settings.BRIEVIE_BACKUP_MOUNT, fallback))
        return "folder"

    def fallback_run(*, label: str) -> object:
        raise BackupError("backup_failed")

    monkeypatch.setattr(backup_services, "initialise_destination", initialise)
    monkeypatch.setattr(backup_services, "run_update_fallback", fallback_run)
    assert runtime.backup_for(layout)("pre-update-0.5.0").ok is False
    assert seen == [(mount, True)]


def test_the_reason_of_a_failed_update_back_up_reaches_the_start(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Found on a Synology (0.9.3): a /backup folder without Brievie's marker failed the
    update with only "the back-up failed"; the code now travels to the sentence."""
    settings.BRIEVIE_BACKUP_DIR_SET = True
    settings.BRIEVIE_BACKUP_REPOSITORY = ""

    class Run:
        id = None
        status = "failed"
        reason_code = "destination_not_ready"

    monkeypatch.setattr(backup_services, "run_update_safety", lambda *, label: Run())
    result = runtime.backup_for("one")("pre-update-0.5.0")
    assert result.ok is False
    assert result.reason == "destination_not_ready"


def test_a_refused_fallback_keeps_its_code(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = ""

    def initialise(*, allow_same_disk: bool, fallback: bool = False) -> str:
        raise BackupError("destination_not_writable")

    monkeypatch.setattr(backup_services, "initialise_destination", initialise)
    assert runtime.backup_for("one")("pre-update-0.5.0").reason == "destination_not_writable"


def test_a_fallback_that_is_not_ready_is_not_blamed_on_the_back_up_folder(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = ""

    def initialise(*, allow_same_disk: bool, fallback: bool = False) -> str:
        raise BackupError("destination_not_ready")

    monkeypatch.setattr(backup_services, "initialise_destination", initialise)
    assert runtime.backup_for("one")("pre-update-0.5.0").reason == "update_backup_unavailable"


def test_a_phase_needs_the_check_for_the_thaw(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        call_command("prepare_server", "--phase", "migrate", "--thaw")
    assert caught.value.code == 1
