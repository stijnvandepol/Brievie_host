"""The first process of the brievie image (spec S 3.7), started by `deploy/brievie/entry`.

It runs as root with the container's six capabilities, before any other process exists:

1. the compose file's revision (no key is made for a wrong file);
2. the key step, in a forked child that first forbids itself every socket
   (`nosocket.deny_sockets`, T5): `init_secrets` makes what is missing, the vault goes to
   root and each process's own keys are placed in memory (`placement`). This process
   never reads a key itself;
   then (`after_keys`) the check (T7), the emergency back-up for an update or an adoption
   (T7), the owners of the volumes (`ownership`) and the old key copies (T9), in that
   order: nothing is re-owned or wiped before the gate and the back-up;
3. each process's environment, from its closed list (`deploy/brievie/env/<process>`), to a
   file only root reads (`/run/brievie/env/<process>`); the container's environment does
   not reach the supervisor;
4. it gives up three capabilities and becomes the supervisor (s6-overlay's `/init`).

With arguments (`docker compose run --rm brievie <command>`): the same revision check and key
step, then one command of a closed list as root and the owners of the volumes; never the
supervisor (`apps.installer.oneoff`; `import-keys` is the key step itself).

A refusal writes `refused:<code>` to `/run/brievie/state` and still starts the supervisor,
whose services then stay idle (`become`), so `restart: unless-stopped` does not run the
step again every few seconds (S 6.3). An ownership pass that stopped writes
`failed:ownership`: no service starts, and the next start walks the tree again.

Importable without Django (`ctypes` for `prctl` and `capset`): `.github/scripts/two-check.sh`
imports it inside the container, and `deploy/brievie/run-as` runs `become` for every
service. Only the key step's child, `say` and the ownership step import Django, lazily.
Nothing here prints a value of a key or a setting: codes, counts and Dutch sentences only.
"""

import contextlib
import ctypes
import errno
import os
import stat
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from apps.common import ids, nosocket
from apps.common.mountpoint import is_mount_point
from apps.common.nosocket import deny_sockets
from apps.installer import oneoff, placement

if TYPE_CHECKING:  # init_secrets imports Django; only the key step's child loads it
    from apps.installer.init_secrets import Layout

CAP_KILL = 5
CAP_SETGID = 6
CAP_SETUID = 7
CAP_SETPCAP = 8
# What the supervisor keeps: start each service under its uid, gid and groups, and signal it.
SUPERVISOR_CAPABILITIES = frozenset({CAP_KILL, CAP_SETGID, CAP_SETUID})
SUPERVISOR = "/init"

_PR_CAPBSET_DROP = 24
_PR_SET_NO_NEW_PRIVS = 38
_PR_CAP_AMBIENT = 47
_PR_CAP_AMBIENT_CLEAR_ALL = 4
_LINUX_CAPABILITY_VERSION_3 = 0x20080522


class _CapHeader(ctypes.Structure):
    _fields_ = (("version", ctypes.c_uint32), ("pid", ctypes.c_int))


class _CapData(ctypes.Structure):
    _fields_ = (
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    )


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


def _prctl(libc: ctypes.CDLL, option: int, arg: int, what: str) -> None:
    zero = ctypes.c_ulong(0)
    if int(libc.prctl(ctypes.c_int(option), ctypes.c_ulong(arg), zero, zero, zero)) != 0:
        error = ctypes.get_errno()
        raise OSError(error, f"{what}: {os.strerror(error)}")


def _status() -> dict[str, str]:
    fields: dict[str, str] = {}
    with open("/proc/self/status") as handle:
        for line in handle:
            name, _, value = line.partition(":")
            fields[name] = value.strip()
    return fields


def _last_capability() -> int:
    with open("/proc/sys/kernel/cap_last_cap") as handle:
        return int(handle.read())


def mask(capabilities: frozenset[int]) -> int:
    return sum(1 << cap for cap in capabilities)


