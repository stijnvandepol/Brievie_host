"""`/backup`'s own owner at the start (0.9.3, 0.9.6): an empty mount point of root's becomes the
keeper's, and since 0.9.6 an empty one of another user on another disk than the data; every
other folder is left and named once. Everything under tmp_path, with the
change of owner injected (the tests run as no root)."""

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from apps.common import ids
from apps.installer import backup_folder
from apps.installer.backup_folder import Folder


def _mounted(_path: str) -> bool:
    return True


def _not_mounted(_path: str) -> bool:
    return False


class Owner:
    """Records the change and pretends the folder is root's (tests run as an ordinary user)."""

    def __init__(self, *, error: OSError | None = None) -> None:
        self.changes: list[tuple[int, int]] = []
        self.error = error

    def chown(self, handle: int, uid: int, gid: int) -> None:
        if self.error is not None:
            raise self.error
        self.changes.append((uid, gid))


@pytest.fixture
def as_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """lstat and fstat report owner 0:0, as Docker makes a missing host folder."""
    real_lstat, real_fstat = os.lstat, os.fstat

    def fake(result: os.stat_result) -> os.stat_result:
        values = list(result)
        values[4] = 0  # st_uid
        values[5] = 0  # st_gid
        return os.stat_result(values)

    monkeypatch.setattr(os, "lstat", lambda path: fake(real_lstat(path)))
    monkeypatch.setattr(os, "fstat", lambda handle: fake(real_fstat(handle)))


def test_nothing_mounted_is_nothing_to_do(tmp_path: Path) -> None:
    owner = Owner()
    word = backup_folder.prepare_owner(tmp_path, mounted=_not_mounted, chown=owner.chown)
    assert word == backup_folder.RIGHT
    assert owner.changes == []
    assert backup_folder.look(tmp_path, mounted=_not_mounted) is None


@pytest.mark.usefixtures("as_root")
def test_an_empty_folder_of_roots_becomes_the_keepers(tmp_path: Path) -> None:
    owner = Owner()
    word = backup_folder.prepare_owner(tmp_path, mounted=_mounted, chown=owner.chown)
    assert word == backup_folder.CHANGED
    assert owner.changes == [(ids.KEEPER, ids.KEEPER)]


@pytest.mark.usefixtures("as_root")
def test_a_folder_of_roots_with_something_in_it_is_left(tmp_path: Path) -> None:
    (tmp_path / "old-backup").mkdir()
    owner = Owner()
    word = backup_folder.prepare_owner(tmp_path, mounted=_mounted, chown=owner.chown)
    assert word == backup_folder.LEFT
    assert owner.changes == []


@pytest.mark.usefixtures("as_root")
def test_a_refused_change_is_failed_and_named_with_the_uid_and_the_command(tmp_path: Path) -> None:
    owner = Owner(error=PermissionError())
    word = backup_folder.prepare_owner(tmp_path, mounted=_mounted, chown=owner.chown)
    assert word == backup_folder.FAILED
    folder = backup_folder.look(tmp_path, mounted=_mounted)
    line = backup_folder.owner_line(word, folder)
    assert "/backup" in line
    assert "uid 0" in line
    assert f"sudo chown -R {ids.KEEPER}:{ids.KEEPER}" in line
    assert str(tmp_path) not in line  # never a folder of the host


OTHER_USER = pytest.mark.skipif(
    os.getuid() in (0, ids.KEEPER), reason="needs a user that is neither"
)


def _disks(folder: Path, *, same: bool) -> Callable[[Path], int]:
    def device(path: Path) -> int:
        return 1 if path == folder or same else 2

    return device


@OTHER_USER
def test_an_empty_folder_of_another_user_on_another_disk_becomes_the_keepers(
    tmp_path: Path,
) -> None:
    # A NAS user made the folder (File Station, uid 1026 say): no terminal is needed.
    owner = Owner()
    tmp_path.chmod(0o755)
    word = backup_folder.prepare_owner(
        tmp_path,
        mounted=_mounted,
        chown=owner.chown,
        data=tmp_path / "data",
        device=_disks(tmp_path, same=False),
    )
    assert word == backup_folder.CHANGED
    assert owner.changes == [(ids.KEEPER, ids.KEEPER)]


