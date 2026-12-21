"""The old role volumes' key copies, wiped after a move to two containers (spec S 7.2).

The nine-service form copies keys into four role volumes (`secrets-api`, `-keeper`, `-init`,
`-intake`). Docker never removes a named volume by itself, so after a move those copies of
the master key and the passwords would stay on disk. The moving variant of 0.6.0's compose
file (`deploy/brievie/docker-compose.move.yml`, gone in 0.7.0) mounted them at
`/legacy-keys/<role>`; `entry`
calls `wipe` at the end of a start that passed the gate, the back-up and the ownership pass,
and only with a vault that is complete (`vault_is_complete`, all eight files there), so a
copy is never the last one of a key.

What goes: in each mounted role directory, only regular files or links (a link is unlinked,
never followed) whose name is in `VAULT_NAMES`, and the old `init-secrets`' own temporary
files (`TEMPORARY`: an interrupted write leaves a key in one). Everything else stays. Each
directory gets a file `emptied`. When all four were mounted and none holds such a name any
more, the vault gets the marker `legacy-wiped`; `entry` publishes it at every start as
`/run/brievie/flags/legacy-wiped` for the api, whose status page says until then that old
copies may still exist.

The marker goes again when the old form ran since (`forget_if_old_form_ran`): its
`init-secrets` gives the vault to 10001 at every start and fills the role volumes again.

Pure standard library (no Django, no database): `entry` imports it before anything else
runs, the api only reads `flag_is_set`. Every path is opened through a directory descriptor
without following a link. It never reads a file's content and never prints anything. The
tests run it only under `tmp_path`.
"""

import contextlib
import errno
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path

from apps.common.mountpoint import is_mount_point
from apps.installer.placement import VAULT_NAMES

ROOT = Path("/legacy-keys")
ROLES = ("api", "keeper", "init", "intake")
VAULT = Path("/vault")
MARKER = "legacy-wiped"
EMPTIED = "emptied"
FLAGS = Path("/run/brievie/flags")
FLAG = FLAGS / MARKER
# The flags directory also carries entry's other word for the api (re-review of PR #88, N9):
# there while this start could not read the container's own addresses (`entry`'s
# `addresses_flag_step`), so every source is public.
ADDRESSES_UNKNOWN = "addresses-unknown"
ADDRESSES_UNKNOWN_FLAG = FLAGS / ADDRESSES_UNKNOWN
# The temporary files of the old init-secrets (`init_secrets._TEMPORARY`; a test keeps them
# equal): `.master_key.tmp-<16 hex>` holds the key it was about to write.
TEMPORARY = re.compile(r"\.[a-z_]+\.tmp-[0-9a-f]{16}")
EMPTIED_TEXT = b"Brievie removed the key copies from this volume. It may be removed.\n"
MARKER_MODE = 0o400
FLAG_MODE = 0o644
FLAGS_MODE = 0o755

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW

IsMount = Callable[[str], bool]

__all__ = [
    "ADDRESSES_UNKNOWN",
    "ADDRESSES_UNKNOWN_FLAG",
    "EMPTIED",
    "FLAG",
    "MARKER",
    "ROLES",
    "ROOT",
    "TEMPORARY",
    "VAULT",
    "VAULT_NAMES",
    "flag_is_set",
    "forget_if_old_form_ran",
    "is_marked",
    "mark_wiped",
    "mounted_roles",
    "publish",
    "set_flag",
    "vault_is_complete",
    "wipe",
]


def _is_key_copy(name: str) -> bool:
    return name in VAULT_NAMES or TEMPORARY.fullmatch(name) is not None


def _open_directory(path: Path) -> int | None:
    """`path` as a directory descriptor (no link followed); None when it is not there."""
    try:
        return os.open(path, _DIRECTORY)
    except FileNotFoundError:
        return None


def _lstat_at(directory: int, name: str) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None


def vault_is_complete(vault: Path = VAULT) -> bool:
    """Every file of `VAULT_NAMES` is in the vault as a regular, non-empty file. Looks at
    the names only (`lstat`), never at a key."""
    try:
        directory = _open_directory(vault)
    except OSError:
        return False
    if directory is None:
        return False
    try:
        for name in VAULT_NAMES:
            info = _lstat_at(directory, name)
            if info is None or not stat.S_ISREG(info.st_mode) or info.st_size == 0:
                return False
        return True
    except OSError:
        return False
    finally:
        os.close(directory)


def mounted_roles(root: Path = ROOT, *, is_mount: IsMount = is_mount_point) -> tuple[str, ...]:
    """The roles whose old volume is mounted (a mount point, not a directory of the image)."""
    return tuple(role for role in ROLES if is_mount(str(root / role)))


def _empty(directory: int) -> tuple[int, bool]:
    """Removes the key copies of one role directory. Returns how many went and whether one
    is still there (a directory or a special file with such a name: never removed here)."""
    removed = 0
    left = False
    for name in os.listdir(directory):
        if not _is_key_copy(name):
            continue
        info = _lstat_at(directory, name)
        if info is None:
            continue
        if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
            os.unlink(name, dir_fd=directory)
            removed += 1
        else:
            left = True
    os.fsync(directory)
    return removed, left


