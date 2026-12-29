"""The first process of the brievie image (spec S 3.7), started by `deploy/brievie/entry`.

It runs as root with the container's six capabilities, before any other process exists:

1. the compose file's revision (no key is made for a wrong file);
2. the key step, in a forked child that first forbids itself every socket
   (`nosocket.deny_sockets`, T5): `init_secrets` makes what is missing, the vault goes to
   root and each process's own keys are placed in memory (`placement`). This process
   never reads a key itself;
   then PostgreSQL's start step (one container S 6.1 to 6.4): the database volume is judged
   read-only (`database_server.judge_volume`), `/run/postgresql` is made, the volume's lock
   is taken and the start-step server started (`initdb` first on an empty volume); with it
   (`after_keys`) the check (`prepare_server --phase check` as `init`), the emergency
   back-up for an update or an adoption (`--phase backup` as the keeper; a failure is
   thawed by `--phase check --thaw` as `init`), the owners of the volumes (`ownership`),
   the claim line in the volume's `postgresql.conf` and the old role volumes' key copies
   (`legacy_keys`, only from a complete vault), in that order: nothing is re-owned, claimed
   or wiped before the gate and the back-up. The server is stopped on every way out, also on
   a SIGTERM or SIGINT during the start step (`handle_stop_signals`);
3. each process's environment, from its closed list (`deploy/brievie/env/<process>`), to a
   file only root reads (`/run/brievie/env/<process>`); the container's environment does
   not reach the supervisor;
4. it gives up three capabilities and becomes the supervisor (s6-overlay's `/init`).

With arguments (`docker compose run --rm brievie <command>`): the same revision check and key
step, then one command of a closed list as root and the owners of the volumes; never the
supervisor (`apps.installer.oneoff`; `import-keys` is the key step itself). A command that
needs the database holds the volume's lock, and runs its own start-step server when it needs
one (`restore_install`, `manage`), stopped on every way out as at a start (one container S 10).

The state (`apps.installer.state`): the check writes `outcome:<...>`, and the one-shot
`init-migrate` (s6) migrates on it and writes `ready`, after which the services start. A
refusal writes `refused:<code>`, a failed step `failed:<step>`; the supervisor still starts,
`init-migrate` then fails at once, so no service starts and the container stays up, idle,
and `restart: unless-stopped` does not run the gate again every few seconds (S 6.3). An
ownership pass that stopped writes `failed:ownership`, and the next start walks the tree
again.

Importable without Django (`ctypes` for `prctl` and `capset`): `.github/scripts/two-check.sh`
imports it inside the container, and `deploy/brievie/run-as` runs `become` for every
service. Only the key step's child, `say` and the ownership step import Django, lazily.
Nothing here prints a value of a key or a setting: codes, counts and Dutch sentences only.
"""

import contextlib
import ctypes
import errno
import ipaddress
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import TYPE_CHECKING, Protocol

from apps.access import gateways
from apps.common import ids, nosocket
from apps.common.mountpoint import is_mount_point
from apps.common.nosocket import deny_sockets
from apps.installer import (
    admin_flags,
    legacy_keys,
    oneoff,
    placement,
    setting_values,
    settings_copy,
)
from apps.installer import state as start_state
from apps.installer.state import OUTCOME, READY, StateFile

if TYPE_CHECKING:  # init_secrets imports Django; only the key step's child loads it
    from apps.installer.database_server import DatabaseServerError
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
_PR_GET_NO_NEW_PRIVS = 39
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


def _field(status: Mapping[str, str], name: str) -> str:
    """A line of `/proc/self/status`; `OSError` (never a KeyError) when the kernel has none."""
    if name not in status:
        raise OSError(f"{name} is not in /proc/self/status")
    return status[name]


def _no_new_privs_set(status: Mapping[str, str], libc: ctypes.CDLL) -> bool:
    """Whether `no_new_privs` holds. Linux before 4.10 (the 4.4 kernel of a Synology) has no
    `NoNewPrivs` line in /proc/self/status: the kernel is asked then (`PR_GET_NO_NEW_PRIVS`,
    Linux 3.5)."""
    if "NoNewPrivs" in status:
        return status["NoNewPrivs"] == "1"
    zero = ctypes.c_ulong(0)
    return int(libc.prctl(ctypes.c_int(_PR_GET_NO_NEW_PRIVS), zero, zero, zero, zero)) == 1


def _last_capability() -> int:
    with open("/proc/sys/kernel/cap_last_cap") as handle:
        return int(handle.read())


def mask(capabilities: frozenset[int]) -> int:
    return sum(1 << cap for cap in capabilities)


def set_no_new_privs() -> None:
    """`no_new_privs` for this process and all it starts, first thing in `main`: the check
    (as `init`) and the back-up (as the keeper) run before `drop_capabilities`, and a file
    without the compose line `no-new-privileges` must not leave them without it (review of
    PR #74, runtime L4). It takes nothing from root's own capabilities."""
    _prctl(_libc(), _PR_SET_NO_NEW_PRIVS, 1, "no_new_privs")


def shrink_bounding_set(keep: frozenset[int], libc: ctypes.CDLL | None = None) -> None:
    """Drops every capability outside `keep` from the bounding set, `CAP_SETPCAP` last (it is
    what allows the others). Needs `CAP_SETPCAP` in the effective set; the effective and
    permitted sets are left as they are (`drop_capabilities` sets those)."""
    libc = libc or _libc()
    for cap in range(_last_capability() + 1):
        if cap not in keep and cap != CAP_SETPCAP:
            _prctl(libc, _PR_CAPBSET_DROP, cap, f"bounding set, capability {cap}")
    if CAP_SETPCAP not in keep:
        _prctl(libc, _PR_CAPBSET_DROP, CAP_SETPCAP, "bounding set, CAP_SETPCAP")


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
    held = int(_field(_status(), "CapPrm"), 16)
    if int(_field(_status(), "CapEff"), 16) >> CAP_SETPCAP & 1:
        shrink_bounding_set(keep, libc)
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
        if int(_field(status, field), 16) != wanted:
            raise OSError(f"{field} is {status[field]} after dropping")
    if int(_field(status, "CapInh"), 16) or int(_field(status, "CapAmb"), 16):
        raise OSError("inheritable or ambient set not as asked")
    if not _no_new_privs_set(status, libc):
        raise OSError("no_new_privs not as asked")


# --- where things are --------------------------------------------------------------------

RUN_ROOT = Path("/run/brievie")
STATE = RUN_ROOT / "state"
ENV_ROOT = RUN_ROOT / "env"
ENV_LISTS = Path("/app/deploy/brievie/env")
APPLYUIDGID = "/command/s6-applyuidgid"
# What an idle service runs (a refusal): nothing listens, nothing reads a key.
IDLE = ("/bin/sleep", "infinity")
# Who the postgres service idles as after a refusal: nobody's uid, no row of the table.
NOBODY = 65534
IDLE_AS_NOBODY = ("-u", str(NOBODY), "-g", str(NOBODY), "-G", str(NOBODY))
# The key step passed (inside `main` only; the state file says `outcome:<...>` or `ready`).
STATE_OK = "ok"
STRICT_FLAG = "BRIEVIE_STRICT_SECRET_FILES"
# Set by the image (deploy/Dockerfile, Dockerfile.brievie), given to every process but the
# parser, whose list says exactly what it gets. The layout and the container flag are written
# with the image's own values (`IMAGE_VALUES`), never the container's: a pasted
# `BRIEVIE_LAYOUT: services` would have the api, the worker and intake parse a stranger's
# file in a child of their own again (review of PR #74, runtime L5).
IMAGE_NAMES = (
    "PATH",
    "LANG",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONUNBUFFERED",
    "BRIEVIE_IN_CONTAINER",
    "BRIEVIE_LAYOUT",
)
IMAGE_VALUES = {"BRIEVIE_LAYOUT": "one", "BRIEVIE_IN_CONTAINER": "1"}
# `postgres` reads no Brievie setting and holds no key (S 5.7, S 5.2); the start adds its PGDATA.
NO_FIXED = frozenset({"parser", "postgres"})
MAX_ENV_BYTES = 256 * 1024