def drop_capabilities(keep: frozenset[int]) -> None:
    """Gives up every capability outside `keep`, for this process and everything it execs.

    1. `no_new_privs`, set here and not only by the compose file: no exec by this process or
       a child (a root run script included) gains a capability again, and setuid bits are
       ignored. This is what holds the result, because:
    2. the bounding set can only shrink while holding `CAP_SETPCAP` (prctl(2)), which the
       compose file does not give. Without it the bounding set stays the container's; with
       it (a user who added it) every capability outside `keep` is dropped from it too.
    3. the ambient set is cleared; effective and permitted become `keep` (as far as held),
       inheritable becomes empty.

    Raises `OSError` when the kernel refuses a step or the result read back from
    `/proc/self/status` is not what was asked.
    """
    libc = _libc()
    _prctl(libc, _PR_SET_NO_NEW_PRIVS, 1, "no_new_privs")
    held = int(_status()["CapPrm"], 16)
    if int(_status()["CapEff"], 16) >> CAP_SETPCAP & 1:
        for cap in range(_last_capability() + 1):
            if cap not in keep and cap != CAP_SETPCAP:
                _prctl(libc, _PR_CAPBSET_DROP, cap, f"bounding set, capability {cap}")
        if CAP_SETPCAP not in keep:
            _prctl(libc, _PR_CAPBSET_DROP, CAP_SETPCAP, "bounding set, CAP_SETPCAP")
    _prctl(libc, _PR_CAP_AMBIENT, _PR_CAP_AMBIENT_CLEAR_ALL, "ambient set")

    wanted = mask(keep) & held
    header = _CapHeader(_LINUX_CAPABILITY_VERSION_3, 0)
    data = (_CapData * 2)()
    for index in (0, 1):
        part = (wanted >> (32 * index)) & 0xFFFFFFFF
        data[index].effective = part
        data[index].permitted = part
        data[index].inheritable = 0
    if int(libc.capset(ctypes.byref(header), data)) != 0:
        error = ctypes.get_errno()
        raise OSError(error, f"capset: {os.strerror(error)}")

    status = _status()
    for field in ("CapEff", "CapPrm"):
        if int(status[field], 16) != wanted:
            raise OSError(f"{field} is {status[field]} after dropping")
    if int(status["CapInh"], 16) or int(status["CapAmb"], 16) or status["NoNewPrivs"] != "1":
        raise OSError("inheritable, ambient or no_new_privs not as asked")


# --- where things are --------------------------------------------------------------------

RUN_ROOT = Path("/run/brievie")
STATE = RUN_ROOT / "state"
ENV_ROOT = RUN_ROOT / "env"
ENV_LISTS = Path("/app/deploy/brievie/env")
APPLYUIDGID = "/command/s6-applyuidgid"
# What an idle service runs (a refusal): nothing listens, nothing reads a key.
IDLE = ("/bin/sleep", "infinity")
STATE_OK = "ok"
STRICT_FLAG = "BRIEVIE_STRICT_SECRET_FILES"
# Set by the image (deploy/Dockerfile, Dockerfile.brievie), given to every process but the
# parser, whose list says exactly what it gets.
IMAGE_NAMES = (
    "PATH",
    "LANG",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONUNBUFFERED",
    "BRIEVIE_IN_CONTAINER",
    "BRIEVIE_LAYOUT",
)
NO_FIXED = frozenset({"parser"})
MAX_ENV_BYTES = 256 * 1024

# What the nine-service file wrote into each service as a literal (spec S 3.5, plan T6): the
# start writes it, whatever the container says. The flag of a compose install reaches the
# api alone (it is the one that offers the recovery sheet).
_APP_URL = "postgres://brievie_app@postgres:5432/brievie"
_BACKUP_URL = "postgres://brievie_backup@postgres:5432/brievie"
API_SOCKET = "/run/brievie/api/api.sock"
CA_COPY = "/run/brievie/ca"
FIXED_VALUES: dict[str, dict[str, str]] = {
    "api": {
        "DATABASE_URL": _APP_URL,
        "BRIEVIE_PROXY_COUNT": "1",
        "BRIEVIE_BEHIND_CADDY": "true",
        "BRIEVIE_COMPOSE_INSTALL": "true",
        # Caddy's data is not the api's: publish copies the CA's public root here.
        "BRIEVIE_CA_CERT_PATH": f"{CA_COPY}/root.crt",
    },
    "worker": {"DATABASE_URL": _APP_URL},
    "intake": {"DATABASE_URL": _APP_URL},
    "keeper": {"DATABASE_URL": _APP_URL, "DATABASE_BACKUP_URL": _BACKUP_URL},
    "init": {
        "BRIEVIE_DB_ROLE": "owner",
        "BRIEVIE_INIT_WRITABLE": "true",
        "DATABASE_OWNER_URL": "postgres://brievie_owner@postgres:5432/brievie",
        "DATABASE_BACKUP_URL": _BACKUP_URL,
        "DATABASE_SUPERUSER_URL": "postgres://postgres@postgres:5432/postgres",
    },
    # Caddy is not root here: 8080 and 8443 inside, the api's socket as its upstream, and no
    # admin endpoint (every process of the container could reach localhost:2019).
    "caddy": {
        "XDG_DATA_HOME": "/caddy-data",
        "XDG_CONFIG_HOME": "/run/brievie/caddy-config",
        "BRIEVIE_CADDY_HTTP": "8080",
        "BRIEVIE_CADDY_HTTPS": "8443",
        "BRIEVIE_API_UPSTREAM": f"unix/{API_SOCKET}",
        "BRIEVIE_CADDY_ADMIN": "off",
    },
    # deploy/caddy-publish-root.sh with this form's places and owners (the keeper reads the
    # authority copy through its group).
    "publish": {
        "BRIEVIE_PUBLISH_PKI": "/caddy-data/caddy/pki/authorities/local",
        "BRIEVIE_PUBLISH_CA": CA_COPY,
        "BRIEVIE_PUBLISH_AUTHORITY": "/data/authority",
        "BRIEVIE_PUBLISH_OWNER": f"{ids.CADDY}:{ids.AUTHORITY_GID}",
        "BRIEVIE_PUBLISH_FILE_MODE": "0640",
        "BRIEVIE_PUBLISH_DIRECTORY_MODE": "2750",
        "BRIEVIE_PUBLISH_RUN_CADDY": "false",
    },
}
# The defaults of the nine-service file (`${X:-default}`) where Django's own default differs
# or the process is no Django: used when the container leaves the name out or empty.
DEFAULTS: dict[str, dict[str, str]] = {
    "api": {"BRIEVIE_HSTS_SECONDS": "0"},
    "caddy": {
        "BRIEVIE_HSTS_SECONDS": "0",
        "BRIEVIE_MAX_BODY_BYTES": "2621440",
        "BRIEVIE_MAX_UPLOAD_BYTES": "33554432",
        "BRIEVIE_TRUSTED_PROXIES": "127.0.0.1/32",
    },
    "init": {"BRIEVIE_HTTP_PORT": "80", "BRIEVIE_HTTPS_PORT": "443"},
}
PUBLIC_NAME_UNSET = "public-hostname-not-set.invalid"
SCAN_GID = "BRIEVIE_SCAN_GID"
SCAN_GID_DEFAULT = "100"
SCAN_ROOT = "/scan"
# Names the start derives from the container's environment for one process.
DERIVED_NAMES: dict[str, frozenset[str]] = {
    "caddy": frozenset({"BRIEVIE_PUBLIC_HOST_MATCH"}),
    "intake": frozenset({SCAN_GID}),
}
_NAME_CHARACTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


