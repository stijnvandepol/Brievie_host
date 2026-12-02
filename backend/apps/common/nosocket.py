"""No sockets: a seccomp filter that a process puts on itself (spec S 5.2).

Standard library only (`ctypes`); no Django import, so the parser, `entry`'s key step and the
selftest load it without settings. `deny_sockets(mode)` sets `no_new_privs`, then installs a
classic-BPF program (`program`) for the calling process and everything it forks or execs. It
cannot be taken off again.

The program
1. kills the process on any architecture but the one it was built for (`AUDIT_ARCH_X86_64` or
   `AUDIT_ARCH_AARCH64`): a 32-bit call path would use other numbers;
2. on x86-64 refuses the x32 numbers (`nr >= 0x40000000`);
3. answers `EPERM` for `socket`, `connect`, `socketpair` and `io_uring_setup` (which could
   open a socket past this filter). In the `unix_only` mode `socket` is allowed when its
   first argument is `AF_UNIX` (the parser's own listening socket);
4. in both modes answers `EPERM` for `ptrace`, `process_vm_readv`, `process_vm_writev` and
   `pidfd_getfd`: a process taken over by a file may not read or change another process of
   its uid, nor take its descriptors (security review of PR #74, M1);
5. in both modes answers `EPERM` for `prlimit64` on any process but the caller (pid 0: the
   C library's `setrlimit` and `getrlimit` go through it) and for `fcntl` `F_SETOWN` and
   `F_SETOWN_EX` (a descriptor's owner is who gets its `SIGIO`, and `F_SETSIG` makes that
   any signal): another process of the uid cannot be limited to death or signalled that way
   (re-review of PR #74, N1);
6. in the `all` mode (the parser's child) answers `EPERM` for every call that sends a
   signal: `kill`, `tkill`, `tgkill`, `rt_sigqueueinfo`, `rt_tgsigqueueinfo` and
   `pidfd_send_signal`, so a child taken over by a file cannot end or stop the server that
   enforces its timeout (N1). Not in `unix_only`: the server kills its children. This is
   depth; what holds whatever a child finds next is the sweep before every start of the
   server (`apps.parser.sweep`);
7. in the `all` mode answers `EPERM` for the calls that change another process's
   scheduling, which need only the same uid and outlive the child (re-review of PR #88,
   N8): `sched_setscheduler`, `sched_setparam`, `sched_setattr` and `sched_setaffinity`
   on any pid but 0, `setpriority` unless `PRIO_PROCESS` with who 0, and `ioprio_set`
   unless `IOPRIO_WHO_PROCESS` with who 0. The process's own stay allowed (Tesseract's
   OpenMP may set its own affinity; nothing PDFium or Pillow do touches them).

A kernel without seccomp filters, another machine or a failing `prctl` raises `NoSocketError`;
what then happens is the caller's choice (the parser: `apps.parser.server.WITHOUT_FILTER`).

`python -I nosocket.py --selftest` tries both modes in forked children and exits 0 only when
they hold (the image job runs it on amd64 and arm64).
"""

import ctypes
import os
import platform
import socket
import sys
from collections.abc import Callable
from typing import Literal

Mode = Literal["unix_only", "all"]

# linux/filter.h: BPF_LD|BPF_W|BPF_ABS, BPF_JMP|BPF_JEQ|BPF_K, BPF_JMP|BPF_JGE|BPF_K,
# BPF_RET|BPF_K.
BPF_ABS_LOAD = 0x20
BPF_JEQ = 0x15
BPF_JGE = 0x35
BPF_RET = 0x06

# linux/seccomp.h: the actions. KILL_PROCESS (Linux 4.14) reads as KILL_THREAD on an older
# kernel, which masks the action with 0x7fff0000; both end the call path.
RET_KILL = 0x80000000
RET_ALLOW = 0x7FFF0000
_RET_ERRNO = 0x00050000
_EPERM = 1
RET_EPERM = _RET_ERRNO | _EPERM