# What the nine-service file wrote into each service as a literal (spec S 3.5, plan T6): the
# start writes it, whatever the container says. The flag of a compose install reaches the
# api alone (it is the one that offers the recovery sheet).
# Form `one` (S 5.5): the database is reached over its unix socket, as the role the
# process's uid maps to (`pg_ident`); no URL holds a password and no `_FILE` variable names one.
_SOCKET = "//run/postgresql"
_APP_URL = f"postgres://brievie_app@{_SOCKET}/brievie"
_BACKUP_URL = f"postgres://brievie_backup@{_SOCKET}/brievie"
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
    "courier": {"DATABASE_URL": _APP_URL},
    "keeper": {
        "DATABASE_URL": _APP_URL,
        "DATABASE_BACKUP_URL": _BACKUP_URL,
        # restic's cache goes below HOME, and the temporary cache of `restic check` to
        # TMPDIR (`apps.backup.restic.restic_env`): both on the 2 GB /run, the keeper's own.
        "HOME": "/run/brievie/keeper-home",
        "TMPDIR": "/run/brievie/keeper-home",
    },
    "init": {
        "BRIEVIE_DB_ROLE": "owner",
        "BRIEVIE_INIT_WRITABLE": "true",
        "DATABASE_OWNER_URL": f"postgres://brievie_owner@{_SOCKET}/brievie",
        "DATABASE_BACKUP_URL": _BACKUP_URL,
        "DATABASE_SUPERUSER_URL": f"postgres://postgres@{_SOCKET}/postgres",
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
    # S 12.1: the file publishes 8443 only, so a file without the line still matches; no HTTP
    # port is published (Caddy's 8080 stays inside).
    "init": {"BRIEVIE_HTTPS_PORT": "8443"},
}
PUBLIC_NAME_UNSET = "public-hostname-not-set.invalid"
# Caddy's @vpn while BRIEVIE_VPN_HOSTNAME is unset or empty: a name that resolves nowhere, so
# Tailscale's CGNAT range is never home then (security review of PR #142).
VPN_NAME_UNSET = "vpn-hostname-not-set.invalid"
SCAN_GID = "BRIEVIE_SCAN_GID"
SCAN_GID_DEFAULT = "100"
SCAN_ROOT = "/scan"
# Names the start derives from the container's environment for one process.
DERIVED_NAMES: dict[str, frozenset[str]] = {
    "caddy": frozenset(
        {
            "BRIEVIE_PUBLIC_HOST_MATCH",
            "BRIEVIE_VPN_HOST_MATCH",
            "BRIEVIE_LOCAL_ADDRESSES",
            "BRIEVIE_WEB_ROUTES",
            "BRIEVIE_DOCKER_GATEWAYS",
        }
    ),
    "api": frozenset({"BRIEVIE_DOCKER_GATEWAYS"}),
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


# Loopback, whatever the container's own addresses are.
LOOPBACK = ("127.0.0.0/8", "::1/128")


def own_ipv4(fib_trie: str) -> list[str]:
    """The IPv4 addresses of this network namespace, from /proc/net/fib_trie: every
    `|-- <address>` followed by a `/32 host LOCAL` line."""
    found: set[str] = set()
    last = ""
    for line in fib_trie.splitlines():
        text = line.strip()
        if text.startswith("|-- "):
            last = text[4:].strip()
        elif text.startswith("/32 host LOCAL") and last:
            with contextlib.suppress(ValueError):
                found.add(str(ipaddress.IPv4Address(last)))
    return sorted(found, key=ipaddress.IPv4Address)


def own_ipv6(if_inet6: str) -> list[str]:
    """The IPv6 addresses of this network namespace, from /proc/net/if_inet6 (32 hex digits
    first on each line)."""
    found: set[str] = set()
    for line in if_inet6.splitlines():
        fields = line.split()
        if fields and len(fields[0]) == 32:
            with contextlib.suppress(ValueError):
                found.add(str(ipaddress.IPv6Address(int(fields[0], 16))))
    return sorted(found, key=ipaddress.IPv6Address)


FIB_TRIE = Path("/proc/net/fib_trie")
IF_INET6 = Path("/proc/net/if_inet6")
# When the container's own addresses cannot be read: every source is public (re-review of
# PR #74, N6). A process inside could otherwise pass as a home device from the container's
# own address; this way home devices lose the private route instead, at every start until
# /proc/net can be read again, and the status page says so (`addresses_flag_step`, N9).
EVERY_ADDRESS = gateways.EVERY_ADDRESS


class AddressesUnknownError(Exception):
    """The container's own addresses could not be read; the message is an errno name."""


def own_addresses(fib_trie: Path = FIB_TRIE, if_inet6: Path = IF_INET6) -> list[str]:
    """Every address a process of this container can connect from (read at the start).
    Raises `AddressesUnknownError` when `fib_trie` cannot be read, or `if_inet6` exists but
    cannot be read; a missing `if_inet6` is a kernel without IPv6 (no address there)."""
    found: list[str] = []
    for path, read, optional in ((fib_trie, own_ipv4, False), (if_inet6, own_ipv6, True)):
        try:
            text = path.read_text(encoding="ascii", errors="replace")
        except FileNotFoundError:
            if optional:
                continue
            raise AddressesUnknownError("ENOENT") from None
        except OSError as error:
            raise AddressesUnknownError(
                errno.errorcode.get(error.errno or 0, type(error).__name__)
            ) from None
        found.extend(read(text))
    return found


ROUTE = Path("/proc/net/route")
IPV6_ROUTE = Path("/proc/net/ipv6_route")
TRUST_GATEWAY = "BRIEVIE_TRUST_DOCKER_GATEWAY"


def _read_table(path: Path, *, optional: bool) -> str:
    """A /proc/net table's text; empty for a missing one that may be missing. Raises
    `AddressesUnknownError` (an errno name) for one that cannot be read."""
    try:
        return path.read_text(encoding="ascii", errors="replace")
    except FileNotFoundError:
        if optional:
            return ""
        raise AddressesUnknownError("ENOENT") from None
    except OSError as error:
        raise AddressesUnknownError(
            errno.errorcode.get(error.errno or 0, type(error).__name__)
        ) from None


def own_gateways(route: Path = ROUTE, ipv6_route: Path = IPV6_ROUTE) -> list[str]:
    """The gateways of the container's networks as one-address ranges (`apps.access.gateways`),
    read from /proc/net/route and /proc/net/ipv6_route. Raises `AddressesUnknownError` when the
    IPv4 table cannot be read; a missing IPv6 table is a kernel without IPv6 (no address)."""
    found: list[gateways.Address] = []
    found.extend(gateways.ipv4_gateways(_read_table(route, optional=False)))
    found.extend(gateways.ipv6_gateways(_read_table(ipv6_route, optional=True)))
    return gateways.as_ranges(found)


def gateway_ranges(
    environ: Mapping[str, str], read: Callable[[], list[str]] | None = None
) -> list[str]:
    """The ranges that do not count as home because they are Docker's gateway: none while
    the owner trusts it (`BRIEVIE_TRUST_DOCKER_GATEWAY`), else the gateways of the container's
    networks. When they cannot be read, every address (fail closed, as `local_addresses`),
    with one line in the log and no address in it."""
    if gateways.is_trusted(environ.get(TRUST_GATEWAY, "")):
        return []
    try:
        return gateways.with_hidden_ranges((read or own_gateways)())
    except AddressesUnknownError as error:
        print(
            f"brievie entry: the container's gateways could not be read ({error}); every source"
            " is treated as public, at every start until /proc/net can be read again, or"
            f" until {TRUST_GATEWAY}=true",
            file=sys.stderr,
        )
        return list(EVERY_ADDRESS)


def local_addresses(read: Callable[[], list[str]] | None = None) -> str:
    """Caddy's `BRIEVIE_LOCAL_ADDRESSES`: loopback and the container's own addresses, as
    ranges. A request from one of them comes from a process inside, which Caddy treats as
    the public route, never as home (review of PR #74, runtime L2). When they cannot be
    read, every address, with one line in the log (fail closed, N6; N9 for the line)."""
    try:
        own = [ipaddress.ip_network(address) for address in (read or own_addresses)()]
    except AddressesUnknownError as error:
        print(
            f"brievie entry: the container's own addresses could not be read ({error});"
            " every source is treated as public, at every start until /proc/net can be read"
            " again: home devices cannot pair (the status page says so)",
            file=sys.stderr,
        )
        return " ".join(EVERY_ADDRESS)
    return " ".join([*LOOPBACK, *(str(net) for net in own if not net.network_address.is_loopback)])


def addresses_flag_step(
    read: Callable[[], list[str]] | None = None, *, flags: Path = legacy_keys.FLAGS
) -> None:
    """At every start, after the environments: the flag `addresses-unknown` for the api's
    status page while the container's own addresses cannot be read (so Caddy treats every
    source as public, `local_addresses`), and no flag once they can (re-review of PR #88,
    N9). Never stops the start: a flag that cannot be written is said by its errno name."""
    try:
        (read or own_addresses)()
        unknown = False
    except AddressesUnknownError:
        unknown = True
    try:
        legacy_keys.set_flag(legacy_keys.ADDRESSES_UNKNOWN, unknown, flags)
    except OSError as error:
        name = errno.errorcode.get(error.errno or 0, type(error).__name__)
        print(f"brievie entry: the address flag not written ({name})", file=sys.stderr)


def facts_flag_step(
    *, facts: Path = admin_flags.FACTS_PATH, flags: Path = legacy_keys.FLAGS
) -> None:
    """What the check phase saw (`admin_flags`: the PostgreSQL version, a collation version
    that differs) as flags for the status page, at every start. Never stops the start: a flag
    that cannot be written is said by its errno name."""
    try:
        admin_flags.publish_facts(admin_flags.read_facts(facts), flags)
    except OSError as error:
        name = errno.errorcode.get(error.errno or 0, type(error).__name__)
        print(f"brievie entry: the server facts not written ({name})", file=sys.stderr)


def flags_step() -> None:
    """The flags of every start that went on: the container's own addresses, then the facts
    of the check (the settings copy's own flags come with `settings_copy_step`)."""
    addresses_flag_step()
    facts_flag_step()


def web_routes(environ: Mapping[str, str]) -> str:
    """The routes on which Caddy serves the web app's files itself: the public one only while
    the web interface is open there. Those requests never reach the api's own gate
    (`apps.access.middleware.PublicRouteGate`), which reads the same switch."""
    open_outside = gateways.is_true(environ.get("BRIEVIE_PUBLIC_WEB", ""))
    return "private public" if open_outside else "private"


def derived_environment(process: str, environ: Mapping[str, str]) -> dict[str, str]:
    """What the nine-service file derived from another setting: the public name Caddy
    matches (a name that resolves nowhere while unset), and intake's scan group; and for
    Caddy the VPN name it matches for Tailscale's range (the same while unset) and the
    addresses a process inside can connect from (`local_addresses`)."""
    if process == "caddy":
        public = setting_values.server_name(environ.get("BRIEVIE_PUBLIC_HOSTNAME", ""))
        vpn = setting_values.server_name(environ.get("BRIEVIE_VPN_HOSTNAME", ""))
        return {
            "BRIEVIE_PUBLIC_HOST_MATCH": public or PUBLIC_NAME_UNSET,
            "BRIEVIE_VPN_HOST_MATCH": vpn or VPN_NAME_UNSET,
            "BRIEVIE_LOCAL_ADDRESSES": local_addresses(),
            "BRIEVIE_WEB_ROUTES": web_routes(environ),
            "BRIEVIE_DOCKER_GATEWAYS": gateways.caddy_value(gateway_ranges(environ)),
        }
    if process == "api":
        return {"BRIEVIE_DOCKER_GATEWAYS": " ".join(gateway_ranges(environ))}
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
    fixed.update(IMAGE_VALUES)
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
KEEPER_HOME = "keeper-home"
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
    # The keeper's HOME (restic's cache) and the parser's temporary files, each its own: in
    # the shared /tmp any uid could make the name first (review of PR #74, runtime L1).
    (KEEPER_HOME, ids.KEEPER, ids.KEEPER, 0o700),
    ("parser-tmp", ids.PARSER, ids.PARSER, 0o700),
    # The worker's heartbeat file (apps.common.heartbeat), which the health check reads as root.
    ("worker-state", ids.WORKER, ids.WORKER, 0o700),
)


