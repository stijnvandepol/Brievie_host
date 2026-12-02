"""nosocket: the seccomp filter that takes sockets away (spec S 5.2).

`program` is pure and read instruction by instruction here. `deny_sockets` is tried for
real in a forked child (Linux only; the CI runner and the image), never in the test process
itself: a filter cannot be taken off again.
"""

import os
import socket
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from apps.common import nosocket
from apps.common.nosocket import (
    AUDIT_ARCH_AARCH64,
    AUDIT_ARCH_X86_64,
    BPF_ABS_LOAD,
    BPF_JEQ,
    BPF_JGE,
    BPF_RET,
    RET_ALLOW,
    RET_EPERM,
    RET_KILL,
    NoSocketError,
)

Instruction = tuple[int, int, int, int]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use no database."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def run(program: list[Instruction], nr: int, arch: int, arg0: int = 0, arg1: int = 0) -> int:
    """A classic-BPF interpreter for the few instructions the filter uses: what the kernel
    would return for this call."""
    index = 0
    accumulator = 0
    while True:
        code, jt, jf, k = program[index]
        if code == BPF_ABS_LOAD:
            accumulator = {0: nr, 4: arch, 16: arg0, 24: arg1}[k]
            index += 1
        elif code == BPF_JEQ:
            index += 1 + (jt if accumulator == k else jf)
        elif code == BPF_JGE:
            index += 1 + (jt if accumulator >= k else jf)
        elif code == BPF_RET:
            return k
        else:
            raise AssertionError(f"unexpected instruction {code:#x}")


def compared(program: list[Instruction]) -> set[int]:
    return {k for code, _jt, _jf, k in program if code == BPF_JEQ}


def test_x86_64_checks_the_architecture_first() -> None:
    program = nosocket.program("all", "x86_64")

    assert program[0] == (BPF_ABS_LOAD, 0, 0, 4)
    assert program[1][0] == BPF_JEQ
    assert program[1][3] == AUDIT_ARCH_X86_64
    assert run(program, 41, AUDIT_ARCH_AARCH64) == RET_KILL
    assert run(program, 0, 0x40000003) == RET_KILL  # i386 on a 64-bit kernel


@pytest.mark.parametrize("nr", [41, 42, 53, 425])
def test_x86_64_all_refuses_the_socket_calls(nr: int) -> None:
    program = nosocket.program("all", "x86_64")

    assert nr in compared(program)
    assert run(program, nr, AUDIT_ARCH_X86_64, arg0=1) == RET_EPERM


def test_x86_64_refuses_the_x32_numbers() -> None:
    program = nosocket.program("all", "x86_64")

    assert run(program, 0x40000000 + 41, AUDIT_ARCH_X86_64) == RET_EPERM
    assert run(program, 0x40000000, AUDIT_ARCH_X86_64) == RET_EPERM


@pytest.mark.parametrize("nr", [0, 1, 2, 257, 60, 231])  # read, write, open, openat, exit
def test_x86_64_allows_everything_else(nr: int) -> None:
    assert run(nosocket.program("all", "x86_64"), nr, AUDIT_ARCH_X86_64) == RET_ALLOW


@pytest.mark.parametrize("nr", [198, 199, 203, 425])
def test_aarch64_all_refuses_the_socket_calls(nr: int) -> None:
    program = nosocket.program("all", "aarch64")

    assert program[1][3] == AUDIT_ARCH_AARCH64
    assert nr in compared(program)
    assert run(program, nr, AUDIT_ARCH_AARCH64, arg0=1) == RET_EPERM
    assert run(program, nr, AUDIT_ARCH_X86_64) == RET_KILL


@pytest.mark.parametrize("nr", [63, 64, 56, 93])  # read, write, openat, exit
def test_aarch64_allows_everything_else(nr: int) -> None:
    assert run(nosocket.program("all", "aarch64"), nr, AUDIT_ARCH_AARCH64) == RET_ALLOW


