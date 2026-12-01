"""The first process of the brievie image (spec S 3.7), started by `deploy/brievie/entry`.

It runs as root with the container's six capabilities, before any other process exists. In
plan T1 it only gives three of them up and starts the supervisor (s6-overlay's `/init`, which
stays PID 1); later tasks put the key step, the check, the back-up and the ownership step
before that.

Pure standard library (`ctypes` for `prctl` and `capset`): it is imported without Django,
under `python -I`, and by `.github/scripts/two-check.sh` inside the container.
"""

import ctypes
import os
import sys
from collections.abc import Mapping, Sequence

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


def main(argv: Sequence[str], environ: Mapping[str, str]) -> int:
    """Gives up what the supervisor does not need, then becomes the supervisor (PID 1)."""
    try:
        drop_capabilities(SUPERVISOR_CAPABILITIES)
    except OSError as error:
        # Technical, for the container log; no value of any setting is in it.
        print(f"brievie entry: capabilities could not be dropped: {error}", file=sys.stderr)
        return 1
    os.execve(SUPERVISOR, [SUPERVISOR, *argv], dict(environ))  # noqa: S606 (a fixed path)
    return 1  # pragma: no cover (execve does not return)