@OTHER_USER
def test_an_empty_folder_of_another_user_on_the_disk_of_the_data_is_left(
    tmp_path: Path,
) -> None:
    owner = Owner()
    tmp_path.chmod(0o755)
    word = backup_folder.prepare_owner(
        tmp_path,
        mounted=_mounted,
        chown=owner.chown,
        data=tmp_path / "data",
        device=_disks(tmp_path, same=True),
    )
    assert word == backup_folder.SAME_DISK
    assert owner.changes == []
    line = backup_folder.owner_line(word, backup_folder.look(tmp_path, mounted=_mounted))
    assert "on the disk of Brievie's data" in line
    assert f"sudo chown -R {ids.KEEPER}:{ids.KEEPER} <your back-up folder>" in line
    assert str(tmp_path) not in line


@OTHER_USER
def test_a_folder_of_another_user_with_something_in_it_is_left_with_the_command(
    tmp_path: Path,
) -> None:
    (tmp_path / "photo.jpg").write_bytes(b"")
    owner = Owner()
    tmp_path.chmod(0o755)
    word = backup_folder.prepare_owner(
        tmp_path,
        mounted=_mounted,
        chown=owner.chown,
        data=tmp_path / "data",
        device=_disks(tmp_path, same=False),
    )
    assert word == backup_folder.LEFT
    assert owner.changes == []
    line = backup_folder.owner_line(word, backup_folder.look(tmp_path, mounted=_mounted))
    assert line == (
        f"brievie entry: /backup belongs to uid {os.getuid()}, Brievie writes there as uid "
        f"{ids.KEEPER}; on the host: sudo chown -R {ids.KEEPER}:{ids.KEEPER} <your back-up folder>"
    )


@OTHER_USER
def test_another_users_folder_is_left_when_the_disk_cannot_be_judged(tmp_path: Path) -> None:
    def no_disk(_path: Path) -> int:
        raise OSError

    owner = Owner()
    tmp_path.chmod(0o755)
    word = backup_folder.prepare_owner(
        tmp_path, mounted=_mounted, chown=owner.chown, device=no_disk
    )
    assert word == backup_folder.LEFT
    assert owner.changes == []


@pytest.mark.usefixtures("as_root")
def test_an_empty_folder_of_roots_still_becomes_the_keepers_on_any_disk(tmp_path: Path) -> None:
    # 0.9.3: what Docker made itself is nobody's folder; the disk is judged by the back-up.
    owner = Owner()
    word = backup_folder.prepare_owner(
        tmp_path,
        mounted=_mounted,
        chown=owner.chown,
        data=tmp_path / "data",
        device=_disks(tmp_path, same=True),
    )
    assert word == backup_folder.CHANGED
    assert owner.changes == [(ids.KEEPER, ids.KEEPER)]


def test_a_link_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    link = tmp_path / "backup"
    link.symlink_to(target)
    owner = Owner()
    assert backup_folder.look(link, mounted=_mounted) is None
    assert backup_folder.prepare_owner(link, mounted=_mounted, chown=owner.chown) == "right"
    assert owner.changes == []


def test_the_look_sees_the_marker() -> None:
    folder = Folder(uid=ids.KEEPER, gid=ids.KEEPER, mode=0o700, empty=False, marker=True)
    assert folder.keepers
    assert backup_folder.owner_line(backup_folder.LEFT, folder) == ""


def test_a_folder_anyone_may_write_in_needs_no_line() -> None:
    folder = Folder(uid=1026, gid=100, mode=0o777, empty=False, marker=False)
    assert folder.keepers
    assert backup_folder.owner_line(backup_folder.LEFT, folder) == ""


def test_the_marker_name_is_the_back_ups() -> None:
    from apps.backup.destination import MARKER_NAME

    assert backup_folder.MARKER_NAME == MARKER_NAME