def test_aarch64_has_no_x32_rule() -> None:
    # 0x40000000 is just an unknown number on aarch64: allowed, the kernel answers ENOSYS.
    assert run(nosocket.program("all", "aarch64"), 0x40000000, AUDIT_ARCH_AARCH64) == RET_ALLOW


# Linux v6.12: arch/x86/entry/syscalls/syscall_64.tbl and include/uapi/asm-generic/unistd.h
# (which arm64 uses): ptrace, process_vm_readv, process_vm_writev, pidfd_getfd.
INSPECTION = {"x86_64": (101, 310, 311, 438), "aarch64": (117, 270, 271, 438)}


@pytest.mark.parametrize("mode", ["all", "unix_only"])
@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_both_modes_refuse_looking_into_another_process(mode: nosocket.Mode, machine: str) -> None:
    """A parser child taken over by a file may not read or write a sibling's or its
    parent's memory or descriptors (security review of PR #74, M1)."""
    program = nosocket.program(mode, machine)
    arch = AUDIT_ARCH_X86_64 if machine == "x86_64" else AUDIT_ARCH_AARCH64

    for nr in INSPECTION[machine]:
        assert nr in compared(program)
        assert run(program, nr, arch) == RET_EPERM


# Linux v6.12, the same tables: kill, tkill, tgkill, rt_sigqueueinfo, rt_tgsigqueueinfo,
# pidfd_send_signal; then prlimit64 and fcntl.
SIGNALS = {"x86_64": (62, 200, 234, 129, 297, 424), "aarch64": (129, 130, 131, 138, 240, 424)}
PRLIMIT64 = {"x86_64": 302, "aarch64": 261}
FCNTL = {"x86_64": 72, "aarch64": 25}


def arch_of(machine: str) -> int:
    return AUDIT_ARCH_X86_64 if machine == "x86_64" else AUDIT_ARCH_AARCH64


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_the_child_may_not_send_a_signal(machine: str) -> None:
    """A parser child taken over by a file may not end or stop its server, nor any other
    process of its uid (re-review of PR #74, N1), whatever pid it names: its own group (0)
    and every process it may signal (-1) included."""
    program = nosocket.program("all", machine)

    for nr in SIGNALS[machine]:
        assert nr in compared(program)
        for pid in (0, 1, 4242, 0xFFFFFFFF):
            assert run(program, nr, arch_of(machine), arg0=pid) == RET_EPERM


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_the_server_may_still_kill_its_children(machine: str) -> None:
    program = nosocket.program("unix_only", machine)

    for nr in SIGNALS[machine]:
        assert run(program, nr, arch_of(machine), arg0=4242) == RET_ALLOW


@pytest.mark.parametrize("mode", ["all", "unix_only"])
@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_prlimit64_only_on_the_process_itself(mode: nosocket.Mode, machine: str) -> None:
    """`prlimit64` checks uid and gid only, so `RLIMIT_CPU` 0 on the server would end it;
    pid 0 (the C library's own `setrlimit`, which the children use) stays allowed."""
    program = nosocket.program(mode, machine)

    assert run(program, PRLIMIT64[machine], arch_of(machine), arg0=0) == RET_ALLOW
    for pid in (1, 4242, 0xFFFFFFFF):
        assert run(program, PRLIMIT64[machine], arch_of(machine), arg0=pid) == RET_EPERM


@pytest.mark.parametrize("mode", ["all", "unix_only"])
@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_fcntl_may_not_set_a_signal_owner(mode: nosocket.Mode, machine: str) -> None:
    """`F_SETOWN`/`F_SETOWN_EX` would let a descriptor's SIGIO (any signal, with `F_SETSIG`)
    reach another process; every other command stays allowed."""
    program = nosocket.program(mode, machine)
    nr = FCNTL[machine]

    assert run(program, nr, arch_of(machine), arg0=3, arg1=nosocket.F_SETOWN) == RET_EPERM
    assert run(program, nr, arch_of(machine), arg0=3, arg1=nosocket.F_SETOWN_EX) == RET_EPERM
    for command in (0, 1, 2, 3, 4, 1030):  # F_DUPFD, F_GETFD, F_SETFD, F_GETFL, F_SETFL, ...
        assert run(program, nr, arch_of(machine), arg0=3, arg1=command) == RET_ALLOW


