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
from django.db import DatabaseError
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
    assert settings_copy.older_copy_saw_a_folder(copy) is False


@pytest.mark.parametrize(
    ("text", "saw"),
    [
        (OLD_COPY, True),
        (OLD_COPY.replace("DIR_SET=1", "DIR_SET=0"), False),
        # The nine-service form's own word.
        (OLD_COPY.replace("DIR_SET=1", "DIR_SET=true"), True),
        # A copy older than the key, or rubbish: nothing sensible, so the caller fails closed
        # (review of PR #180, K-3).
        ("# Written by Brievie at start\nBRIEVIE_HOSTNAME=nas.local\n", None),
        ("rubbish \x00 that is no copy\n", None),
        ("", None),
    ],
)
def test_what_an_older_copy_says_about_a_folder(text: str, saw: bool | None) -> None:
    assert settings_copy.older_copy_saw_a_folder(settings_copy.parse_settings_copy(text)) is saw


def test_a_readable_copy_that_says_nothing_sensible_fails_closed(settings: Settings) -> None:
    _copy(settings, "rubbish that is no copy\n")
    assert services.prepared_evidence() == services.UNKNOWN
    assert services.ever_prepared()


def _installed(version: str) -> None:
    from apps.updates.models import InstalledVersion

    InstalledVersion.objects.all().delete()
    InstalledVersion.objects.create(version=version)


def test_an_older_copy_counts_only_for_a_database_of_before_0_9_8(settings: Settings) -> None:
    """0.9.8 records a prepared destination itself: a database that belongs to it needs no
    copy, and its copy must not block a folder 0.9.8 let be prepared (review of PR #180,
    B-3)."""
    _copy(settings, OLD_COPY)
    _installed("0.9.8")
    assert services.prepared_evidence() == ""
    # A copy that says nothing sensible still fails closed (coordinator's item 6).
    _copy(settings, "rubbish that is no copy\n")
    assert services.prepared_evidence() == services.UNKNOWN
    _copy(settings, OLD_COPY)
    _installed("0.9.7")
    assert services.prepared_evidence() == services.OLDER_COPY


