"""The optional parser container (design 2026-12-15): the brievie image started with
`/app/deploy/brievie/parser-external` instead of its entry, for a kernel without seccomp
filters (a Synology on DSM 7).

It runs `apps.parser.server.run` on the socket in the shared tmpfs volume (`parser.EXTERNAL`),
under the compose file's `user: "0:10012"`, `network_mode: none`, `read_only`, `cap_drop: ALL`
with only `SETUID`, `SETGID` and `KILL` back, and `no-new-privileges`; it gets no secret, no
environment of its own and no Brievie volume.

Threat model (design 2026-12-15, S 4): without the seccomp filter a child taken over by a file
can make unix sockets. So the server and its children are different users: the server is root
of this container (it owns the socket's directory, which the volume makes `root:parse 0750`);
every child drops to uid and gid `parser` (`server.drop_to`, which leaves it no capability)
before it reads a byte. A child can then not write that directory (no socket or link of its
own at the socket's name, no state), not signal the server and not read its memory. The
brievie container connects only to a peer of uid 0 (`client.EXTERNAL_UID`, `SO_PEERCRED`).

A child can also not write the container's /tmp (security review of 0.9.0, K1): the compose
file mounts it `mode=1777` for anyone, so before serving the server, the tmpfs's owner, makes it
`0700` (`close_temporary`; no capability needed). Every temporary file of a request (the body
and the answer) is made by the server before the fork and handed to the child, so a child taken
over by a file cannot fill /tmp with names that outlive it and stop every later reading. The
health check also fails while /tmp has no room to read a letter (`health`).

It fails closed: it serves only as root with exactly those three capabilities, and without
the socket filter only when no network device but `lo` can carry traffic (`interfaces`).
Anything else is said in one line, the state says `unavailable` (or nothing is written) and it
waits.

The server is PID 1 here (no init); `SIGTERM` (`docker stop`) ends it through `serve`'s
`finally`, which kills every child. Not a Django app: nothing here imports Django or reads a
setting. Logs hold codes only.
"""

import os
import signal
import sys
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from types import FrameType

from apps import parser
from apps.common import ids, nosocket
from apps.parser import client, server

# What `/sys/class/net` lists in the container's own network namespace.
NETWORK = Path("/sys/class/net")
LOOPBACK = "lo"
TEMPORARY = Path("/tmp")  # noqa: S108 (the container's own tmpfs, see the compose file)
HEALTH = "--health"
STATUS = Path("/proc/self/status")
# The capabilities the server needs, by kernel number: to make each child another user, and
# to end a child of that other user. Nothing else (no CHOWN, no DAC_OVERRIDE).
CAP_KILL = 5
CAP_SETGID = 6
CAP_SETUID = 7
CAPABILITIES = (1 << CAP_KILL) | (1 << CAP_SETGID) | (1 << CAP_SETUID)
# What every child becomes.
CHILD_IDS = (ids.PARSER, ids.PARSER)


def isolated(names: Iterable[str] | None) -> bool:
    """Whether a network namespace with these interfaces reaches nothing: only the loopback
    device, or none at all. `None` (the list could not be read) is not isolated."""
    if names is None:
        return False
    return set(names) <= {LOOPBACK}


# This network namespace's IPv4 routes, local addresses and IPv6 addresses.
PROC_NET = Path("/proc/net")
IFF_UP = 0x1
# Said for an IPv4 address that belongs to no name we listed (`fib_trie` names no device).
AN_ADDRESS = "(an IPv4 address)"


def interfaces(root: Path = NETWORK, proc: Path = PROC_NET) -> list[str] | None:
    """The interfaces of this network namespace that could carry traffic, `lo` included, or
    None when that cannot be read (then it is not isolated: fail closed).

    Judged on what reaches anything, not on names (e2e test of 0.9.0, B1): a kernel with the
    ipip, gre, sit or bonding modules gives every new namespace its own fallback devices
    (`tunl0`, `gre0`, `sit0`, ...), down and without an address, also under
    `network_mode: none`. Such a device does not count. A device counts when it is up (the
    `IFF_UP` flag) or its `operstate` is anything but `down`, when a route uses it
    (`/proc/net/route`), or when it has an IPv6 address (`/proc/net/if_inet6`); any local IPv4
    address outside 127.0.0.0/8 (`/proc/net/fib_trie`) counts too. An entry that is no device
    (`bonding_masters`, a file) is left out. The container lacks `NET_ADMIN`, so a device that
    is down stays down."""
    try:
        entries = sorted(os.scandir(root), key=lambda entry: entry.name)
        counted = {LOOPBACK} if any(entry.name == LOOPBACK for entry in entries) else set()
        for entry in entries:
            if entry.name == LOOPBACK or not entry.is_dir():
                continue
            device = Path(entry.path)
            flags = int((device / "flags").read_text().strip(), 16)
            operstate = (device / "operstate").read_text().strip()
            if flags & IFF_UP or operstate != "down":
                counted.add(entry.name)
        counted |= _routed(proc / "route")
        counted |= _with_ipv6(proc / "if_inet6")
        if _local_ipv4(proc / "fib_trie"):
            counted.add(AN_ADDRESS)
    except (OSError, ValueError):
        return None
    return sorted(counted)