# Linux v6.12, the same tables (re-review of PR #88, N8): sched_setscheduler, sched_setparam,
# sched_setattr and sched_setaffinity take the pid first; then setpriority and ioprio_set.
SCHEDULING = {"x86_64": (144, 142, 314, 203), "aarch64": (119, 118, 274, 122)}
SETPRIORITY = {"x86_64": 141, "aarch64": 140}
IOPRIO_SET = {"x86_64": 251, "aarch64": 30}


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_the_child_may_not_slow_another_process(machine: str) -> None:
    """A child taken over by a file may not lower the server's scheduling for good (a lower
    policy, priority, CPUs or I/O class; re-review of PR #88, N8). Its own (pid 0) stays
    allowed: Tesseract's OpenMP may set its own affinity."""
    program = nosocket.program("all", machine)
    arch = arch_of(machine)

    for nr in SCHEDULING[machine]:
        assert nr in compared(program)
        assert run(program, nr, arch, arg0=0) == RET_ALLOW
        for pid in (1, 4242, 0xFFFFFFFF):
            assert run(program, nr, arch, arg0=pid) == RET_EPERM


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_setpriority_only_on_the_process_itself(machine: str) -> None:
    """`setpriority(which, who, prio)`: only `PRIO_PROCESS` (0) with who 0. Who 0 of
    `PRIO_PGRP` is the caller's group, which a child can make the server's, and of
    `PRIO_USER` every process of its uid."""
    program = nosocket.program("all", machine)
    nr, arch = SETPRIORITY[machine], arch_of(machine)

    assert nr in compared(program)
    assert run(program, nr, arch, arg0=0, arg1=0) == RET_ALLOW
    for which, who in ((0, 4242), (0, 0xFFFFFFFF), (1, 0), (2, 0), (1, 4242), (2, 1000), (3, 0)):
        assert run(program, nr, arch, arg0=which, arg1=who) == RET_EPERM


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_ioprio_set_only_on_the_process_itself(machine: str) -> None:
    """`ioprio_set(which, who, ioprio)`: only `IOPRIO_WHO_PROCESS` (1) with who 0."""
    program = nosocket.program("all", machine)
    nr, arch = IOPRIO_SET[machine], arch_of(machine)

    assert nr in compared(program)
    assert run(program, nr, arch, arg0=1, arg1=0) == RET_ALLOW
    for which, who in ((1, 4242), (1, 0xFFFFFFFF), (2, 0), (3, 0), (0, 0), (2, 4242)):
        assert run(program, nr, arch, arg0=which, arg1=who) == RET_EPERM


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_the_server_keeps_its_scheduling_calls(machine: str) -> None:
    """Only the children's program refuses them; the server's own mode is unchanged."""
    program = nosocket.program("unix_only", machine)
    arch = arch_of(machine)

    for nr in (*SCHEDULING[machine], SETPRIORITY[machine], IOPRIO_SET[machine]):
        assert run(program, nr, arch, arg0=4242, arg1=4242) == RET_ALLOW


@pytest.mark.parametrize(("machine", "socket_nr"), [("x86_64", 41), ("aarch64", 198)])
def test_unix_only_compares_the_family_of_socket(machine: str, socket_nr: int) -> None:
    program = nosocket.program("unix_only", machine)
    arch = AUDIT_ARCH_X86_64 if machine == "x86_64" else AUDIT_ARCH_AARCH64

    assert run(program, socket_nr, arch, arg0=socket.AF_UNIX) == RET_ALLOW
    assert run(program, socket_nr, arch, arg0=socket.AF_INET) == RET_EPERM
    assert run(program, socket_nr, arch, arg0=socket.AF_INET6) == RET_EPERM
    assert run(program, socket_nr, arch, arg0=16) == RET_EPERM  # AF_NETLINK
    assert run(program, 425, arch) == RET_EPERM


