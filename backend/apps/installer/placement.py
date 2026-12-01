"""Each process's own keys, copied from the vault to memory (spec S 3.4).

The vault (`/vault`, directory `0700`, files `0400`, owner root) is read only by root. At
every start the key step copies each process's files to `/run/brievie/keys/<process>/` on
the tmpfs: directory `0500`, files `0400`, owner that process. A copy is gone when the
container stops; no process can read another's directory.

Pure standard library: no Django import, no database. It never prints or returns a value;
an error carries a closed code (`vault_unsafe`, `directory_missing`) and no content. Every
file is opened through a directory descriptor without following a link. The tests run it
only under `tmp_path`, with `chown` injected.
"""

import contextlib
import errno
import os
import stat
from collections.abc import Callable, Mapping
from pathlib import Path

from apps.common import ids

# Which vault files each started process gets (S 3.4). `ids.PROCESSES` minus `entry` (it is
# the starter and reads the vault itself); `tests/test_two_placement.py` keeps them equal.
PROCESS_FILES: dict[str, tuple[str, ...]] = {
    "api": ("secret_key", "app_password", "master_key", "backup_password"),
    "worker": ("secret_key", "app_password", "master_key"),
    "intake": ("secret_key", "app_password", "master_key"),
    "keeper": ("secret_key", "app_password", "backup_db_password", "backup_password"),
    # backup_db_password: init sets the back-up role's password (it is the superuser
    # already; DECISIONS "init keeps the back-up role's password", plan T6).
    "init": (
        "secret_key",
        "postgres_password",
        "owner_password",
        "app_password",
        "backup_db_password",
    ),
    "caddy": (),
    "parser": (),
    "publish": (),
}
# The variable that names each key file for the process that reads it (`X_FILE`).
FILE_VARIABLES: dict[str, str] = {
    "secret_key": "SECRET_KEY_FILE",
    "app_password": "DATABASE_PASSWORD_FILE",
    "master_key": "BRIEVIE_MASTER_KEY_FILE",
    "backup_password": "BRIEVIE_BACKUP_PASSWORD_FILE",
    "backup_db_password": "DATABASE_BACKUP_PASSWORD_FILE",
    "owner_password": "DATABASE_OWNER_PASSWORD_FILE",
    "postgres_password": "DATABASE_SUPERUSER_PASSWORD_FILE",
}
# The eight names of `init_secrets.VAULT_NAMES` (kept equal by a test; that module imports
# Django, this one may not).
VAULT_NAMES = (
    "postgres_password",
    "owner_password",
    "app_password",
    "backup_db_password",
    "secret_key",
    "installation_id",
    "backup_password",
    "master_key",
)
KEYS_ROOT = Path("/run/brievie/keys")
VAULT_MODE = 0o400
VAULT_DIRECTORY_MODE = 0o700
FILE_MODE = 0o400
DIRECTORY_MODE = 0o500
# Root's directory of the process directories: each process may pass, none may list it.
ROOT_MODE = 0o711
MAX_FILE_BYTES = 4096

Chown = Callable[[int, int, int], None]

_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_NO_LINK = frozenset({errno.ELOOP, errno.ENOTDIR, errno.EMLINK})


