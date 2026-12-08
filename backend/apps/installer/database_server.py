"""PostgreSQL inside the brievie container (one-container form; spec S 5.3, 6.1 to 6.3).

What is judged on the volume before any server starts, the lock that keeps two servers off one
directory, `initdb` into a temporary directory, the claim line, and the start-step server that
`entry` runs around the phases. The judgements are pure functions over paths and file text:
no Django models, no database. Nothing here follows a link; everything that removes goes
through `apps.backup.safepaths`. Never a password, a key or a setting value in a message.
"""

import contextlib
import ctypes
import errno
import fcntl
import os
import secrets
import signal
import stat
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Literal, Protocol

from apps.backup import safepaths
from apps.common import ids

POSTGRES_UID = ids.PROCESSES["postgres"].uid
POSTGRES_GID = ids.PROCESSES["postgres"].gid
DB_GID = ids.DB_GID

PGROOT = Path("/var/lib/postgresql")
PGDATA = PGROOT / "18" / "docker"
LOCK = PGROOT / "brievie.lock"
SOCKET_DIR = Path("/run/postgresql")
CLAIM_LINE = "include '/etc/brievie/postgres/claimed'  # brievie: one container"
# Written once a cluster exists on the volume (S 6.1): with it, an empty PGDATA is a lost one.
BACKUP_CONFIG = Path("/data/backup-config")
MARKER = "database-initialised"
MARKER_OWNER = (ids.KEEPER, ids.KEEPER)
_MARKER_MODE = 0o400

PG_BIN = Path("/usr/lib/postgresql/18/bin")
CONFIG_DIR = Path("/etc/brievie/postgres")
MAJOR = "18"
STALE_PREFIX = "docker.initdb-"
# Brievie's server writes these two lines of postmaster.pid (line 5 and 6); the official image
# writes `/var/run/postgresql` and `*`.
BRIEVIE_SOCKET_DIR = "/run/postgresql"
BRIEVIE_LISTEN = ""

_PID_FILE_LIMIT = 4096
_STATFS_BUFFER = 256
_NETWORK_TYPES = frozenset({0x6969, 0xFF534D42, 0xFE534D42})  # nfs, cifs, smb2
_DEPTH = 4
_VERSION_PARTS = 2  # `18/docker` below the root
_MODE = 0o700
_BASE_MODE = 0o755  # `18`, as the official image leaves it (measured on a 0.6.0 volume)

# --- errors -----------------------------------------------------------------------------


class DatabaseServerError(Exception):
    """A failure by code: `code` is a refusal code (judged, nothing changed) or a failed step."""

    code = "database"


class DatabaseInUseError(DatabaseServerError):
    """The lock is taken: another server uses this directory (`refused:database_in_use`)."""

    code = "database_in_use"


class OldDatabaseRunningError(DatabaseServerError):
    """A `postmaster.pid` that Brievie did not write (`refused:old_database_running`)."""

    code = "old_database_running"


class DatabaseStartError(DatabaseServerError):
    """`initdb`, the start-step server or its stop failed (`failed:database`)."""

    code = "database"


# --- judging the volume (S 6.2) ---------------------------------------------------------