@pytest.mark.parametrize("machine", ["riscv64", "armv7l", "i686", "arm64", ""])
def test_another_machine_raises(machine: str) -> None:
    with pytest.raises(NoSocketError):
        nosocket.program("all", machine)


def test_an_unknown_mode_raises() -> None:
    with pytest.raises(NoSocketError):
        nosocket.program("tcp", "x86_64")  # type: ignore[arg-type]


def test_every_program_ends_in_a_return_and_jumps_stay_inside() -> None:
    for mode in ("all", "unix_only"):
        for machine in ("x86_64", "aarch64"):
            program = nosocket.program(mode, machine)
            assert program[-1][0] == BPF_RET
            for index, (code, jt, jf, _k) in enumerate(program):
                if code in (BPF_JEQ, BPF_JGE):
                    assert index + 1 + max(jt, jf) < len(program)


# --- the real filter, in a forked child ---------------------------------------------------

linux_only = pytest.mark.skipif(
    sys.platform != "linux" or os.uname().machine not in ("x86_64", "aarch64"),
    reason="seccomp filters exist on Linux, for the two machines Brievie runs on",
)


def in_child(check: Callable[[], bool]) -> bool:
    """`check` in a forked child (the filter stays with that child); True when it returned
    True. The child reports one byte; it never returns into pytest."""
    read_end, write_end = os.pipe()
    child = os.fork()
    if child == 0:  # pragma: no cover (the child exits)
        os.close(read_end)
        result = b"0"
        try:
            result = b"1" if check() else b"0"
        except BaseException:  # noqa: BLE001 (any failure is a "no")
            result = b"0"
        finally:
            os.write(write_end, result)
            os._exit(0)
    os.close(write_end)
    try:
        reply = os.read(read_end, 1)
    finally:
        os.close(read_end)
    os.waitpid(child, 0)
    return reply == b"1"


def refused(family: int) -> bool:
    try:
        socket.socket(family, socket.SOCK_STREAM).close()
    except PermissionError:
        return True
    return False


@linux_only
def test_all_takes_every_socket_away_and_files_still_open() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        with open(__file__, "rb") as handle:
            handle.read(10)
        return refused(socket.AF_INET) and refused(socket.AF_UNIX) and refused(socket.AF_INET6)

    assert in_child(check)


@linux_only
def test_all_refuses_a_socket_pair() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        try:
            socket.socketpair()
        except PermissionError:
            return True
        return False

    assert in_child(check)


@linux_only
def test_unix_only_keeps_unix_sockets(tmp_path: Path) -> None:
    def check() -> bool:
        nosocket.deny_sockets("unix_only")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(tmp_path / "s"))
        listener.listen(1)
        listener.close()
        return refused(socket.AF_INET) and refused(socket.AF_INET6)

    assert in_child(check)


@linux_only
def test_the_filter_is_seen_in_proc_status() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        return "Seccomp:\t2" in Path("/proc/self/status").read_text()

    assert in_child(check)


@linux_only
def test_the_filter_reaches_an_execd_program() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        pid = os.fork()
        if pid == 0:
            code = (
                "import socket\ntry:\n socket.socket()\nexcept PermissionError:\n"
                " raise SystemExit(7)"
            )
            os.execv(sys.executable, [sys.executable, "-I", "-c", code])  # noqa: S606
        _, status = os.waitpid(pid, 0)
        return os.waitstatus_to_exitcode(status) == 7

    assert in_child(check)


@linux_only
def test_the_selftest_passes_here() -> None:
    assert nosocket.selftest() == []
    assert nosocket.available()


@linux_only
def test_all_refuses_ptrace_and_reading_another_process() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        return nosocket._inspection_allowed() == []

    assert in_child(check)


