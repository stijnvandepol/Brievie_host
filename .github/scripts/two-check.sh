#!/usr/bin/env bash
# Checks of the two-container form, run on a CI runner against a running `brievie` container.
#
#   two-check.sh proof <container>   plan T1: the process model (spec S 3.3, 3.6)
#
# What a process may do is read from /proc inside the container (`docker exec` as root, with
# the container's capabilities: it only reads), never from the image's own claims. Nothing
# here prints a key: the proof container holds none.
set -euo pipefail

fail() {
  echo "two-check: $*" >&2
  exit 1
}

proof() {
  local container=$1
  # Every assertion about a running process is made in one Python program inside the
  # container: /proc/<pid>/status of PID 1 (s6-svscan) and of each probe, a file of uid 10001
  # read as another uid and with exactly PID 1's credentials (no s6-setuidgid: a forked child
  # gives up what `entry` gives up), and writes on the read-only root.
  docker exec -i "$container" /opt/venv/bin/python -I - <<'PY' || fail "the process model does not hold"
import ctypes
import errno
import os
import sys
import time

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402
from apps.installer.entry import SUPERVISOR_CAPABILITIES, drop_capabilities  # noqa: E402

PROBES = ("keeper", "api", "caddy")
SECRET = "/tmp/probe-keeper/secret"
problems: list[str] = []


def status(pid: int | str) -> dict[str, str]:
    fields = {}
    with open(f"/proc/{pid}/status") as handle:
        for line in handle:
            name, _, value = line.partition(":")
            fields[name] = value.strip()
    return fields


def mask(capabilities: frozenset[int]) -> str:
    return f"{sum(1 << cap for cap in capabilities):016x}"


def probe_pids() -> dict[str, int]:
    found: dict[str, int] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
        except OSError:
            continue
        if b"/app/deploy/brievie/probe" in argv:
            name = argv[argv.index(b"/app/deploy/brievie/probe") + 1].decode()
            if name in found:
                problems.append(f"probe {name} runs twice")
            found[name] = int(entry)
    return found


def expect(what: str, got: object, want: object) -> None:
    if got != want:
        problems.append(f"{what}: {got!r}, expected {want!r}")


# Wait for the supervisor to start the probes and for each probe to have done its part.
deadline = time.monotonic() + 90
while time.monotonic() < deadline:
    pids = probe_pids()
    if set(pids) == set(PROBES) and all(
        os.path.exists(f"/tmp/probe-{name}/ready") for name in PROBES
    ):
        break
    time.sleep(1)
else:
    sys.exit(f"the probes did not all start: {sorted(probe_pids())}")

# (a) PID 1: the supervisor, root, with only SETUID, SETGID and KILL.
one = status(1)
supervisor = mask(SUPERVISOR_CAPABILITIES)
print("PID 1:", one["Name"], "CapEff", one["CapEff"], "CapPrm", one["CapPrm"],
      "CapBnd", one["CapBnd"], "CapInh", one["CapInh"], "CapAmb", one["CapAmb"],
      "NoNewPrivs", one["NoNewPrivs"])
expect("PID 1 name", one["Name"], "s6-svscan")
expect("PID 1 uid", one["Uid"].split(), ["0"] * 4)
expect("PID 1 CapEff", one["CapEff"], supervisor)
expect("PID 1 CapPrm", one["CapPrm"], supervisor)
expect("PID 1 CapInh", one["CapInh"], "0" * 16)
expect("PID 1 CapAmb", one["CapAmb"], "0" * 16)
expect("PID 1 NoNewPrivs", one["NoNewPrivs"], "1")
# The bounding set cannot shrink without CAP_SETPCAP, which the container does not have
# (spec S 3.6 as corrected by T1): it stays the container's six, and no_new_privs keeps
# every exec of PID 1 and its children from gaining any of them back.
expect("PID 1 CapBnd", one["CapBnd"], mask(frozenset(ids.CONTAINER_CAPABILITIES.values())))

# (b) every probe: its own uid, gid and groups, no capability, no_new_privs.
for name, pid in sorted(probe_pids().items()):
    row = ids.PROCESSES[name]
    st = status(pid)
    print(f"probe {name}: pid {pid} Uid {st['Uid']} Gid {st['Gid']} Groups {st['Groups']}"
          f" CapEff {st['CapEff']} CapPrm {st['CapPrm']} NoNewPrivs {st['NoNewPrivs']}")
    expect(f"{name} uid", st["Uid"].split(), [str(row.uid)] * 4)
    expect(f"{name} gid", st["Gid"].split(), [str(row.gid)] * 4)
    # s6-applyuidgid puts the primary gid in the supplementary list too (measured in T1);
    # that is the process's own group, so the list is its groups plus its gid, nothing else.
    expect(f"{name} groups", sorted(int(g) for g in st["Groups"].split()),
           sorted({row.gid, *row.groups}))
    expect(f"{name} CapEff", st["CapEff"], "0" * 16)
    expect(f"{name} CapPrm", st["CapPrm"], "0" * 16)
    expect(f"{name} CapAmb", st["CapAmb"], "0" * 16)
    expect(f"{name} NoNewPrivs", st["NoNewPrivs"], "1")

# (c) a 0400 file of uid 10001 (made by the keeper probe) is closed to the api's and Caddy's
# uid, and to a root process with PID 1's credentials.
secret = os.stat(SECRET)
expect("secret owner", (secret.st_uid, secret.st_mode & 0o7777), (ids.KEEPER, 0o400))
for name in ("api", "caddy"):
    with open(f"/tmp/probe-{name}/result") as handle:
        expect(f"{name} reading the keeper's file", handle.read().strip(), "EACCES")
child = os.fork()
if child == 0:
    # The drop and its check stand apart from the read: a failed drop is never an EACCES.
    try:
        drop_capabilities(SUPERVISOR_CAPABILITIES)
    except BaseException:
        os._exit(2)
    if status("self")["CapEff"] != supervisor or status("self")["CapPrm"] != supervisor:
        os._exit(3)
    try:
        with open(SECRET, "rb"):
            os._exit(1)
    except OSError as error:
        os._exit(0 if error.errno == errno.EACCES else 4)
_, code = os.waitpid(child, 0)
expect("root with PID 1's credentials reading the keeper's file (0 = EACCES)",
       os.waitstatus_to_exitcode(code), 0)

# Measured, for DECISIONS: can root in this container shrink its bounding set? The kernel
# asks CAP_SETPCAP for that, which the compose file does not give.
libc = ctypes.CDLL(None, use_errno=True)
result = libc.prctl(24, ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0))
print("PR_CAPBSET_DROP as root in the container:",
      "allowed" if result == 0 else errno.errorcode.get(ctypes.get_errno()))

# (d) the root filesystem is read-only, also for root with every capability of the container.
for path in ("/app/x", "/etc/x", "/usr/local/bin/x"):
    try:
        with open(path, "w"):
            problems.append(f"{path} could be written")
    except OSError as error:
        expect(f"writing {path}", errno.errorcode.get(error.errno or 0), "EROFS")

if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
print("the process model holds")
PY

  # (e) a stop ends the container within 15 s with exit code 0.
  local start elapsed code
  start=$(date +%s)
  docker stop --time 30 "$container" >/dev/null
  elapsed=$(($(date +%s) - start))
  code=$(docker inspect --format '{{.State.ExitCode}}' "$container")
  echo "docker stop took ${elapsed}s, ExitCode $code"
  [ "$elapsed" -le 15 ] || fail "docker stop took ${elapsed}s"
  [ "$code" = 0 ] || fail "the container exited with $code"
}

case "${1:-}" in
  proof) proof "${2:?container name}" ;;
  *) fail "usage: two-check.sh proof <container>" ;;
esac