# --- the environment per process (S 3.5) ------------------------------------------------


class EnvironmentListError(Exception):
    """An environment list or file that may not be used; the text holds no value."""


def load_list(process: str, directory: Path = ENV_LISTS) -> tuple[str, ...]:
    """The closed list of variable names `process` gets from the container's environment:
    one name per line; empty lines and lines starting with `#` are skipped."""
    names: list[str] = []
    for raw in (directory / process).read_text(encoding="ascii").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not set(line) <= _NAME_CHARACTERS or line[0].isdigit() or line in names:
            raise EnvironmentListError(f"{process}: not a variable name, or twice")
        names.append(line)
    return tuple(names)


def derived_environment(process: str, environ: Mapping[str, str]) -> dict[str, str]:
    """What the nine-service file derived from another setting: the public name Caddy
    matches (a name that resolves nowhere while unset), and intake's scan group."""
    if process == "caddy":
        public = environ.get("BRIEVIE_PUBLIC_HOSTNAME", "").strip()
        return {"BRIEVIE_PUBLIC_HOST_MATCH": public or PUBLIC_NAME_UNSET}
    if process == "intake":
        return {SCAN_GID: environ.get(SCAN_GID, "").strip() or SCAN_GID_DEFAULT}
    return {}


def fixed_environment(process: str, environ: Mapping[str, str]) -> dict[str, str]:
    """What the start writes for `process` whatever the container says: the image's own
    settings, strict secret files, the paths of its key files, the literal values of the
    nine-service file and what it derived."""
    if process in NO_FIXED:
        return {}
    fixed = {name: environ[name] for name in IMAGE_NAMES if name in environ}
    fixed[STRICT_FLAG] = "true"
    fixed.update(placement.file_variables(process))
    fixed.update(FIXED_VALUES.get(process, {}))
    fixed.update(derived_environment(process, environ))
    return fixed


def environment_for(
    process: str, environ: Mapping[str, str], *, lists: Path = ENV_LISTS
) -> dict[str, str]:
    """An empty environment plus `process`'s list (a default where the container leaves a
    name out or empty), then its fixed values (they win)."""
    listed = {name: environ[name] for name in load_list(process, lists) if name in environ}
    for name, default in DEFAULTS.get(process, {}).items():
        if not listed.get(name, "").strip():
            listed[name] = default
    return {**listed, **fixed_environment(process, environ)}


def allowed_names(process: str, *, lists: Path = ENV_LISTS) -> frozenset[str]:
    """Every name the environment of `process` may hold (its list and its fixed names)."""
    fixed = set() if process in NO_FIXED else {*IMAGE_NAMES, STRICT_FLAG}
    if process not in NO_FIXED:
        fixed |= set(placement.file_variables(process))
        fixed |= set(FIXED_VALUES.get(process, {}))
        fixed |= DERIVED_NAMES.get(process, frozenset())
    return frozenset({*load_list(process, lists), *DEFAULTS.get(process, {}), *fixed})


def encode_environment(environment: Mapping[str, str]) -> bytes:
    """`NAME=value` entries separated by NUL, as /proc/<pid>/environ (a value may hold any
    character but NUL, which an environment cannot hold either)."""
    return b"\0".join(f"{name}={value}".encode() for name, value in environment.items())