def make_socket_directories(
    root: Path = RUN_ROOT,
    *,
    chown: Callable[[int, int, int], None] = os.fchown,
    only: frozenset[str] | None = None,
) -> None:
    """The directories of `RUN_DIRECTORIES` under `root` (or those named in `only`), each
    with its owner, group and mode. Made here, as the supervisor and the run scripts keep no
    `CAP_CHOWN`. A link or anything but a directory there is refused."""
    root.mkdir(mode=0o755, parents=True, exist_ok=True)
    for name, uid, gid, mode in RUN_DIRECTORIES:
        if only is not None and name not in only:
            continue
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


BACKUP_MOUNT = "/backup"
_OLD_COPY_MAX = 65536


def _read_old_copy(directory: Path) -> dict[str, str]:
    """The settings copy of the last start (no link followed); nothing when there is none."""
    from apps.backup.envcopy import ENV_COPY_NAME

    try:
        handle = os.open(directory / ENV_COPY_NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return {}
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            return {}
        return settings_copy.parse_settings_copy(
            os.read(handle, _OLD_COPY_MAX).decode("utf-8", "replace")
        )
    except OSError:
        return {}
    finally:
        os.close(handle)


def changes_sentences(changes: settings_copy.Changes) -> list[str]:
    """The Dutch sentences a start says once for what differs from the last (owner decision
    E6); the status page says it too, with the paired devices counted."""
    if not (changes.https_port or changes.backup_folder):
        return []
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print these sentences

    init_secrets._bootstrap_translation()
    found: list[str] = []
    if changes.https_port:
        found.append(
            gettext(
                "De HTTPS-poort is anders dan bij de vorige start. Een gekoppelde iPhone zoekt "
                "de server op het adres en de poort van de koppeling; koppel hem opnieuw als "
                "hij Brievie niet meer vindt."
            )
        )
    if changes.backup_folder:
        found.append(
            gettext(
                "De back-upmap is niet meer gekoppeld; back-ups gaan nu naar de schijf van "
                "Brievie zelf."
            )
        )
    return found


def settings_copy_step(
    environ: Mapping[str, str],
    *,
    directory: Path = BACKUP_CONFIG,
    flags: Path = legacy_keys.FLAGS,
    is_mount: Callable[[str], bool] = is_mount_point,
    chown: Callable[[int, int, int], None] = os.fchown,
) -> None:
    """The settings copy of this start, after the comparison with the last one (owner
    decision E6): a changed HTTPS port and a back-up folder that is gone become flags for
    the status page and one sentence each in the log. Nothing is refused: a deliberate change
    is allowed. `BRIEVIE_BACKUP_DIR_SET` is what `entry` sees, never what the environment
    says. Raises `OSError` as `write_settings_copy` does; a flag that fails is only said."""
    mounted = is_mount(BACKUP_MOUNT)
    merged = {**DEFAULTS["init"], **{k: v for k, v in environ.items() if v}}
    merged["BRIEVIE_BACKUP_DIR_SET"] = "1" if mounted else "0"
    changes = settings_copy.changes_since(_read_old_copy(directory), merged, backup_mounted=mounted)
    try:
        legacy_keys.set_flag(admin_flags.HTTPS_PORT_CHANGED, changes.https_port, flags)
        legacy_keys.set_flag(admin_flags.BACKUP_FOLDER_GONE, changes.backup_folder, flags)
    except OSError as error:
        name = errno.errorcode.get(error.errno or 0, type(error).__name__)
        print(f"brievie entry: the settings flags not written ({name})", file=sys.stderr)
    for sentence in changes_sentences(changes):
        print(sentence, file=sys.stderr)
    write_settings_copy(merged, directory=directory, chown=chown)


def write_state(text: str, path: Path = STATE) -> None:
    """A word of `apps.installer.state` (`outcome:<...>`, `refused:<code>`, `failed:<step>`).
    Readable by every process (`0644`); written in place, so a file `init` owns stays its."""
    StateFile(path).write(text)


def read_state(path: Path = STATE) -> str:
    return StateFile(path).read()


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
    {0, ids.DATA_GID, ids.WEB_GID, ids.PARSE_GID, ids.AUTHORITY_GID, ids.DB_GID}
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
    database: Callable[[Mapping[str, str]], None] | None = None,
) -> None:
    """A run script's one step (`deploy/brievie/run-as`): replace the environment by the
    process's own (written by `entry`), then exec `argv` under its uid. A service runs only
    once the state is `ready`, otherwise `IDLE`, with no environment at all; `init` (the
    one-shot init-migrate) only on an outcome, otherwise it exits 1. intake runs only when
    /scan is a mount, with the share's group added; a group that is not one is said once
    and intake idles."""
    environment: dict[str, str] = {}
    target: list[str] = list(IDLE)
    extra: tuple[int, ...] = ()
    current = read_state(state)
    if process == "postgres":
        # The supervised server (one container S 6.4): it runs on an outcome (init-migrate
        # still has to run) or `ready` (s6 restarts it), and idles otherwise, as every service.
        if current.startswith(OUTCOME) or current == READY:
            environment = environment_for("postgres", _POSTGRES_ENVIRONMENT, lists=lists)
            (database or exec_database)(environment)
            return
        # Idle as nobody (S 18.4): after a refusal no process of uid 999 may exist, and
        # `command()` only knows the table's rows, so the argv is built here.
        execve(APPLYUIDGID, [APPLYUIDGID, *IDLE_AS_NOBODY, *IDLE], {})
        return
    elif process == "init":
        # The one-shot init-migrate: only on a check that let the start go on. Otherwise it
        # ends at once (never idles: s6 would wait on it), and no service starts after it.
        if not current.startswith(OUTCOME):
            print(f"brievie: {current or 'starting'}; no service starts", file=sys.stderr)
            raise SystemExit(1)
        environment = read_environment(process, root=root, lists=lists)
        target = list(argv)
    elif current == READY:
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