def _write_new(directory: int, name: str, data: bytes, mode: int) -> None:
    """`name` made in `directory` (never through a link); one that is there already stays."""
    try:
        handle = os.open(name, _NEW_FILE, mode, dir_fd=directory)
    except FileExistsError:
        return
    try:
        os.fchmod(handle, mode)
        view = memoryview(data)
        while view:
            view = view[os.write(handle, view) :]
        os.fsync(handle)
    finally:
        os.close(handle)
    os.fsync(directory)


def mark_wiped(vault: Path = VAULT) -> None:
    """The vault's marker: no old role volume holds a key copy any more."""
    directory = os.open(vault, _DIRECTORY)
    try:
        _write_new(directory, MARKER, b"", MARKER_MODE)
    finally:
        os.close(directory)


def is_marked(vault: Path = VAULT) -> bool:
    try:
        directory = _open_directory(vault)
    except OSError:
        return False
    if directory is None:
        return False
    try:
        info = _lstat_at(directory, MARKER)
    finally:
        os.close(directory)
    return info is not None and stat.S_ISREG(info.st_mode)


def _refuse_the_vault(root: Path, roles: tuple[str, ...], vault: Path) -> None:
    """Raises `OSError` when a mounted role directory is the vault itself (device and inode;
    a wrong line `- secrets:/legacy-keys/<role>` mounts it twice), before any is emptied
    (review of PR #74, lifecycle L1)."""
    if not roles:
        return
    directory = os.open(vault, _DIRECTORY)
    try:
        own = os.fstat(directory)
    finally:
        os.close(directory)
    for role in roles:
        directory = os.open(root / role, _DIRECTORY)
        try:
            found = os.fstat(directory)
        finally:
            os.close(directory)
        if (found.st_dev, found.st_ino) == (own.st_dev, own.st_ino):
            raise OSError(errno.EEXIST, f"the old key volume of {role} is the vault")


def wipe(
    root: Path = ROOT,
    *,
    vault_complete: bool,
    vault: Path = VAULT,
    is_mount: IsMount = is_mount_point,
) -> int:
    """Removes the key copies from every mounted old role volume; see the module text.
    Nothing happens unless `vault_complete`. Returns how many entries were removed. Raises
    `OSError` when a role directory cannot be opened as one (a link there, for one) or an
    entry cannot be removed; then no marker is written."""
    if not vault_complete:
        return 0
    roles = mounted_roles(root, is_mount=is_mount)
    _refuse_the_vault(root, roles, vault)
    removed = 0
    emptied = 0
    for role in roles:
        directory = os.open(root / role, _DIRECTORY)
        try:
            gone, left = _empty(directory)
            removed += gone
            _write_new(directory, EMPTIED, EMPTIED_TEXT, 0o644)
            if not left:
                emptied += 1
        finally:
            os.close(directory)
    if len(roles) == len(ROLES) and emptied == len(ROLES):
        mark_wiped(vault)
    return removed


def forget_if_old_form_ran(vault: Path = VAULT, *, new_form_owner: int = 0) -> bool:
    """Removes the marker when the vault's directory is not owned as the new form leaves it
    (root): the old `init-secrets` ran since and filled the role volumes again. True when a
    marker went."""
    try:
        directory = _open_directory(vault)
    except OSError:
        return False
    if directory is None:
        return False
    try:
        if os.fstat(directory).st_uid == new_form_owner:
            return False
        info = _lstat_at(directory, MARKER)
        if info is None or stat.S_ISDIR(info.st_mode):
            return False
        os.unlink(MARKER, dir_fd=directory)
        os.fsync(directory)
        return True
    finally:
        os.close(directory)


def _flags_directory(flags: Path) -> int:
    flags.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        os.mkdir(flags, FLAGS_MODE)
    directory = os.open(flags, _DIRECTORY)
    try:
        if os.fstat(directory).st_uid != os.geteuid():
            raise OSError(f"{flags} is not this process's")
        os.fchmod(directory, FLAGS_MODE)
    except BaseException:
        os.close(directory)
        raise
    return directory


def publish(vault: Path = VAULT, flags: Path = FLAGS) -> bool:
    """At every start: the vault's marker as an empty file `flags/legacy-wiped` (`0644`)
    that the api may read, or no such file. Returns whether it is there."""
    marked = is_marked(vault)
    set_flag(MARKER, marked, flags)
    return marked


def set_flag(name: str, on: bool, flags: Path = FLAGS, *, text: bytes = b"") -> None:
    """A file `flags/<name>` (`0644`, empty unless `text` is given: a word for the api) that
    the api may read, or no such file. Made and removed through the directory's descriptor,
    never through a link; a flag with text is made again, so it never keeps an old word."""
    directory = _flags_directory(flags)
    try:
        if on:
            if text:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=directory)
            _write_new(directory, name, text, FLAG_MODE)
        else:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=directory)
    finally:
        os.close(directory)


def flag_set_at(flag: Path) -> float | None:
    """When the published flag was made (its mtime), or None when it is not there."""
    try:
        info = os.lstat(flag)
    except OSError:
        return None
    return info.st_mtime if stat.S_ISREG(info.st_mode) else None


def flag_is_set(flag: Path = FLAG) -> bool:
    """What the api reads: the published flag is there as a regular file."""
    try:
        info = os.lstat(flag)
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode)