# linux/audit.h: EM_X86_64 and EM_AARCH64 with __AUDIT_ARCH_64BIT|__AUDIT_ARCH_LE.
AUDIT_ARCH_X86_64 = 0xC000003E
AUDIT_ARCH_AARCH64 = 0xC00000B7
_X32_SYSCALL_BIT = 0x40000000

# struct seccomp_data: int nr; __u32 arch; __u64 instruction_pointer; __u64 args[6].
# Both machines are little-endian: the low word of args[0] is at 16, of args[1] at 24. Each
# argument compared here is an `int` or `unsigned int` in the kernel (a pid, a command), so
# the low word is all the kernel reads.
_OFFSET_NR = 0
_OFFSET_ARCH = 4
_OFFSET_ARG0 = 16
_OFFSET_ARG1 = 24

_AF_UNIX = 1
# include/uapi/asm-generic/fcntl.h (both machines).
F_SETOWN = 8
F_SETOWN_EX = 15


class _Numbers:
    def __init__(
        self,
        arch: int,
        socket: int,
        connect: int,
        socketpair: int,
        inspection: tuple[int, ...],
        signals: tuple[int, ...],
        *,
        prlimit64: int,
        fcntl: int,
        scheduling: tuple[int, ...],
        setpriority: int,
        ioprio_set: int,
        x32: bool,
    ) -> None:
        self.arch = arch
        self.socket = socket
        self.connect = connect
        self.socketpair = socketpair
        self.inspection = inspection
        self.signals = signals
        self.prlimit64 = prlimit64
        self.fcntl = fcntl
        self.scheduling = scheduling
        self.setpriority = setpriority
        self.ioprio_set = ioprio_set
        self.x32 = x32


# The calls one process uses to look into another (`INSPECTION_CALLS`, in this order). Their
# numbers, as every number here, are those of Linux v6.12: arch/x86/entry/syscalls/
# syscall_64.tbl for x86-64 and include/uapi/asm-generic/unistd.h, which arm64 uses.
INSPECTION_CALLS = ("ptrace", "process_vm_readv", "process_vm_writev", "pidfd_getfd")
# The calls that send a signal (`SIGNAL_CALLS`, in this order), refused in the `all` mode.
# Checked against Linux v6.12's syscall_64.tbl (x86-64: 62, 200, 234, 129, 297, 424;
# prlimit64 302, fcntl 72) and asm-generic/unistd.h (arm64: 129, 130, 131, 138, 240, 424;
# prlimit64 261, fcntl 25).
SIGNAL_CALLS = (
    "kill",
    "tkill",
    "tgkill",
    "rt_sigqueueinfo",
    "rt_tgsigqueueinfo",
    "pidfd_send_signal",
)
# The calls that change a process's scheduling by its pid (`SCHEDULING_CALLS`, in this
# order), refused in the `all` mode unless the pid is 0 (re-review of PR #88, N8). Linux
# v6.12's syscall_64.tbl (x86-64: 144, 142, 314, 203; setpriority 141, ioprio_set 251) and
# asm-generic/unistd.h (arm64: 119, 118, 274, 122; setpriority 140, ioprio_set 30).
SCHEDULING_CALLS = ("sched_setscheduler", "sched_setparam", "sched_setattr", "sched_setaffinity")
# include/uapi/linux/resource.h and include/uapi/linux/ioprio.h.
PRIO_PROCESS = 0
IOPRIO_WHO_PROCESS = 1
_IO_URING_SETUP = 425  # the same number on both machines
MACHINES: dict[str, _Numbers] = {
    "x86_64": _Numbers(
        AUDIT_ARCH_X86_64,
        socket=41,
        connect=42,
        socketpair=53,
        inspection=(101, 310, 311, 438),
        signals=(62, 200, 234, 129, 297, 424),
        prlimit64=302,
        fcntl=72,
        scheduling=(144, 142, 314, 203),
        setpriority=141,
        ioprio_set=251,
        x32=True,
    ),
    "aarch64": _Numbers(
        AUDIT_ARCH_AARCH64,
        socket=198,
        connect=203,
        socketpair=199,
        inspection=(117, 270, 271, 438),
        signals=(129, 130, 131, 138, 240, 424),
        prlimit64=261,
        fcntl=25,
        scheduling=(119, 118, 274, 122),
        setpriority=140,
        ioprio_set=30,
        x32=False,
    ),
}