def exec_database(
    environment: Mapping[str, str],
    *,
    drop: Callable[[int, int], None] | None = None,
    lock: Callable[[Path], int] | None = None,
    clear: Callable[[Path], None] | None = None,
    execve: Callable[[str, list[str], dict[str, str]], None] = os.execve,
    chdir: Callable[[str], None] = os.chdir,
) -> None:
    """The supervised PostgreSQL (one container S 6.3): become uid 999 (its own group only), take
    the volume's lock as that uid (the supervisor has no CAP_DAC_OVERRIDE), judge and clear a
    stale `postmaster.pid` and exec the postmaster with the lock descriptor left open, so the
    lock lives as long as any of its processes. A refusal says its sentence, ends with exit
    1 and leaves the retry to s6."""
    from apps.installer import database_server

    row = ids.PROCESSES["postgres"]
    (drop or _drop_to)(row.uid, row.gid)
    try:
        # `lock` is a name only the tests replace; the open descriptor stays in this process.
        (lock or database_server.take_lock)(database_server.LOCK)
        (clear or database_server.clear_stale_pid_file)(database_server.PGDATA)
    except database_server.DatabaseServerError as error:
        # s6 retries every second: the full sentence only for a server that is not ours (it
        # does not go away by itself); a held lock is a left-over backend that does.
        if isinstance(error, database_server.OldDatabaseRunningError):
            say(error.code, os.environ)
        print(f"brievie: refused:{error.code}", file=sys.stderr)
        raise SystemExit(1) from None
    except OSError as error:
        print(
            "brievie: the database lock cannot be taken "
            f"({errno.errorcode.get(error.errno or 0, 'error')})",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    chdir("/")
    argv = database_server.postgres_argv()
    execve(argv[0], argv, dict(environment))


def _drop_to(uid: int, gid: int) -> None:
    os.setgroups([gid])  # as s6-applyuidgid -G lists it: its own group, no other
    os.setgid(gid)
    os.setuid(uid)


def phase_command(
    process: str,
    argv: Sequence[str],
    environ: Mapping[str, str],
    *,
    lists: Path = ENV_LISTS,
    extra_groups: Sequence[int] = (),
    extra_env: Mapping[str, str] | None = None,
) -> tuple[list[str], dict[str, str]]:
    """What `run_as` execs: `argv` as `process` (and `extra_groups`), with only its
    environment plus `extra_env` (a setting for this one call, never in its file)."""
    full = command(process, argv, extra_groups)
    environment = {**environment_for(process, environ, lists=lists), **(extra_env or {})}
    return full, environment


def run_as(
    process: str,
    argv: Sequence[str],
    environ: Mapping[str, str],
    *,
    lists: Path = ENV_LISTS,
    extra_groups: Sequence[int] = (),
    extra_env: Mapping[str, str] | None = None,
) -> int:
    """Runs `argv` as `process` with only its environment and waits for it (the phases of a
    start run this way). Returns its exit code."""
    full, environment = phase_command(
        process, argv, environ, lists=lists, extra_groups=extra_groups, extra_env=extra_env
    )
    return run_child(full, environment)


# A child that could not become what it should (`prepare` failed): it never execs.
NOT_PREPARED = 126


def run_child(
    argv: Sequence[str],
    environment: Mapping[str, str],
    *,
    cwd: str | None = None,
    prepare: Callable[[], None] | None = None,
) -> int:
    """Forks, runs `prepare` in the child (an id or capability change), execs `argv` there
    and waits for it; its exit code. The phases of a start, the one-off commands and
    `brievie-manage` run this way."""
    # Flushed first: a buffered line would otherwise be written by the child as well.
    sys.stdout.flush()
    sys.stderr.flush()
    # Known before the wait: a stop signal ends it (`end_phase_children`), as only PID 1 gets
    # Docker's SIGTERM. Held back from the fork until the child is recorded, so a stop never
    # misses it; the child gets the mask of before.
    before = signal.pthread_sigmask(signal.SIG_BLOCK, STOP_SIGNALS)
    try:
        child = os.fork()
        if child == 0:  # pragma: no cover (the child execs or exits)
            code = 127
            try:
                # Default handlers first: a stop held back during the fork then ends this child
                # (never PID 1's handler here) and survives `execve`.
                for number in STOP_SIGNALS:
                    signal.signal(number, signal.SIG_DFL)
                signal.pthread_sigmask(signal.SIG_SETMASK, before)
                if cwd is not None:
                    os.chdir(cwd)
                if prepare is not None:
                    code = NOT_PREPARED
                    try:
                        prepare()
                    except Exception as error:  # said by type, raised again: it never execs
                        print(f"brievie: not started ({type(error).__name__})", file=sys.stderr)
                        raise
                    code = 127
                os.execve(argv[0], list(argv), dict(environment))  # noqa: S606 (a fixed path)
            finally:
                os._exit(code)
        PHASE_CHILDREN.add(child)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)
    _, status = os.waitpid(child, 0)
    PHASE_CHILDREN.discard(child)
    return os.waitstatus_to_exitcode(status)


# The phase that runs now (`run_as`): at most one.
PHASE_CHILDREN: set[int] = set()
STOP_SIGNALS = frozenset({signal.SIGTERM, signal.SIGINT})
PHASE_GRACE_SECONDS = 10.0


def end_phase_children(grace: float = PHASE_GRACE_SECONDS) -> None:
    """SIGTERM to a running phase, SIGKILL after `grace` seconds, and reaped."""
    for child in sorted(PHASE_CHILDREN):
        with contextlib.suppress(ProcessLookupError):
            os.kill(child, signal.SIGTERM)
        deadline = time.monotonic() + grace
        while True:
            try:
                done, _ = os.waitpid(child, os.WNOHANG)
            except ChildProcessError:
                break
            if done:
                break
            if time.monotonic() >= deadline:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(child, signal.SIGKILL)
                with contextlib.suppress(ChildProcessError):
                    os.waitpid(child, 0)
                break
            time.sleep(0.1)
        PHASE_CHILDREN.discard(child)


# --- the revision of the compose file ----------------------------------------------------

# The layout of this image (S 6.1): the gate's revisions for "one" are the accepted ones.
LAYOUT = "one"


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
    layout = layout or init_secrets.CONTAINER_LAYOUT_ONE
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
                print(
                    "brievie entry: no socket filter on this kernel (for the key step only; "
                    "the start block says how letters are read)",
                    file=sys.stderr,
                )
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


# The image's own release data (deploy/Dockerfile copies deploy/release.json here).
IMAGE_RELEASE = Path("/app/release.json")


def image_version(path: Path | None = None) -> str:
    """The image's version for a sentence (`{target}`): the brievie image sets no
    BRIEVIE_VERSION (the wrapper's deploy/.env did), so a sentence of a refused file read
    "versie ?" (Task 9, job one-gate). `""` when the file is missing or not a version."""
    try:
        version = json.loads((path or IMAGE_RELEASE).read_text("utf-8")).get("version", "")
    except (OSError, ValueError, AttributeError):
        return ""
    if isinstance(version, str) and re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", version):
        return version
    return ""


def say(code: str, environ: Mapping[str, str]) -> None:
    """The Dutch sentence of a refusal of the compose file or of the database volume, for the
    container log."""
    from apps.installer import init_secrets  # Django, only to print this sentence
    from apps.updates import gate
    from apps.updates.release import NOTHING_CHANGED, REASONS

    init_secrets._bootstrap_translation()
    if code in init_secrets.REASONS:
        shown = init_secrets.CONTAINER_LAYOUT_ONE.sentences.get(code, code)
        print(str(init_secrets.REASONS[shown]), file=sys.stderr)
        return
    version = environ.get("BRIEVIE_VERSION", "").strip() or image_version() or "?"
    shown = gate.reason_code(code, LAYOUT)
    if shown not in REASONS:
        print(code, file=sys.stderr)
        return
    sentence = str(REASONS[shown]).replace("{target}", version)
    separator = " " if sentence.endswith(".") else "\n"
    print(f"{sentence}{separator}{NOTHING_CHANGED}", file=sys.stderr)


SETTING_REFUSAL = "setting"


def say_settings(rules: Sequence[setting_values.Rule]) -> None:
    """One line per setting whose value cannot work, in the server's language (never the
    value itself)."""
    from apps.installer import init_secrets  # Django, only to print these sentences

    init_secrets._bootstrap_translation()
    for rule in rules:
        print(setting_values.sentence(rule), file=sys.stderr, flush=True)


def supervisor_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """What the supervisor sees: its own settings and PATH, nothing of the user's file.

    s6-overlay keeps a copy of its environment in /run/s6/container_environment; no
    setting of Brievie may end up there.
    """
    return {
        name: value for name, value in environ.items() if name == "PATH" or name.startswith("S6_")
    }


# --- after the keys: the check, the back-up, the owners, the old key copies (S 3.7) --------

# What the check leaves in the state file when the start may go on (`apps.installer.state`).
CHECK_START = f"{OUTCOME}fresh"
CHECK_UPDATE = f"{OUTCOME}update"
CHECK_ADOPT = f"{OUTCOME}adopt"
# `prepare_server --phase <phase>`, run by `run_as` (the image's python and manage.py).
PHASE_ARGV = ("/opt/venv/bin/python", "/app/manage.py", "prepare_server", "--phase")
_TRUE = frozenset({"1", "true", "yes", "on"})


class RunAs(Protocol):
    def __call__(
        self,
        process: str,
        argv: Sequence[str],
        environ: Mapping[str, str],
        *,
        extra_groups: Sequence[int] = (),
        extra_env: Mapping[str, str] | None = None,
    ) -> int: ...


def _prepare_state_for(uid: int) -> None:
    start_state.prepare(STATE, uid)
    # The facts the check writes for `facts_flag_step`; the same file for every phase's uid.
    start_state.prepare(admin_flags.FACTS_PATH, uid)


def check(
    environ: Mapping[str, str],
    *,
    state: StateFile | None = None,
    run: RunAs = run_as,
    prepare_state: Callable[[int], None] = _prepare_state_for,
) -> str:
    """The check as `init` (S 6.2 phase 1): it waits for PostgreSQL, judges the database,
    asks the gate, makes the roles and, for an update or an adoption, freezes. It writes
    its word in the state file, which is given to `init` first. Returns that word when it
    is an outcome, a refusal or a failure; anything else is `failed:check`.

    With the group `data` added for this call: the space an update needs counts the
    documents tree (the nine-service `init` read it through its `:ro` mount).
    """
    state = state or StateFile(STATE)
    prepare_state(ids.INIT)
    code = run("init", [*PHASE_ARGV, "check"], environ, extra_groups=(ids.DATA_GID,))
    current = state.read()
    if code == 0 and state.outcome():
        return current
    if code != 0 and current.startswith((start_state.REFUSED, start_state.FAILED)):
        return current
    return f"{start_state.FAILED}check"


def wants_auto_init(environ: Mapping[str, str]) -> bool:
    return environ.get("BRIEVIE_BACKUP_AUTO_INIT", "").strip().lower() in _TRUE


def _keeper_home() -> None:
    make_socket_directories(only=frozenset({KEEPER_HOME}))


