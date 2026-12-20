"""BRIEVIE_BACKUP_AUTO_INIT prepares an empty folder only while no back-up destination was
ever prepared here (0.9.8, review B1): an unplugged disk leaves an empty folder at /backup,
and that must never silently become a new repository."""

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import pytest
from django.utils import translation
from pytest_django import Settings

from apps.backup import destination, services
from apps.backup.models import BackupRun
from apps.installer import runtime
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


def _record(settings: Settings) -> Path:
    return Path(settings.BRIEVIE_BACKUP_CONFIG_DIR) / services.PREPARED_NAME


def test_the_first_empty_folder_is_prepared_and_recorded(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    with translation.override("en"):
        note = runtime._auto_init()
    assert note == "The backup folder is ready for the backups."
    assert fake_restic.calls == [["init"]]
    assert (mount / destination.MARKER_NAME).is_file()
    assert _record(settings).is_file()
    assert oct(_record(settings).stat().st_mode & 0o777) == "0o600"


def test_an_empty_folder_after_an_earlier_one_is_refused(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    runtime._auto_init()
    # The disk is unplugged: an empty folder at /backup again.
    for entry in mount.iterdir():
        if entry.is_dir():
            shutil.rmtree(entry)  # only under this test's tmp_path
        else:
            entry.unlink()
    calls_before = len(fake_restic.calls)
    with translation.override("en"):
        note = runtime._auto_init()
    assert "was prepared here before" in note
    assert "backup_init" in note
    assert len(fake_restic.calls) == calls_before
    assert list(mount.iterdir()) == []


def test_a_succeeded_back_up_of_an_older_version_counts_as_prepared(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    """Installs prepared before 0.9.8 have no record: their back-up history speaks."""
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP,
        status=BackupRun.Status.SUCCEEDED,
        destination_kind="folder",
    )
    assert services.ever_prepared()
    assert "was prepared here before" in _english(runtime._auto_init)
    assert fake_restic.calls == []
    assert list(mount.iterdir()) == []


def test_a_failed_run_or_an_update_fallback_does_not_count(mount: Path) -> None:
    """A failed run records "folder" for an unprepared mount too; a fallback is not own."""
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP, status=BackupRun.Status.FAILED, destination_kind="folder"
    )
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP, status=BackupRun.Status.SUCCEEDED, destination_kind="update"
    )
    assert not services.ever_prepared()


def test_a_ready_folder_of_an_older_version_is_recorded(mount: Path, settings: Settings) -> None:
    (mount / destination.MARKER_NAME).write_text(
        json.dumps({"format": destination.MARKER_FORMAT, "repository": destination.REPOSITORY_DIR})
    )
    assert not _record(settings).exists()
    assert runtime._auto_init() == ""
    assert _record(settings).is_file()


def test_a_manual_backup_init_records_it_too(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    services.initialise_destination(allow_same_disk=False)
    assert _record(settings).is_file()


def test_the_record_is_handed_to_the_keeper_when_root_writes_it(
    mount: Path, fake_restic: FakeBinary
) -> None:
    with mock.patch("os.geteuid", return_value=0), mock.patch("os.fchown") as fchown:
        services.initialise_destination(allow_same_disk=False)
    assert fchown.call_args_list
    assert all(call.args[1:] == (10001, 10001) for call in fchown.call_args_list)


def test_a_record_that_cannot_be_read_counts_as_prepared(
    mount: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(services, "_record_state", lambda: None)
    assert services.ever_prepared()


def test_without_auto_init_nothing_is_prepared_or_said(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    settings.BRIEVIE_BACKUP_AUTO_INIT = False
    assert runtime._auto_init() == ""
    assert fake_restic.calls == []


def _english(call: Callable[[], str]) -> str:
    with translation.override("en"):
        return call()