def decode_environment(data: bytes, allowed: frozenset[str]) -> dict[str, str]:
    """The inverse of `encode_environment`; refuses a name that is not in `allowed`."""
    environment: dict[str, str] = {}
    for entry in data.split(b"\0") if data else []:
        name, separator, value = entry.decode().partition("=")
        if not separator or name not in allowed or name in environment:
            raise EnvironmentListError("an environment file holds a name outside its list")
        environment[name] = value
    return environment


def _open_private_directory(path: Path, mode: int) -> int:
    """`path` (made with `mode` when missing; parents `0755`), opened without following a
    link, owned by this process and set to `mode`."""
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        os.mkdir(path, mode)
    handle = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(handle).st_uid != os.geteuid():
            raise EnvironmentListError(f"{path} is not this process's")
        os.fchmod(handle, mode)
    except BaseException:
        os.close(handle)
        raise
    return handle


def _replace_file(directory: int, name: str, data: bytes, mode: int) -> None:
    """Writes `name` in `directory` through a temporary file and a rename; no link followed."""
    temporary = f".{name}.tmp"
    with contextlib.suppress(FileNotFoundError):
        os.unlink(temporary, dir_fd=directory)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    handle = os.open(temporary, flags, mode, dir_fd=directory)
    try:
        os.fchmod(handle, mode)
        view = memoryview(data)
        while view:
            view = view[os.write(handle, view) :]
    finally:
        os.close(handle)
    os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)


def write_environments(
    environ: Mapping[str, str], *, root: Path = ENV_ROOT, lists: Path = ENV_LISTS
) -> int:
    """One file per process (`0400`) in a directory only root may open (`0700`): what its
    run script gives it (`become`). Returns the number of files written."""
    directory = _open_private_directory(root, 0o700)
    try:
        for process in placement.PROCESS_FILES:
            data = encode_environment(environment_for(process, environ, lists=lists))
            _replace_file(directory, process, data, 0o400)
    finally:
        os.close(directory)
    return len(placement.PROCESS_FILES)


def read_environment(
    process: str, *, root: Path = ENV_ROOT, lists: Path = ENV_LISTS
) -> dict[str, str]:
    """The environment `write_environments` wrote for `process`. Refuses a link, a file
    that is not this process's own (root's) or that others may read, and a name outside the
    process's list."""
    try:
        handle = os.open(root / process, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise EnvironmentListError(f"the environment file of {process} cannot be opened") from None
    try:
        info = os.fstat(handle)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_size > MAX_ENV_BYTES
        ):
            raise EnvironmentListError(f"the environment file of {process} may not be used")
        data = os.read(handle, MAX_ENV_BYTES + 1)
    finally:
        os.close(handle)
    return decode_environment(data, allowed_names(process, lists=lists))


# --- the state of this start -------------------------------------------------------------


PARSER_SOCKETS = "parser"
# The directories of /run/brievie a service needs and may not make itself (the supervisor
# and the run scripts keep no CAP_CHOWN): name, owner, group, mode (spec S 4, S 5.1).
RUN_DIRECTORIES: tuple[tuple[str, int, int, int], ...] = (
    # The set-group-id bit gives the parser's socket and state file the group `parse`, which
    # the api, the worker and intake have; nobody else may enter.
    (PARSER_SOCKETS, ids.PARSER, ids.PARSE_GID, 0o2750),
    # The api's socket. gunicorn gives the socket its own uid and gid after the bind, so
    # this directory is the gate: the api and Caddy's group `web` pass, nobody else.
    ("api", ids.API, ids.WEB_GID, 0o750),
    # The CA's public root, copied by publish (uid caddy), read by the api.
    ("ca", ids.CADDY, ids.CADDY, 0o755),
    # Caddy's own configuration directory (its autosave).
    ("caddy-config", ids.CADDY, ids.CADDY, 0o700),
)


def make_socket_directories(
    root: Path = RUN_ROOT, *, chown: Callable[[int, int, int], None] = os.fchown
) -> None:
    """The directories of `RUN_DIRECTORIES` under `root`, each with its owner, group and
    mode. Made here, as the supervisor and the run scripts keep no `CAP_CHOWN`. A link or
    anything but a directory there is refused."""
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    for name, uid, gid, mode in RUN_DIRECTORIES:
        directory = root / name
        with contextlib.suppress(FileExistsError):
            directory.mkdir(mode=0o700)
        # O_NOFOLLOW: a link there fails (ELOOP), and so does anything but a directory.
        handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            # The mode first, while root's group owns it: without CAP_FSETID the kernel
            # drops the set-group-id bit when root sets it on a group it is not in. A chown
            # keeps it on a directory.
            os.fchmod(handle, mode)
            chown(handle, uid, gid)
            if stat.S_IMODE(os.fstat(handle).st_mode) != mode:
                raise OSError(f"{directory} did not keep mode {mode:o}")
        finally:
            os.close(handle)