def backup(
    environ: Mapping[str, str],
    outcome: str,
    *,
    run: RunAs = run_as,
    home: Callable[[], None] = _keeper_home,
) -> bool:
    """The keeper's phase (S 6.2 phase 2): for an update or an adoption the emergency
    back-up and its check; first the back-up folder's own preparation when
    BRIEVIE_BACKUP_AUTO_INIT says so. Its sessions may write while the database is frozen
    (`BRIEVIE_INIT_WRITABLE`, for this call only). When it fails, `init` lifts the freeze
    (the keeper has no superuser password); True when it passed. The keeper's HOME (restic's
    cache) is made first: the other run directories come only after the phases."""
    extra = {"BRIEVIE_INIT_WRITABLE": "true"}
    try:
        home()
    except OSError as error:
        print(
            f"brievie entry: the keeper's home not made ({type(error).__name__})", file=sys.stderr
        )
        run("init", [*PHASE_ARGV, "check", "--thaw"], environ)
        return False
    if "BRIEVIE_BACKUP_AUTO_INIT" in environ:
        extra["BRIEVIE_BACKUP_AUTO_INIT"] = environ["BRIEVIE_BACKUP_AUTO_INIT"]
    if run("keeper", [*PHASE_ARGV, "backup"], environ, extra_env=extra) == 0:
        return True
    run("init", [*PHASE_ARGV, "check", "--thaw"], environ)
    return False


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


def backup_owner_step() -> None:
    """An empty mounted `/backup` becomes the keeper's (`backup_folder`: root's, or another
    user's on another disk than the data), said in one line with the uid it had; for a folder
    the keeper cannot write in, one line with the uid and the command."""
    from apps.installer import backup_folder

    before = backup_folder.look()
    word = backup_folder.prepare_owner()
    if word == backup_folder.CHANGED:
        had = f", uid {before.uid}" if before is not None else ""
        print(f"brievie entry: /backup (empty{had}) now belongs to uid {ids.KEEPER}", flush=True)
        return
    line = backup_folder.owner_line(word, backup_folder.look())
    if line:
        print(line, file=sys.stderr, flush=True)


def filter_works() -> bool:
    """Whether the parser's socket filter installs on this kernel: the parser's own test
    (`nosocket.available`, in a forked child), so the start block says what the parser will
    do. An error of the test counts as not working (said, never a stop of the start)."""
    from apps.parser import server

    if server.WITHOUT_FILTER != "refuse":
        return True
    try:
        return nosocket.available()
    except Exception as error:  # noqa: BLE001 - reported by type; the start goes on
        print(f"brievie entry: the filter test failed ({type(error).__name__})", file=sys.stderr)
        return False


NO_FILTER_LINE = (
    "brievie entry: no socket filter on this kernel; letters are not read with this compose "
    "file, use brievie-compose-parser.yml (docs/SELFHOST.md, section 24b)"
)


def banner_step(
    environ: Mapping[str, str],
    *,
    works: Callable[[], bool] = filter_works,
    flags: Path = legacy_keys.FLAGS,
) -> None:
    """The block of a ready start (`apps.installer.banner`, English like the whole log), on
    stdout; where letters cannot be read, also the technical line on stderr. The code lines
    follow whether anyone has set Brievie up (the check phase's facts, `admin_flags`)."""
    from apps.common.mountpoint import is_mount_point
    from apps.installer import backup_folder, banner, init_secrets
    from apps.parser import EXTERNAL

    init_secrets._bootstrap_translation()
    external = is_mount_point(EXTERNAL)
    how = banner.reading(filter_works=works(), parser_container=external)
    accounts = admin_flags.read_facts().accounts
    folder = backup_folder.look()
    try:
        # Made again at every start (with a word), so its time is this start's even where
        # /run is no tmpfs (review of PR #180, K-2): the status compares back-ups with it.
        legacy_keys.set_flag(
            admin_flags.BACKUP_NOT_READY,
            folder is not None and not folder.marker,
            flags,
            text=b"1",
        )
    except OSError as error:
        print(
            f"brievie entry: the back-up flag not written ({type(error).__name__})",
            file=sys.stderr,
        )
    block = banner.lines(
        environ,
        version=image_version(),
        how=how,
        folder=folder,
        set_up=None if accounts < 0 else accounts == 1,
    )
    print("\n".join(block), flush=True)  # the supervisor is exec'd next
    if how == "no_filter":
        print(NO_FILTER_LINE, file=sys.stderr, flush=True)


def legacy_sentence() -> str:
    """The Dutch sentence a start says while the moving variant's four lines are still
    there and the old role volumes hold no key any more (S 7.2)."""
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print this sentence

    init_secrets._bootstrap_translation()
    return gettext(
        "De oude kopieën van de sleutels zijn gewist. Je kunt de vier regels met /legacy-keys "
        "uit het compose-bestand halen en daarna de volumes secrets-api, secrets-keeper, "
        "secrets-init en secrets-intake verwijderen."
    )


def legacy_step(
    outcome: str,
    *,
    root: Path = legacy_keys.ROOT,
    vault: Path = legacy_keys.VAULT,
    flags: Path = legacy_keys.FLAGS,
    is_mount: Callable[[str], bool] = is_mount_point,
    sentence: Callable[[], str] = legacy_sentence,
) -> None:
    """S 3.7 step 6, after the owners: the old role volumes' key copies (`legacy_keys`),
    only from a vault that is complete (looked at here, by name, whatever the key step
    said), then the flag the api reads, at every start.

    An adoption marks the vault as wiped without looking for volumes: its data come from a
    `./brievie` install, which kept its keys in deploy/.env and never had role volumes (a
    nine-service install always has a recorded version, so its move is an update).

    Never stops the start: a wipe that fails is said (its errno only) and tried again at the
    next start; the flag then stays away, so the status page keeps saying it."""
    try:
        complete = legacy_keys.vault_is_complete(vault)
        removed = legacy_keys.wipe(root, vault_complete=complete, vault=vault, is_mount=is_mount)
        if outcome == "adopt" and complete:
            legacy_keys.mark_wiped(vault)
        marked = legacy_keys.publish(vault, flags)
    except OSError as error:
        name = errno.errorcode.get(error.errno or 0, type(error).__name__)
        print(
            f"brievie entry: old key copies not wiped ({name}); the next start tries again",
            file=sys.stderr,
        )
        return
    if removed:
        print(f"brievie entry: old key copies: {removed} removed", flush=True)
    if marked and len(legacy_keys.mounted_roles(root, is_mount=is_mount)) == len(legacy_keys.ROLES):
        print(sentence(), flush=True)


def forget_wiped_marker() -> None:
    """Before the key step gives the vault to root: when the old form ran since the last
    start (it owns the vault then), its role volumes were filled again and the marker goes
    (`legacy_keys.forget_if_old_form_ran`)."""
    legacy_keys.forget_if_old_form_ran(legacy_keys.VAULT)


@dataclass
class StartProgress:
    """How far this start is, for a stop signal (`undo_start_step`)."""

    # Brievie's data existed before the key step (`brievie_data_exists`).
    has_data: bool = False
    # The volume's lock is held or the start-step server runs: `stop_server` undoes both.
    server: bool = False
    # The check froze the database for the back-up, and the back-up has not ended yet.
    frozen: bool = False
    # A one-off: its word (`restore_install`, `manage`, ...), for what a stop says; empty for
    # the start of the container.
    one_off: str = ""
    # The one-off's command was started (a stop before it changed nothing of the data).
    ran: bool = False


def after_keys(
    environ: Mapping[str, str], steps: "Steps", progress: StartProgress | None = None
) -> str:
    """S 3.7 steps 4 to 6 with the start-step server running, in this order: the check (a
    refusal stops here, nothing was changed), the keeper's phase (the back-up for an update
    or an adoption), the owners, the claim (one container S 6.3: only after the gate and the
    back-up), the old key copies. Returns the state of this start: the check's outcome when
    every step passed."""
    progress = progress or StartProgress()
    state = steps.check(environ)
    if not state.startswith(OUTCOME):
        return state
    outcome = state[len(OUTCOME) :]
    backs_up = outcome in ("update", "adopt")
    progress.frozen = backs_up
    # The back-up folder's own owner (an empty one of root's only), so a back-up can write.
    steps.backup_owner()
    if backs_up or wants_auto_init(environ):
        passed = steps.backup(environ, outcome)
        # Ended either way: a failed back-up thawed already, a passed one keeps the freeze
        # for the migrations.
        progress.frozen = False
        if not passed:
            return f"{start_state.FAILED}backup"
    if not steps.ownership():
        return f"{start_state.FAILED}ownership"
    try:
        steps.claim()
    except OSError as error:
        print(f"brievie entry: the claim not written ({type(error).__name__})", file=sys.stderr)
        return f"{start_state.FAILED}claim"
    steps.wipe_legacy_keys(outcome)
    return state


def import_keys_step(environ: Mapping[str, str], path: str) -> str:
    """`import-keys <file>`: the key step, with the vault's keys from that file first."""
    return key_step(environ, import_path=path)


def run_command(argv: list[str], environment: dict[str, str], *, cwd: str = oneoff.WORKDIR) -> int:
    """A one-off command as a child of this root process, in `cwd` (the image's `/app`); its
    exit code. The parent waits, so the server can be stopped and the owners set afterwards
    (`one_off`). A child entry knows (`PHASE_CHILDREN`): a stop signal ends it before the
    server stops."""
    # argv comes from the closed list of apps.installer.oneoff.
    return run_child(argv, environment, cwd=cwd)


def ownership_of_every_tree() -> bool:
    return ownership_step(every_tree=True)