@linux_only
def test_without_the_filter_the_inspection_calls_are_not_eperm() -> None:
    """The selftest's probes would pass by accident if an unfiltered call said EPERM."""
    assert in_child(lambda: nosocket._inspection_allowed() == list(nosocket.INSPECTION_CALLS))


@linux_only
def test_all_refuses_every_signal_and_foreign_limit_but_keeps_its_own() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        return nosocket._signalling_allowed() == [] and nosocket._own_limits_work()

    assert in_child(check)


@linux_only
def test_all_cannot_signal_its_parent() -> None:
    """The real case of N1: a filtered child sends its parent signal 0 (no harm), refused."""
    parent = os.getpid()

    def check() -> bool:
        nosocket.deny_sockets("all")
        try:
            os.kill(parent, 0)
        except PermissionError:
            return True
        return False

    assert in_child(check)

    # Without the filter the same call is allowed, so the refusal above is the filter's.
    def unfiltered() -> bool:
        os.kill(parent, 0)
        return True

    assert in_child(unfiltered)


@linux_only
def test_unix_only_keeps_signals_and_its_own_limits() -> None:
    def check() -> bool:
        nosocket.deny_sockets("unix_only")
        allowed = nosocket._signalling_allowed()
        return allowed == list(nosocket.SIGNAL_CALLS) and nosocket._own_limits_work()

    assert in_child(check)


@linux_only
def test_without_the_filter_the_signal_probes_are_not_eperm() -> None:
    expected = [*nosocket.SIGNAL_CALLS, "prlimit64", "fcntl_setown"]
    assert in_child(lambda: nosocket._signalling_allowed() == expected)


@linux_only
def test_all_refuses_scheduling_another_process_but_keeps_its_own() -> None:
    def check() -> bool:
        nosocket.deny_sockets("all")
        return nosocket._scheduling_allowed() == [] and nosocket._own_scheduling_works()

    assert in_child(check)


@linux_only
def test_without_the_filter_the_scheduling_probes_get_the_kernels_own_answer() -> None:
    """Each probe by number gets the error its arguments cause (a NULL parameter: EINVAL;
    no such pid: ESRCH), so a wrong number in the table would show here; each wrapper gets
    ESRCH. None is EPERM, so the refusal under the filter is the filter's."""
    import errno

    expected = {
        "sched_setscheduler": errno.EINVAL,
        "sched_setparam": errno.EINVAL,
        "sched_setattr": errno.EINVAL,
        "sched_setaffinity": errno.ESRCH,
        "setpriority": errno.ESRCH,
        "ioprio_set": errno.ESRCH,
        "os.sched_setscheduler": errno.ESRCH,
        "os.sched_setparam": errno.ESRCH,
        "os.sched_setaffinity": errno.ESRCH,
        "os.setpriority": errno.ESRCH,
    }

    def check() -> bool:
        return nosocket._scheduling_answers() == expected and nosocket._own_scheduling_works()

    assert in_child(check)


@linux_only
def test_unix_only_keeps_its_scheduling_calls() -> None:
    def check() -> bool:
        nosocket.deny_sockets("unix_only")
        allowed = nosocket._scheduling_allowed()
        return allowed == list(nosocket._SCHEDULING_PROBES) and nosocket._own_scheduling_works()

    assert in_child(check)


@linux_only
def test_own_scheduling_is_the_selftests_not_a_reason_to_stop_serving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A runtime that answers a process's own scheduling calls otherwise must not stop the
    parser (`available`, which `server.run` asks); the selftest still reports it."""
    monkeypatch.setattr(nosocket, "_own_scheduling_works", lambda: False)

    assert nosocket.available()
    found = nosocket.selftest()
    assert "all: the process could not set its own scheduling" in found
    assert "unix_only: the process could not set its own scheduling" in found


def test_deny_sockets_raises_off_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nosocket, "_system", lambda: "darwin")

    with pytest.raises(NoSocketError):
        nosocket.deny_sockets("all")