BACKUP_CONFIG = Path("/data/backup-config")


def write_settings_copy(
    environ: Mapping[str, str],
    *,
    directory: Path = BACKUP_CONFIG,
    chown: Callable[[int, int, int], None] = os.fchown,
) -> None:
    """The settings copy a restore on a new machine needs (`apps.backup.envcopy`), written
    for the keeper (`0600`, its owner) into its back-up config, after the gate and the
    ownership pass: `init`'s uid may not write there. Atomic, never through a link; refuses
    a text with a secret (`OSError`, no value in it)."""
    from apps.backup.envcopy import ENV_COPY_NAME, _leaks  # imported here: entry stays light
    from apps.installer.settings_copy import settings_copy_text

    text = settings_copy_text({**DEFAULTS["init"], **{k: v for k, v in environ.items() if v}})
    if any(_leaks(line) for line in text.splitlines()):
        raise OSError("the settings copy would hold a secret")
    handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        temporary = f".{ENV_COPY_NAME}.tmp"
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=handle)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        file = os.open(temporary, flags, 0o600, dir_fd=handle)
        try:
            os.fchmod(file, 0o600)
            chown(file, ids.KEEPER, ids.KEEPER)
            view = memoryview(text.encode())
            while view:
                view = view[os.write(file, view) :]
            os.fsync(file)
        finally:
            os.close(file)
        os.replace(temporary, ENV_COPY_NAME, src_dir_fd=handle, dst_dir_fd=handle)
        os.fsync(handle)
    finally:
        os.close(handle)


def write_state(text: str, path: Path = STATE) -> None:
    """`ok`, `refused:<code>` or `failed:<step>`: what the health check and the services
    read. Readable by every process (`0644`); never a value."""
    directory = _open_private_directory(path.parent, 0o755)
    try:
        _replace_file(directory, path.name, f"{text}\n".encode(), 0o644)
    finally:
        os.close(directory)


def read_state(path: Path = STATE) -> str:
    try:
        with open(path, encoding="ascii") as handle:
            return handle.read(256).strip()
    except (OSError, UnicodeDecodeError):
        return ""


# --- starting a process under its own uid ------------------------------------------------


def command(process: str, argv: Sequence[str], extra_groups: Sequence[int] = ()) -> list[str]:
    """`argv` run by s6-applyuidgid as `process`: its uid, gid and supplementary groups (its
    own gid first, as s6-applyuidgid lists it anyway), then `extra_groups`."""
    if process == "entry" or process not in ids.PROCESSES or not argv:
        raise EnvironmentListError(f"no process {process!r} to start")
    row = ids.PROCESSES[process]
    groups = ",".join(str(gid) for gid in (row.gid, *row.groups, *extra_groups))
    return [APPLYUIDGID, "-u", str(row.uid), "-g", str(row.gid), "-G", groups, *argv]


# Brievie's own uids and gids, and root's: never the scan share's group (`web` would let
# intake open the api's socket, `parse` is its own already).
_OWN_IDS = frozenset(
    {0, ids.DATA_GID, ids.WEB_GID, ids.PARSE_GID, ids.AUTHORITY_GID}
    | {row.uid for row in ids.PROCESSES.values()}
    | {row.gid for row in ids.PROCESSES.values()}
)
_MAX_GID = 2**31 - 1


def scan_group(environment: Mapping[str, str]) -> int | None:
    """The scan share's group from intake's environment (`BRIEVIE_SCAN_GID`): a plain
    number of a group that is not root's or Brievie's own, else None."""
    value = environment.get(SCAN_GID, SCAN_GID_DEFAULT).strip()
    if not value or not value.isascii() or not value.isdigit():
        return None
    gid = int(value)
    if gid > _MAX_GID or gid in _OWN_IDS:
        return None
    return gid


def scan_group_sentence() -> str:
    """The Dutch sentence intake prints when the scan group is not one (once: it then idles)."""
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print this sentence

    init_secrets._bootstrap_translation()
    return gettext(
        "De scanmap werkt niet: BRIEVIE_SCAN_GID moet het nummer van een groep zijn. Gebruik "
        "alleen cijfers, niet 0 en geen nummer van Brievie zelf. Pas het aan en start opnieuw."
    )