_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2


# A jump target before it is resolved: "next", a block's or a return's name, or 0.
_Target = str | int


class NoSocketError(Exception):
    """The filter could not be installed (no seccomp, another machine, a refusing kernel).
    Not an `OSError`: a caller that catches those does not swallow this one by accident."""


def program(mode: Mode, machine: str) -> list[tuple[int, int, int, int]]:
    """The filter as `(code, jt, jf, k)` instructions for `machine` (`platform.machine()`).

    Pure. Raises `NoSocketError` for another machine or mode.
    """
    numbers = MACHINES.get(machine)
    if numbers is None or mode not in ("all", "unix_only"):
        raise NoSocketError(f"no filter for {machine or 'this machine'} ({mode})")
    # Instructions with symbolic jump targets, resolved below. A target is "next", one of
    # the blocks (an argument compared after the number) or one of the three returns.
    body: list[tuple[int, _Target, _Target, int]] = [
        (BPF_ABS_LOAD, 0, 0, _OFFSET_ARCH),
        (BPF_JEQ, "next", "kill", numbers.arch),
        (BPF_ABS_LOAD, 0, 0, _OFFSET_NR),
    ]
    if numbers.x32:
        body.append((BPF_JGE, "eperm", "next", _X32_SYSCALL_BIT))
    refused = [numbers.connect, numbers.socketpair, _IO_URING_SETUP, *numbers.inspection]
    if mode == "all":
        refused += [*numbers.signals, numbers.socket]
    for nr in refused:
        body.append((BPF_JEQ, "eperm", "next", nr))
    body.append((BPF_JEQ, "own_pid", "next", numbers.prlimit64))
    body.append((BPF_JEQ, "fcntl", "next", numbers.fcntl))
    if mode == "all":
        for nr in numbers.scheduling:
            body.append((BPF_JEQ, "own_pid", "next", nr))
        body.append((BPF_JEQ, "setpriority", "next", numbers.setpriority))
        body.append((BPF_JEQ, "ioprio", "next", numbers.ioprio_set))
    if mode == "unix_only":
        body.append((BPF_JEQ, "socket", "next", numbers.socket))
    body.append((BPF_RET, 0, 0, RET_ALLOW))
    # The blocks load an argument, which replaces the number in the accumulator: each ends
    # in a return.
    blocks: dict[str, list[tuple[int, _Target, _Target, int]]] = {
        # prlimit64(pid, ...), and in `all` sched_setscheduler, sched_setparam,
        # sched_setattr and sched_setaffinity(pid, ...): only pid 0, the caller itself.
        "own_pid": [(BPF_ABS_LOAD, 0, 0, _OFFSET_ARG0), (BPF_JEQ, "allow", "eperm", 0)],
        # fcntl(fd, cmd, ...): never a new owner of a descriptor's signals.
        "fcntl": [
            (BPF_ABS_LOAD, 0, 0, _OFFSET_ARG1),
            (BPF_JEQ, "eperm", "next", F_SETOWN),
            (BPF_JEQ, "eperm", "allow", F_SETOWN_EX),
        ],
    }
    if mode == "all":
        # setpriority(which, who, ...) and ioprio_set(which, who, ...): the caller itself
        # only. Who 0 of a group or a user would reach the server too.
        blocks["setpriority"] = [
            (BPF_ABS_LOAD, 0, 0, _OFFSET_ARG0),
            (BPF_JEQ, "next", "eperm", PRIO_PROCESS),
            (BPF_ABS_LOAD, 0, 0, _OFFSET_ARG1),
            (BPF_JEQ, "allow", "eperm", 0),
        ]
        blocks["ioprio"] = [
            (BPF_ABS_LOAD, 0, 0, _OFFSET_ARG0),
            (BPF_JEQ, "next", "eperm", IOPRIO_WHO_PROCESS),
            (BPF_ABS_LOAD, 0, 0, _OFFSET_ARG1),
            (BPF_JEQ, "allow", "eperm", 0),
        ]
    if mode == "unix_only":
        # socket(family, ...): AF_UNIX only.
        blocks["socket"] = [
            (BPF_ABS_LOAD, 0, 0, _OFFSET_ARG0),
            (BPF_JEQ, "allow", "eperm", _AF_UNIX),
        ]
    labels: dict[str, int] = {}
    for name, block in blocks.items():
        labels[name] = len(body)
        body.extend(block)
    returns = {"kill": RET_KILL, "eperm": RET_EPERM, "allow": RET_ALLOW}
    labels.update({name: len(body) + offset for offset, name in enumerate(returns)})

    def jump(index: int, target: _Target) -> int:
        if target == "next" or target == 0:
            return 0
        return labels[str(target)] - index - 1

    resolved = [
        (code, jump(index, jt), jump(index, jf), k) for index, (code, jt, jf, k) in enumerate(body)
    ]
    return resolved + [(BPF_RET, 0, 0, value) for value in returns.values()]