def _exit_quietly(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(0)


def quiet_stop() -> None:
    """SIGTERM and SIGINT end PID 1 with 0 and no traceback (idling, or on the way there)."""
    for number in STOP_SIGNALS:
        signal.signal(number, _exit_quietly)


def idle_forever() -> None:
    """PID 1 without the supervisor: waits until the container is stopped. An exit would let
    `restart: unless-stopped` start the container again, and each round would repeat the
    check and the emergency back-up (review of PR #74, lifecycle L3)."""

    quiet_stop()
    while True:
        signal.pause()


# --- PostgreSQL's start step (one container S 6.1 to 6.4) ---------------------------------

POSTGRES_RUN = Path("/run/postgresql")
POSTGRES_RUN_MODE = 0o2750
PGROOT = Path("/var/lib/postgresql")
DOCUMENTS = Path("/data/documents")
# One container S 14.2: refused in 0.7.0 rather than ignored (`X_FILE` is the same setting).
EXTERNAL_DATABASE = ("BRIEVIE_DATABASE_URL", "BRIEVIE_DATABASE_URL_FILE")
EXTERNAL_DATABASE_REFUSAL = "external_database_unsupported"
# The two refusals of the lock and the pid file; any other code of the server is a failure.
DATABASE_REFUSALS = frozenset({"database_in_use", "old_database_running"})
_POSTGRES_ENVIRONMENT = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8"}


def external_database(environ: Mapping[str, str]) -> bool:
    return any(environ.get(name, "").strip() for name in EXTERNAL_DATABASE)


def make_postgres_run_directory(
    path: Path = POSTGRES_RUN, *, chown: Callable[[int, int, int], None] = os.fchown
) -> None:
    """PostgreSQL's socket directory, `postgres:db 2750`, before the start-step server (one
    container S 5.3, S 6.1). The mode first, then the owner: without CAP_FSETID a chmod by root
    (group 0) on a directory of another group loses the set-group-id bit; a chown keeps it. A
    link or anything but a directory there is refused."""
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        path.mkdir(mode=0o700)
    handle = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(handle, POSTGRES_RUN_MODE)
        chown(handle, ids.PROCESSES["postgres"].uid, ids.DB_GID)
        if stat.S_IMODE(os.fstat(handle).st_mode) != POSTGRES_RUN_MODE:
            raise OSError(f"{path} did not keep mode {POSTGRES_RUN_MODE:o}")
    finally:
        os.close(handle)


def _has_a_file(root: Path) -> bool:
    """Any file below `root`, links not followed. A tree that cannot be read counts as one
    (fail closed: an empty database next to letters is refused, never made silently)."""
    if not os.path.isdir(root):
        return False

    def unreadable(error: OSError) -> None:
        raise error

    try:
        return any(files for _, _, files in os.walk(root, followlinks=False, onerror=unreadable))
    except OSError:
        return True


def brievie_data_exists(*, config: Path = BACKUP_CONFIG, documents: Path = DOCUMENTS) -> bool:
    """Whether an empty database volume would be a lost one (one container S 6.1): the marker
    of an earlier cluster in the back-up's settings, or a letter in the documents tree. Never
    the keys or the installation id (`database_server.has_brievie_data`)."""
    from apps.installer import database_server

    return database_server.has_brievie_data(
        marker=os.path.lexists(config / database_server.MARKER), documents=_has_a_file(documents)
    )


def _writable(path: Path) -> bool:
    try:
        return not os.statvfs(path).f_flag & os.ST_RDONLY
    except OSError:
        return False


def judge_database_volume(has_data: bool) -> str:
    """The file rows of one container S 6.2, read-only, as root: `""` or a refusal code. A
    volume on a network file system is said, never refused (S 6.3)."""
    from apps.installer import database_server

    code = database_server.judge_volume(
        database_server.PGROOT,
        has_brievie_data=has_data,
        is_mount=lambda path: is_mount_point(str(path)),
        writable=_writable,
    )
    if not code and database_server.network_filesystem(database_server.PGROOT):
        print(network_filesystem_sentence(), file=sys.stderr)
    return code


def network_filesystem_sentence() -> str:
    """Said, never refused (one container S 6.3): the volume is on NFS or SMB."""
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print this sentence

    init_secrets._bootstrap_translation()
    return gettext(
        "Let op: de database staat op een netwerkschijf (NFS of SMB). PostgreSQL werkt daar "
        "niet goed, en twee servers zien daar misschien niet dat de ander al draait. Zet de "
        "database liever op een schijf van deze computer."
    )


def marker_sentence() -> str:
    """Said before `failed:database` when the marker of a cluster cannot be written."""
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print this sentence

    init_secrets._bootstrap_translation()
    return gettext(
        "Brievie kan in /data/backup-config niet opschrijven dat er een database is. Zonder "
        "die aantekening start Brievie niet. Controleer de rechten van die map en start "
        "opnieuw."
    )


def run_as_postgres(argv: Sequence[str]) -> int:
    """`initdb` as uid 999 with PATH and LANG only (S 5.7)."""
    row = ids.PROCESSES["postgres"]
    done = subprocess.run(  # noqa: S603 - a fixed program of the image
        list(argv),
        user=row.uid,
        group=row.gid,
        extra_groups=[],
        env=dict(_POSTGRES_ENVIRONMENT),
        cwd="/",
        check=False,
    )
    return done.returncode


class _Server(Protocol):
    def __enter__(self) -> object: ...
    def stop(self) -> None: ...


class StartStepDatabase:
    """The start-step server of `entry` (one container S 6.1): `lock` takes the volume's lock,
    `start` removes an interrupted `initdb`, makes the cluster on an empty volume and writes its
    marker (`database_server.write_marker`; a cluster it finds gets the marker in
    `claim_step`, after the gate, so a refusal writes nothing) and starts the server with
    that lock; `stop` undoes whatever of it there is (a fast shutdown, or only the lock), and
    a second call does nothing. The paths, `initdb`, the marker's owner and the server are
    arguments for the tests; the defaults are the image's."""

    def __init__(
        self,
        *,
        pgroot: Path = PGROOT,
        config: Path = BACKUP_CONFIG,
        initdb: Callable[[Path], None] | None = None,
        marker_owner: tuple[int, int] | None = None,
        server: Callable[[int], _Server] | None = None,
    ) -> None:
        self._pgroot = pgroot
        self._config = config
        self._initdb = initdb
        self._marker_owner = marker_owner
        self._server_factory = server
        self._lock: int | None = None
        self._server: _Server | None = None

    def lock(self) -> None:
        from apps.installer import database_server

        path = self._pgroot / database_server.LOCK.name
        database_server.ensure_lock_file(path)
        self._lock = database_server.take_lock(path)

    def start(self) -> None:
        from apps.backup.errors import BackupError
        from apps.installer import database_server

        if self._lock is None:
            raise database_server.DatabaseStartError("database")
        removed = database_server.remove_stale_initdb(self._pgroot)
        if removed:
            print(f"brievie entry: {removed} interrupted initdb removed", flush=True)
        pgdata = self._pgroot / database_server.PGDATA.relative_to(database_server.PGROOT)
        if not os.path.lexists(pgdata / "PG_VERSION"):
            print("brievie entry: a new database cluster is made", flush=True)
            if self._initdb is None:
                database_server.initdb(self._pgroot, run_as_postgres)
            else:
                self._initdb(self._pgroot)
            # A cluster it found gets its claim and marker after the gate (`claim_step`): the
            # only write before the gate is the lock file (S 6.2; Task 9, job one-orphan). One
            # it just made has no gate to wait for, and is claimed at once: a kill at any
            # later point leaves a claimed cluster, so an early `postmaster.pid` is stale
            # (`judge_pid_file`) and the next start is a normal restart.
            try:
                database_server.write_claim(pgdata)
            except OSError as error:
                print(
                    f"brievie entry: the claim not written ({type(error).__name__})",
                    file=sys.stderr,
                )
                raise database_server.DatabaseStartError("database") from None
            owner = self._marker_owner or database_server.MARKER_OWNER
            try:
                database_server.write_marker(self._config, owner=owner)
            except (BackupError, OSError):
                # Without it, a later empty volume would look like a fresh install.
                print(marker_sentence(), file=sys.stderr)
                raise database_server.DatabaseStartError("database") from None
        descriptor, self._lock = self._lock, None
        # Known before it starts, so a stop signal while it waits stops it.
        if self._server_factory is None:
            self._server = database_server.StartStepServer(lock_descriptor=descriptor)
        else:
            self._server = self._server_factory(descriptor)
        self._server.__enter__()

    def stop(self) -> None:
        descriptor, self._lock = self._lock, None
        server, self._server = self._server, None
        if descriptor is not None:
            os.close(descriptor)
        if server is not None:
            server.stop()


START_STEP_DATABASE = StartStepDatabase()


def claim_step() -> None:
    """After the gate, the back-up and the ownership pass: the claim line, then the marker of
    a cluster that had none (a volume of 0.6.0, or of before the marker). An `OSError` is
    `failed:claim`."""
    from apps.installer import database_server

    database_server.write_claim(database_server.PGDATA)
    mark_cluster()


def mark_cluster(
    *,
    pgroot: Path = PGROOT,
    config: Path = BACKUP_CONFIG,
    owner: tuple[int, int] | None = None,
) -> None:
    """The marker of a cluster (one container S 6.1), after a one-off with a server: a
    restore with `--replace` empties the back-up config, the marker with it, and a back-up
    of an older form has none. Nothing when the volume holds no cluster."""
    from apps.backup.errors import BackupError
    from apps.installer import database_server

    pgdata = pgroot / database_server.PGDATA.relative_to(database_server.PGROOT)
    if not os.path.lexists(pgdata / "PG_VERSION"):
        return
    try:
        database_server.write_marker(config, owner=owner or database_server.MARKER_OWNER)
    except BackupError as error:  # a link or a folder outside the fixed list
        raise OSError(f"the marker was refused ({error.code})") from None


def _release_sentence(released: bool) -> str:
    from django.utils.translation import gettext

    from apps.installer import init_secrets  # Django, only to print this sentence

    init_secrets._bootstrap_translation()
    if released:
        return gettext(
            "De database is vrijgegeven: de regel van Brievie in postgresql.conf is weg. Zet nu "
            "het vorige compose-bestand terug en ga verder met de volgende stap."
        )
    return gettext(
        "De database was al vrij: er stond geen regel van Brievie in. Er is niets veranderd."
    )


def release_main(pgdata: Path | None = None) -> int:
    """`database --release` (one container S 6.3, S 8.3): removes exactly the claim line from
    the volume's `postgresql.conf`, so the official image's PostgreSQL starts on it again.
    Runs as root while `entry` holds the volume's lock. 0 also when there is nothing to
    release (no cluster, no line); 1 when the file may not be changed (a link, unreadable)."""
    from apps.installer import database_server

    pgdata = pgdata or database_server.PGDATA
    try:
        released = database_server.release_claim(pgdata)
    except FileNotFoundError:
        released = False
    except OSError as error:
        print(f"brievie: the claim not released ({type(error).__name__})", file=sys.stderr)
        return 1
    print(_release_sentence(released), flush=True)
    return 0


def thaw_step(environ: Mapping[str, str]) -> None:
    """`init` lifts the freeze of the check (as `backup` does when the back-up failed)."""
    run_as("init", [*PHASE_ARGV, "check", "--thaw"], environ)


# --- a stop signal during the start (one container S 6.1, ruling D5) -----------------------


class StopRequested(BaseException):
    """SIGTERM or SIGINT to PID 1 during the start: the start step was undone; `main`
    returns 0 without the supervisor. A BaseException, so no `except Exception` of a step
    takes it for that step's own failure."""


@dataclass
class _StopState:
    requested: bool = False
    # A stop of the server runs in the start's own flow: let it finish, then leave.
    deferred: bool = False


_STOP = _StopState()


def handle_stop_signals(stop: Callable[[], None]) -> None:
    """For the whole start (a Python PID 1 ignores SIGTERM without a handler): the first
    SIGTERM or SIGINT runs `stop` (end the phase, thaw, stop the server) and raises
    `StopRequested`; a later one is ignored. While the start's own flow stops the server, the
    signal only marks the request, and the flow leaves once the server is down."""
    _STOP.requested = False
    _STOP.deferred = False

    def handler(signum: int, frame: FrameType | None) -> None:
        if _STOP.requested:
            return
        _STOP.requested = True
        if _STOP.deferred:
            return
        _STOP.deferred = True
        stop()
        raise StopRequested

    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)