def become(
    process: str,
    argv: Sequence[str],
    *,
    state: Path = STATE,
    root: Path = ENV_ROOT,
    lists: Path = ENV_LISTS,
    execve: Callable[[str, list[str], dict[str, str]], None] = os.execve,
    is_mount: Callable[[str], bool] = is_mount_point,
    sentence: Callable[[], str] = scan_group_sentence,
) -> None:
    """A run script's one step (`deploy/brievie/run-as`): replace the environment by the
    process's own (written by `entry`), then exec `argv` under its uid. When this start was
    refused, the service runs `IDLE` instead, with no environment at all. intake runs only
    when /scan is a mount, with the share's group added; a group that is not one is said
    once and intake idles."""
    environment: dict[str, str] = {}
    target: list[str] = list(IDLE)
    extra: tuple[int, ...] = ()
    if read_state(state) == STATE_OK:
        environment = read_environment(process, root=root, lists=lists)
        target = list(argv)
        if process == "intake":
            gid = scan_group(environment) if is_mount(SCAN_ROOT) else None
            if gid is None:
                if is_mount(SCAN_ROOT):
                    print(sentence(), file=sys.stderr)
                environment, target = {}, list(IDLE)
            else:
                extra = (gid,)
    full = command(process, target, extra)
    execve(full[0], full, environment)


def run_as(
    process: str,
    argv: Sequence[str],
    environ: Mapping[str, str],
    *,
    lists: Path = ENV_LISTS,
) -> int:
    """Runs `argv` as `process` with only its environment and waits for it (the phases of a
    start run this way; T7). Returns its exit code."""
    full = command(process, argv)
    environment = environment_for(process, environ, lists=lists)
    # Flushed first: a buffered line would otherwise be written by the child as well.
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child == 0:  # pragma: no cover (the child execs or exits)
        try:
            os.execve(full[0], full, environment)  # noqa: S606 (a fixed path)
        finally:
            os._exit(127)
    _, status = os.waitpid(child, 0)
    return os.waitstatus_to_exitcode(status)


# --- the revision of the compose file ----------------------------------------------------

# The layout of this image (S 6.1): the gate's revisions for "two" are the accepted ones.
LAYOUT = "two"


def compose_revision(environ: Mapping[str, str]) -> int:
    """`BRIEVIE_COMPOSE_REVISION` as a number; missing or not a number is 0 (refused)."""
    value = environ.get("BRIEVIE_COMPOSE_REVISION", "").strip()
    return int(value) if value.isascii() and value.isdigit() else 0


def accepted_revisions() -> frozenset[int]:
    from apps.updates import gate  # imported here: entry stays light to import

    return gate.accepted_for(LAYOUT)


def revision_refusal(compose_revision: int, accepted: frozenset[int]) -> str:
    """`""`, `"compose_too_old"` or `"compose_too_new"` (the gate's rule); no database."""
    from apps.updates import gate

    return gate.revision_refusal(compose_revision, accepted)


# --- the key step ------------------------------------------------------------------------


KEY_STEP_OK = "ok"
KEY_STEP_FAILED = "failed"
# Every code the key step may report (init_secrets.REASONS and placement's two).
KEY_STEP_CODES = frozenset(
    {
        "data_without_keys",
        "installation_differs",
        "vault_unsafe",
        "directory_missing",
        "data_unreadable",
        "backup_password_invalid",
        "pgdata_not_mounted",
        # import-keys (apps.installer.oneoff)
        "import_unreadable",
        "import_invalid",
        "import_differs",
        "import_incomplete",
    }
)


def _make_and_place(
    environ: Mapping[str, str],
    layout: "Layout | None",
    keys_root: Path,
    chown: placement.Chown,
    import_path: str = "",
) -> str:
    """In the child: make what is missing (with `import_path`: from that file first, as
    `init_secrets --import`), give the vault to root, place every process's keys. Prints
    Dutch sentences and counts; returns `ok` or a refusal code."""
    from apps.installer import init_secrets  # Django: only in the child

    init_secrets._bootstrap_translation()
    layout = layout or init_secrets.CONTAINER_LAYOUT_TWO
    try:
        import_values = None
        if import_path:
            try:
                text = init_secrets._read_import_file(import_path)
            except (OSError, UnicodeDecodeError):
                raise init_secrets.InitSecretsError("import_unreadable") from None
            import_values = init_secrets.parse_import(text)
        report = init_secrets.run(layout, environ, import_values=import_values)
        placement.secure_vault(layout.vault, chown=chown)
        placed = placement.place(layout.vault, keys_root, chown=chown)
    except init_secrets.InitSecretsError as error:
        print(error.sentence(), file=sys.stderr)
        return error.code
    except placement.PlacementError as error:
        print(str(init_secrets.REASONS[error.code]), file=sys.stderr)
        return error.code
    print(init_secrets.ready_sentence(len(report.created), placed))
    return KEY_STEP_OK