class _SockFilter(ctypes.Structure):
    _fields_ = (
        ("code", ctypes.c_uint16),
        ("jt", ctypes.c_uint8),
        ("jf", ctypes.c_uint8),
        ("k", ctypes.c_uint32),
    )


class _SockFprog(ctypes.Structure):
    _fields_ = (("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter)))


def _status_field(name: str) -> str:
    with open("/proc/self/status") as handle:
        for line in handle:
            field, _, value = line.partition(":")
            if field == name:
                return value.strip()
    return ""


def _system() -> str:
    return sys.platform


def deny_sockets(mode: Mode) -> None:
    """Installs the filter for this process and all it starts; raises `NoSocketError` when it
    cannot. Only for a single-threaded process: `prctl` filters the calling thread, so a
    second thread would keep its sockets (checked, refused)."""
    machine = platform.machine()
    if _system() != "linux":
        raise NoSocketError("seccomp filters exist on Linux only")
    instructions = program(mode, machine)
    if _status_field("Threads") != "1":
        raise NoSocketError("the process has more than one thread")
    array = (_SockFilter * len(instructions))(
        *(_SockFilter(code, jt, jf, k) for code, jt, jf, k in instructions)
    )
    fprog = _SockFprog(len(instructions), array)
    libc = ctypes.CDLL(None, use_errno=True)
    zero = ctypes.c_ulong(0)
    if int(libc.prctl(ctypes.c_int(_PR_SET_NO_NEW_PRIVS), ctypes.c_ulong(1), zero, zero, zero)):
        raise NoSocketError(f"no_new_privs: {os.strerror(ctypes.get_errno())}")
    result = libc.prctl(
        ctypes.c_int(_PR_SET_SECCOMP),
        ctypes.c_ulong(_SECCOMP_MODE_FILTER),
        ctypes.byref(fprog),
        zero,
        zero,
    )
    if int(result):
        raise NoSocketError(f"seccomp: {os.strerror(ctypes.get_errno())}")
    # Read back, as entry does with its capabilities: the kernel says what holds.
    if _status_field("Seccomp") != "2" or _status_field("NoNewPrivs") != "1":
        raise NoSocketError("the filter is not in force after installing it")


# --- the selftest -------------------------------------------------------------------------


def _refused(family: int) -> bool:
    try:
        socket.socket(family, socket.SOCK_STREAM).close()
    except PermissionError:
        return True
    return False


# Arguments the kernel refuses with another error than EPERM when no filter stands (a pid
# that cannot exist, flags it does not know): EPERM can then only be the filter's answer.
_NO_PID = 0x7FFFFFFF
_PTRACE_ATTACH = 16


def _inspection_allowed() -> list[str]:
    """The calls of `INSPECTION_CALLS` the kernel did not refuse with EPERM, each tried by its
    number on this machine with harmless arguments."""
    numbers = MACHINES.get(platform.machine())
    if numbers is None:
        return list(INSPECTION_CALLS)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    null = ctypes.c_void_p(0)
    arguments: dict[str, tuple[object, ...]] = {
        "ptrace": (ctypes.c_long(_PTRACE_ATTACH), ctypes.c_long(_NO_PID), null, null),
        "process_vm_readv": (
            ctypes.c_long(_NO_PID),
            null,
            ctypes.c_ulong(0),
            null,
            ctypes.c_ulong(0),
            ctypes.c_ulong(1),
        ),
        "process_vm_writev": (
            ctypes.c_long(_NO_PID),
            null,
            ctypes.c_ulong(0),
            null,
            ctypes.c_ulong(0),
            ctypes.c_ulong(1),
        ),
        "pidfd_getfd": (ctypes.c_int(-1), ctypes.c_int(0), ctypes.c_uint(1)),
    }
    allowed: list[str] = []
    for name, nr in zip(INSPECTION_CALLS, numbers.inspection, strict=True):
        ctypes.set_errno(0)
        result = libc.syscall(ctypes.c_long(nr), *arguments[name])
        if result != -1 or ctypes.get_errno() != _EPERM:
            allowed.append(name)
    return allowed


def _signalling_allowed() -> list[str]:
    """The calls of `SIGNAL_CALLS`, then `prlimit64` on another pid and `fcntl` `F_SETOWN`,
    that the kernel did not refuse with EPERM. By number with arguments the kernel refuses
    otherwise (no such pid: ESRCH; a NULL siginfo: EFAULT; descriptor -1: EBADF), and, where
    the C library or Python has a wrapper, through that wrapper as well (a table with a wrong
    number would pass a by-number probe of the same table)."""
    numbers = MACHINES.get(platform.machine())
    names = [*SIGNAL_CALLS, "prlimit64", "fcntl_setown"]
    if numbers is None:
        return names
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    null = ctypes.c_void_p(0)
    no_pid = ctypes.c_long(_NO_PID)
    zero = ctypes.c_long(0)
    calls: list[tuple[str, int, tuple[object, ...]]] = [
        ("kill", numbers.signals[0], (no_pid, zero)),
        ("tkill", numbers.signals[1], (no_pid, zero)),
        ("tgkill", numbers.signals[2], (no_pid, no_pid, zero)),
        ("rt_sigqueueinfo", numbers.signals[3], (no_pid, zero, null)),
        ("rt_tgsigqueueinfo", numbers.signals[4], (no_pid, no_pid, zero, null)),
        ("pidfd_send_signal", numbers.signals[5], (ctypes.c_long(-1), zero, null, zero)),
        ("prlimit64", numbers.prlimit64, (no_pid, ctypes.c_long(7), null, null)),
        ("fcntl_setown", numbers.fcntl, (ctypes.c_long(-1), ctypes.c_long(F_SETOWN), zero)),
    ]
    allowed: list[str] = []
    for name, nr, arguments in calls:
        ctypes.set_errno(0)
        result = libc.syscall(ctypes.c_long(nr), *arguments)
        if result != -1 or ctypes.get_errno() != _EPERM:
            allowed.append(name)
    if sys.platform == "linux":
        import resource
        import signal

        wrappers: list[tuple[str, Callable[[], object]]] = [
            ("kill", lambda: os.kill(_NO_PID, 0)),
            ("pidfd_send_signal", lambda: signal.pidfd_send_signal(-1, 0)),
            ("prlimit64", lambda: resource.prlimit(_NO_PID, resource.RLIMIT_NOFILE)),
        ]
        for name, wrapper in wrappers:
            try:
                wrapper()
            except PermissionError:
                continue
            except OSError:
                pass
            if name not in allowed:
                allowed.append(name)
    return allowed


# The scheduling probes, in this order: by number (`SCHEDULING_CALLS`, `setpriority`,
# `ioprio_set`), then through Python's wrappers.
_SCHEDULING_PROBES = (
    *SCHEDULING_CALLS,
    "setpriority",
    "ioprio_set",
    "os.sched_setscheduler",
    "os.sched_setparam",
    "os.sched_setaffinity",
    "os.setpriority",
)


def _scheduling_answers() -> dict[str, int]:
    """Each probe of `_SCHEDULING_PROBES` against a pid that cannot exist, with the errno it
    got (0: done). Unfiltered the kernel answers EINVAL (a NULL parameter) or ESRCH; under
    the `all` filter every one is EPERM. Nothing is changed either way."""
    numbers = MACHINES.get(platform.machine())
    if numbers is None or sys.platform != "linux":
        return dict.fromkeys(_SCHEDULING_PROBES, 0)
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    null = ctypes.c_void_p(0)
    no_pid = ctypes.c_long(_NO_PID)
    zero = ctypes.c_long(0)
    by_number: list[tuple[str, int, tuple[object, ...]]] = [
        ("sched_setscheduler", numbers.scheduling[0], (no_pid, zero, null)),
        ("sched_setparam", numbers.scheduling[1], (no_pid, null)),
        ("sched_setattr", numbers.scheduling[2], (no_pid, null, zero)),
        ("sched_setaffinity", numbers.scheduling[3], (no_pid, zero, null)),
        ("setpriority", numbers.setpriority, (ctypes.c_long(PRIO_PROCESS), no_pid, zero)),
        ("ioprio_set", numbers.ioprio_set, (ctypes.c_long(IOPRIO_WHO_PROCESS), no_pid, zero)),
    ]
    answers: dict[str, int] = {}
    for name, nr, arguments in by_number:
        ctypes.set_errno(0)
        result = libc.syscall(ctypes.c_long(nr), *arguments)
        answers[name] = 0 if result != -1 else ctypes.get_errno()
    wrappers: list[tuple[str, Callable[[], object]]] = [
        (
            "os.sched_setscheduler",
            lambda: os.sched_setscheduler(_NO_PID, os.SCHED_OTHER, os.sched_param(0)),
        ),
        ("os.sched_setparam", lambda: os.sched_setparam(_NO_PID, os.sched_param(0))),
        ("os.sched_setaffinity", lambda: os.sched_setaffinity(_NO_PID, {0})),
        ("os.setpriority", lambda: os.setpriority(os.PRIO_PROCESS, _NO_PID, 0)),
    ]
    for name, wrapper in wrappers:
        try:
            wrapper()
            answers[name] = 0
        except OSError as error:
            answers[name] = error.errno or 0
    return answers


def _scheduling_allowed() -> list[str]:
    """The probes of `_SCHEDULING_PROBES` the kernel did not refuse with EPERM."""
    return [name for name, number in _scheduling_answers().items() if number != _EPERM]


def _own_scheduling_works() -> bool:
    """The process may still set its own scheduling (pid 0, `PRIO_PROCESS` 0,
    `IOPRIO_WHO_PROCESS` 0), each to what it already is."""
    numbers = MACHINES.get(platform.machine())
    if numbers is None or sys.platform != "linux":
        return False
    try:
        os.sched_setaffinity(0, os.sched_getaffinity(0))
        os.setpriority(os.PRIO_PROCESS, 0, os.getpriority(os.PRIO_PROCESS, 0))
        os.sched_setscheduler(0, os.sched_getscheduler(0), os.sched_getparam(0))
        os.sched_setparam(0, os.sched_getparam(0))
    except OSError:
        return False
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    zero = ctypes.c_long(0)
    # IOPRIO_CLASS_NONE: the default class, which every process may set for itself.
    result = libc.syscall(
        ctypes.c_long(numbers.ioprio_set), ctypes.c_long(IOPRIO_WHO_PROCESS), zero, zero
    )
    return int(result) == 0


def _own_limits_work() -> bool:
    """The process may still read and set its own limits (pid 0 through `prlimit64`): the
    parser's children set theirs after the filter is in force."""
    import resource

    try:
        # The soft limit may be RLIM_INFINITY (-1 here); lowering it to 0 is always allowed.
        _soft, hard = resource.getrlimit(resource.RLIMIT_CORE)
        resource.setrlimit(resource.RLIMIT_CORE, (0, hard))
        return resource.getrlimit(resource.RLIMIT_CORE)[0] == 0
    except (OSError, ValueError):
        return False


def _check(mode: Mode, *, strict: bool = True) -> list[str]:
    """In the filtered child: what does not hold (empty when all does). `strict` (the
    selftest) also asks that the process can still set its own scheduling, and that
    `unix_only` refuses none of it; `available` leaves both out, so a runtime that answers
    those calls otherwise does not stop the parser from serving."""
    problems: list[str] = []
    deny_sockets(mode)
    if not _refused(socket.AF_INET):
        problems.append(f"{mode}: an AF_INET socket was made")
    if not _refused(socket.AF_INET6):
        problems.append(f"{mode}: an AF_INET6 socket was made")
    unix_refused = _refused(socket.AF_UNIX)
    if mode == "all" and not unix_refused:
        problems.append("all: an AF_UNIX socket was made")
    if mode == "unix_only" and unix_refused:
        problems.append("unix_only: no AF_UNIX socket could be made")
    if mode == "all":
        try:
            socket.socketpair()
            problems.append("all: a socket pair was made")
        except PermissionError:
            pass
    problems.extend(f"{mode}: {name} was not refused" for name in _inspection_allowed())
    allowed = _signalling_allowed()
    problems.extend(
        f"{mode}: {name} was not refused"
        for name in allowed
        if name in ("prlimit64", "fcntl_setown") or mode == "all"
    )
    if mode == "unix_only":
        # The server kills its own children: in its mode a signal is not refused.
        problems.extend(
            f"unix_only: {name} was refused" for name in SIGNAL_CALLS if name not in allowed
        )
    if not _own_limits_work():
        problems.append(f"{mode}: the process could not set its own limits")
    scheduling = _scheduling_allowed()
    if mode == "all":
        problems.extend(f"all: {name} on another process was not refused" for name in scheduling)
    elif strict and scheduling != list(_SCHEDULING_PROBES):
        problems.append("unix_only: a scheduling call was refused")
    if strict and not _own_scheduling_works():
        problems.append(f"{mode}: the process could not set its own scheduling")
    try:
        with open("/etc/hostname", "rb") as handle:
            handle.read(64)
    except OSError:
        problems.append(f"{mode}: /etc/hostname could not be read")
    return problems


def _in_child(mode: Mode, *, strict: bool = True) -> list[str]:
    """`_check(mode, strict=strict)` in a forked child; its findings, one per line over a
    pipe."""
    read_end, write_end = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    child = os.fork()
    if child == 0:  # pragma: no cover (the child exits)
        os.close(read_end)
        try:
            found = _check(mode, strict=strict)
        except NoSocketError as error:
            found = [f"{mode}: {error}"]
        except Exception as error:  # noqa: BLE001 (reported by type)
            found = [f"{mode}: {type(error).__name__}"]
        os.write(write_end, ("\n".join(found) or "ok").encode()[:4000])
        os._exit(0)
    os.close(write_end)
    chunks = []
    while chunk := os.read(read_end, 4096):
        chunks.append(chunk)
    os.close(read_end)
    _, status = os.waitpid(child, 0)
    reply = b"".join(chunks).decode(errors="replace")
    if os.waitstatus_to_exitcode(status) != 0:
        return [f"{mode}: the child ended with {os.waitstatus_to_exitcode(status)}"]
    return [] if reply == "ok" else reply.splitlines()


def selftest() -> list[str]:
    """Both modes, each in a forked child; what does not hold (empty: the filter works)."""
    return [*_in_child("all"), *_in_child("unix_only")]


def available() -> bool:
    """Whether this kernel installs the filter and it refuses what it should (tried in a
    forked child). Not whether the process may set its own scheduling: that is the
    selftest's (`strict`), and no reason to read nothing."""
    return not _in_child("all", strict=False)


if __name__ == "__main__":
    if sys.argv[1:] != ["--selftest"]:
        sys.exit("usage: nosocket.py --selftest")
    findings = selftest()
    for line in findings:
        print(f"nosocket: {line}", file=sys.stderr)
    print("nosocket: " + ("FAILED" if findings else f"ok ({platform.machine()})"))
    sys.exit(1 if findings else 0)