def test_the_evidence_holds_when_the_record_cannot_be_written(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy(settings, OLD_COPY)

    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(services, "write_private", refuse)
    assert services.ever_prepared()
    # Nothing rewrote the copy (a failed start never does): the next start sees it again.
    assert services.ever_prepared()


def test_the_older_evidence_is_kept_on_a_start_without_a_folder(settings: Settings) -> None:
    """Review of PR #180: an update without the /backup line writes a copy of this format;
    the record keeps what the older copy said."""
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = ""
    _copy(settings, OLD_COPY)
    runtime._auto_init()
    assert (_config(settings) / services.PREPARED_NAME).is_file()


def test_a_0_9_7_install_without_a_back_up_is_not_prepared_again(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    """0.9.7 auto-initialised the USB disk, no back-up yet; 0.9.8+ starts without the disk."""
    _copy(settings, OLD_COPY)
    with translation.override("en"):
        note = runtime._auto_init()
    assert "was mounted here before" in note
    assert "restart Brievie" in note
    assert "--new-disk" in note
    # No command form here: the line after it names the one that works (review, K-1).
    assert "docker compose" not in note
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
    assert message.startswith("A back-up folder was mounted here before. Is that disk missing")
    assert "did Brievie never prepare the folder" in message
    assert "--new-disk" in message
    assert "--allow-same-disk" in message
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


def test_backup_init_refuses_after_an_older_copy_also_with_auto_init_off(
    mount: Path, fake_restic: FakeBinary, settings: Settings
) -> None:
    settings.BRIEVIE_BACKUP_AUTO_INIT = False
    _copy(settings, OLD_COPY)
    assert runtime._auto_init() == ""
    with pytest.raises(CommandError):
        call_command("backup_init")
    assert fake_restic.calls == []


def test_the_fallback_of_an_update_writes_no_record(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(destination, "initialise", lambda **kwargs: None)
    services.initialise_destination(allow_same_disk=True, fallback=True)
    assert not (_config(settings) / services.PREPARED_NAME).exists()


def test_every_way_on_says_the_disk_and_a_restart_first() -> None:
    with translation.override("en"):
        for code in ("destination_not_ready", "destination_prepared_before"):
            text = str(REASONS[code])
            assert "connect" in text.lower()
            # A disk connected later needs a restart (review of PR #180, B-1).
            assert "restart Brievie" in text
            assert "by itself" not in text
            assert "--new-disk" in text
            assert len(text) <= 300
        assert "docker compose exec brievie brievie-manage backup_init --new-disk" in str(
            REASONS["destination_not_ready"]
        )
        assert "--allow-same-disk" in str(REASONS["same_disk"])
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


def _flag_of_an_hour_ago(flags: Path) -> None:
    flag = flags / admin_flags.BACKUP_NOT_READY
    flag.write_bytes(b"1")
    past = (timezone.now() - timedelta(hours=1)).timestamp()
    os.utime(flag, (past, past))


def test_a_backup_init_after_the_flag_makes_it_ready(
    mount: Path, flags: Path, fake_restic: FakeBinary
) -> None:
    """Test of 0.10.4: the page said "not ready" until the first back-up had succeeded."""
    _flag_of_an_hour_ago(flags)
    assert schedule.status().destination_ready is False
    call_command("backup_init", "--new-disk")
    run = BackupRun.objects.get()
    assert (run.kind, run.status) == (BackupRun.Kind.INIT, BackupRun.Status.SUCCEEDED)
    assert (run.destination_kind, run.requested_by) == ("folder", "cli")
    assert schedule.status().destination_ready is True


def test_a_backup_init_from_before_this_start_does_not_make_it_ready(
    mount: Path, flags: Path, fake_restic: FakeBinary
) -> None:
    call_command("backup_init")
    BackupRun.objects.update(finished_at=timezone.now() - timedelta(hours=2))
    _flag_of_an_hour_ago(flags)
    assert schedule.status().destination_ready is False


def _failed(code: str, *, hours_ago: float) -> None:
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP,
        status=BackupRun.Status.FAILED,
        destination_kind="folder",
        reason_code=code,
        reason=str(REASONS[code]),
        finished_at=timezone.now() - timedelta(hours=hours_ago),
    )


def _terminal_status(capsys: pytest.CaptureFixture[str]) -> str:
    capsys.readouterr()
    with translation.override("nl"):
        call_command("backup_status")
    return capsys.readouterr().out


def test_a_backup_init_ends_the_failure_of_a_night_without_the_folder(
    mount: Path, flags: Path, fake_restic: FakeBinary, capsys: pytest.CaptureFixture[str]
) -> None:
    _flag_of_an_hour_ago(flags)
    _failed("destination_not_ready", hours_ago=0.5)
    assert schedule.status().last_failure_at is not None
    assert "Laatste fout" in _terminal_status(capsys)
    call_command("backup_init", "--new-disk")
    status = schedule.status()
    assert (status.last_failure_at, status.last_failure_reason) == (None, "")
    assert status.destination_ready is True
    assert "Laatste fout" not in _terminal_status(capsys)


def test_a_backup_init_leaves_every_other_failure(
    mount: Path, fake_restic: FakeBinary, capsys: pytest.CaptureFixture[str]
) -> None:
    """Also one from before the night without the folder: no back-up succeeded since."""
    _failed("destination_full", hours_ago=25)
    _failed("destination_not_ready", hours_ago=1)
    call_command("backup_init", "--new-disk")
    reason = str(REASONS["destination_full"])
    assert schedule.status().last_failure_reason == reason
    assert f": {reason}" in _terminal_status(capsys)


def test_a_folder_that_is_gone_again_after_backup_init_is_a_failure(
    mount: Path, fake_restic: FakeBinary, capsys: pytest.CaptureFixture[str]
) -> None:
    call_command("backup_init")
    BackupRun.objects.update(finished_at=timezone.now() - timedelta(hours=2))
    _failed("destination_not_ready", hours_ago=1)
    assert schedule.status().last_failure_reason == str(REASONS["destination_not_ready"])
    assert "Laatste fout" in _terminal_status(capsys)


def test_a_prepared_folder_is_no_back_up(mount: Path, fake_restic: FakeBinary) -> None:
    call_command("backup_init")
    status = schedule.status()
    assert (status.last_success_at, status.last_check_at) == (None, None)
    assert (status.late, status.running) == (True, False)
    assert services.succeeded_within(1) is False
    summary = services.status_summary()
    assert (summary.last_success, summary.last_check, summary.open_run) == (None, None, None)


def test_only_a_marker_of_an_own_folder_is_recorded(
    mount: Path, fake_restic: FakeBinary, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.backup.errors import BackupError

    def refuse(**_: object) -> None:
        raise BackupError("same_disk")

    with monkeypatch.context() as patched:
        patched.setattr(destination, "initialise", refuse)
        with pytest.raises(CommandError):
            call_command("backup_init")
    assert not BackupRun.objects.exists()
    # An update's emergency folder is no destination of its own.
    call_command("backup_init", "--update-fallback")
    assert (mount / destination.MARKER_NAME).is_file()
    assert not BackupRun.objects.exists()


def test_a_remote_destination_is_not_recorded(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = "s3:https://s3.example.com/back-up"
    monkeypatch.setattr(destination, "initialise", lambda **kwargs: None)
    assert services.initialise_destination(allow_same_disk=False, record_run=True) == "s3"
    assert not BackupRun.objects.exists()


def test_the_folder_is_prepared_also_when_that_cannot_be_recorded(
    mount: Path, fake_restic: FakeBinary, capsys: pytest.CaptureFixture[str]
) -> None:
    with mock.patch.object(BackupRun.objects, "create", side_effect=DatabaseError("no")):
        call_command("backup_init")
    assert (mount / destination.MARKER_NAME).is_file()
    assert capsys.readouterr().out.strip() == "De back-up is ingesteld."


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


# --- review of PR #180: the flag's time, the chown before a refusal, the update end to end ----


def test_every_start_makes_the_flag_again_also_where_run_is_no_tmpfs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """K-2: a flag left from an earlier start must not keep its old time, or a back-up made in
    between would read as "ready" while the folder is not."""
    from apps.installer import backup_folder, entry

    directory = tmp_path / "flags"
    directory.mkdir()
    monkeypatch.setattr(
        backup_folder,
        "look",
        lambda: backup_folder.Folder(uid=10001, gid=10001, mode=0o700, empty=True, marker=False),
    )
    flag = directory / admin_flags.BACKUP_NOT_READY
    entry.banner_step({"BRIEVIE_HOSTNAME": "nas.local"}, works=lambda: True, flags=directory)
    old = (timezone.now() - timedelta(days=2)).timestamp()
    os.utime(flag, (old, old))
    entry.banner_step({"BRIEVIE_HOSTNAME": "nas.local"}, works=lambda: True, flags=directory)
    assert flag.stat().st_mtime > old + 3600
    capsys.readouterr()


def test_the_status_after_a_back_up_from_before_this_start_is_not_ready(
    configured_folder: Path, flags: Path
) -> None:
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP,
        status=BackupRun.Status.SUCCEEDED,
        destination_kind="folder",
        finished_at=timezone.now() - timedelta(hours=1),
    )
    (flags / admin_flags.BACKUP_NOT_READY).write_bytes(b"1")
    assert schedule.status().destination_ready is False


def test_a_root_backup_init_refused_for_the_same_disk_has_given_the_folder_away(
    mount: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """K-5, recorded as it is: the start gives the same empty folder to the keeper too, so
    the owner change before the refusal is no new step."""
    from apps.backup.errors import BackupError
    from apps.installer import backup_folder

    given: list[Path] = []

    def prepare_owner(path: Path, **kwargs: object) -> str:
        given.append(path)
        return backup_folder.CHANGED

    def same_disk(**kwargs: object) -> None:
        raise BackupError("same_disk")

    monkeypatch.setattr(backup_folder, "prepare_owner", prepare_owner)
    monkeypatch.setattr(destination, "initialise", same_disk)
    with mock.patch("os.geteuid", return_value=0), pytest.raises(BackupError):
        services.initialise_destination(allow_same_disk=False)
    assert given == [mount]


def test_an_update_from_0_9_7_with_an_empty_folder_stops_and_writes_nothing(
    mount: Path, fake_restic: FakeBinary, settings: Settings, tmp_path: Path
) -> None:
    """The keeper's phase of an update end to end (K1): 0.9.7 auto-initialised the disk, no
    back-up yet, and the update starts with the disk missing. The auto-init refuses, the
    update's back-up fails on the unready folder, nothing is written to /backup, and the
    record keeps the evidence."""
    import dataclasses

    from apps.installer import prepare
    from apps.installer.database import Names
    from apps.installer.state import StateFile
    from tests.test_installer_prepare import Fakes, make_deps

    _copy(settings, OLD_COPY)
    _installed("0.9.7")
    fakes = Fakes()
    deps = dataclasses.replace(
        # The keeper's phase has no superuser (runtime._no_superuser), as in production.
        make_deps(runtime._no_superuser, Names(), fakes),
        auto_init=runtime._auto_init,
        backup=runtime.backup_for("one"),
        migrating_mark=lambda: False,
    )
    state = StateFile(tmp_path / "state")
    state.write("outcome:update")
    with translation.override("en"):
        assert prepare._backup_phase(deps, state) == 1
    assert any("was mounted here before" in line for line in fakes.said)
    (failure,) = fakes.complained
    assert "docker compose run --rm brievie manage backup_init --new-disk" in failure
    assert "--allow-same-disk" in failure
    assert "docker compose exec" not in failure
    assert fake_restic.calls == []
    assert list(mount.iterdir()) == []
    assert (_config(settings) / services.PREPARED_NAME).is_file()