def key_step(
    environ: Mapping[str, str],
    *,
    layout: "Layout | None" = None,
    keys_root: Path = placement.KEYS_ROOT,
    chown: placement.Chown = os.fchown,
    deny: Callable[[nosocket.Mode], None] = deny_sockets,
    import_path: str = "",
) -> str:
    """Runs the key step in a forked child and returns `ok`, a refusal code or `failed`.
    With `import_path` (`import-keys`) the vault's keys come from that file first.

    The child forbids itself every socket first (`nosocket.deny_sockets("all")`; a kernel
    without seccomp filters is said and passed); it reports one closed code over a pipe and
    nothing else. The parent never opens the vault, so no key is ever in the memory of the
    process that becomes the supervisor.
    """
    read_end, write_end = os.pipe()
    # Flushed first: a buffered line would otherwise be written by the child as well.
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child == 0:  # pragma: no cover (measured through its code and its files)
        os.close(read_end)
        code = KEY_STEP_FAILED
        try:
            try:
                deny("all")
            except nosocket.NoSocketError:
                # Only Brievie's own files are read here; without the filter the step still
                # runs rather than stop the install on such a kernel (the parser refuses).
                print("brievie entry: no socket filter on this kernel", file=sys.stderr)
            code = _make_and_place(environ, layout, keys_root, chown, import_path)
        except Exception as error:  # noqa: BLE001 (reported as a code; the type only)
            print(f"brievie entry: the key step failed ({type(error).__name__})", file=sys.stderr)
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            os.write(write_end, code.encode("ascii"))
            os._exit(0)
    os.close(write_end)
    try:
        reply = os.read(read_end, 64).decode("ascii", "replace")
    finally:
        os.close(read_end)
    _, status = os.waitpid(child, 0)
    if os.waitstatus_to_exitcode(status) != 0:
        return KEY_STEP_FAILED
    if reply == KEY_STEP_OK or reply in KEY_STEP_CODES:
        return reply
    return KEY_STEP_FAILED


# --- the start ---------------------------------------------------------------------------


def say(code: str, environ: Mapping[str, str]) -> None:
    """The Dutch sentence of a refusal of the compose file, for the container log."""
    from apps.installer import init_secrets  # Django, only to print this sentence
    from apps.updates import gate
    from apps.updates.release import REASONS

    init_secrets._bootstrap_translation()
    version = environ.get("BRIEVIE_VERSION", "").strip() or "?"
    shown = gate.reason_code(code, LAYOUT)
    sentence = str(REASONS[shown]) if shown in REASONS else code
    print(sentence.replace("{target}", version), file=sys.stderr)


def supervisor_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """What the supervisor sees: its own settings and PATH, nothing of the user's file.

    s6-overlay keeps a copy of its environment in /run/s6/container_environment; no
    setting of Brievie may end up there.
    """
    return {
        name: value for name, value in environ.items() if name == "PATH" or name.startswith("S6_")
    }


# --- after the keys: the check, the back-up, the owners, the old key copies (S 3.7) --------

# What the check reports (T7 runs it as uid `init`: PostgreSQL, the gate, the freeze).
CHECK_START = "start"
CHECK_UPDATE = "update"
CHECK_ADOPT = "adopt"


def check(environ: Mapping[str, str]) -> str:
    """Stub until T7: `start`, `update`, `adopt` or `refused:<code>`. Until then every start
    is a plain one (the image is not published before T7)."""
    return CHECK_START


def backup(environ: Mapping[str, str], outcome: str) -> bool:
    """Stub until T7: the emergency back-up as uid `keeper` before an update or an
    adoption; True when it was made and checked."""
    return True


def ownership_step(*, every_tree: bool = False) -> bool:
    """The ownership pass (`apps.installer.ownership`, S 7.3); False when it stopped or a
    root was refused. `every_tree`: also walk a root that already looks right (after a
    restore). Prints counts only, never a path."""
    from apps.backup.errors import BackupError  # Django's lazy text only, no settings
    from apps.installer import ownership

    try:
        report = ownership.apply(every_tree=True) if every_tree else ownership.apply()
    except BackupError as error:
        print(f"brievie entry: ownership refused ({error.code})", file=sys.stderr)
        return False
    except OSError as error:
        name = errno.errorcode.get(error.errno or 0, type(error).__name__)
        print(f"brievie entry: ownership stopped ({name}); it runs again", file=sys.stderr)
        return False
    print(
        f"brievie entry: ownership: {report.changed} changed, {report.skipped_roots} volumes"
        f" already right, {report.left} left alone",
        flush=True,  # the supervisor is exec'd next: a buffered line would be lost
    )
    return True


def wipe_legacy_keys() -> None:
    """Stub until T9 (`legacy_keys.wipe`): the old role volumes' key copies (S 7.2)."""


def after_keys(environ: Mapping[str, str], steps: "Steps") -> str:
    """S 3.7 steps 4 to 6, in this order: the check (a refusal stops here, nothing was
    changed), the back-up for an update or an adoption, the owners, the old key copies.
    Returns the state of this start."""
    outcome = steps.check(environ)
    if outcome.startswith("refused:"):
        return outcome
    if outcome in (CHECK_UPDATE, CHECK_ADOPT) and not steps.backup(environ, outcome):
        return "failed:backup"
    if not steps.ownership():
        return "failed:ownership"
    steps.wipe_legacy_keys()
    return STATE_OK


