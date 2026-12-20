"""A back-up disk that is not connected (Synology test of 0.9.8): an install that 0.9.7
prepared counts as prepared before (K1), `backup_init` asks for --new-disk (K2), the status
says it from the start (B3), and a one-off `backup_init` gives the empty folder to the keeper
(B5)."""

import os
from datetime import timedelta
from pathlib import Path
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone, translation
from pytest_django import Settings

from apps.backup import destination, schedule, services
from apps.backup.errors import REASONS
from apps.backup.models import BackupRun
from apps.installer import admin_flags, runtime, settings_copy
from tests.backup_support import FakeBinary

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def mount(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty, mounted /backup on another disk than the data, with auto-init on."""
    folder = tmp_path / "backup"
    folder.mkdir()
    settings.BRIEVIE_BACKUP_DIR_SET = True
    settings.BRIEVIE_BACKUP_MOUNT = str(folder)
    settings.BRIEVIE_BACKUP_PASSWORD = "p" * 40
    settings.BRIEVIE_BACKUP_AUTO_INIT = True
    monkeypatch.setattr(destination, "_device", lambda path: 2 if str(path) == str(folder) else 1)
    return folder


def _config(settings: Settings) -> Path:
    config = Path(settings.BRIEVIE_BACKUP_CONFIG_DIR)
    config.mkdir(mode=0o700, exist_ok=True)
    return config


def _copy(settings: Settings, text: str) -> None:
    (_config(settings) / "env").write_text(text)


OLD_COPY = "# Written by Brievie at start\nBRIEVIE_HOSTNAME=nas.local\nBRIEVIE_BACKUP_DIR_SET=1\n"


# --- K1: what 0.9.7 left behind ------------------------------------------------------------


def test_the_copy_now_carries_its_format() -> None:
    text = settings_copy.settings_copy_text({"BRIEVIE_BACKUP_DIR_SET": "1"})
    copy = settings_copy.parse_settings_copy(text)
    assert copy[settings_copy.COPY_FORMAT_KEY] == settings_copy.COPY_FORMAT
    assert not settings_copy.older_copy_with_backup_folder(copy)


def test_an_older_copy_with_a_folder_counts_as_prepared() -> None:
    old = settings_copy.parse_settings_copy(OLD_COPY)
    assert settings_copy.older_copy_with_backup_folder(old)
    without = settings_copy.parse_settings_copy(OLD_COPY.replace("DIR_SET=1", "DIR_SET=0"))
    assert not settings_copy.older_copy_with_backup_folder(without)


def test_a_0_9_7_install_without_a_back_up_is_not_prepared_again(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    """0.9.7 auto-initialised the USB disk, no back-up yet; 0.9.8+ starts without the disk."""
    _copy(settings, OLD_COPY)
    with translation.override("en"):
        note = runtime._auto_init()
    assert "was prepared here before" in note
    assert "--new-disk" in note
    assert fake_restic.calls == []
    assert list(mount.iterdir()) == []
    # Recorded: the next copy (of this version) no longer says it, the record does.
    assert (_config(settings) / services.PREPARED_NAME).is_file()
    _copy(settings, settings_copy.settings_copy_text({"BRIEVIE_BACKUP_DIR_SET": "1"}))
    assert services.ever_prepared()


def test_a_copy_of_this_version_or_none_lets_the_first_folder_be_prepared(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    _copy(settings, settings_copy.settings_copy_text({"BRIEVIE_BACKUP_DIR_SET": "1"}))
    assert services.prepared_evidence() == ""
    runtime._auto_init()
    assert fake_restic.calls == [["init"]]


def test_an_older_copy_without_a_folder_is_no_evidence(settings: Settings) -> None:
    _copy(settings, OLD_COPY.replace("DIR_SET=1", "DIR_SET=0"))
    assert services.prepared_evidence() == ""


def test_a_copy_that_cannot_be_read_fails_closed(
    mount: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(services, "_older_copy_saw_a_folder", lambda: None)
    assert services.prepared_evidence() == services.UNKNOWN
    assert services.ever_prepared()


# --- K2: backup_init asks for a new disk ----------------------------------------------------


def test_backup_init_refuses_an_empty_folder_after_an_earlier_destination(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    _copy(settings, OLD_COPY)
    with translation.override("en"), pytest.raises(CommandError) as caught:
        call_command("backup_init")
    message = str(caught.value)
    assert message.startswith("A back-up disk was prepared here before. Connect that disk first")
    assert "docker compose exec brievie brievie-manage backup_init --new-disk" in message
    assert fake_restic.calls == []
    assert list(mount.iterdir()) == []


def test_backup_init_with_new_disk_prepares_it(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    _copy(settings, OLD_COPY)
    call_command("backup_init", "--new-disk")
    assert fake_restic.calls == [["init"]]
    assert (mount / destination.MARKER_NAME).is_file()


def test_backup_init_on_a_first_folder_needs_no_flag(mount: Path, fake_restic: FakeBinary) -> None:
    call_command("backup_init")
    assert fake_restic.calls == [["init"]]


def test_every_way_on_says_the_disk_first_and_one_command() -> None:
    with translation.override("en"):
        for code in ("destination_not_ready", "destination_prepared_before"):
            text = str(REASONS[code])
            assert "connect" in text.lower()
            assert "docker compose exec brievie brievie-manage backup_init --new-disk" in text
            assert len(text) <= 300
    with translation.override("nl"):
        for code in ("destination_not_ready", "destination_prepared_before"):
            assert len(str(REASONS[code])) <= 300


# --- B3: the status knows it from the start --------------------------------------------------


@pytest.fixture
def flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "flags"
    directory.mkdir()
    monkeypatch.setattr(schedule, "FLAGS_DIR", directory)
    return directory


def test_the_status_says_the_folder_is_not_ready_from_the_start(
    configured_folder: Path, flags: Path
) -> None:
    assert schedule.status().destination_ready is True
    (flags / admin_flags.BACKUP_NOT_READY).write_bytes(b"")
    assert schedule.status().destination_ready is False


def test_a_back_up_after_the_flag_makes_it_ready_again(
    configured_folder: Path, flags: Path
) -> None:
    flag = flags / admin_flags.BACKUP_NOT_READY
    flag.write_bytes(b"")
    past = (timezone.now() - timedelta(hours=1)).timestamp()
    os.utime(flag, (past, past))
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP,
        status=BackupRun.Status.SUCCEEDED,
        destination_kind="folder",
        finished_at=timezone.now(),
    )
    assert schedule.status().destination_ready is True


def test_the_flag_counts_only_for_a_folder(flags: Path) -> None:
    (flags / admin_flags.BACKUP_NOT_READY).write_bytes(b"")
    assert schedule.destination_ready("remote") is True
    assert schedule.destination_ready("none") is True


def test_the_start_publishes_the_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from apps.installer import backup_folder, entry

    directory = tmp_path / "flags"
    directory.mkdir()
    monkeypatch.setattr(
        backup_folder,
        "look",
        lambda: backup_folder.Folder(uid=10001, gid=10001, mode=0o700, empty=True, marker=False),
    )
    entry.banner_step({"BRIEVIE_HOSTNAME": "nas.local"}, works=lambda: True, flags=directory)
    assert (directory / admin_flags.BACKUP_NOT_READY).is_file()
    monkeypatch.setattr(
        backup_folder,
        "look",
        lambda: backup_folder.Folder(uid=10001, gid=10001, mode=0o700, empty=False, marker=True),
    )
    entry.banner_step({"BRIEVIE_HOSTNAME": "nas.local"}, works=lambda: True, flags=directory)
    assert not (directory / admin_flags.BACKUP_NOT_READY).exists()
    capsys.readouterr()


def test_backup_status_in_the_terminal_says_it(
    mount: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with translation.override("en"):
        call_command("backup_status")
    out = capsys.readouterr().out
    assert "The back-up disk may not be connected" in out


# --- B5: a one-off backup_init gives the empty folder to the keeper ---------------------------


def test_backup_init_as_root_hands_the_empty_folder_to_the_keeper(
    mount: Path, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    from apps.installer import backup_folder

    seen: list[tuple[Path, object]] = []

    def prepare_owner(path: Path, **kwargs: object) -> str:
        seen.append((path, kwargs.get("data")))
        return backup_folder.CHANGED

    owners: list[int | None] = []
    monkeypatch.setattr(backup_folder, "prepare_owner", prepare_owner)
    monkeypatch.setattr(
        destination, "initialise", lambda **kwargs: owners.append(kwargs["owner_uid"])
    )
    monkeypatch.setattr(services, "remember_prepared", lambda: None)
    with mock.patch("os.geteuid", return_value=0):
        services.initialise_destination(allow_same_disk=False)
    assert seen == [(mount, Path(settings.BRIEVIE_STORAGE_ROOT))]
    assert owners == [services.KEEPER_UID]


def test_backup_init_as_the_keeper_changes_no_owner(
    mount: Path, fake_restic: FakeBinary, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.installer import backup_folder

    def refuse(*args: object, **kwargs: object) -> str:
        raise AssertionError("no owner change without root")

    monkeypatch.setattr(backup_folder, "prepare_owner", refuse)
    services.initialise_destination(allow_same_disk=False)


# --- small: the list shows labels, restic's cause reaches the log -----------------------------


def test_the_list_shows_the_label_of_an_update_back_up() -> None:
    from datetime import UTC, datetime

    from apps.backup import restic, restore

    tagged = restic.Snapshot(
        id="a" * 8,
        time=datetime(2026, 12, 20, tzinfo=UTC),
        tags=("kind:db", "run:x", "label:pre-update-0.9.8"),
        paths=(),
    )
    plain = restic.Snapshot(id="b" * 8, time=tagged.time, tags=("kind:db",), paths=())
    assert restore._label(tagged) == "pre-update-0.9.8"
    assert restore._label(plain) == ""
    assert restore._label(None) == ""


def test_restics_cause_and_its_end_reach_the_log() -> None:
    cause = "Fatal: unable to open cache: mkdir /x/.cache/restic: permission denied\n"
    stack = "goroutine 1 [running]:\n" + "main.main()\n" * 200
    kept = services.stderr_ends(cause + stack)
    assert kept.startswith("Fatal: unable to open cache")
    assert kept.endswith(stack[-50:])
    assert services.stderr_ends("short") == "short"