def _routed(path: Path) -> set[str]:
    """Devices an IPv4 route uses (the first line is the header)."""
    lines = path.read_text().splitlines()[1:]
    return {line.split()[0] for line in lines if line.strip() and line.split()[0] != LOOPBACK}


def _with_ipv6(path: Path) -> set[str]:
    """Devices with an IPv6 address. No file means no IPv6 in this kernel at all."""
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return set()
    return {line.split()[-1] for line in lines if line.strip() and line.split()[-1] != LOOPBACK}


def _local_ipv4(path: Path) -> bool:
    """Whether a local IPv4 address outside 127.0.0.0/8 exists (`/32 host LOCAL` under it)."""
    address = ""
    for line in path.read_text().splitlines():
        text = line.strip()
        if text.startswith("|-- "):
            address = text[4:].strip()
        elif (
            text.startswith("/32")
            and text.endswith("host LOCAL")
            and address
            and not address.startswith("127.")
        ):
            return True
    return False


def effective_capabilities(status: Path = STATUS) -> int | None:
    """`CapEff` of this process, or None when it cannot be read."""
    try:
        for line in status.read_text().splitlines():
            name, _, value = line.partition(":")
            if name == "CapEff":
                return int(value.strip(), 16)
    except (OSError, ValueError):
        return None
    return None


def refusal(uid: int, gid: int, capabilities: int | None) -> str:
    """Why this process may not serve at all, or "": root of the container, group `parse`
    (the socket's and the state's group), and exactly SETUID, SETGID and KILL."""
    shape = f'user: "0:{ids.PARSE_GID}", cap_drop ALL, cap_add SETUID, SETGID and KILL'
    if uid != 0 or gid != ids.PARSE_GID:
        return f"runs only as {shape}"
    if capabilities != CAPABILITIES:
        return f"runs only with {shape}"
    return ""


# Room /tmp must have to read a letter at all: a full /tmp (ENOSPC) fails every request.
# Small on purpose, so a large request in progress does not make the container unhealthy.
ROOM_BYTES = 16 * 1024 * 1024
ROOM_NAMES = 16


def room(path: Path = TEMPORARY, *, stat: Callable[[str], os.statvfs_result] = os.statvfs) -> bool:
    """Whether `path` has room to read a letter (bytes and names); False when it cannot
    be asked."""
    try:
        found = stat(str(path))
    except OSError:
        return False
    # A file system without an inode count (some report 0 files in all) is not short of names.
    names = found.f_favail >= ROOM_NAMES or found.f_files == 0
    return found.f_bavail * found.f_frsize >= ROOM_BYTES and names


def health(
    read: Callable[[], str] = client.external_state, has_room: Callable[[], bool] = room
) -> int:
    """The container's health check: 0 while the server says `ready` (and said it lately)
    and /tmp has room to read a letter (K1)."""
    return 0 if read() == parser.READY and has_room() else 1


def close_temporary(path: Path = TEMPORARY) -> str:
    """Make `path` the server's alone (`0700`), so no child can make a name there (K1).
    The tmpfs's root belongs to root, so the owner's `chmod` needs no capability. Returns
    why it could not ("" when it did); then the server does not serve."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        return f"{path} could not be closed ({type(error).__name__})"
    try:
        os.fchmod(descriptor, 0o700)
        found = os.fstat(descriptor)
    except OSError as error:
        return f"{path} could not be closed ({type(error).__name__})"
    finally:
        os.close(descriptor)
    if found.st_uid != os.getuid() or found.st_mode & 0o7777 != 0o700:
        return f"{path} could not be closed"
    return ""


def _stop(signum: int, frame: FrameType | None) -> None:
    sys.exit(0)


def _on_term() -> None:
    signal.signal(signal.SIGTERM, _stop)


def main(
    argv: Sequence[str],
    *,
    uid: Callable[[], int] = os.getuid,
    gid: Callable[[], int] = os.getgid,
    capabilities: Callable[[], int | None] = effective_capabilities,
    run: Callable[..., int] = server.run,
    wait: Callable[[], None] = signal.pause,
    available: Callable[[], bool] = nosocket.available,
    network: Callable[[], list[str] | None] = interfaces,
    on_term: Callable[[], None] = _on_term,
    close: Callable[[], str] = close_temporary,
) -> int:
    if list(argv) == [HEALTH]:
        return health()
    if argv:
        print(f"usage: parser-external [{HEALTH}]", file=sys.stderr)
        return 2
    on_term()
    reason = refusal(uid(), gid(), capabilities()) or close()
    if reason:
        # Nothing is written: a state of another owner is read by nobody (`client.state`).
        print(f"brievie parser: {reason}; not serving", file=sys.stderr)
        while True:
            wait()

    def without_network() -> bool:
        found = network()
        if isolated(found):
            return True
        print(
            "brievie parser: no socket filter on this kernel and the container has a network"
            " (a device that is up, has an address or a route; network_mode: none is"
            " missing); not serving",
            file=sys.stderr,
        )
        return False

    return run(
        Path(parser.EXTERNAL_SOCKET),
        Path(parser.EXTERNAL_STATE),
        available=available,
        wait=wait,
        temporary=TEMPORARY,
        isolated=without_network,
        child_ids=CHILD_IDS,
    )
