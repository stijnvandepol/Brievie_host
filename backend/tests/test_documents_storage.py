import errno
import os
import stat
from pathlib import Path
from uuid import uuid4

import pytest
from pytest_django import Settings

from apps.documents import export_files
from apps.documents.storage import FileSystemStorage, default_storage


def test_write_read_delete_round_trip(tmp_path: Path) -> None:
    storage = FileSystemStorage(tmp_path)

    storage.write("ws/doc/1.page", b"versleuteld")

    assert storage.read("ws/doc/1.page") == b"versleuteld"
    assert (tmp_path / "ws" / "doc" / "1.page").read_bytes() == b"versleuteld"
    storage.delete("ws/doc/1.page")
    assert not (tmp_path / "ws" / "doc" / "1.page").exists()


def test_write_leaves_no_temporary_file(tmp_path: Path) -> None:
    FileSystemStorage(tmp_path).write("ws/doc/1.page", b"x")

    assert [p.name for p in (tmp_path / "ws" / "doc").iterdir()] == ["1.page"]


def _watch_disk(monkeypatch: pytest.MonkeyPatch, *, refuse: int | None = None) -> list[str]:
    """What `write` syncs and renames, in order, by name (a temporary file as `temp`).
    `refuse`: the error a directory's fsync gives, as on some network shares."""
    steps: list[str] = []
    real_fsync, real_replace, real_open = os.fsync, os.replace, os.open
    names: dict[int, str] = {}

    def opened(path: str | Path, flags: int, mode: int = 0o777) -> int:
        descriptor = real_open(path, flags, mode)
        names[descriptor] = Path(path).name
        return descriptor

    def fsync(descriptor: int) -> None:
        info = os.fstat(descriptor)
        if stat.S_ISDIR(info.st_mode):
            steps.append(f"fsync directory {names[descriptor]}")
            if refuse is not None:
                raise OSError(refuse, os.strerror(refuse))
        else:
            steps.append(f"fsync file of {info.st_size}")
        real_fsync(descriptor)

    def replace(source: str, target: Path) -> None:
        steps.append(f"rename to {target.name}")
        real_replace(source, target)

    monkeypatch.setattr(os, "open", opened)
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    return steps


@pytest.mark.parametrize("dir_mode", [None, 0o2770])
def test_a_written_file_is_on_the_disk_before_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dir_mode: int | None
) -> None:
    """A power cut after "stored" must not leave an empty letter: the bytes first, then the
    name, then every directory that got a new entry (a new letter has a new directory)."""
    root = tmp_path / "root"
    root.mkdir()
    steps = _watch_disk(monkeypatch)
    storage = FileSystemStorage(root, dir_mode=dir_mode)

    storage.write("ws/doc/1.page", b"12345")

    assert steps == [
        "fsync file of 5",
        "rename to 1.page",
        "fsync directory doc",
        "fsync directory ws",
        "fsync directory root",
    ]
    steps.clear()
    storage.write("ws/doc/2.page", b"123")
    assert steps == ["fsync file of 3", "rename to 2.page", "fsync directory doc"]


@pytest.mark.parametrize("refused", [errno.EINVAL, errno.ENOTSUP, errno.EACCES])
def test_a_directory_that_cannot_be_synced_does_not_fail_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refused: int
) -> None:
    steps = _watch_disk(monkeypatch, refuse=refused)

    FileSystemStorage(tmp_path).write("ws/doc/1.page", b"x")

    assert "fsync directory doc" in steps
    assert (tmp_path / "ws" / "doc" / "1.page").read_bytes() == b"x"


def test_a_disk_error_on_the_directory_fails_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not a refusal: the disk is failing, so nobody may hear "stored"."""
    steps = _watch_disk(monkeypatch, refuse=errno.EIO)

    with pytest.raises(OSError, match="Input/output error") as raised:
        FileSystemStorage(tmp_path).write("ws/doc/1.page", b"x")

    assert raised.value.errno == errno.EIO
    assert steps[-1] == "fsync directory doc"


def test_a_file_that_cannot_be_synced_fails_the_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(descriptor: int) -> None:
        raise OSError(errno.EIO, "disk error")

    monkeypatch.setattr(os, "fsync", broken)

    with pytest.raises(OSError, match="disk error"):
        FileSystemStorage(tmp_path).write("ws/doc/1.page", b"x")

    assert list((tmp_path / "ws" / "doc").iterdir()) == []


def test_delete_of_a_missing_file_is_fine(tmp_path: Path) -> None:
    FileSystemStorage(tmp_path).delete("ws/doc/1.page")


@pytest.mark.parametrize("path", ["../x", "ws/../../x", "/etc/passwd", "", "ws/./../../x"])
def test_paths_outside_the_root_are_refused(tmp_path: Path, path: str) -> None:
    storage = FileSystemStorage(tmp_path / "root")
    with pytest.raises(ValueError, match="path"):
        storage.read(path)
    with pytest.raises(ValueError, match="path"):
        storage.write(path, b"x")
    with pytest.raises(ValueError, match="path"):
        storage.delete(path)


def test_default_storage_uses_the_configured_root(settings: Settings, tmp_path: Path) -> None:
    settings.BRIEVIE_STORAGE_ROOT = str(tmp_path / "docs")

    default_storage().write("a/b/1.page", b"x")

    assert (tmp_path / "docs" / "a" / "b" / "1.page").is_file()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_in_the_two_container_form_files_are_0660_in_2770_directories(
    settings: Settings,
) -> None:
    # Three uids write the tree (api, worker, intake) and the keeper reads it, all through
    # the group `data` (spec S 3.3): the mode comes from the ownership rule, not the umask.
    settings.BRIEVIE_LAYOUT = "two"
    root = Path(settings.BRIEVIE_STORAGE_ROOT)
    root.mkdir()
    root.chmod(0o2770)
    old = os.umask(0o077)
    try:
        default_storage().write("ws/doc/1.page", b"x")
        default_storage().write("ws/doc/1.page", b"y")
    finally:
        os.umask(old)

    assert _mode(root / "ws") == 0o2770
    assert _mode(root / "ws" / "doc") == 0o2770
    assert _mode(root / "ws" / "doc" / "1.page") == 0o660
    assert (root / "ws" / "doc" / "1.page").read_bytes() == b"y"


def test_in_the_old_form_files_stay_private(settings: Settings) -> None:
    settings.BRIEVIE_LAYOUT = "services"
    root = Path(settings.BRIEVIE_STORAGE_ROOT)

    default_storage().write("ws/doc/1.page", b"x")

    assert _mode(root / "ws" / "doc" / "1.page") == 0o600


@pytest.mark.parametrize(
    ("layout", "file_mode", "directory_mode"),
    [("two", 0o660, 0o2770), ("services", 0o600, 0o700)],
)
def test_an_export_file_has_the_modes_of_its_form(
    settings: Settings, layout: str, file_mode: int, directory_mode: int
) -> None:
    # The worker makes an export, the api serves it: in the two-container form those are
    # two uids that share the group `data`.
    settings.BRIEVIE_LAYOUT = layout
    path = export_files.export_root() / str(uuid4()) / f"{uuid4()}.sealed"
    old = os.umask(0o077)
    try:
        with export_files.open_export_for_write(path) as handle:
            handle.write(b"sealed")
    finally:
        os.umask(old)

    assert _mode(path) == file_mode
    assert _mode(path.parent) == directory_mode
    assert _mode(export_files.export_root()) == directory_mode