class PlacementError(Exception):
    """A refusal by code; nothing was written. The text holds no value."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def key_path(process: str, name: str, root: Path = KEYS_ROOT) -> Path:
    return root / process / name


def file_variables(process: str, root: Path = KEYS_ROOT) -> dict[str, str]:
    """`X_FILE` -> the path of that key for `process` (what its environment says)."""
    return {
        FILE_VARIABLES[name]: str(key_path(process, name, root)) for name in PROCESS_FILES[process]
    }


def _open_directory(path: Path, *, create: int | None = None) -> int:
    """`path` opened as a directory, component by component, never through a link (a
    system link directly below `/`, such as macOS's /var, is followed). With `create`, a
    missing last component is made with that mode and a missing parent with `0755`."""
    if not path.is_absolute():
        raise PlacementError("directory_missing")
    descriptor = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for index, part in enumerate(path.parts[1:]):
            flags = _DIRECTORY & ~os.O_NOFOLLOW if index == 0 else _DIRECTORY
            try:
                child = os.open(part, flags, dir_fd=descriptor)
            except FileNotFoundError:
                if create is None:
                    raise PlacementError("directory_missing") from None
                last = index == len(path.parts) - 2
                os.mkdir(part, create if last else 0o755, dir_fd=descriptor)
                child = os.open(part, _DIRECTORY, dir_fd=descriptor)
            except OSError as error:
                if error.errno in _NO_LINK:
                    raise PlacementError("directory_missing") from None
                raise
            os.close(descriptor)
            descriptor = child
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _read_vault_file(vault: int, name: str) -> bytes:
    """The bytes of one vault file. Refuses a link, a missing or empty file, a file that is
    not regular, and any mode but `0400`."""
    try:
        handle = os.open(name, _READ, dir_fd=vault)
    except OSError:
        raise PlacementError("vault_unsafe") from None
    try:
        info = os.fstat(handle)
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != VAULT_MODE
            or not 0 < info.st_size <= MAX_FILE_BYTES
        ):
            raise PlacementError("vault_unsafe")
        data = os.read(handle, MAX_FILE_BYTES + 1)
    finally:
        os.close(handle)
    if not data.strip() or len(data) > MAX_FILE_BYTES:
        raise PlacementError("vault_unsafe")
    return data


def secure_vault(vault: Path, *, chown: Chown = os.fchown) -> None:
    """The vault to root: the directory `0700`, every file of the list owned by root.

    The only change `entry` makes before the gate (S 3.7, step 3); harmless to the old
    form, whose `init-secrets` reads the vault as root. A file whose mode lets anyone but
    its owner in is refused, not repaired (`vault_unsafe`).
    """
    directory = _open_directory(vault)
    try:
        handles: list[int] = []
        try:
            for name in VAULT_NAMES:
                try:
                    handle = os.open(name, _READ, dir_fd=directory)
                except FileNotFoundError:
                    continue
                except OSError:
                    raise PlacementError("vault_unsafe") from None
                handles.append(handle)
                info = os.fstat(handle)
                if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o177:
                    raise PlacementError("vault_unsafe")
            for handle in handles:
                chown(handle, 0, 0)
                os.fchmod(handle, VAULT_MODE)
        finally:
            for handle in handles:
                os.close(handle)
        chown(directory, 0, 0)
        os.fchmod(directory, VAULT_DIRECTORY_MODE)
    finally:
        os.close(directory)


def _clear(directory: int, keep: frozenset[str]) -> None:
    """Remove every entry of a process directory that is not one of its files (a file of an
    earlier start that is no longer listed, a link, an empty directory)."""
    for name in os.listdir(directory):
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if name in keep and stat.S_ISREG(info.st_mode):
            continue  # replaced by `_write`
        if stat.S_ISDIR(info.st_mode):
            try:
                os.rmdir(name, dir_fd=directory)
            except OSError:
                raise PlacementError("directory_missing") from None
        else:
            os.unlink(name, dir_fd=directory)


def _write(directory: int, name: str, data: bytes, owner: tuple[int, int], chown: Chown) -> None:
    """A fresh file (no link followed, never an existing one), `0400`, owner the process."""
    with contextlib.suppress(FileNotFoundError):
        os.unlink(name, dir_fd=directory)
    handle = os.open(
        name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, FILE_MODE, dir_fd=directory
    )
    try:
        os.fchmod(handle, FILE_MODE)
        view = memoryview(data)
        while view:
            view = view[os.write(handle, view) :]
        chown(handle, *owner)
    finally:
        os.close(handle)


def _process_directory(root: int, process: str) -> int:
    with contextlib.suppress(FileExistsError):
        os.mkdir(process, DIRECTORY_MODE, dir_fd=root)
    try:
        return os.open(process, _DIRECTORY, dir_fd=root)
    except OSError as error:
        if error.errno in _NO_LINK:
            raise PlacementError("directory_missing") from None
        raise


def place(
    vault: Path,
    keys_root: Path,
    *,
    chown: Chown = os.fchown,
    files: Mapping[str, tuple[str, ...]] = PROCESS_FILES,
) -> int:
    """Copies each process's own files from the vault to `keys_root/<process>/`; returns the
    number of files written.

    Every vault file a process needs is read and judged first: a link, a missing or empty
    file or a mode other than `0400` refuses (`vault_unsafe`) before anything is written.
    Then per process: the directory (`0500`, owner the process; made `0700` for the
    writing), its files (`0400`, owner the process), and nothing else in it.
    """
    needed = sorted({name for names in files.values() for name in names})
    directory = _open_directory(vault)
    try:
        values = {name: _read_vault_file(directory, name) for name in needed}
    finally:
        os.close(directory)

    root = _open_directory(keys_root, create=ROOT_MODE)
    written = 0
    try:
        chown(root, 0, 0)
        os.fchmod(root, ROOT_MODE)
        for process, names in files.items():
            row = ids.PROCESSES[process]
            owner = (row.uid, row.gid)
            handle = _process_directory(root, process)
            try:
                # Writable for this pass only; the owner (root here) sets it back below.
                os.fchmod(handle, 0o700)
                _clear(handle, frozenset(names))
                for name in names:
                    _write(handle, name, values[name], owner, chown)
                    written += 1
                os.fchmod(handle, DIRECTORY_MODE)
                chown(handle, *owner)
            finally:
                os.close(handle)
    finally:
        os.close(root)
    return written
