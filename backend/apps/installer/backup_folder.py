"""The back-up folder `/backup` at the start: what it looks like, and the one owner `entry`
sets itself (0.9.3, widened in 0.9.6; DECISIONS 2026-12-17).

`apps.installer.ownership` refuses `/backup` (the user's own folder) and stays so. This
module changes one thing only: the folder itself (never what is in it) when it is a mount
point and empty. An empty folder of root's (what Docker makes for a host folder that did
not exist) gets the keeper's uid, as in 0.9.3. Since 0.9.6 so does an empty folder of
another user (a NAS user made it, say uid 1026), but only when it is not on the disk of the
data, the check of `apps.backup.destination.initialise`. Owner, emptiness and disk are
judged again on the opened folder. Every other folder is left as it is; the start then
says once which uid it needs and how.

Pure standard library (`entry` imports it before Django). Says only the fixed path
`/backup`, never a folder of the host.
"""

import contextlib
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from apps.common import ids
from apps.common.mountpoint import is_mount_point

MOUNT = Path("/backup")
DATA = Path("/data/documents")  # settings.BRIEVIE_STORAGE_ROOT of the one container
MARKER_NAME = "brievie-backup.json"  # apps.backup.destination.MARKER_NAME (no Django here)


@dataclass(frozen=True)
class Folder:
    """`/backup` as the start sees it; `None` from `look` when nothing is mounted there."""

    uid: int
    gid: int
    mode: int
    empty: bool
    marker: bool

    @property
    def keepers(self) -> bool:
        """Whether the keeper can write in it: its owner with the owner's write bit, or a
        folder anyone may write in (ACLs are not judged: the back-up then says it)."""
        if self.uid == ids.KEEPER:
            return bool(self.mode & stat.S_IWUSR)
        return bool(self.mode & stat.S_IWOTH)


def look(path: Path = MOUNT, *, mounted: Callable[[str], bool] = is_mount_point) -> Folder | None:
    """`/backup` when it is a mounted folder (no link followed); None when it is not mounted
    or cannot be looked at."""
    if not mounted(str(path)):
        return None
    try:
        info = os.lstat(path)
        if not stat.S_ISDIR(info.st_mode):
            return None
        with os.scandir(path) as entries:
            names = [entry.name for entry in entries]
    except OSError:
        return None
    return Folder(
        uid=info.st_uid,
        gid=info.st_gid,
        mode=stat.S_IMODE(info.st_mode),
        empty=not names,
        marker=MARKER_NAME in names,
    )


CHANGED = "changed"  # an empty folder now belongs to the keeper
RIGHT = "right"  # the keeper's already (or nothing mounted: nothing to do)
LEFT = "left"  # someone else's or not empty: left as it is, said once
FAILED = "failed"  # the change was refused (an ACL, a root-squashing share)
SAME_DISK = "same_disk"  # empty, another user's, but on the disk of the data: left


def _device(path: Path) -> int:
    return os.stat(path).st_dev


def prepare_owner(
    path: Path = MOUNT,
    *,
    mounted: Callable[[str], bool] = is_mount_point,
    chown: Callable[[int, int, int], None] = os.fchown,
    data: Path = DATA,
    device: Callable[[Path], int] = _device,
) -> str:
    """Gives an empty mounted `/backup` to the keeper (the folder only, through a descriptor
    opened without following a link): one of root's always, one of another user only when it
    is not on the disk of the data. One of the five words above."""
    folder = look(path, mounted=mounted)
    if folder is None or folder.keepers:
        return RIGHT
    if not folder.empty:
        return LEFT
    roots = folder.uid == 0 and folder.gid == 0
    try:
        data_device = device(data)
    except OSError:
        data_device = None
    if not roots and (data_device is None or device(path) == data_device):
        return SAME_DISK if data_device is not None else LEFT
    try:
        handle = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return FAILED
    try:
        # Judged again on the descriptor: the folder that is changed is the one looked at,
        # with the same owner, still empty and (another user's) still on another disk.
        info = os.fstat(handle)
        if (info.st_uid, info.st_gid) != (folder.uid, folder.gid) or os.listdir(handle):
            return LEFT
        if not roots and info.st_dev == data_device:
            return SAME_DISK
        chown(handle, ids.KEEPER, ids.KEEPER)
    except OSError:
        return FAILED
    finally:
        with contextlib.suppress(OSError):
            os.close(handle)
    return CHANGED


def owner_line(word: str, folder: Folder | None) -> str:
    """The one line of the start for a folder the keeper cannot write in; "" otherwise."""
    if word not in (LEFT, FAILED, SAME_DISK) or folder is None or folder.keepers:
        return ""
    command = f"sudo chown -R {ids.KEEPER}:{ids.KEEPER} <your back-up folder>"
    if word == SAME_DISK:
        return (
            f"brievie entry: /backup (empty, uid {folder.uid}) is on the disk of Brievie's data, "
            f"so it was left as it is; choose a folder on another disk, or on the host: {command}"
        )
    return (
        f"brievie entry: /backup belongs to uid {folder.uid}, Brievie writes there as uid "
        f"{ids.KEEPER}; on the host: {command}"
    )