def import_keys_step(environ: Mapping[str, str], path: str) -> str:
    """`import-keys <file>`: the key step, with the vault's keys from that file first."""
    return key_step(environ, import_path=path)


def run_command(argv: list[str], environment: dict[str, str]) -> int:
    """A one-off command as a child of this root process; its exit code. The parent waits,
    so the owners can be set afterwards (`one_off`)."""
    try:
        # argv comes from the closed list of apps.installer.oneoff.
        done = subprocess.run(argv, env=environment, cwd=oneoff.WORKDIR, check=False)  # noqa: S603
        return done.returncode
    except KeyboardInterrupt:
        return 130


def ownership_of_every_tree() -> bool:
    return ownership_step(every_tree=True)


@dataclass(frozen=True)
class Steps:
    """What `main` does, as functions (tests replace them)."""

    revision_refusal: Callable[[int, frozenset[int]], str] = revision_refusal
    key_step: Callable[[Mapping[str, str]], str] = key_step
    write_environments: Callable[[Mapping[str, str]], int] = write_environments
    socket_directories: Callable[[], None] = make_socket_directories
    settings_copy: Callable[[Mapping[str, str]], None] = write_settings_copy
    write_state: Callable[[str], None] = write_state
    say: Callable[[str, Mapping[str, str]], None] = say
    check: Callable[[Mapping[str, str]], str] = check
    backup: Callable[[Mapping[str, str], str], bool] = backup
    ownership: Callable[[], bool] = ownership_step
    wipe_legacy_keys: Callable[[], None] = wipe_legacy_keys
    drop_capabilities: Callable[[frozenset[int]], None] = drop_capabilities
    execve: Callable[[str, list[str], dict[str, str]], None] = os.execve
    execvpe: Callable[[str, list[str], dict[str, str]], None] = os.execvpe
    # One-off commands (apps.installer.oneoff, plan T8).
    import_keys: Callable[[Mapping[str, str], str], str] = import_keys_step
    run_command: Callable[[list[str], dict[str, str]], int] = run_command
    ownership_all: Callable[[], bool] = ownership_of_every_tree


def one_off(argv: Sequence[str], environ: Mapping[str, str], state: str, steps: Steps) -> int:
    """After the revision and the key step: the command as root (never the supervisor),
    then the owners of the volumes. Its exit code; 1 when the owners could not be set."""
    if state != STATE_OK:
        print(f"brievie entry: {state}", file=sys.stderr)
        return 1
    command = oneoff.resolve(argv)
    if command.import_file:
        return 0  # the key step was the import
    code = steps.run_command(command.argv, oneoff.environment(environ))
    if command.settle == oneoff.SETTLE_NONE:
        return code
    settle = steps.ownership_all if command.settle == oneoff.SETTLE_ALL else steps.ownership
    if not settle() and code == 0:
        return 1
    return code


def main(argv: Sequence[str], environ: Mapping[str, str], steps: Steps | None = None) -> int:
    """The start of the container (S 3.7). With arguments (a one-off command): the same
    checks and key step, then the command instead of the supervisor."""
    steps = steps or Steps()
    command: oneoff.OneOff | None = None
    if argv:
        try:
            command = oneoff.resolve(argv)
        except oneoff.OneOffError as error:
            print(str(error), file=sys.stderr)
            return 2
    refusal = steps.revision_refusal(compose_revision(environ), accepted_revisions())
    if refusal:
        steps.say(refusal, environ)
        state = f"refused:{refusal}"
    else:
        if command is not None and command.import_file:
            result = steps.import_keys(environ, command.import_file)
        else:
            result = steps.key_step(environ)
        if result == KEY_STEP_OK:
            state = STATE_OK
        elif result in KEY_STEP_CODES:
            state = f"refused:{result}"
        else:
            state = "failed:keys"

    if argv:
        return one_off(argv, environ, state, steps)

    if state == STATE_OK:
        state = after_keys(environ, steps)
    if state == STATE_OK:
        try:
            steps.settings_copy(environ)
        except OSError as error:
            print(
                f"brievie entry: settings copy not written ({type(error).__name__})",
                file=sys.stderr,
            )
            state = "failed:settings"
    if state == STATE_OK:
        try:
            steps.write_environments(environ)
            steps.socket_directories()
        except (OSError, EnvironmentListError) as error:
            print(
                f"brievie entry: environments not written ({type(error).__name__})", file=sys.stderr
            )
            state = "failed:environment"
    steps.write_state(state)
    if state != STATE_OK:
        print(f"brievie entry: {state}; no service starts", file=sys.stderr)
    try:
        steps.drop_capabilities(SUPERVISOR_CAPABILITIES)
    except OSError as error:
        # Technical, for the container log; no value of any setting is in it.
        print(f"brievie entry: capabilities could not be dropped: {error}", file=sys.stderr)
        return 1
    steps.execve(SUPERVISOR, [SUPERVISOR], supervisor_environment(environ))
    return 1  # pragma: no cover (execve does not return)