def undo_start_step(environ: Mapping[str, str], steps: "Steps", progress: StartProgress) -> None:
    """What a stop signal undoes: the running phase, a freeze whose back-up did not end (as
    `init`, while the server still runs), then the server, fast. Each step is said by type."""
    end_phase_children()
    if progress.frozen:
        progress.frozen = False
        try:
            steps.thaw(environ)
        except Exception as error:  # noqa: BLE001 - reported by type; the server still stops
            print(f"brievie entry: the freeze not lifted ({type(error).__name__})", file=sys.stderr)
    if progress.server:
        progress.server = False
        try:
            steps.stop_server()
        except Exception as error:  # noqa: BLE001 - reported by type
            name = type(error).__name__
            print(f"brievie entry: the database not stopped ({name})", file=sys.stderr)
    if progress.one_off:
        print(
            f"brievie entry: the one-off {progress.one_off} was stopped; "
            "no PostgreSQL left running",
            file=sys.stderr,
        )
    else:
        print(
            "brievie entry: stopped during the start; no PostgreSQL left running", file=sys.stderr
        )


def _database_errors() -> tuple[type["DatabaseServerError"], type[OSError]]:
    from apps.installer.database_server import DatabaseServerError

    return DatabaseServerError, OSError


def _server_word(error: BaseException, environ: Mapping[str, str], steps: "Steps") -> str:
    code = getattr(error, "code", "")
    if code in DATABASE_REFUSALS:
        steps.say(code, environ)
        return f"{start_state.REFUSED}{code}"
    print(f"brievie entry: the database did not start ({type(error).__name__})", file=sys.stderr)
    return f"{start_state.FAILED}database"


def _stop_server(steps: "Steps", progress: StartProgress) -> bool:
    """The start's own stop of the server; False when it failed. A signal meanwhile waits for
    it, then the start leaves (`StopRequested`)."""
    if not progress.server:
        return True
    stopped = True
    _STOP.deferred = True
    try:
        steps.stop_server()
    except _database_errors() as error:
        print(f"brievie entry: the database not stopped ({type(error).__name__})", file=sys.stderr)
        stopped = False
    finally:
        progress.server = False
        _STOP.deferred = False
    if _STOP.requested:
        raise StopRequested
    return stopped


def _locked(environ: Mapping[str, str], steps: "Steps", progress: StartProgress) -> str:
    """The lock, the server, then the phases. Only the lock's and the server's own errors are
    a refusal or `failed:database`; any other error of a phase goes up (`failed:entry`)."""
    try:
        steps.lock()
        steps.start_server()
    except _database_errors() as error:
        return _server_word(error, environ, steps)
    return after_keys(environ, steps, progress)


def database_start(environ: Mapping[str, str], steps: "Steps", progress: StartProgress) -> str:
    """One container S 6.2 to 6.4 around the phases: judge the volume, make the socket
    directory, take the lock, start the server, run the phases, stop the server. The server
    is stopped on every way out; a stop that fails turns an outcome into `failed:database`."""
    code = steps.judge_volume(progress.has_data)
    if code:
        steps.say(code, environ)
        return f"{start_state.REFUSED}{code}"
    try:
        steps.postgres_directory()
    except OSError as error:
        print(f"brievie entry: /run/postgresql not made ({type(error).__name__})", file=sys.stderr)
        return f"{start_state.FAILED}database"
    progress.server = True
    try:
        state = _locked(environ, steps, progress)
    except BaseException:
        # `failed:entry` (an error of a step) or a stop signal (which stopped it already).
        if not _STOP.requested:
            _stop_server(steps, progress)
        raise
    if not _stop_server(steps, progress) and state.startswith(OUTCOME):
        state = f"{start_state.FAILED}database"
    return state


@dataclass(frozen=True)
class Steps:
    """What `main` does, as functions (tests replace them)."""

    revision_refusal: Callable[[int, frozenset[int]], str] = revision_refusal
    key_step: Callable[[Mapping[str, str]], str] = key_step
    write_environments: Callable[[Mapping[str, str]], int] = write_environments
    socket_directories: Callable[[], None] = make_socket_directories
    addresses_flag: Callable[[], None] = flags_step
    settings_copy: Callable[[Mapping[str, str]], None] = settings_copy_step
    write_state: Callable[[str], None] = write_state
    say: Callable[[str, Mapping[str, str]], None] = say
    say_settings: Callable[[Sequence[setting_values.Rule]], None] = say_settings
    check: Callable[[Mapping[str, str]], str] = check
    backup: Callable[[Mapping[str, str], str], bool] = backup
    ownership: Callable[[], bool] = ownership_step
    backup_owner: Callable[[], None] = backup_owner_step
    banner: Callable[[Mapping[str, str]], None] = banner_step
    wipe_legacy_keys: Callable[[str], None] = legacy_step
    forget_wiped: Callable[[], None] = forget_wiped_marker
    no_new_privs: Callable[[], None] = set_no_new_privs
    idle: Callable[[], None] = idle_forever
    drop_capabilities: Callable[[frozenset[int]], None] = drop_capabilities
    execve: Callable[[str, list[str], dict[str, str]], None] = os.execve
    execvpe: Callable[[str, list[str], dict[str, str]], None] = os.execvpe
    # One-off commands (apps.installer.oneoff, plan T8).
    import_keys: Callable[[Mapping[str, str], str], str] = import_keys_step
    run_command: Callable[[list[str], dict[str, str]], int] = run_command
    ownership_all: Callable[[], bool] = ownership_of_every_tree
    # PostgreSQL's start step (one container S 6.1 to 6.4).
    brievie_data: Callable[[], bool] = brievie_data_exists
    judge_volume: Callable[[bool], str] = judge_database_volume
    postgres_directory: Callable[[], None] = make_postgres_run_directory
    lock: Callable[[], None] = START_STEP_DATABASE.lock
    start_server: Callable[[], None] = START_STEP_DATABASE.start
    stop_server: Callable[[], None] = START_STEP_DATABASE.stop
    claim: Callable[[], None] = claim_step
    mark_cluster: Callable[[], None] = mark_cluster
    thaw: Callable[[Mapping[str, str]], None] = thaw_step
    stop_signals: Callable[[Callable[[], None]], None] = handle_stop_signals


# A one-off refused because Brievie runs (the lock is taken): the sentence names the stop.
ONE_OFF_IN_USE = "database_in_use_oneoff"


def _one_off_word(code: str) -> str:
    return ONE_OFF_IN_USE if code == "database_in_use" else code