def _regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _is_docker_dir(path: Path, root: Path) -> bool:
    """`<root>/<major digits>/docker`, the place of an official-image cluster."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return len(parts) == _VERSION_PARTS and parts[0].isdigit() and parts[1] == "docker"


def _version_files(root: Path) -> list[Path]:
    """Every regular `PG_VERSION` within the depth, links never followed. Not below one that
    was found (a cluster's own `base/<oid>/PG_VERSION` is no layout), and leftovers of an
    interrupted `initdb` (`docker.initdb-*`, never a cluster) are skipped."""
    found: list[Path] = []
    base = len(root.parts)
    for current, directories, files in os.walk(root, followlinks=False):
        directories[:] = [name for name in directories if not name.startswith(STALE_PREFIX)]
        here = Path(current)
        if "PG_VERSION" in files and _regular(here / "PG_VERSION"):
            found.append(here / "PG_VERSION")
            # A cluster: its own `base/<oid>/PG_VERSION` files are not volume layout.
            directories.clear()
        if len(here.parts) - base >= _DEPTH:
            directories.clear()
    return found


def _read_version(path: Path) -> str:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        return os.read(descriptor, 64).decode("ascii", "replace").strip()
    finally:
        os.close(descriptor)


def _pgdata_private(pgdata: Path, uid: int) -> bool:
    try:
        info = os.lstat(pgdata)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == uid and stat.S_IMODE(info.st_mode) == _MODE


def judge_volume(
    root: Path,
    *,
    has_brievie_data: bool,
    is_mount: Callable[[Path], bool],
    writable: Callable[[Path], bool],
    uid: int = POSTGRES_UID,
) -> str:
    """`""` when the volume may be started on, or the first refusal code of S 6.2's file rows.

    Read-only, links never followed. `has_brievie_data` (`has_brievie_data()`): this volume
    held a cluster before, or a document exists, so an empty database is a lost one. `uid`:
    the owner PGDATA must have.
    """
    if not is_mount(root):
        return "pgdata_not_mounted"
    if not writable(root):
        return "pgdata_read_only"
    pgdata = root / "18" / "docker"
    versions = _version_files(root)
    if any(not _is_docker_dir(path.parent, root) for path in versions):
        return "pgdata_layout_unknown"
    mine = pgdata / "PG_VERSION"
    if mine not in versions:
        if versions:
            return "postgres_major_differs"
        return "database_missing" if has_brievie_data else ""
    try:
        major = _read_version(mine)
    except OSError:
        return "pgdata_layout_unknown"
    if major != MAJOR:
        return "postgres_major_differs"
    if not _pgdata_private(pgdata, uid):
        return "pgdata_owner_differs"
    return ""


def has_brievie_data(*, marker: bool, documents: bool) -> bool:
    """Whether an empty `PGDATA` is a lost database (`database_missing`, S 6.1): the marker
    says a cluster was made or found here before, or a letter exists. The keys and the
    installation id never count: a first start writes them before its `initdb`, and a first
    start that stopped before the cluster existed must be able to start again."""
    return marker or documents


def write_marker(config: Path = BACKUP_CONFIG, *, owner: tuple[int, int] = MARKER_OWNER) -> bool:
    """The marker in `config` once a cluster exists (after the rename of `initdb`, or found on
    a start): a temporary file, then a rename; never through a link. False when it was there."""
    directory = safepaths.open_dir_nofollow(config)
    try:
        with contextlib.suppress(FileNotFoundError):
            os.stat(MARKER, dir_fd=directory, follow_symlinks=False)
            return False
        temporary = f".{MARKER}.tmp-{secrets.token_hex(8)}"
        # Makes, syncs and on its own failure removes the temporary file.
        handle = safepaths.write_new_at(directory, temporary, b"18\n", mode=_MARKER_MODE)
        try:
            try:
                os.fchown(handle, *owner)
            finally:
                os.close(handle)
            os.replace(temporary, MARKER, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            # Through the directory's descriptor; an unlink never follows a link.
            with contextlib.suppress(OSError):
                os.unlink(temporary, dir_fd=directory)
            raise
        os.fsync(directory)
        return True
    finally:
        os.close(directory)


# --- postmaster.pid (S 6.3) -------------------------------------------------------------


@dataclass(frozen=True)
class PidFile:
    """Lines 5 and 6 of `postmaster.pid`: the socket directory and the listen addresses.
    `regular`: a plain file that could be read (a short one too)."""

    socket_dir: str
    listen: str
    regular: bool = True


# What a link, a directory or an unreadable file reads as: never Brievie's, never removed.
_UNKNOWN = PidFile("?", "?", regular=False)
# A plain file that is too short (PostgreSQL made it and was stopped before it was written):
# it names no socket directory yet, as the early file does (`judge_pid_file`).
_SHORT = PidFile("", "")


def read_pid_file(path: Path) -> PidFile | None:
    """The two lines of `path`, None when it does not exist. A link, a directory or a file
    that is too short reads as a file that is not Brievie's (fail closed)."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        return _UNKNOWN
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return _UNKNOWN
        text = os.read(descriptor, _PID_FILE_LIMIT).decode("utf-8", "replace")
    except OSError:
        return _UNKNOWN
    finally:
        os.close(descriptor)
    lines = text.split("\n")
    minimum = 6
    if len(lines) < minimum:
        return _SHORT
    return PidFile(lines[4].rstrip("\r"), lines[5].rstrip("\r"))


def judge_pid_file(
    pid: PidFile | None, *, claimed: bool = False
) -> Literal["start", "remove_then_start", "old_database_running"]:
    """With the lock taken: no file starts, Brievie's own file is stale (no Brievie server
    lives, or it would hold the lock), anything else is another server's.

    A server stopped in its first moments leaves a file without its socket directory and
    listen line (PostgreSQL writes those later, after it made the socket; review M1), or an
    empty one. On a claimed cluster (`claimed`: the claim line is in its `postgresql.conf`)
    such a plain file is Brievie's: the official image reads the configuration before it
    makes the file and stops (FATAL) on the claim. A file that names another socket
    directory stays another server's, claimed or not."""
    if pid is None:
        return "start"
    if pid.socket_dir == BRIEVIE_SOCKET_DIR and pid.listen == BRIEVIE_LISTEN:
        return "remove_then_start"
    if claimed and pid.regular and pid.socket_dir == "" and pid.listen == "":
        return "remove_then_start"
    return "old_database_running"


def clear_stale_pid_file(pgdata: Path) -> None:
    """Judge `pgdata/postmaster.pid` (the lock must be held) and remove Brievie's stale one.

    Raises OldDatabaseRunningError for a file that is not Brievie's; touches nothing then.
    """
    pid = read_pid_file(pgdata / "postmaster.pid")
    verdict = judge_pid_file(pid, claimed=pid is not None and is_claimed(pgdata))
    if verdict == "old_database_running":
        raise OldDatabaseRunningError(verdict)
    if verdict == "remove_then_start":
        safepaths.require_fixed_root(pgdata, [PGDATA])
        directory = safepaths.open_dir_nofollow(pgdata)
        try:
            with contextlib.suppress(FileNotFoundError):
                os.unlink("postmaster.pid", dir_fd=directory)
        finally:
            os.close(directory)


# --- the lock (S 6.3) -------------------------------------------------------------------


def ensure_lock_file(path: Path, *, uid: int = POSTGRES_UID, gid: int = POSTGRES_GID) -> None:
    """Make the lock file when missing (empty, `uid:gid`, `0600`), as root, never through a link.
    The official image ignores it."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "the lock file is not a plain file")
        os.fchown(descriptor, uid, gid)
        os.fchmod(descriptor, 0o600)
    finally:
        os.close(descriptor)


def take_lock(path: Path) -> int:
    """`flock(LOCK_EX | LOCK_NB)` on `path`; the descriptor is inheritable (no `O_CLOEXEC`), so
    the postmaster and every backend keep the lock after the `exec`. Raises DatabaseInUseError
    when another description holds it."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(errno.EINVAL, "the lock file is not a plain file")
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in {errno.EWOULDBLOCK, errno.EAGAIN}:
                raise DatabaseInUseError("database_in_use") from None
            raise
        os.set_inheritable(descriptor, True)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


# --- initdb (S 6.1) ---------------------------------------------------------------------


def initdb_argv(target: Path) -> list[str]:
    return [
        str(PG_BIN / "initdb"),
        "-D",
        str(target),
        "--username=postgres",
        "--auth-local=peer",
        "--auth-host=reject",
        "--locale-provider=builtin",
        "--builtin-locale=C.UTF-8",
        "--encoding=UTF8",
        "--data-checksums",
    ]


def _fsync_path(path: Path, *, directory: bool = False) -> None:
    flags = os.O_RDONLY | os.O_NOFOLLOW
    if directory:
        flags |= os.O_DIRECTORY
    descriptor = os.open(path, flags)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _fsync_tree(root: Path) -> None:
    for current, directories, files in os.walk(root, followlinks=False):
        for name in files:
            path = Path(current, name)
            if _regular(path):
                _fsync_path(path)
        for name in directories:
            if not os.path.islink(Path(current, name)):
                _fsync_path(Path(current, name), directory=True)
        _fsync_path(Path(current), directory=True)


def _empty_directory(path: Path) -> bool:
    """A plain (not linked) directory with nothing in it."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode) and not os.listdir(path)
    except OSError:
        return False


def initdb(
    root: Path,
    run: Callable[[Sequence[str]], int],
    *,
    uid: int = POSTGRES_UID,
    gid: int = POSTGRES_GID,
    chown: Callable[[Path, int, int], None] = os.chown,
) -> None:
    """A new cluster at `root/18/docker`, made in `18/docker.initdb-<token>` and renamed in
    one step after an `fsync` of everything, so a stop or a power cut leaves a leftover
    directory, never a half cluster with a `PG_VERSION`. `run` runs the argv as uid 999, so
    the temporary directory (and `18`, when made here) is handed to `uid:gid`, first.
    An existing empty `18/docker` (a fresh install that was prepared) is replaced; anything
    else there is refused (`failed:database`, nothing removed)."""
    base = root / "18"
    target = base / "docker"
    try:
        os.mkdir(base, _BASE_MODE)
        os.chmod(base, _BASE_MODE)
        chown(base, uid, gid)
    except FileExistsError:
        pass
    if os.path.lexists(target) and not _empty_directory(target):
        raise DatabaseStartError("database")
    temporary = base / f"{STALE_PREFIX}{secrets.token_hex(8)}"
    os.mkdir(temporary, _MODE)
    chown(temporary, uid, gid)
    if run(initdb_argv(temporary)) != 0:
        raise DatabaseStartError("database")
    _fsync_tree(temporary)
    _fsync_path(base, directory=True)
    # A rename over an empty directory is atomic; a link or a filled one was refused above.
    os.rename(temporary, target)
    _fsync_path(base, directory=True)


def remove_stale_initdb(root: Path) -> int:
    """Remove the `docker.initdb-*` entries of `root/18` (an interrupted `initdb`; the name
    proves they never held data). Returns how many. Only those names, through safepaths."""
    base = root / "18"
    safepaths.require_fixed_root(base, [PGROOT / "18"])
    try:
        directory = safepaths.open_dir_nofollow(base)
    except FileNotFoundError:
        return 0
    removed = 0
    try:
        for name in sorted(os.listdir(directory)):
            if name.startswith(STALE_PREFIX) and len(name) > len(STALE_PREFIX):
                safepaths.remove_tree_at(directory, name)
                removed += 1
    finally:
        os.close(directory)
    return removed


# --- network file systems (S 6.3) -------------------------------------------------------


def _statfs_type(path: Path) -> int:
    """`f_type` of `statfs(2)`: the first field of the structure on Linux."""
    libc = ctypes.CDLL(None, use_errno=True)
    buffer = ctypes.create_string_buffer(_STATFS_BUFFER)
    if libc.statfs(os.fsencode(path), buffer) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return int(ctypes.c_long.from_buffer(buffer).value) & 0xFFFFFFFF


def network_filesystem(root: Path, statfs: Callable[[Path], int] = _statfs_type) -> bool:
    """Whether `root` is on NFS, CIFS or SMB2. A warning only, never a refusal: where this
    cannot be read it is False."""
    try:
        return statfs(root) in _NETWORK_TYPES
    except (OSError, AttributeError):
        return False


# --- the claim (S 6.3) ------------------------------------------------------------------

_CLAIM = CLAIM_LINE.encode()


def _read_conf(pgdata: Path) -> tuple[bytes, os.stat_result]:
    descriptor = os.open(pgdata / "postgresql.conf", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "postgresql.conf is not a plain file")
        chunks: list[bytes] = []
        while chunk := os.read(descriptor, 1 << 16):
            chunks.append(chunk)
        return b"".join(chunks), info
    finally:
        os.close(descriptor)


def _replace_conf(pgdata: Path, data: bytes, info: os.stat_result) -> None:
    """The whole file in a temporary file next to it, `fsync`ed, then renamed over it."""
    temporary = pgdata / f"postgresql.conf.brievie-{secrets.token_hex(6)}"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        try:
            os.fchown(descriptor, info.st_uid, info.st_gid)
            os.fchmod(descriptor, stat.S_IMODE(info.st_mode))
            view = memoryview(data)
            while view:
                view = view[os.write(descriptor, view) :]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.rename(temporary, pgdata / "postgresql.conf")
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
    _fsync_path(pgdata, directory=True)


def _lines(data: bytes) -> list[bytes]:
    return data.splitlines(keepends=True)


def write_claim(pgdata: Path) -> None:
    """Append the claim line to `postgresql.conf`: all or nothing, a second call changes
    nothing. Raises OSError (the caller says `failed:claim`)."""
    data, info = _read_conf(pgdata)
    if any(line.rstrip(b"\r\n") == _CLAIM for line in _lines(data)):
        return
    separator = b"" if not data or data.endswith(b"\n") else b"\n"
    _replace_conf(pgdata, data + separator + _CLAIM + b"\n", info)


def is_claimed(pgdata: Path) -> bool:
    """Whether `pgdata/postgresql.conf` holds the claim line (exactly, as `write_claim` writes
    it). A file that cannot be read is not claimed (fail closed)."""
    try:
        data, _info = _read_conf(pgdata)
    except OSError:
        return False
    return any(line.rstrip(b"\r\n") == _CLAIM for line in _lines(data))


def release_claim(pgdata: Path) -> bool:
    """Remove exactly the claim line. Returns whether there was one."""
    data, info = _read_conf(pgdata)
    lines = _lines(data)
    kept = [line for line in lines if line.rstrip(b"\r\n") != _CLAIM]
    if len(kept) == len(lines):
        return False
    _replace_conf(pgdata, b"".join(kept), info)
    return True


# --- the command line (S 5.3) -----------------------------------------------------------


def postgres_argv() -> list[str]:
    """The one command line of the start-step server and of the s6 run script."""
    settings = (
        "listen_addresses=",
        f"config_file={CONFIG_DIR}/postgresql.conf",
        f"hba_file={CONFIG_DIR}/pg_hba.conf",
        f"ident_file={CONFIG_DIR}/pg_ident.conf",
        f"unix_socket_directories={SOCKET_DIR}",
        "unix_socket_permissions=0770",
        "fsync=on",
        "full_page_writes=on",
        "synchronous_commit=on",
        "allow_alter_system=off",
        # English server messages whatever a volume's `postgresql.auto.conf` says: the
        # check's locale match reads them (`prepare.locale_missing`).
        "lc_messages=C",
    )
    argv = [str(PG_BIN / "postgres"), "-D", str(PGDATA)]
    for setting in settings:
        argv += ["-c", setting]
    return argv


# --- the start-step server (S 6.1) ------------------------------------------------------


class Process(Protocol):
    returncode: int | None

    def poll(self) -> int | None: ...
    def send_signal(self, sig: int) -> None: ...
    def kill(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int: ...


Spawn = Callable[..., Process]

_ENVIRONMENT = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8"}
WAIT_SECONDS = 570.0
STOP_SECONDS = 120.0


# The readiness probe runs as root (entry, a one-off). Without a role name libpq asks for
# the role "root", which pg_ident.conf does not map: the server would log "Peer
# authentication failed for user "root"" on every start. Root is mapped to `postgres`
# (S 5.5), so the probe names that role and its database; nothing is widened.
PROBE_ARGV = ("-q", "-h", str(SOCKET_DIR), "-U", "postgres", "-d", "postgres")


def _pg_isready() -> bool:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(PG_BIN / "pg_isready"), *PROBE_ARGV],
        check=False,
        timeout=10,
    )
    return result.returncode == 0


class StartStepServer:
    """A PostgreSQL server for the phases of `entry` and for one-offs.

    `__enter__` takes the lock, judges `postmaster.pid`, starts `postgres` as uid 999 with the
    lock descriptor passed and waits until it accepts connections; `stop()` is a fast shutdown
    (`SIGINT`) and a wait, idempotent, and `__exit__` calls it on every way out.
    """

    def __init__(
        self,
        *,
        lock_descriptor: int | None = None,
        lock_path: Path = LOCK,
        pgdata: Path = PGDATA,
        spawn: Spawn = subprocess.Popen,
        is_ready: Callable[[], bool] = _pg_isready,
        wait_seconds: float = WAIT_SECONDS,
        stop_seconds: float = STOP_SECONDS,
        poll_seconds: float = 0.2,
    ) -> None:
        self._lock_descriptor = lock_descriptor
        self._lock_path = lock_path
        self._pgdata = pgdata
        self._spawn = spawn
        self._is_ready = is_ready
        self._wait = wait_seconds
        self._stop_after = stop_seconds
        self._poll = poll_seconds
        self._process: Process | None = None

    def __enter__(self) -> "StartStepServer":
        # A lock the caller already holds (`entry` takes it before `initdb`) is taken over,
        # and closed here like one taken now.
        descriptor, self._lock_descriptor = self._lock_descriptor, None
        if descriptor is None:
            descriptor = take_lock(self._lock_path)
        try:
            clear_stale_pid_file(self._pgdata)
            try:
                self._process = self._spawn(
                    postgres_argv(),
                    pass_fds=(descriptor,),
                    user=POSTGRES_UID,
                    group=POSTGRES_GID,
                    extra_groups=[],
                    env=dict(_ENVIRONMENT),
                    cwd="/",
                )
            except OSError:
                raise DatabaseStartError("database") from None
        finally:
            # The postmaster and its backends hold the lock now; this copy must not outlive
            # the server, or the lock would stay taken after it is gone.
            os.close(descriptor)
        try:
            self._wait_until_ready()
        except BaseException:
            with contextlib.suppress(DatabaseServerError):
                self.stop()
            raise
        return self

    def _wait_until_ready(self) -> None:
        process = self._process
        if process is None:
            raise DatabaseStartError("database")
        deadline = time.monotonic() + self._wait
        while True:
            if process.poll() is not None:
                raise DatabaseStartError("database")
            if self._is_ready():
                return
            if time.monotonic() >= deadline:
                raise DatabaseStartError("database")
            time.sleep(self._poll)

    def stop(self) -> None:
        """A fast shutdown and a wait. A server that does not stop in time is killed and is
        a `failed:database`; so is one that stops with an error. A second call does nothing."""
        process, self._process = self._process, None
        if process is None:
            return
        if process.poll() is None:
            process.send_signal(signal.SIGINT)
        try:
            code = process.wait(timeout=self._stop_after)
        except subprocess.TimeoutExpired:
            process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=self._stop_after)
            raise DatabaseStartError("database") from None
        if code != 0:
            raise DatabaseStartError("database")

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc is None:
            self.stop()
            return
        # Stopping must not hide the reason the caller is leaving.
        with contextlib.suppress(DatabaseServerError):
            self.stop()