def _with_database(
    command: oneoff.OneOff,
    environ: Mapping[str, str],
    steps: Steps,
    progress: StartProgress,
) -> int | None:
    """A one-off's command with the volume's lock held, and with its own start-step server
    when it needs one (one container S 6.1, S 10): judge the volume, make the socket
    directory, take the lock, start the server, run the command, stop the server fast (also
    on an error or a stop signal), write the marker of the cluster. None: refused or failed
    before the command, nothing changed; else the command's code (1 when the server did not
    stop)."""
    server = command.database == oneoff.DATABASE_SERVER
    # Only the restore may make a cluster next to letters (S 10): the marker is not counted.
    code = steps.judge_volume(False if command.new_cluster else progress.has_data)
    if code:
        steps.say(code, environ)
        return None
    if server:
        try:
            steps.postgres_directory()
        except OSError as error:
            name = type(error).__name__
            print(f"brievie entry: /run/postgresql not made ({name})", file=sys.stderr)
            return None
    progress.server = True
    try:
        try:
            steps.lock()
            if server:
                steps.start_server()
        except _database_errors() as error:
            word = getattr(error, "code", "")
            if word in DATABASE_REFUSALS:
                steps.say(_one_off_word(word), environ)
            else:
                name = type(error).__name__
                print(f"brievie entry: the database did not start ({name})", file=sys.stderr)
            _stop_server(steps, progress)
            return None
        progress.ran = True
        result = steps.run_command(command.argv, oneoff.environment(environ))
    except BaseException:
        # An error of entry, or a stop signal (whose handler stopped the server already).
        if not _STOP.requested:
            _stop_server(steps, progress)
        raise
    if not _stop_server(steps, progress) and result == 0:
        result = 1
    if server:
        try:
            steps.mark_cluster()
        except OSError as error:
            print(marker_sentence(), file=sys.stderr)
            print(
                f"brievie entry: the marker not written ({type(error).__name__})", file=sys.stderr
            )
            if result == 0:
                result = 1
    return result


def one_off(
    argv: Sequence[str],
    environ: Mapping[str, str],
    state: str,
    steps: Steps,
    progress: StartProgress | None = None,
) -> int:
    """After the revision and the key step: the command as root (never the supervisor),
    with the database it needs, then the owners of the volumes. Its exit code; 1 when it was
    refused or the owners could not be set."""
    if state != STATE_OK:
        print(f"brievie entry: {state}", file=sys.stderr)
        return 1
    command = oneoff.resolve(argv)
    if command.import_file:
        return 0  # the key step was the import
    if command.database == oneoff.DATABASE_NONE:
        code = steps.run_command(command.argv, oneoff.environment(environ))
    else:
        progress = progress or StartProgress()
        try:
            found = _with_database(command, environ, steps, progress)
        except StopRequested:
            if command.settle == oneoff.SETTLE_ALL and progress.ran:
                _after_a_stopped_restore(environ, steps)
            raise
        if found is None:
            return 1
        code = found
    if command.settle == oneoff.SETTLE_NONE:
        return code
    settle = steps.ownership_all if command.settle == oneoff.SETTLE_ALL else steps.ownership
    if not settle() and code == 0:
        return 1
    return code


def _after_a_stopped_restore(environ: Mapping[str, str], steps: Steps) -> None:
    """A restore stopped during its command, with its server already down (a later signal is
    ignored): every tree gets its owners (the restore sets them per step; a stop between a
    write and that step would leave the next start a root it skips), then the sentence that
    the restore must run again before `up -d`. The marker waits for that run or a start."""
    try:
        steps.ownership_all()
    except Exception as error:  # noqa: BLE001 - reported by type; the sentence still follows
        print(f"brievie entry: the owners not set ({type(error).__name__})", file=sys.stderr)
    steps.say("restore_interrupted", environ)


# The exit code of a one-off stopped by a signal (as a shell reports a SIGINT): never 0, an
# interrupted restore did not happen.
STOPPED = 130


# Brievie's own code: apps/ and the tests beside it; never the standard library or a venv.
_OWN_CODE = Path(__file__).resolve().parents[2]
_OWN_TREES = frozenset({"apps", "tests"})


def error_place(error: BaseException) -> str:
    """Where an unexpected error was raised, for the owner to report: the innermost function
    of Brievie's own code and its file and line (`drop_capabilities (entry.py:205)`). Never
    the error's text: a KeyError's text is its key, an OSError's may be a path."""
    place = "unknown place"
    traceback = error.__traceback__
    while traceback is not None:
        code = traceback.tb_frame.f_code
        path = Path(code.co_filename)
        if path.is_relative_to(_OWN_CODE) and path.relative_to(_OWN_CODE).parts[0] in _OWN_TREES:
            place = f"{code.co_name} ({path.name}:{traceback.tb_lineno})"
        traceback = traceback.tb_next
    return place


def main(argv: Sequence[str], environ: Mapping[str, str], steps: Steps | None = None) -> int:
    """The start of the container (S 3.7). With arguments (a one-off command): the same
    checks and key step, then the command instead of the supervisor.

    A start that cannot go on writes its word and idles (`Steps.idle`) rather than exit, so
    Docker does not restart it in a loop; an unexpected error does the same with
    `failed:entry`. A one-off command ends with its code (1 for an unexpected error)."""
    steps = steps or Steps()
    try:
        return _start(argv, environ, steps)
    except StopRequested:
        # Docker's stop during the start: the start step was undone; no supervisor, no idle.
        # A one-off that was stopped did not finish its command.
        return STOPPED if argv else 0
    except Exception as error:  # noqa: BLE001 - reported by type; never a value
        try:
            if not argv:
                # First: the start step is over (undone on the way out), so a stop from here
                # on, before `idle` installs its own, ends PID 1 quietly (exit 0) rather than
                # with a traceback. A one-off keeps the start step's handler: its stop is
                # never a 0.
                quiet_stop()
            name = type(error).__name__
            print(f"brievie entry: stopped by {name} in {error_place(error)}", file=sys.stderr)
            if argv:
                return 1
            with contextlib.suppress(Exception):
                steps.write_state(f"{start_state.FAILED}entry")
            print("brievie entry: failed:entry; no service starts", file=sys.stderr)
            steps.idle()
        except StopRequested:
            # A stop that reached the start step's handler before `quiet_stop`, or a one-off's.
            return STOPPED if argv else 0
        return 1


def _start(argv: Sequence[str], environ: Mapping[str, str], steps: Steps) -> int:
    command: oneoff.OneOff | None = None
    if argv:
        try:
            command = oneoff.resolve(argv)
        except oneoff.OneOffError as error:
            print(str(error), file=sys.stderr)
            return 2
    # A one-off's word only (from the closed list), never an argument.
    progress = StartProgress(one_off=argv[0] if command is not None else "")
    # A start and a one-off alike: a SIGTERM (`docker stop`) or a SIGINT (Ctrl-C) ends the
    # running child and stops the start-step server (plan Task 7).
    steps.stop_signals(lambda: undo_start_step(environ, steps, progress))
    try:
        steps.no_new_privs()
    except OSError as error:
        print(f"brievie entry: no_new_privs could not be set: {error}", file=sys.stderr)
        if argv:
            return 1
        steps.write_state(f"{start_state.FAILED}capabilities")
        steps.idle()
        return 1
    refusal = steps.revision_refusal(compose_revision(environ), accepted_revisions())
    wrong_settings = setting_values.wrong(environ)
    if refusal:
        steps.say(refusal, environ)
        state = f"refused:{refusal}"
    elif wrong_settings:
        # Before the key step: a value no process can start with refuses at once (0.9.6).
        steps.say_settings(wrong_settings)
        state = f"refused:{SETTING_REFUSAL}"
    elif external_database(environ):
        # Before the key step: nothing is made for a file that points elsewhere.
        steps.say(EXTERNAL_DATABASE_REFUSAL, environ)
        state = f"refused:{EXTERNAL_DATABASE_REFUSAL}"
    else:
        if command is None:
            for line in setting_values.risky(environ):
                print(line, file=sys.stderr, flush=True)
        if command is None or command.database != oneoff.DATABASE_NONE:
            progress.has_data = steps.brievie_data()
        try:
            steps.forget_wiped()
        except OSError as error:
            print(
                f"brievie entry: the old-key marker not judged ({type(error).__name__})",
                file=sys.stderr,
            )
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
        return one_off(argv, environ, state, steps, progress)

    if state == STATE_OK:
        state = database_start(environ, steps, progress)
    if state.startswith(OUTCOME):
        try:
            steps.settings_copy(environ)
        except OSError as error:
            print(
                f"brievie entry: settings copy not written ({type(error).__name__})",
                file=sys.stderr,
            )
            state = "failed:settings"
    if state.startswith(OUTCOME):
        try:
            steps.write_environments(environ)
            steps.socket_directories()
        except (OSError, EnvironmentListError) as error:
            print(
                f"brievie entry: environments not written ({type(error).__name__})", file=sys.stderr
            )
            state = "failed:environment"
    if state.startswith(OUTCOME):
        steps.addresses_flag()
    steps.write_state(state)
    if not state.startswith(OUTCOME):
        print(f"brievie entry: {state}; no service starts", file=sys.stderr)
    else:
        try:
            steps.banner(environ)
        except Exception as error:  # noqa: BLE001 - a block of the log never stops a start
            print(f"brievie entry: no start block ({type(error).__name__})", file=sys.stderr)
    try:
        steps.drop_capabilities(SUPERVISOR_CAPABILITIES)
    except OSError as error:
        # Technical, for the container log; no value of any setting is in it. Never the
        # supervisor with capabilities it should not have: the state says so, and PID 1
        # idles (an exit would restart the container and repeat the back-up).
        print(f"brievie entry: capabilities could not be dropped: {error}", file=sys.stderr)
        steps.write_state(f"{start_state.FAILED}capabilities")
        steps.idle()
        return 1
    steps.execve(SUPERVISOR, [SUPERVISOR], supervisor_environment(environ))
    return 1  # pragma: no cover (execve does not return)
