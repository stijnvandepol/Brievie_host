#!/usr/bin/env bash
# Copy of two-check.sh (the checks of the two-container form, kept until the one-container
# plan replaces them in Task 6), plus the mode proof-one of Task 1 (below, before the dispatch).
# Checks of the two-container form, run on a CI runner against a running `brievie` container.
#
#   one-check.sh proof <container>   plan T1: the process model (spec S 3.3, 3.6); plan T3:
#                                    the keys and the environment per process (S 3.4, 3.5),
#                                    a second start, nothing of a key in any output
#   one-check.sh keys <container>    plan T3 only: the keys and environments of a running start
#   one-check.sh refusals <image>    plan T3: never a key over existing data (a database with
#                                    no vault and no back-up settings; no pgdata mount)
#   one-check.sh owners <image>      plan T4: volumes of the old form (uid 10001) re-owned per
#                                    process; a pass stopped halfway (EPERM on the documents
#                                    root) starts no service and is finished by the next start
#   one-check.sh parser <container>  plan T5: the parser runs with no key and no socket, the
#                                    filter works in the image, the api's uid gets answers
#   one-check.sh stack <container>   plan T6: on the compose stack, the documents tree shared
#                                    by its writers and the keeper, closed to Caddy and parser
#   one-check.sh scan <container>    plan T6: only intake reads the scan share (SCAN_GID)
#   one-check.sh proof <container>   runs on the real services since T6 (job two-stack): the
#                                    probes of T1 are gone
#   one-check.sh idle <container> <state>  plan T7: a refused or failed start stays up, idle,
#                                    unhealthy, without a restart (job two-update)
#
# What a process may do is read from /proc inside the container (`docker exec` as root, with
# the container's capabilities), or tried as that process's uid in a forked child, never
# taken from the image's own claims. Nothing here prints a key or a setting's value: names,
# modes, owners, counts and errno names only. Needs PLANTED_TOKEN and PLANTED_REST_PASSWORD
# (planted by the job on `docker run`; they reach the api and the keeper only).
set -euo pipefail

fail() {
  echo "one-check: $*" >&2
  exit 1
}

# A command line of a service (plan T6: the real services, no probe). A start that was
# refused or stopped runs none of them: every service idles in `sleep infinity`.
SERVICE_PATTERN='gunicorn|procrastinate|/usr/bin/caddy|publish-root|/app/deploy/brievie/parser|prepare_server'

proof() {
  local container=$1
  # Every assertion about a running process is made in one Python program inside the
  # container: /proc/<pid>/status of PID 1 (s6-svscan) and of every process of the
  # services (plan T6: the real ones, no probes), a key file of uid 10001 read as another uid
  # and with exactly PID 1's credentials (no s6-setuidgid: a forked child gives up what
  # `entry` gives up), and writes on the read-only root. SCAN_GID: intake's extra group.
  docker exec -i -e "SCAN_GID=${SCAN_GID:-}" "$container" /opt/venv/bin/python -I - <<'PY' || fail "the process model does not hold"
import ctypes
import errno
import os
import sys
import time

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402
from apps.installer.entry import SUPERVISOR_CAPABILITIES, drop_capabilities  # noqa: E402

SECRET = "/run/brievie/keys/keeper/backup_db_password"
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


def expect(what: str, got: object, want: object) -> None:
    if got != want:
        problems.append(f"{what}: {got!r}, expected {want!r}")


EXPECTED = ("api", "worker", "intake", "keeper", "caddy", "publish", "parser")


def service_of(argv: list[bytes], uid: int) -> str | None:
    """Which service a process is the main process of, by its command line and uid."""
    if argv[0] == b"/bin/sh" and argv[1:2] == [b"-c"]:
        return None  # a run script's shell, before it execs the service
    if uid == ids.API and any(a.endswith(b"gunicorn") for a in argv[:2]):
        return "api"
    if b"procrastinate" in argv:
        for name, queue in (("worker", b"pipeline"), ("intake", b"intake"), ("keeper", b"backup")):
            if queue in argv and uid == ids.PROCESSES[name].uid:
                return name
    if uid == ids.CADDY and argv[0] == b"/usr/bin/caddy":
        return "caddy"
    if uid == ids.CADDY and argv[:2] == [b"/bin/sh", b"/etc/caddy/publish-root.sh"]:
        return "publish"
    if uid == ids.PARSER and b"/app/deploy/brievie/parser" in argv:
        return "parser"
    if uid == ids.INTAKE and argv[0] == b"/bin/sleep":
        return "intake"  # idle: no scan folder
    return None


def services() -> dict[str, int]:
    """The main process (lowest pid) of each running service."""
    found: dict[str, int] = {}
    for pid in sorted(int(e) for e in os.listdir("/proc") if e.isdigit()):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
            with open(f"/proc/{pid}/status") as handle:
                uid = int(next(l for l in handle if l.startswith("Uid:")).split()[1])
        except (OSError, StopIteration):
            continue
        name = service_of(argv, uid)
        if name and name not in found:
            found[name] = pid
    return found


deadline = time.monotonic() + 300
while time.monotonic() < deadline and set(services()) != set(EXPECTED):
    time.sleep(2)
if set(services()) != set(EXPECTED):
    sys.exit(f"the services did not all start: {sorted(services())}")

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

# (b) every process in the supervisor's tree: a service's uid with exactly that row's groups
# (intake: plus the scan group when one is mounted), no capability, no_new_privs; root only
# as the supervisor is (s6 and the run scripts before they become their process). What
# `docker exec` starts (this check, the health check) has no parent in the container.
def in_supervisors_tree(pid: int) -> bool:
    seen = 0
    while pid not in (0, 1) and seen < 64:
        try:
            pid = int(status(pid)["PPid"])
        except (OSError, KeyError):
            return False
        seen += 1
    return pid == 1


scan = int(os.environ["SCAN_GID"]) if os.environ.get("SCAN_GID") else None
counted: dict[str, int] = {}
for pid in sorted(int(e) for e in os.listdir("/proc") if e.isdigit()):
    if pid == 1 or not in_supervisors_tree(pid):
        continue
    try:
        st = status(pid)
    except OSError:
        continue  # gone meanwhile
    uid = int(st["Uid"].split()[0])
    expect(f"pid {pid} uids", len(set(st["Uid"].split())), 1)
    expect(f"pid {pid} NoNewPrivs", st["NoNewPrivs"], "1")
    if uid == 0:
        for field in ("CapEff", "CapPrm"):
            if int(st[field], 16) & ~int(supervisor, 16):
                problems.append(f"root pid {pid} ({st['Name']}) {field} {st[field]}")
        counted["root"] = counted.get("root", 0) + 1
        continue
    rows = [n for n, r in ids.PROCESSES.items() if r.uid == uid and n != "entry"]
    groups = sorted(int(g) for g in st["Groups"].split())
    allowed = [sorted({ids.PROCESSES[n].gid, *ids.PROCESSES[n].groups}) for n in rows]
    if "intake" in rows and scan is not None:
        row = ids.PROCESSES["intake"]
        allowed.append(sorted({row.gid, *row.groups, scan}))
    if not rows or groups not in allowed:
        problems.append(f"pid {pid} ({st['Name']}): uid {uid} groups {groups}, allowed {allowed}")
    for field in ("CapEff", "CapPrm", "CapAmb", "CapInh"):
        expect(f"pid {pid} ({st['Name']}) {field}", st[field], "0" * 16)
    name = "/".join(rows)
    counted[name] = counted.get(name, 0) + 1
print("processes per uid:", counted)
for name, pid in sorted(services().items()):
    row = ids.PROCESSES[name]
    st = status(pid)
    print(f"{name}: pid {pid} Uid {st['Uid']} Gid {st['Gid']} Groups {st['Groups']}"
          f" CapEff {st['CapEff']} NoNewPrivs {st['NoNewPrivs']}")
    expect(f"{name} uid", st["Uid"].split(), [str(row.uid)] * 4)
    expect(f"{name} gid", st["Gid"].split(), [str(row.gid)] * 4)

# (c) a 0400 key file of uid 10001 (the keeper's) is closed to the api's and Caddy's uid, and
# to a root process with PID 1's credentials.
secret = os.stat(SECRET)
expect("secret owner", (secret.st_uid, secret.st_mode & 0o7777), (ids.KEEPER, 0o400))
for name in ("api", "caddy"):
    row = ids.PROCESSES[name]
    child = os.fork()
    if child == 0:
        try:
            os.setgroups([row.gid, *row.groups])
            os.setgid(row.gid)
            os.setuid(row.uid)
            with open(SECRET, "rb"):
                os._exit(1)
        except PermissionError:
            os._exit(0)
        except BaseException:
            os._exit(2)
    _, code = os.waitpid(child, 0)
    expect(f"{name} reading the keeper's key (0 = EACCES)", os.waitstatus_to_exitcode(code), 0)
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
expect("root with PID 1's credentials reading the keeper's key (0 = EACCES)",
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

  # (f) plan T3: the keys and the environment per process; nothing of a key in any output.
  keys "$container"
  # (h) plan T5: no key and no socket for the parser.
  parser "$container"
  .github/scripts/compose-secrets-check.sh two "$container"
  local before
  before=$(vault_digest "$container")

  # (e) a stop ends the container with exit code 0 (never 137, Docker's SIGKILL), well
  # within the grace of the user's file (stop_grace_period 70 s) for services at rest.
  local start elapsed code
  start=$(date +%s)
  docker stop --time 70 "$container" >/dev/null
  elapsed=$(($(date +%s) - start))
  code=$(docker inspect --format '{{.State.ExitCode}}' "$container")
  echo "docker stop took ${elapsed}s, ExitCode $code"
  [ "$elapsed" -le 30 ] || fail "docker stop took ${elapsed}s"
  [ "$code" = 0 ] || fail "the container exited with $code"

  # (g) a second start makes no new key and places the same ones again (the tmpfs is new).
  docker start "$container" >/dev/null
  wait_healthy "$container"
  keys "$container"
  [ "$(vault_digest "$container")" = "$before" ] || fail "the second start changed the vault"
  .github/scripts/compose-secrets-check.sh two "$container"
  echo "the second start made no new key"
}

parser() {
  local container=$1
  # In the container, as root: the selftest stands for the key step's child (root, before
  # the supervisor, `deny_sockets("all")`); then the parser's own process from /proc, its
  # directory, what its uid can read, and real requests from the api's uid and Caddy's.
  docker exec -i "$container" /opt/venv/bin/python -I /app/apps/common/nosocket.py --selftest \
    || fail "the socket filter does not hold for root in the image"
  docker exec -i "$container" /opt/venv/bin/python -I - <<'PY' || fail "the parser is not as spec S 5.1 says"
import errno
import io
import os
import stat
import subprocess
import sys
import time

sys.path.insert(0, "/app")
from apps import parser  # noqa: E402
from apps.common import ids  # noqa: E402

problems: list[str] = []


def expect(what: str, got: object, want: object) -> None:
    if got != want:
        problems.append(f"{what}: {got!r}, expected {want!r}")


def status(pid: int) -> dict[str, str]:
    fields = {}
    with open(f"/proc/{pid}/status") as handle:
        for line in handle:
            name, _, value = line.partition(":")
            fields[name] = value.strip()
    return fields


def parser_pids() -> list[int]:
    found = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
        except OSError:
            continue
        if b"/app/deploy/brievie/parser" in argv:
            found.append(int(entry))
    return found


deadline = time.monotonic() + 60
while time.monotonic() < deadline and not (
    parser_pids() and os.path.exists(parser.SOCKET) and os.path.exists(parser.STATE)
):
    time.sleep(1)
pids = parser_pids()
expect("parser processes", len(pids), 1)
for pid in pids:
    st = status(pid)
    print(f"parser: pid {pid} Uid {st['Uid']} Groups {st['Groups']} CapEff {st['CapEff']}"
          f" NoNewPrivs {st['NoNewPrivs']} Seccomp {st['Seccomp']}"
          f" filters {st.get('Seccomp_filters', '?')}")
    expect("parser uid", st["Uid"].split(), [str(ids.PARSER)] * 4)
    expect("parser gid", st["Gid"].split(), [str(ids.PARSER)] * 4)
    expect("parser groups", st["Groups"].split(), [str(ids.PARSER)])
    expect("parser CapEff", st["CapEff"], "0" * 16)
    expect("parser CapPrm", st["CapPrm"], "0" * 16)
    expect("parser NoNewPrivs", st["NoNewPrivs"], "1")
    # 2 = a seccomp filter is in force (Docker's own profile is one; the parser adds its own).
    expect("parser Seccomp", st["Seccomp"], "2")
    if "Seccomp_filters" in st:
        if int(st["Seccomp_filters"]) < 2:
            problems.append(f"parser has {st['Seccomp_filters']} filter(s); its own is missing")
with open(parser.STATE) as handle:
    expect("parser state", handle.read().strip(), parser.READY)

directory = os.lstat(os.path.dirname(parser.SOCKET))
expect("socket directory", (directory.st_uid, directory.st_gid, stat.S_IMODE(directory.st_mode)),
       (ids.PARSER, ids.PARSE_GID, 0o2750))
sock = os.lstat(parser.SOCKET)
expect("socket", (stat.S_ISSOCK(sock.st_mode), sock.st_uid, sock.st_gid, stat.S_IMODE(sock.st_mode)),
       (True, ids.PARSER, ids.PARSE_GID, 0o660))


def as_process(name: str, code: str) -> str:
    """`code` run by a fresh interpreter under `name`'s uid, gid and groups; its stdout."""
    row = ids.PROCESSES[name]

    def drop() -> None:
        os.setgroups([row.gid, *row.groups])
        os.setgid(row.gid)
        os.setuid(row.uid)

    done = subprocess.run(
        ["/opt/venv/bin/python", "-I", "-c", "import sys; sys.path.insert(0, '/app')\n" + code],
        preexec_fn=drop, capture_output=True, text=True, timeout=180,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "BRIEVIE_LAYOUT": "two"},
    )
    if done.returncode != 0:
        problems.append(f"{name}: exit {done.returncode}: {done.stderr.strip()[-400:]}")
    return done.stdout.strip()


# The parser's uid reads no key: every key directory is another uid's (0500), the vault root's.
key_files = ["/vault/master_key"] + [
    os.path.join(root, name) for root, _dirs, names in os.walk("/run/brievie/keys") for name in names
]
expect("key files found to try", len(key_files) > 5, True)
tried = as_process("parser", f"""
import errno
results = set()
for path in {key_files!r}:
    try:
        open(path, "rb").close()
        results.add("READ " + path)
    except OSError as error:
        results.add(errno.errorcode.get(error.errno, "?"))
print(" ".join(sorted(results)))
""")
print("the parser's uid opening key files:", tried)
expect("the parser's uid opening key files", tried, "EACCES")

# The parser is undumpable (PR #74 review, M1): its own uid, as a child taken over by a file
# would be, may not list its descriptors (every request's files), open one, read its
# environment or attach to it. One child at a time, so no sibling is there to look into.
for pid in pids:
    looked = as_process("parser", f"""
import ctypes, errno, os
def tried(action):
    try:
        action()
        return "OPENED"
    except OSError as error:
        return errno.errorcode.get(error.errno, "?")
fd = tried(lambda: os.listdir("/proc/{pid}/fd"))
fd0 = tried(lambda: open("/proc/{pid}/fd/0", "rb").close())
environ = tried(lambda: open("/proc/{pid}/environ", "rb").close())
libc = ctypes.CDLL(None, use_errno=True)
ptrace = "ATTACHED" if libc.ptrace(16, {pid}, None, None) == 0 else errno.errorcode.get(ctypes.get_errno(), "?")
print(fd, fd0, environ, ptrace)
""")
    print("the parser's uid looking into the parser:", looked)
    expect("the parser's uid looking into the parser", looked, "EACCES EACCES EACCES EPERM")
    expect("the parser's environ is root's (undumpable)", os.stat(f"/proc/{pid}/environ").st_uid, 0)

# One child at a time (PR #74 review, M1): two renders asked at once by the api's uid both
# answer, and the parser never has more than one child meanwhile (sampled from /proc).
import threading  # noqa: E402

both: list[str] = []
asking = threading.Thread(target=lambda: both.append(as_process("api", """
import io, threading
import pypdfium2
from apps.intake import sandbox
document = pypdfium2.PdfDocument.new()
for _ in range(20):
    document.new_page(595, 842)
pdf = io.BytesIO()
document.save(pdf)
answers = []
def render():
    answers.append(len(sandbox.render(pdf.getvalue(), kind="pdf", max_pages=30, timeout=120)))
threads = [threading.Thread(target=render) for _ in range(2)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join()
print(" ".join(str(n) for n in sorted(answers)))
""")))
asking.start()
most = 0
while asking.is_alive():
    children = 0
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[1]) in pids:
            children += 1
    most = max(most, children)
    time.sleep(0.02)
asking.join()
print("two renders at once:", both, "most children of the parser at a time:", most)
expect("two renders at once", both, ["20 20"])
expect("most children of the parser at a time", most, 1)

# The api's uid (group parse) gets real answers: a count, a render and Tesseract's text.
answers = as_process("api", """
import io
import pypdfium2
from PIL import Image, ImageDraw, ImageFont
from apps.intake import sandbox
document = pypdfium2.PdfDocument.new()
document.new_page(595, 842)
document.new_page(595, 842)
pdf = io.BytesIO()
document.save(pdf)
picture = Image.new("RGB", (1600, 300), "white")
ImageDraw.Draw(picture).text((60, 100), "Betaal 3 december 2026", font=ImageFont.load_default(size=64), fill="black")
jpeg = io.BytesIO()
picture.save(jpeg, "JPEG", quality=90)
count = sandbox.count_pdf_pages(pdf.getvalue(), timeout=30)
pages = sandbox.render(pdf.getvalue(), kind="pdf", max_pages=30, timeout=60)
text = sandbox.read_text(jpeg.getvalue(), timeout=60)
try:
    sandbox.count_pdf_pages(b"%PDF-1.7 broken", timeout=30)
    broken = "read"
except sandbox.IsolationError as error:
    broken = str(error)
print(count, len(pages), "december" in text, broken)
""")
print("the api's uid asking the parser:", answers)
expect("count, pages, OCR, a broken file", answers, "2 2 True file_unreadable")

# Caddy's uid (no group parse) cannot open the socket: unavailable, never an answer.
refused = as_process("caddy", """
from apps.intake import sandbox
try:
    sandbox.count_pdf_pages(b"%PDF", timeout=10)
    print("answered")
except sandbox.ParserUnavailableError:
    print("unavailable")
""")
expect("Caddy's uid asking the parser", refused, "unavailable")

# Tesseract is undumpable while it reads a page (re-review of PR #74, N1): it may be run but
# not read by its uid, so the kernel leaves it undumpable after the exec. Sampled from /proc
# during real OCR requests: its environ belongs to root, as the server's does.
import signal  # noqa: E402

reading = threading.Thread(target=lambda: as_process("api", """
import io
from PIL import Image, ImageDraw, ImageFont
from apps.intake import sandbox
picture = Image.new("RGB", (2400, 3400), "white")
draw = ImageDraw.Draw(picture)
font = ImageFont.load_default(size=40)
for row in range(60):
    draw.text((60, 40 + row * 55), f"Regel {row} van een lange brief met veel woorden erin", font=font, fill="black")
jpeg = io.BytesIO()
picture.save(jpeg, "JPEG", quality=90)
for _ in range(3):
    sandbox.read_text(jpeg.getvalue(), timeout=120)
"""))
reading.start()
owners: set[int] = set()
while reading.is_alive():
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
            if not argv[0].endswith(b"tesseract"):
                continue
            owners.add(os.stat(f"/proc/{entry}/environ").st_uid)
        except OSError:
            continue
    time.sleep(0.005)
reading.join()
print("owners of a running Tesseract's environ:", sorted(owners))
expect("Tesseract was seen running", bool(owners), True)
expect("owners of a running Tesseract's environ (undumpable)", owners, {0} if owners else set())

# A filtered child of the parser's uid cannot signal the server (N1): signal 0 (harmless)
# from a process that installed the children's filter is refused; the same call without
# the filter is allowed, so the refusal is the filter's.
for pid in parser_pids():
    signalled = as_process("parser", f"""
import os
from apps.common import nosocket
def tried():
    try:
        os.kill({pid}, 0)
        return "SENT"
    except PermissionError:
        return "EPERM"
before = tried()
nosocket.deny_sockets("all")
print(before, tried())
""")
    print("the parser's uid signalling the server, without and with the filter:", signalled)
    expect("signal 0 to the server, without and with the children's filter", signalled, "SENT EPERM")

# The parser's filter in its children, measured by behaviour: the selftest under its uid.
selftest = as_process("parser", """
from apps.common import nosocket
print(" ".join(nosocket.selftest()) or "ok")
""")
expect("the selftest as the parser's uid", selftest, "ok")

# A process of the parser's uid that outlived its server (N1) is gone after the parser
# starts again: a stray of that uid, then the server killed as an OOM kill would; s6 starts
# it again, and its run script ends the stray (as root) before the new server serves.
def drop_to_parser() -> None:
    row = ids.PROCESSES["parser"]
    os.setgroups([row.gid])
    os.setgid(row.gid)
    os.setuid(row.uid)


stray = subprocess.Popen(["/bin/sleep", "600"], preexec_fn=drop_to_parser)
old_servers = parser_pids()
expect("one server before the restart", len(old_servers), 1)
for pid in old_servers:
    os.kill(pid, signal.SIGKILL)
try:
    code = stray.wait(timeout=60)
except subprocess.TimeoutExpired:
    stray.kill()
    code = stray.wait()
    problems.append("the stray of the parser's uid outlived the parser's restart")
print("the stray of the parser's uid ended with", code)
expect("the stray ended by SIGKILL", code, -signal.SIGKILL)


def new_servers() -> list[int]:
    found = []
    for pid in parser_pids():
        try:
            if pid not in old_servers and status(pid)["Uid"].split()[0] == str(ids.PARSER):
                found.append(pid)
        except (OSError, KeyError):
            continue
    return found


deadline = time.monotonic() + 60
while time.monotonic() < deadline and not new_servers():
    time.sleep(0.5)
expect("a new server after the restart", len(new_servers()), 1)
again = as_process("api", """
import time
from apps.intake import sandbox
for _ in range(60):
    try:
        sandbox.count_pdf_pages(b"%PDF-1.7 broken", timeout=30)
        print("read")
        break
    except sandbox.ParserUnavailableError:
        time.sleep(1)
    except sandbox.IsolationError as error:
        print(str(error) or "isolation")
        break
else:
    print("unavailable")
""")
expect("the restarted parser answers", again, "file_unreadable")

if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
print("the parser holds: no key, no socket, answers for the parse group only")
PY
}

keys() {
  local container=$1
  # Every assertion in one Python program inside the container. A process's view is tried in
  # a forked child that takes that process's uid, gid and groups (the container's root may;
  # the child then holds no capability), so "may not read" is the kernel's answer.
  docker exec -i -e "PLANTED_TOKEN=${PLANTED_TOKEN:?}" \
    -e "PLANTED_REST_PASSWORD=${PLANTED_REST_PASSWORD:?}" "$container" \
    /opt/venv/bin/python -I - <<'PY' || fail "the keys or the environments per process do not hold"
import errno
import os
import stat
import sys
import time

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402
from apps.installer import entry, placement  # noqa: E402

PLANTED = {"api": os.environ["PLANTED_TOKEN"], "keeper": os.environ["PLANTED_REST_PASSWORD"]}
problems: list[str] = []


def expect(what: str, got: object, want: object) -> None:
    if got != want:
        problems.append(f"{what}: {got!r}, expected {want!r}")


def owner_mode(path: str) -> tuple[int, int, int]:
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        problems.append(f"{path} is a link")
    return info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)


def as_process(name: str, action) -> int:
    """Runs `action` in a child with the uid, gid and groups of process `name`; its result
    (an int below 256) is the child's exit code."""
    row = ids.PROCESSES[name]
    child = os.fork()
    if child == 0:
        try:
            os.setgroups([row.gid, *row.groups])
            os.setgid(row.gid)
            os.setuid(row.uid)
            code = action()
        except BaseException:
            code = 250
        os._exit(code)
    _, status = os.waitpid(child, 0)
    return os.waitstatus_to_exitcode(status)


def opened(path: str, *, directory: bool = False) -> int:
    """0 when `path` opens (a directory: lists), else the errno (EACCES, ...)."""
    try:
        if directory:
            os.listdir(path)
        else:
            with open(path, "rb") as handle:
                handle.read(1)
        return 0
    except OSError as error:
        return error.errno or 255


EXPECTED = ("api", "worker", "intake", "keeper", "caddy", "publish", "parser")


def service_of(argv: list[bytes], uid: int) -> str | None:
    """Which service a process is the main process of, by its command line and uid."""
    if argv[0] == b"/bin/sh" and argv[1:2] == [b"-c"]:
        return None  # a run script's shell, before it execs the service
    if uid == ids.API and any(a.endswith(b"gunicorn") for a in argv[:2]):
        return "api"
    if b"procrastinate" in argv:
        for name, queue in (("worker", b"pipeline"), ("intake", b"intake"), ("keeper", b"backup")):
            if queue in argv and uid == ids.PROCESSES[name].uid:
                return name
    if uid == ids.CADDY and argv[0] == b"/usr/bin/caddy":
        return "caddy"
    if uid == ids.CADDY and argv[:2] == [b"/bin/sh", b"/etc/caddy/publish-root.sh"]:
        return "publish"
    if uid == ids.PARSER and b"/app/deploy/brievie/parser" in argv:
        return "parser"
    if uid == ids.INTAKE and argv[0] == b"/bin/sleep":
        return "intake"  # idle: no scan folder
    return None


def services() -> dict[str, int]:
    """The main process (lowest pid) of each running service."""
    found: dict[str, int] = {}
    for pid in sorted(int(e) for e in os.listdir("/proc") if e.isdigit()):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
            with open(f"/proc/{pid}/status") as handle:
                uid = int(next(l for l in handle if l.startswith("Uid:")).split()[1])
        except (OSError, StopIteration):
            continue
        name = service_of(argv, uid)
        if name and name not in found:
            found[name] = pid
    return found


deadline = time.monotonic() + 300
while time.monotonic() < deadline and set(services()) != set(EXPECTED):
    time.sleep(2)
if set(services()) != set(EXPECTED):
    sys.exit(f"the services did not all start: {sorted(services())}")

expect("state", entry.read_state(), entry.READY)

# The vault: root's, 0700, the eight files 0400; PostgreSQL's password for uid 999.
expect("vault", owner_mode("/vault"), (0, 0, 0o700))
expect("vault files", sorted(os.listdir("/vault")), sorted(placement.VAULT_NAMES))
for name in placement.VAULT_NAMES:
    expect(f"vault {name}", owner_mode(f"/vault/{name}"), (0, 0, 0o400))
expect("postgres password", owner_mode("/out/postgres/postgres_password")[0::2], (999, 0o400))

# The keys in memory: per process exactly its files, 0400 and 0500, owner that process.
root = str(placement.KEYS_ROOT)
expect("keys root", owner_mode(root), (0, 0, 0o711))
expect("key directories", sorted(os.listdir(root)), sorted(placement.PROCESS_FILES))
for process, names in placement.PROCESS_FILES.items():
    row = ids.PROCESSES[process]
    expect(f"{process} directory", owner_mode(f"{root}/{process}"), (row.uid, row.gid, 0o500))
    expect(f"{process} files", sorted(os.listdir(f"{root}/{process}")), sorted(names))
    for name in names:
        expect(f"{process}/{name}", owner_mode(f"{root}/{process}/{name}"), (row.uid, row.gid, 0o400))
print("keys:", {p: len(n) for p, n in placement.PROCESS_FILES.items()})

# The environments: root's alone.
expect("environment directory", owner_mode(str(entry.ENV_ROOT)), (0, 0, 0o700))
for process in placement.PROCESS_FILES:
    expect(f"{process} environment file", owner_mode(f"{entry.ENV_ROOT}/{process}"), (0, 0, 0o400))

# What each process may open, tried as that process.
for process, names in placement.PROCESS_FILES.items():
    uid = ids.PROCESSES[process].uid
    for name in names:
        path = f"{root}/{process}/{name}"
        expect(f"{process} reads its {name}", as_process(process, lambda p=path: opened(p)), 0)
    for other, other_names in placement.PROCESS_FILES.items():
        if ids.PROCESSES[other].uid == uid:
            continue
        expect(f"{process} lists {other}'s keys",
               as_process(process, lambda o=other: opened(f"{root}/{o}", directory=True)),
               errno.EACCES)
        for name in other_names:
            path = f"{root}/{other}/{name}"
            expect(f"{process} reads {other}'s {name}",
                   as_process(process, lambda p=path: opened(p)), errno.EACCES)
    for path in ("/vault", str(entry.ENV_ROOT)):
        expect(f"{process} lists {path}",
               as_process(process, lambda p=path: opened(p, directory=True)), errno.EACCES)
    for path in ("/vault/master_key", f"{entry.ENV_ROOT}/{process}"):
        expect(f"{process} reads {path}", as_process(process, lambda p=path: opened(p)),
               errno.EACCES)
print("each process reads its own keys and nothing of another's, the vault or the environments")

# Each process's environment file: only its names; the planted values only where they
# belong. The file is what run-as gives the process (it replaces the whole environment).
for name in sorted(placement.PROCESS_FILES):
    found = entry.read_environment(name)
    allowed = entry.allowed_names(name)
    if not set(found) <= allowed:
        problems.append(f"{name}'s environment file holds {sorted(set(found) - allowed)}")
    for holder, value in PLANTED.items():
        expect(f"the planted value of {holder} in {name}'s environment file",
               value in found.values(), holder == name)

# Each running service's environment: only its names, read as its own uid; another uid may
# not read it. A Django process and the parser make themselves undumpable
# (apps.common.hardening; measured: the api, the worker, the keeper and the parser): then not
# even its own uid reads it, which is checked instead (its environment file above is what it
# was given).
for name, pid in sorted(services().items()):
    read_end, write_end = os.pipe()

    def environment(pid: int = pid, write_end: int = write_end) -> int:
        try:
            with open(f"/proc/{pid}/environ", "rb") as handle:
                os.write(write_end, handle.read())
        except PermissionError:
            return 13
        return 0

    code = as_process(name, environment)
    os.close(write_end)
    data = b""
    while chunk := os.read(read_end, 65536):
        data += chunk
    os.close(read_end)
    if code == 13:
        expect(f"{name} is undumpable (its environ is root's)", os.stat(f"/proc/{pid}/environ").st_uid, 0)
        print(f"{name}: undumpable, its environment is unreadable even to its own uid")
        continue
    expect(f"{name} reads its own environment", code, 0)
    found = dict(e.decode().partition("=")[::2] for e in data.split(b"\0") if e)
    # A run script that chains two commands does so in `sh -c` (dash), which hands its
    # working directory on as PWD: the shell's, never a setting of the container.
    allowed = entry.allowed_names(name) | {"PWD"}
    if not set(found) <= allowed:
        problems.append(f"{name}'s environment holds {sorted(set(found) - allowed)}")
    if found.get("PWD", "/app") != "/app":
        problems.append(f"{name}'s PWD is not the run script's working directory")
    for holder, value in PLANTED.items():
        expect(f"the planted value of {holder} in {name}'s environment",
               value in found.values(), holder == name)
    print(f"{name}: {len(found)} variables, all on its list")
    if name != "parser":
        expect(f"parser reads {name}'s environment",
               as_process("parser", lambda pid=pid: opened(f"/proc/{pid}/environ")) in
               (errno.EACCES, errno.EPERM), True)

# The supervisor: PATH and its own settings only; s6's copy of its environment likewise
# (s6-overlay adds PWD, the working directory, to that copy itself; measured).
SUPERVISOR_NAMES = {"PATH", "PWD"}
with open("/proc/1/environ", "rb") as handle:
    names = {e.split(b"=", 1)[0].decode() for e in handle.read().split(b"\0") if e}
outside = sorted(n for n in names if n not in SUPERVISOR_NAMES and not n.startswith("S6_"))
expect("PID 1's environment beyond PATH, PWD and S6_*", outside, [])
copy = "/run/s6/container_environment"
if os.path.isdir(copy):
    outside = sorted(
        n for n in os.listdir(copy) if n not in SUPERVISOR_NAMES and not n.startswith("S6_")
    )
    expect("s6's copy of the environment beyond PATH, PWD and S6_*", outside, [])

if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
print("the keys and the environments hold")
PY
}

# A digest per vault file, to compare two starts; never printed (a digest is no key, but
# nothing of the vault goes to the log at all).
vault_digest() {
  docker exec "$1" sh -c 'cd /vault && sha256sum postgres_password owner_password app_password backup_db_password secret_key installation_id backup_password master_key' | sha256sum | cut -d' ' -f1
}

# One start of <image> as the user's file starts it, with fresh volumes named <prefix>-*;
# "$@" are extra docker run options (the pgdata mount or not).
start_like_the_file() {
  local name=$1 image=$2
  shift 2
  docker run --detach --name "$name" --read-only \
    --tmpfs /run:exec,mode=0755 --tmpfs /tmp:mode=1777 \
    --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER \
    --cap-add SETUID --cap-add SETGID --cap-add KILL \
    --security-opt no-new-privileges:true \
    --env BRIEVIE_COMPOSE_REVISION=2 \
    --volume "$name-secrets:/vault" \
    --volume "$name-secrets-postgres:/out/postgres" \
    --volume "$name-documents:/data/documents" \
    --volume "$name-backup-config:/data/backup-config" \
    "$@" "$image" >/dev/null
}

# Waits for /run/brievie/state, then asserts the refusal: the state, the Dutch sentence in
# the log, an empty vault, no key placed, the container up (no restart loop) and idle.
expect_refusal() {
  local name=$1 code=$2 sentence=$3 state=""
  for _ in $(seq 1 60); do
    state=$(docker exec "$name" cat /run/brievie/state 2>/dev/null || true)
    [ -n "$state" ] && break
    sleep 1
  done
  [ "$state" = "refused:$code" ] || fail "$name: state '$state', expected refused:$code"
  # The state file can appear a moment before the container's log shows the sentence.
  said=no
  for _ in $(seq 1 15); do
    # Read whole first: `grep -q` stops at the first match and the pipe's writer would fail.
    if grep -qF "$sentence" <<<"$(docker logs "$name" 2>&1)"; then said=yes && break; fi
    sleep 1
  done
  [ "$said" = yes ] || fail "$name: the log does not say why"
  [ -z "$(docker exec "$name" ls -A /vault)" ] || fail "$name: a key was made"
  if docker exec "$name" test -e /run/brievie/keys; then fail "$name: keys were placed"; fi
  sleep 5
  [ "$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' "$name")" = "running 0" ] ||
    fail "$name: not up, or restarted"
  if docker exec "$name" sh -c 'for f in /proc/[0-9]*/cmdline; do tr "\0" " " <"$f" 2>/dev/null; echo; done' |
    grep -qE "$SERVICE_PATTERN"; then
    fail "$name: a service started after a refusal"
  fi
  echo "$name: refused:$code, nothing made, idle"
}

refusals() {
  local image=$1
  # A database exists (PG_VERSION where postgres:18 keeps it), the vault and the back-up's
  # settings are empty: a lost `secrets` volume. Never a new master key over it.
  docker run --rm --user 0 --network none --entrypoint sh \
    --volume two-refuse-pgdata:/p "$image" \
    -c 'mkdir -p /p/18/docker && echo 18 > /p/18/docker/PG_VERSION'
  start_like_the_file two-refuse "$image" --volume two-refuse-pgdata:/var/lib/postgresql:ro
  expect_refusal two-refuse data_without_keys "Er zijn al gegevens, maar de sleutels ontbreken."
  # A file without the pgdata line: the start cannot see a database, so it makes nothing.
  start_like_the_file two-nopg "$image"
  expect_refusal two-nopg pgdata_not_mounted "'pgdata:/var/lib/postgresql' terug in de regel volumes"
}

# --- plan T4: the owners of the volumes ---------------------------------------------------

OWNER_VOLUMES="documents authority backup-config caddy-data update-backup backup secrets"

# Plan T7: the check runs as `init` before the ownership pass and needs PostgreSQL, so the
# proof starts one beside the image, as the user's file does (it restarts until the first
# start wrote its password).
owners_postgres() {
  docker network inspect two-owners >/dev/null 2>&1 || docker network create two-owners >/dev/null
  if ! docker inspect two-owners-pg >/dev/null 2>&1; then
    docker run --detach --name two-owners-pg --network two-owners --network-alias postgres \
      --restart unless-stopped \
      --env POSTGRES_PASSWORD_FILE=/run/brievie/postgres_password \
      --volume two-owners-pgdata:/var/lib/postgresql \
      --volume two-owners-secrets-postgres:/run/brievie:ro \
      postgres:18 >/dev/null
  fi
}

owners_start() {
  owners_postgres
  start_like_the_file two-owners "$1" \
    --network two-owners --env BRIEVIE_HOSTNAME=localhost \
    --volume two-owners-pgdata:/var/lib/postgresql:ro \
    --volume two-owners-authority:/data/authority \
    --volume two-owners-caddy-data:/caddy-data \
    --volume two-owners-update-backup:/update-backup \
    --volume two-owners-backup:/backup
}

# Up to five minutes: a first start migrates an empty database before it says `ready`.
wait_state() {
  local name=$1 want=$2 state=""
  for _ in $(seq 1 300); do
    state=$(docker exec "$name" cat /run/brievie/state 2>/dev/null || true)
    [ "$state" = "$want" ] && return 0
    sleep 1
  done
  fail "$name: state '$state', expected $want"
}

# Every entry of the volumes as `uid:gid mode type links path -> target`, read by root in a
# helper container (read-only mounts, no network).
owners_listing() {
  local image=$1 mounts=() volume
  for volume in $OWNER_VOLUMES; do
    mounts+=(--volume "two-owners-$volume:/v/$volume:ro")
  done
  docker run --rm --user 0 --network none --entrypoint find "${mounts[@]}" "$image" /v \
    -mindepth 1 -printf '%U:%G %m %y %n %p -> %l\n'
}

# The volumes as the old form leaves them: everything 10001 (Caddy's data root's), owner-only
# modes, plus what the pass must leave alone: links out of the volume, a hard link, a fifo.
owners_fill_old_form() {
  local image=$1 mounts=() volume
  for volume in $OWNER_VOLUMES; do
    mounts+=(--volume "two-owners-$volume:/v/$volume")
  done
  docker run --rm --user 0 --network none --entrypoint sh "${mounts[@]}" "$image" -euc '
    D=/v/documents A=/v/authority B=/v/backup-config C=/v/caddy-data U=/v/update-backup K=/v/backup
    for w in 1 2 3; do for d in $(seq 1 50); do
      mkdir -p "$D/ws$w/doc$d"
      for p in 1 2 3 4; do printf sealed > "$D/ws$w/doc$d/$p.page"; done
    done; done
    mkdir -p "$D/exports/x" && printf sealed > "$D/exports/x/e.sealed"
    printf twice > "$D/ws1/twice" && ln "$D/ws1/twice" "$D/ws2/twice"
    mkfifo "$D/ws1/pipe"
    printf marked > "$D/ws1/marked"
    ln -s /backup/keep "$D/ws1/to-backup-file"
    ln -s /backup "$D/to-backup-dir"
    printf crt > "$A/root.crt" && printf key > "$A/root.key"
    printf manifest > "$B/manifest"
    mkdir -p "$C/caddy/pki/authorities/local"
    printf key > "$C/caddy/pki/authorities/local/root.key" && printf tool > "$C/caddy/tool"
    mkdir -p "$U/restic/data" && printf config > "$U/restic/config"
    printf keep > "$K/keep"
    chown -R 10001:10001 "$D" "$A" "$B" "$U" "$K"
    chown -R 0:0 "$C"
    # Five digits: GNU chmod keeps the setgid bit of a directory for a four-digit mode.
    find "$D" -type d -exec chmod 00755 {} +
    find "$D" -type f -exec chmod 0600 {} +
    chmod 4755 "$D/ws1/marked"
    chmod 00700 "$A" && chmod 0600 "$A/root.crt" "$A/root.key"
    chmod 00755 "$C" && chmod 6755 "$C/caddy/tool" && chmod 0600 "$C/caddy/pki/authorities/local/root.key"
    chmod 00755 "$U" "$U/restic" "$U/restic/data"
    chmod 00750 "$K" && chmod 0600 "$K/keep"
  '
}

# Compares the listing with the rules of spec S 7.3. `stopped`: the documents root is still
# the old form's, everything below it already the new one's.
owners_expect() {
  local image=$1 phase=$2
  owners_listing "$image" | PHASE=$phase python3 -c '
import os
import sys

PHASE = os.environ["PHASE"]
API, CADDY, KEEPER, DATA, AUTHORITY = 10002, 10005, 10001, 10010, 10013
problems = []


def want(path, owner, mode=None):
    got_owner, got_mode = entries[path][0], entries[path][1]
    if got_owner != owner or (mode is not None and got_mode != mode):
        problems.append(f"{path}: {got_owner} {got_mode}, expected {owner} {mode or ...}")


entries = {}
for line in sys.stdin:
    left, _, target = line.rstrip("\n").partition(" -> ")
    owner, mode, kind, links, path = left.split(" ", 4)
    entries[path] = (owner, mode, kind, int(links), target)

for path, (owner, mode, kind, links, target) in sorted(entries.items()):
    volume = path.split("/")[2]
    top = path.count("/") == 2
    if volume == "documents":
        if top and PHASE == "stopped":
            want(path, f"{KEEPER}:{KEEPER}", "755")
        elif kind == "d":
            want(path, f"{API}:{DATA}", "2770")
        elif kind == "f" and links == 1:
            want(path, f"{API}:{DATA}", "660")
        elif kind == "f":
            want(path, f"{KEEPER}:{KEEPER}", "600")  # a hard link: left alone
        elif kind == "l":
            if target not in ("/backup/keep", "/backup"):
                problems.append(f"{path}: a link now points to {target}")
        elif kind == "p":
            want(path, f"{KEEPER}:{KEEPER}")
        else:
            problems.append(f"{path}: unexpected type {kind}")
    elif volume == "authority":
        want(path, f"{CADDY}:{AUTHORITY}", "2750" if kind == "d" else "640")
    elif volume in ("backup-config", "update-backup"):
        want(path, f"{KEEPER}:{KEEPER}", "700" if kind == "d" else None)
    elif volume == "caddy-data":
        modes = {"/v/caddy-data/caddy/tool": "755", "/v/caddy-data/caddy/pki/authorities/local/root.key": "600"}
        want(path, f"{CADDY}:{CADDY}", "700" if kind == "d" else modes.get(path))
    elif volume == "backup":
        want(path, f"{KEEPER}:{KEEPER}", "750" if kind == "d" else "600")
    elif volume == "secrets":
        want(path, "0:0", "700" if kind == "d" else "400")

for needed in ("/v/documents/ws1/to-backup-file", "/v/documents/ws1/pipe", "/v/backup/keep"):
    if needed not in entries:
        problems.append(f"{needed} is gone")
if len([p for p in entries if p.endswith(".page")]) != 600:
    problems.append("a page file is gone")
if problems:
    print("\n".join(problems[:40]), file=sys.stderr)
    sys.exit(1)
print(f"owners ({PHASE}): {len(entries)} entries as the rules say")
' || fail "the owners do not hold ($phase)"
}

# The volumes and the root as the docker host sees them: `chattr` needs the host's root.
documents_root() {
  docker volume inspect --format '{{.Mountpoint}}' two-owners-documents
}

# How many processes of a service run (the first may be init-migrate's prepare_server).
owners_running_services() {
  docker exec "$1" sh -c 'for f in /proc/[0-9]*/cmdline; do tr "\0" " " <"$f" 2>/dev/null; echo; done' |
    grep -cE "$SERVICE_PATTERN" || true
}

owners() {
  local image=$1 last
  # 1. A first start makes the keys (the volumes are empty: a fresh install).
  owners_start "$image"
  wait_state two-owners ready
  docker rm --force two-owners >/dev/null
  # 2. The volumes as the old form leaves them, and a documents root the kernel refuses to
  #    re-own: the pass changes everything below it (bottom-up) and stops at the root, as a
  #    power cut just before the last step would. EPERM stands in for the power cut.
  owners_fill_old_form "$image"
  sudo chattr +i "$(documents_root)"
  owners_start "$image"
  wait_state two-owners failed:ownership
  grep -qF "ownership stopped (EPERM)" <<<"$(docker logs two-owners 2>&1)" ||
    fail "two-owners: the log does not say the pass stopped"
  sleep 5
  [ "$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' two-owners)" = "running 0" ] ||
    fail "two-owners: not up, or restarted"
  [ "$(owners_running_services two-owners)" = "0" ] || fail "two-owners: a service started"
  docker rm --force two-owners >/dev/null
  owners_expect "$image" stopped
  # 3. The next start finishes the pass, root last, and starts the services.
  sudo chattr -i "$(documents_root)"
  owners_start "$image"
  wait_state two-owners ready
  owners_expect "$image" done
  for _ in $(seq 1 60); do
    [ "$(owners_running_services two-owners)" != "0" ] && break
    sleep 1
  done
  [ "$(owners_running_services two-owners)" != "0" ] || fail "two-owners: no service started"
  docker rm --force two-owners >/dev/null
  # 4. Every root right: the next start walks nothing.
  owners_start "$image"
  wait_state two-owners ready
  last=$(docker logs two-owners 2>&1 | grep -F "brievie entry: ownership:" | tail -n 1 || true)
  [ "$last" = "brievie entry: ownership: 0 changed, 6 volumes already right, 0 left alone" ] ||
    fail "two-owners: a third start changed something: $last"
  owners_expect "$image" done
  echo "two-owners: re-owned, a stopped pass finished by the next start, the third a no-op"
}

# --- plan T7: a start that stays up, idle ------------------------------------------------------

# A start refused or failed after its keys (the gate in the check, a failed back-up or
# migration): the state, the container up without a restart, no service running, the health
# check failing. Up to ten minutes for the state: an update makes its back-up first.
idle() {
  local container=$1 want=$2 state=""
  for _ in $(seq 1 600); do
    state=$(docker exec "$container" cat /run/brievie/state 2>/dev/null || true)
    [ "$state" = "$want" ] && break
    sleep 1
  done
  [ "$state" = "$want" ] || fail "$container: state '$state', expected $want"
  sleep 5
  [ "$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' "$container")" = "running 0" ] ||
    fail "$container: not up, or restarted"
  if docker exec "$container" sh -c 'for f in /proc/[0-9]*/cmdline; do tr "\0" " " <"$f" 2>/dev/null; echo; done' |
    grep -qE "$SERVICE_PATTERN"; then
    fail "$container: a service runs after $want"
  fi
  if docker exec "$container" /app/deploy/brievie/health >/dev/null; then
    fail "$container: healthy after $want"
  fi
  echo "$container: $want, up, idle, unhealthy"
}

# --- plan T6: the services on the compose stack --------------------------------------------

# Waits until Docker calls the container healthy (its own HEALTHCHECK: the api through its
# socket, asked as Caddy).
wait_healthy() {
  local container=$1 health=""
  for _ in $(seq 1 150); do
    health=$(docker inspect --format '{{.State.Health.Status}}' "$container")
    [ "$health" = healthy ] && return 0
    sleep 2
  done
  fail "$container: health '$health' after 300 s"
}

stack() {
  local container=$1
  # The documents tree (spec S 3.3): owner api, group data, 2770; its three writers and the
  # keeper share it through the group with umask 0007. A file the worker's uid writes, as
  # the worker does, is read by the keeper's and the api's; Caddy's and the parser's uid
  # cannot even enter the tree.
  docker exec -i "$container" /opt/venv/bin/python -I - <<'PY' || fail "the documents tree is not as spec S 3.3 says"
import errno
import os
import stat
import sys

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402

ROOT = "/data/documents"
NAME = f"{ROOT}/one-check-{os.getpid()}"
problems: list[str] = []


def as_process(name: str, action) -> int:
    row = ids.PROCESSES[name]
    child = os.fork()
    if child == 0:
        try:
            os.setgroups([row.gid, *row.groups])
            os.setgid(row.gid)
            os.setuid(row.uid)
            os.umask(0o007)
            code = action()
        except OSError as error:
            code = 100 + (error.errno or 0) if (error.errno or 0) < 100 else 99
        except BaseException:
            code = 250
        os._exit(code)
    _, status = os.waitpid(child, 0)
    return os.waitstatus_to_exitcode(status)


def write() -> int:
    handle = os.open(NAME, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    os.write(handle, b"one-check\n")
    os.close(handle)
    return 0


def read() -> int:
    with open(NAME, "rb") as handle:
        return 0 if handle.read() == b"one-check\n" else 1


tree = os.lstat(ROOT)
print("documents:", tree.st_uid, tree.st_gid, oct(stat.S_IMODE(tree.st_mode)))
if (tree.st_uid, tree.st_gid, stat.S_IMODE(tree.st_mode)) != (ids.API, ids.DATA_GID, 0o2770):
    problems.append("the documents root is not api:data 2770")
if as_process("worker", write) != 0:
    problems.append("the worker's uid cannot write in the documents tree")
else:
    info = os.lstat(NAME)
    print("a file of the worker:", info.st_uid, info.st_gid, oct(stat.S_IMODE(info.st_mode)))
    if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (ids.WORKER, ids.DATA_GID, 0o660):
        problems.append("the worker's file is not worker:data 0660")
    for name in ("keeper", "api", "intake"):
        if as_process(name, read) != 0:
            problems.append(f"{name} cannot read the worker's file")
    for name in ("caddy", "parser", "publish", "init"):
        if as_process(name, read) != 100 + errno.EACCES:
            problems.append(f"{name} is not refused the worker's file")
    os.unlink(NAME)
if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
print("the documents tree: shared by its writers and the keeper, closed to the others")
PY
}

scan() {
  local container=$1
  # Only intake has the share's group (spec S 8): the api, the worker, Caddy and the parser
  # cannot read the share, the running intake process can. Each read is tried with the
  # groups that process really runs with (/proc), not the table's.
  docker exec -i -e "SCAN_GID=${SCAN_GID:?}" "$container" /opt/venv/bin/python -I - <<'PY' || fail "the scan share is not intake's alone"
import errno
import os
import sys

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402

scan = int(os.environ["SCAN_GID"])
problems: list[str] = []


def groups_of(uid: int) -> list[int] | None:
    for pid in sorted(int(e) for e in os.listdir("/proc") if e.isdigit()):
        try:
            with open(f"/proc/{pid}/status") as handle:
                fields = dict(line.partition(":")[::2] for line in handle)
        except OSError:
            continue
        if int(fields["Uid"].split()[0]) == uid and fields["Name"].strip() != "sleep":
            return [int(g) for g in fields["Groups"].split()]
    return None


def listed(uid: int, gid: int, groups: list[int]) -> str:
    child = os.fork()
    if child == 0:
        try:
            os.setgroups(groups)
            os.setgid(gid)
            os.setuid(uid)
            os.listdir("/scan")
            os._exit(0)
        except OSError as error:
            os._exit(1 if error.errno == errno.EACCES else 2)
    _, status = os.waitpid(child, 0)
    return {0: "read", 1: "EACCES"}.get(os.waitstatus_to_exitcode(status), "other")


for name in ("intake", "api", "worker", "caddy", "parser"):
    row = ids.PROCESSES[name]
    groups = groups_of(row.uid)
    if groups is None:
        problems.append(f"{name} does not run")
        continue
    if (scan in groups) != (name == "intake"):
        problems.append(f"{name} runs with groups {groups}")
    got = listed(row.uid, row.gid, groups)
    print(f"{name}: groups {groups}, the share: {got}")
    if got != ("read" if name == "intake" else "EACCES"):
        problems.append(f"{name} reading the share: {got}")
if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
print("the scan share: intake's alone")
PY
}

# --- one-container plan, Task 1: the proof spike (job one-proof) --------------------------
#
#   one-check.sh proof-one start <image> <name> <volume> <mode> [docker run options]
#                                    a proof container with exactly the options of S 12.1
#   one-check.sh proof-one info <container>        versions and s6 facts (no assertion)
#   one-check.sh proof-one socket <container>      (b) socket group, EACCES, peer (+ the
#                                    non-gating django-environ / pg_dump socket URL, S 18.4)
#   one-check.sh proof-one caps <container>        (f) capabilities
#   one-check.sh proof-one lock <container> <image> <volume>   (a) flock across containers
#   one-check.sh proof-one stop <image>            (c) stop timing, services 60 s + postgres
#   one-check.sh proof-one grace <image>           (c) S6_SERVICES_GRACETIME: total or per service
#   one-check.sh proof-one volume <image> <compose file>       (d) the 0.6.0 volume, kept
#   one-check.sh proof-one claim <image>           (e) the claim, on the volume of (d)
#   one-check.sh proof-one size <label> <base image> <proof image>  (g) compressed delta
#
# Every value that goes into DECISIONS is printed as `MEASURED name=value`. Nothing here
# prints a key; the proof container has none.

PG_BIN=/usr/lib/postgresql/18/bin
OLD_PROJECT=one-old
OLD_VOLUME=${OLD_PROJECT}_pgdata
CLAIM_LINE="include '/etc/brievie/postgres/claimed'  # brievie: one container"

measured() { echo "MEASURED $*"; }
passed() { echo "CHECK PASS $*"; }

# The options of S 12.1 (the file's `read_only`, `tmpfs`, `cap_drop`, `cap_add`,
# `security_opt`, `logging`). The restart policy is left out on purpose: a stop must end the
# container, and the exit code is part of the proof.
proof_options() {
  printf '%s\n' --read-only \
    --tmpfs /run:exec,mode=0755,size=2g --tmpfs /tmp:mode=1777,size=512m \
    --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER \
    --cap-add SETUID --cap-add SETGID --cap-add KILL --cap-add SETPCAP \
    --security-opt no-new-privileges:true \
    --log-driver json-file --log-opt max-size=10m --log-opt max-file=3
}

as_postgres() { local c=$1; shift; docker exec "$c" setpriv --reuid=999 --regid=999 --clear-groups "$@"; }

proof_ready() {
  local c=$1
  for _ in $(seq 1 90); do
    if as_postgres "$c" "$PG_BIN/pg_isready" -h /run/postgresql -q; then return 0; fi
    [ "$(docker inspect --format '{{.State.Running}}' "$c")" = true ] || break
    sleep 1
  done
  docker logs "$c" 2>&1 | tail -n 60
  fail "$c: PostgreSQL did not become ready"
}

# The two lines of postmaster.pid that tell whose server wrote it (S 6.3), in brackets so an
# empty line shows.
pid_lines() {
  local c=$1 file=$2 five six
  five=$(docker exec "$c" sed -n 5p "$file")
  six=$(docker exec "$c" sed -n 6p "$file")
  printf '[%s] [%s]\n' "$five" "$six"
}

proof_start() {
  local name=$1 image=$2 volume=$3 mode=$4
  shift 4
  local -a options
  mapfile -t options < <(proof_options)
  docker run --detach --name "$name" "${options[@]}" --env "PROOF_MODE=$mode" \
    --volume "$volume:/var/lib/postgresql" "$@" "$image" >/dev/null
  proof_ready "$name"
  docker logs "$name" 2>&1 | grep -m1 '^proof: volume root' || true
  echo "postmaster.pid of the Brievie server, line 5 and 6: $(pid_lines "$name" /var/lib/postgresql/18/docker/postmaster.pid)"
}

proof_info() {
  local c=$1
  docker exec -i "$c" sh -s <<'SH'
echo "PROOF-INFO $(/usr/lib/postgresql/18/bin/postgres --version)"
echo "PROOF-INFO packages: $(dpkg-query -W -f='${Package}=${Version} ' postgresql-18 postgresql-client-18 libllvm19 2>&1 | head -c 300)"
echo "PROOF-INFO s6-overlay: $(ls /package/admin 2>&1 | tr '\n' ' ')"
echo "PROOF-INFO flock: $(flock --version 2>&1 | head -n 1); setpriv: $(setpriv --version 2>&1 | head -n 1)"
echo "PROOF-INFO scandir: $(ls /run/service 2>&1 | tr '\n' ' ')"
echo "PROOF-INFO servicedirs: $(ls -d /run/s6-rc*/servicedirs/* 2>&1 | tr '\n' ' ')"
echo "PROOF-INFO volume root: $(stat -c '%u:%g %a' /var/lib/postgresql)"
echo "PROOF-INFO S6_SERVICES_GRACETIME in s6-overlay:"
grep -rn 'S6_SERVICES_GRACETIME' /package/admin/s6-overlay/ /etc/s6-overlay/ 2>/dev/null | head -n 12
echo "PROOF-INFO services-down script:"
cat /package/admin/s6-overlay/etc/s6-rc/scripts/services-down 2>&1 | sed 's/^/  | /'
echo "PROOF-INFO the other s6-overlay scripts that mention gracetime or s6-rc -d:"
grep -rln 'GRACETIME\|s6-rc.* -d' /package/admin/s6-overlay/ 2>/dev/null | head -n 10
SH
}

# (b) --------------------------------------------------------------------------------
proof_socket() {
  local c=$1
  docker exec -i "$c" /opt/venv/bin/python -I - <<'PY' || fail "(b) socket group: the checks above failed"
import errno
import os
import stat
import subprocess
import sys

PG = "/usr/lib/postgresql/18/bin"
SOCK = "/run/postgresql/.s.PGSQL.5432"
problems = []

d = os.stat("/run/postgresql")
print(f"dir /run/postgresql: uid {d.st_uid} gid {d.st_gid} mode {oct(d.st_mode & 0o7777)}")
if (d.st_uid, d.st_gid, d.st_mode & 0o7777) != (999, 10014, 0o2750):
    problems.append("the directory is not postgres:db 2750")
s = os.stat(SOCK)
print(f"socket: gid {s.st_gid} mode {oct(s.st_mode & 0o7777)} is-socket {stat.S_ISSOCK(s.st_mode)}")
if not stat.S_ISSOCK(s.st_mode) or s.st_gid != 10014 or (s.st_mode & 0o7777) != 0o770:
    problems.append("the socket is not group 10014 mode 0770")
pm = int(open("/var/lib/postgresql/18/docker/postmaster.pid").readline())
cmdline = open(f"/proc/{pm}/cmdline", "rb").read().split(b"\0")
if any(b"unix_socket_group" in arg for arg in cmdline):
    problems.append("the postmaster was given unix_socket_group")
print("postmaster started with no unix_socket_group:", not problems)


def as_user(name, argv):
    pw = __import__("pwd").getpwnam(name)
    groups = os.getgrouplist(name, pw.pw_gid)

    def drop():
        os.setgroups(groups)
        os.setgid(pw.pw_gid)
        os.setuid(pw.pw_uid)

    return subprocess.run(argv, preexec_fn=drop, capture_output=True, text=True, timeout=60), groups


CONNECT = (
    "import errno, socket\n"
    "s = socket.socket(socket.AF_UNIX)\n"
    "try:\n"
    f"    s.connect({SOCK!r})\n"
    "    print('connected')\n"
    "except OSError as e:\n"
    "    print(errno.errorcode[e.errno])\n"
)
for name, expected in (("parser", "EACCES"), ("caddy", "EACCES"), ("api", "connected"), ("keeper", "connected")):
    result, groups = as_user(name, [sys.executable, "-I", "-c", CONNECT])
    got = result.stdout.strip() or result.stderr.strip()
    print(f"connect as {name} (groups {groups}): {got}")
    if got != expected:
        problems.append(f"{name}: connect gave {got}, expected {expected}")

psql = [f"{PG}/psql", "-h", "/run/postgresql", "-d", "postgres", "-Atq"]
result, _ = as_user("api", psql + ["-U", "brievie_app", "-c", "select current_user"])
print("peer as api, role brievie_app:", result.stdout.strip() or result.stderr.strip())
if result.stdout.strip() != "brievie_app":
    problems.append("peer authentication as api did not give brievie_app")
result, _ = as_user("api", psql + ["-U", "postgres", "-c", "select current_user"])
print("peer as api, role postgres refused:", result.returncode != 0)
if result.returncode == 0:
    problems.append("api reached the superuser role")
result, _ = as_user("parser", psql + ["-U", "brievie_app", "-c", "select 1"])
print("psql as parser refused:", result.returncode != 0, (result.stderr.strip().splitlines() or [""])[-1])
if result.returncode == 0:
    problems.append("parser connected")

# Not gating (S 18.4): which form of the socket URL django-environ and Django accept, and
# pg_dump with a URL of libpq's own form.
import json

FORMS = {
    "A user@%2Fdir/db": "postgres://brievie_app@%2Frun%2Fpostgresql/postgres",
    "B user@/db?host=/dir": "postgres://brievie_app@/postgres?host=/run/postgresql",
    "C user@localhost/db?host=%2Fdir": "postgres://brievie_app@localhost/postgres?host=%2Frun%2Fpostgresql",
    "D user@//dir/db": "postgres://brievie_app@//run/postgresql/postgres",
}
DJANGO = (
    "import json, sys\n"
    "from django.conf import settings\n"
    "settings.configure(DATABASES={'default': json.loads(sys.argv[1])})\n"
    "import django\n"
    "django.setup()\n"
    "from django.db import connection\n"
    "with connection.cursor() as c:\n"
    "    c.execute('select current_user')\n"
    "    print(c.fetchone()[0])\n"
)
try:
    import environ

    print("NON-GATING django-environ", getattr(environ, "__version__", "?"))
    for label, url in FORMS.items():
        config = environ.Env.db_url_config(url)
        shown = {k: config.get(k) for k in ("ENGINE", "HOST", "PORT", "USER", "NAME", "OPTIONS")}
        result, _ = as_user("api", [sys.executable, "-I", "-c", DJANGO, json.dumps(config)])
        tail = result.stdout.strip() or (result.stderr.strip().splitlines() or [""])[-1][:160]
        print(f"NON-GATING form {label}: parsed {shown} -> Django as api: {tail}")
except Exception as error:  # a proof script: report, never fail on this part
    print("NON-GATING url check raised", type(error).__name__, str(error)[:200])
for label, argv in (
    ("libpq URL %2F", ["--dbname=postgres://brievie_app@%2Frun%2Fpostgresql/postgres"]),
    ("libpq URL ?host=", ["--dbname=postgres://brievie_app@/postgres?host=/run/postgresql"]),
    ("flags -h -U", ["-h", "/run/postgresql", "-U", "brievie_app", "postgres"]),
):
    result, _ = as_user("keeper", [f"{PG}/pg_dump", "--schema-only", *argv])
    print(f"NON-GATING pg_dump as keeper, {label}: exit {result.returncode} {result.stderr.strip()[-120:]}")

# Asserted (controller ruling, fix round 1): the form `postgres://<role>@//<dir>/<db>`. The
# config django-environ gives is used the way apps/backup/database.py builds its conninfo
# (make_conninfo with host/port/user/password/dbname from the parsed config, password and port
# empty) and psycopg connects with it as api; pg_dump runs with libpq_env's PG* variables.
URL = "postgres://brievie_app@//run/postgresql/postgres"
import environ

config = environ.Env.db_url_config(URL)
print("socket URL config:", {k: config.get(k) for k in ("HOST", "PORT", "USER", "NAME", "PASSWORD", "OPTIONS")})
if (config.get("HOST"), config.get("USER"), config.get("NAME")) != ("/run/postgresql", "brievie_app", "postgres"):
    problems.append("django-environ did not give HOST=/run/postgresql from the // form")
else:
    PROBE = (
        "import json, subprocess, sys\n"
        "import psycopg\n"
        "from psycopg.conninfo import conninfo_to_dict, make_conninfo\n"
        "config = json.loads(sys.argv[1])\n"
        "conninfo = make_conninfo(dbname=str(config['NAME']), user=str(config['USER']),\n"
        "    password=str(config.get('PASSWORD', '')), host=str(config['HOST']),\n"
        "    port=str(config.get('PORT', '')), connect_timeout='10')\n"
        "with psycopg.connect(conninfo, autocommit=True) as c:\n"
        "    print('psycopg current_user:', c.execute('select current_user').fetchone()[0])\n"
        "parts = conninfo_to_dict(conninfo)\n"
        "names = {'PGHOST': 'host', 'PGPORT': 'port', 'PGUSER': 'user', 'PGPASSWORD': 'password', 'PGDATABASE': 'dbname'}\n"
        "env = {n: str(parts[k]) for n, k in names.items() if parts.get(k) is not None}\n"
        "r = subprocess.run(['/usr/lib/postgresql/18/bin/pg_dump', '--schema-only'], env=env, capture_output=True, text=True)\n"
        "print('pg_dump exit', r.returncode, 'bytes', len(r.stdout), r.stderr.strip()[-150:])\n"
        "print('PG env keys:', sorted(env))\n"
        "sys.exit(r.returncode)\n"
    )
    result, _ = as_user("api", [sys.executable, "-I", "-c", DJANGO, json.dumps(config)])
    django_answer = result.stdout.strip()
    print("Django (settings.DATABASES from the parsed config) current_user:", django_answer or result.stderr.strip()[-200:])
    if django_answer != "brievie_app":
        problems.append("Django did not answer brievie_app with the // form")
    result, _ = as_user("api", [sys.executable, "-I", "-c", PROBE, json.dumps(config)])
    print(result.stdout.strip() or "(no stdout)", result.stderr.strip()[-300:])
    if result.returncode != 0 or "psycopg current_user: brievie_app" not in result.stdout:
        problems.append("psycopg or pg_dump with the // form failed")

if problems:
    print("PROBLEMS:", *problems, sep="\n  ")
    sys.exit(1)
print("socket group, EACCES for parser and caddy, peer authentication: ok")
PY
  passed "(b) socket group: postgres:db 2750, no unix_socket_group, socket 10014 0770, EACCES, peer"
}

# (f) --------------------------------------------------------------------------------
proof_caps() {
  local c=$1 pid1 shell bnd eff nnp
  pid1=$(docker exec "$c" awk '/^(CapBnd|CapEff|CapPrm|CapInh|NoNewPrivs)/ {printf "%s%s ", $1, $2}' /proc/1/status)
  shell=$(docker exec "$c" sh -c 'cat /proc/self/status' | awk '/^(CapBnd|CapEff|CapPrm|CapInh|NoNewPrivs)/ {printf "%s%s ", $1, $2}')
  echo "PID 1: $pid1"
  echo "docker exec shell: $shell"
  bnd=$(sed -n 's/.*CapBnd:\([0-9a-f]*\).*/\1/p' <<<"$pid1")
  [ "$bnd" = 00000000000000e0 ] || fail "(f) PID 1 CapBnd is '$bnd', expected 00000000000000e0"
  eff=$(sed -n 's/.*CapEff:\([0-9a-f]*\).*/\1/p' <<<"$shell")
  nnp=$(sed -n 's/.*NoNewPrivs:\([0-9]*\).*/\1/p' <<<"$shell")
  # CHOWN 0, DAC_OVERRIDE 1, FOWNER 3, KILL 5, SETGID 6, SETUID 7, SETPCAP 8.
  [ $((0x$eff & ~0x1eb)) -eq 0 ] || fail "(f) the exec shell has capabilities beyond the seven: $eff"
  [ "$nnp" = 1 ] || fail "(f) the exec shell has NoNewPrivs '$nnp'"
  measured "pid1_capbnd=$bnd"
  measured "exec_shell_capeff=$eff exec_shell_nonewprivs=$nnp"
  local service
  service=$(docker exec "$c" awk '/^(CapEff|CapBnd)/ {printf "%s%s ", $1, $2}' "/proc/$(docker exec "$c" head -n 1 /var/lib/postgresql/18/docker/postmaster.pid)/status")
  measured "postmaster_(uid_999)_$service"
  passed "(f) capabilities: PID 1 CapBnd e0, exec shell within the seven with NoNewPrivs 1"
}

# (a) --------------------------------------------------------------------------------
FLOCK_PROBE='
import errno, fcntl, os
fd = os.open("/var/lib/postgresql/brievie.lock", os.O_RDONLY)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    print("LOCK-TAKEN")
except OSError as e:
    print("EWOULDBLOCK" if e.errno == errno.EWOULDBLOCK else errno.errorcode[e.errno])
'

second_container_probe() {
  docker run --rm --volume "$1:/var/lib/postgresql" --entrypoint /opt/venv/bin/python "$2" -I -c "$FLOCK_PROBE"
}

KILL_SCRIPT='
import errno, fcntl, os, signal, sys, time

LOCK = "/var/lib/postgresql/brievie.lock"
PIDFILE = "/var/lib/postgresql/18/docker/postmaster.pid"


def held():
    fd = os.open(LOCK, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except OSError as e:
        if e.errno != errno.EWOULDBLOCK:
            raise
        return True
    finally:
        os.close(fd)


def state(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return "gone"


def children_of(parent):
    found = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat") as f:
                    if int(f.read().rsplit(")", 1)[1].split()[1]) == parent:
                        found.append(int(name))
            except (FileNotFoundError, ProcessLookupError):
                pass
    return found


phase, backend = sys.argv[1], int(sys.argv[2])
if phase == "kill":
    pm = int(open(PIDFILE).readline())
    kids = children_of(pm)
    print("postmaster", pm, "children", kids, "backend", backend)
    assert backend in kids, "the sleeping session is not a child of the postmaster"
    assert held(), "the lock is free while the server runs"
    os.kill(backend, signal.SIGSTOP)
    os.kill(pm, signal.SIGKILL)
    time.sleep(1.5)
    alive = [p for p in kids if state(p) not in ("gone", "Z")]
    print("children still alive after kill -9 of the postmaster alone:", alive, "postmaster:", state(pm))
    assert alive == [backend], f"expected only the stopped backend, got {alive}"
    assert held(), "the lock was released while a backend lives"
    print("lock still held with one backend alive")
elif phase == "release":
    os.kill(backend, signal.SIGCONT)
    start = time.monotonic()
    gone = freed = None
    while time.monotonic() - start < 30:
        if gone is None and state(backend) in ("gone", "Z"):
            gone = time.monotonic()
        if not held():
            freed = time.monotonic()
            break
        time.sleep(0.01)
    assert freed is not None, "the lock was never released"
    if gone is None:
        gone = freed
    delay = max(0.0, freed - gone) * 1000
    print(f"MEASURED lock_free_after_last_backend_exit_ms={delay:.0f} backend_exit_after_sigcont_ms={(gone - start) * 1000:.0f}")
    assert delay <= 1000, f"the lock took {delay:.0f} ms to free"
else:
    raise SystemExit("phase")
'

proof_lock() {
  local c=$1 image=$2 volume=$3 pid="" out
  [ "$(second_container_probe "$volume" "$image")" = EWOULDBLOCK ] ||
    fail "(a) a second container did not get EWOULDBLOCK while the server runs"
  echo "second container, same volume: EWOULDBLOCK"
  docker exec "$c" /command/s6-svc -O /run/service/postgres ||
    fail "(a) s6-svc -O failed (scandir: $(docker exec "$c" ls /run/service))"
  docker exec --detach "$c" setpriv --reuid=10002 --regid=10002 --groups=10010,10012,10014 \
    "$PG_BIN/psql" -h /run/postgresql -U brievie_app -d postgres -Atq -c 'select pg_sleep(600)'
  for _ in $(seq 1 30); do
    pid=$(as_postgres "$c" "$PG_BIN/psql" -h /run/postgresql -U postgres -d postgres -Atq -c \
      "select pid from pg_stat_activity where query like 'select pg_sleep%' and pid <> pg_backend_pid()" || true)
    [ -n "$pid" ] && break
    sleep 1
  done
  [ -n "$pid" ] || fail "(a) the sleeping session did not appear"
  docker exec -i "$c" /opt/venv/bin/python -I - kill "$pid" <<<"$KILL_SCRIPT" || fail "(a) kill -9 of the postmaster alone"
  [ "$(second_container_probe "$volume" "$image")" = EWOULDBLOCK ] ||
    fail "(a) a second container could take the lock after the postmaster died with a backend alive"
  echo "second container, postmaster dead, backend alive: EWOULDBLOCK"
  echo "postmaster.pid left behind, line 5 and 6: $(pid_lines "$c" /var/lib/postgresql/18/docker/postmaster.pid)"
  docker exec -i "$c" /opt/venv/bin/python -I - release "$pid" <<<"$KILL_SCRIPT" || fail "(a) the lock did not free after the last backend"
  [ "$(second_container_probe "$volume" "$image")" = LOCK-TAKEN ] || fail "(a) the lock is not free after the last backend"
  echo "second container after the last backend exited: lock free"
  # S 6.3: the supervised run script finds the lock free and a stale file of a Brievie server.
  docker exec "$c" /command/s6-svc -u /run/service/postgres
  proof_ready "$c"
  out=$(docker logs "$c" 2>&1)
  grep -q 'stale postmaster.pid of a Brievie server removed' <<<"$out" || fail "(a) the stale postmaster.pid was not removed by the run script"
  grep -q 'not properly shut down' <<<"$out" || fail "(a) no crash recovery after kill -9 (the test did not kill the server)"
  [ "$(second_container_probe "$volume" "$image")" = EWOULDBLOCK ] || fail "(a) the restarted server does not hold the lock"
  passed "(a) flock across containers: EWOULDBLOCK, held after kill -9 until the last backend, free within 1 s"
}

# (c) --------------------------------------------------------------------------------
sorted_logs() { docker logs --timestamps "$1" 2>&1 | sort -s -k1,1; }

line_of() { { grep -n -F -m1 "$1" <<<"$2" || true; } | cut -d: -f1; }

stop_timing() { # container; prints wall seconds, exit code
  local c=$1 start end
  start=$(date +%s.%N)
  docker stop --time 100 "$c" >/dev/null
  end=$(date +%s.%N)
  echo "$(awk -v a="$start" -v b="$end" 'BEGIN { printf "%.1f", b - a }') $(docker inspect --format '{{.State.ExitCode}}' "$c")"
}

proof_stop() {
  local image=$1 result wall code logs a b fast down
  docker volume create one-stop-pg >/dev/null
  proof_start one-stop "$image" one-stop-pg stop
  docker exec one-stop sh -c 'for s in postgres sleep-a sleep-b; do d=$(ls -d /run/s6-rc*/servicedirs/$s 2>/dev/null | head -n 1); echo "servicedir $s: timeout-kill=[$(cat "$d/timeout-kill" 2>/dev/null)] down-signal=[$(cat "$d/down-signal" 2>/dev/null)] dir=$d"; done'
  result=$(stop_timing one-stop)
  wall=${result% *}
  code=${result#* }
  logs=$(sorted_logs one-stop)
  { echo "$logs" | grep -E 'proof: |s6-rc: |shutdown request|shut down|received|exit' || true; } | tail -n 40
  measured "stop_wall_seconds=$wall stop_exit_code=$code (services 60 s sleepers, postgres fast)"
  [ "$code" = 0 ] || fail "(c) docker stop ended with exit code $code"
  awk -v w="$wall" 'BEGIN { exit !(w >= 55 && w < 100) }' || fail "(c) the stop took $wall s (expected the sleepers' 60 s plus a little)"
  a=$(line_of 'sleep-a finished' "$logs")
  b=$(line_of 'sleep-b finished' "$logs")
  fast=$(line_of 'received fast shutdown request' "$logs")
  down=$(line_of 'database system is shut down' "$logs")
  [ -n "$a" ] && [ -n "$b" ] || fail "(c) a sleeper's finish line is missing (killed by the container, not by timeout-kill?)"
  [ -n "$fast" ] || fail "(c) postgres did not log a fast shutdown: down-signal SIGINT did not reach the postmaster"
  [ -n "$down" ] || fail "(c) postgres did not log 'database system is shut down'"
  echo "log order: sleep-a finished=$a sleep-b finished=$b fast shutdown request=$fast shut down=$down"
  [ "$a" -lt "$fast" ] && [ "$b" -lt "$fast" ] || fail "(c) postgres was told to stop before both sleepers ended"
  [ "$fast" -lt "$down" ] || fail "(c) the shutdown lines are out of order"
  docker rm --force one-stop >/dev/null || true
  docker volume rm one-stop-pg >/dev/null || true
  passed "(c) stop: sleepers 60 s then postgres fast shutdown, exit 0, wall $wall s"
}

proof_grace() {
  local image=$1 result wall code logs
  docker volume create one-grace-pg >/dev/null
  proof_start one-grace "$image" one-grace-pg grace --env S6_SERVICES_GRACETIME=15000
  result=$(stop_timing one-grace)
  wall=${result% *}
  code=${result#* }
  logs=$(sorted_logs one-grace)
  { echo "$logs" | grep -E 'proof: |s6-rc: |s6-' || true; } | tail -n 40
  measured "grace_wall_seconds=$wall grace_exit_code=$code (g1, g2, g3 chained, each sleeps through SIGTERM until its timeout-kill of 20 s, S6_SERVICES_GRACETIME=15000)"
  if awk -v w="$wall" 'BEGIN { exit !(w < 26) }'; then
    measured "s6_services_gracetime_applies=in_total (cut at 15 s)"
  elif awk -v w="$wall" 'BEGIN { exit !(w >= 40 && w < 55) }'; then
    measured "s6_services_gracetime_applies=per_service (each of the three chained stops cut at 15 s)"
  elif awk -v w="$wall" 'BEGIN { exit !(w >= 58) }'; then
    measured "s6_services_gracetime_applies=not_to_s6-rc_services (all three ran their 20 s timeout-kill)"
  else
    measured "s6_services_gracetime_applies=unclear (wall $wall s)"
  fi
  docker rm --force one-grace >/dev/null || true
  docker volume rm one-grace-pg >/dev/null || true
}

# (d) --------------------------------------------------------------------------------
proof_volume() {
  local image=$1 file=$2 stat_args='%u:%g %a %F %n'
  grep -q 'brievie:0.6.0' "$file" || fail "(d) $file is not the 0.6.0 file"
  docker compose -p "$OLD_PROJECT" -f "$file" up -d --wait --wait-timeout 900
  local pidfile=/var/lib/postgresql/18/docker/postmaster.pid
  echo "official postgres:18 postmaster.pid:"
  docker exec "${OLD_PROJECT}-postgres-1" sed -n 1,9p "$pidfile" | cat -A | sed 's/^/  /'
  measured "official_postmaster_pid_line5_6=$(pid_lines "${OLD_PROJECT}-postgres-1" "$pidfile")"
  docker exec "${OLD_PROJECT}-postgres-1" sh -c 'stat -c "running: %u:%g %a %F %n" /var/lib/postgresql /var/lib/postgresql/18 /var/lib/postgresql/18/docker'
  docker compose -p "$OLD_PROJECT" -f "$file" stop
  local listing
  listing=$(docker run --rm --user 0 --network none --volume "$OLD_VOLUME:/v:ro" --entrypoint stat "$image" \
    -c "$stat_args" /v /v/18 /v/18/docker)
  echo "$listing"
  measured "volume_root_0.6.0=$(sed -n 1p <<<"$listing")"
  measured "volume_18_0.6.0=$(sed -n 2p <<<"$listing")"
  measured "volume_18_docker_0.6.0=$(sed -n 3p <<<"$listing")"
  [ "$(docker run --rm --user 0 --network none --volume "$OLD_VOLUME:/v:ro" --entrypoint sh "$image" -c 'test -e /v/18/docker/postmaster.pid && echo present || echo absent')" = absent ] ||
    fail "(d) the official server left postmaster.pid after a clean stop"
  passed "(d) the 0.6.0 volume measured"
}

# (e) --------------------------------------------------------------------------------
tree_digest() {
  docker run --rm --user 0 --network none --volume "$OLD_VOLUME:/v:ro" --entrypoint sh "$1" -c '
    cd /v
    find . -printf "%y %U:%G %m %s %p\n" | LC_ALL=C sort
    find . -type f -exec sha256sum {} + | LC_ALL=C sort -k2' | sha256sum | cut -d' ' -f1
}

proof_claim() {
  local image=$1 before after code=0 out
  docker run --rm --user 0 --network none --volume "$OLD_VOLUME:/v" --entrypoint sh "$image" \
    -c 'printf "%s\n" "$1" >> /v/18/docker/postgresql.conf' sh "$CLAIM_LINE"
  before=$(tree_digest "$image")
  out=$(timeout 120 docker run --name one-claim --volume "$OLD_VOLUME:/var/lib/postgresql" \
    --env POSTGRES_PASSWORD=unused postgres:18 2>&1) || code=$?
  docker rm -f one-claim >/dev/null 2>&1 || true
  echo "$out" | tail -n 12
  after=$(tree_digest "$image")
  measured "claim_official_exit_code=$code"
  [ "$code" -ne 0 ] || fail "(e) the official postgres:18 started on a claimed volume"
  grep -q 'FATAL' <<<"$out" || fail "(e) the official image exited without a FATAL line"
  [ "$before" = "$after" ] || fail "(e) PGDATA changed ($before -> $after)"
  measured "claim_log=$(grep -m1 'could not open' <<<"$out" | sed 's/^[0-9: .A-Z-]* //') / $(grep -m1 FATAL <<<"$out" | sed 's/^[0-9: .A-Z-]* //')"
  measured "claim_pgdata_digest_unchanged=$after"
  passed "(e) the claim: official postgres:18 exits $code with FATAL, PGDATA unchanged"
}

# (g) --------------------------------------------------------------------------------
# The compressed size of a layer is what a registry stores: both images are pushed to a
# throwaway local registry (gzip, the daemon's own) and the layer sizes read from the manifests.
REGISTRY=localhost:5000
MANIFEST_TYPES='application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.list.v2+json'

registry_manifest() { # repository reference
  local json digest
  json=$(curl -fsS -H "Accept: $MANIFEST_TYPES" "http://$REGISTRY/v2/$1/manifests/$2")
  digest=$(jq -r '.manifests[0].digest // empty' <<<"$json")
  if [ -n "$digest" ]; then
    json=$(curl -fsS -H "Accept: $MANIFEST_TYPES" "http://$REGISTRY/v2/$1/manifests/$digest")
  fi
  echo "$json"
}

# The brievie image of this commit (plan T2): the numbers, the locale, no setuid file, and a
# real PostgreSQL started from the image's own configuration as the image will run it. A
# scratch server in the container's own tmpfs (no volume), with the options of S 12.1.
image_postgres() {
  local image=$1
  local -a options
  mapfile -t options < <(proof_options)
  docker run --rm -i "${options[@]}" --entrypoint /opt/venv/bin/python "$image" -I - <<'PY' ||
import grp
import os
import pwd
import signal
import stat
import subprocess
import sys
import time

sys.path.insert(0, "/app")
PG = "/usr/lib/postgresql/18/bin"
CONF = "/etc/brievie/postgres"
SCRATCH = "/tmp/pgscratch"
DATA = f"{SCRATCH}/data"
problems = []


def check(ok, text):
    print(("ok   " if ok else "FAIL ") + text)
    if not ok:
        problems.append(text)


def drop(uid, gid, groups):
    def preexec():
        os.setgroups(groups)
        os.setgid(gid)
        os.setuid(uid)

    return preexec


def run_as(name, argv, **kwargs):
    row = pwd.getpwnam(name)
    groups = os.getgrouplist(name, row.pw_gid)
    return subprocess.run(
        argv, preexec_fn=drop(row.pw_uid, row.pw_gid, groups), capture_output=True, text=True, timeout=120, **kwargs
    )


# --- the numbers (S 4.1, S 5.1) ---
postgres = pwd.getpwnam("postgres")
check(postgres.pw_uid == 999 and postgres.pw_gid == 999, "postgres is uid 999 and gid 999")
others = [row.pw_name for row in pwd.getpwall() if row.pw_name != "postgres" and 999 in (row.pw_uid, row.pw_gid)]
others += [row.gr_name for row in grp.getgrall() if row.gr_name != "postgres" and row.gr_gid == 999]
check(not others, f"no other account or group has 999 (found {others})")
keeper = pwd.getpwnam("keeper")
check(
    (keeper.pw_uid, keeper.pw_gid, grp.getgrnam("keeper").gr_gid) == (10001, 10001, 10001),
    "keeper is 10001 with primary group 10001",
)
check(os.getgrouplist("postgres", 999) == [999], "postgres is in no group but its own (S 5.2)")
check(not os.path.exists("/etc/ssl/private/ssl-cert-snakeoil.key"), "no generated private key (ssl-cert-snakeoil.key) in the image")
db = grp.getgrnam("db")
check(db.gr_gid == 10014, "group db is 10014")
check(sorted(db.gr_mem) == ["api", "init", "intake", "keeper", "worker"], f"members of db: {sorted(db.gr_mem)}")

# --- the locale (S 4.1): exactly en_US.UTF-8 besides the built-in ones ---
locales = subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout.split()
check("en_US.utf8" in locales, f"locale -a lists en_US.utf8 ({locales})")
check(not [name for name in locales if name not in ("C", "C.utf8", "POSIX", "en_US.utf8")], "no other locale")

# --- no setuid or setgid file (S 16.6, CIS 4.8) ---
left = subprocess.run(
    ["find", "/", "-xdev", "-type", "f", "-perm", "/6000"], capture_output=True, text=True
).stdout.split()
check(not left, f"no setuid or setgid file left (found {left})")

# --- the configuration files are the image's, root's, and read-only ---
for name in ("postgresql.conf", "pg_hba.conf", "pg_ident.conf", "claimed"):
    info = os.stat(f"{CONF}/{name}")
    check(info.st_uid == 0 and not info.st_mode & 0o022, f"{CONF}/{name}: root's, nobody else may write")

# --- a server started as the service will start it (S 5.3, S 5.4) ---
# The order of S 5.3: mkdir, chmod 2750, then chown (the container has no CAP_FSETID).
os.makedirs("/run/postgresql")
os.chmod("/run/postgresql", 0o2750)
os.chown("/run/postgresql", 999, 10014)
info = os.stat("/run/postgresql")
check((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (999, 10014, 0o2750), "/run/postgresql is postgres:db 2750 (0o2750)")
os.makedirs(DATA)
os.chown(SCRATCH, 999, 999)
os.chown(DATA, 999, 999)
os.chmod(DATA, 0o700)
result = run_as(
    "postgres",
    [f"{PG}/initdb", "--pgdata", DATA, "--username=postgres", "--auth-local=peer", "--encoding=UTF8",
     "--locale-provider=builtin", "--builtin-locale=C.UTF-8", "--no-sync"],
)
check(result.returncode == 0, f"initdb as 999: {result.stderr.strip()[-200:]}")
log = open(f"{SCRATCH}/log", "w")
row = pwd.getpwnam("postgres")
server = subprocess.Popen(
    [f"{PG}/postgres", "-D", DATA,
     "-c", f"config_file={CONF}/postgresql.conf", "-c", f"hba_file={CONF}/pg_hba.conf",
     "-c", f"ident_file={CONF}/pg_ident.conf", "-c", "listen_addresses=",
     "-c", "unix_socket_directories=/run/postgresql", "-c", "unix_socket_permissions=0770",
     "-c", "fsync=on", "-c", "full_page_writes=on", "-c", "synchronous_commit=on",
     "-c", "allow_alter_system=off"],
    preexec_fn=drop(row.pw_uid, row.pw_gid, []), stdout=log, stderr=log,
)


def psql(user, role, sql="select current_user", dbname="postgres"):
    return run_as(user, [f"{PG}/psql", "-h", "/run/postgresql", "-U", role, "-d", dbname, "-Atq", "-c", sql])


def stop():
    server.send_signal(signal.SIGINT)
    try:
        server.wait(60)
    except subprocess.TimeoutExpired:
        server.kill()


try:
    for _ in range(60):
        if run_as("postgres", [f"{PG}/pg_isready", "-h", "/run/postgresql", "-q"]).returncode == 0:
            break
        time.sleep(1)
    else:
        print(open(f"{SCRATCH}/log").read()[-1500:])
        raise SystemExit("the server did not start with the configuration of the image")
    check(True, "the server started with config_file, hba_file and ident_file of the image")
    sock = os.stat("/run/postgresql/.s.PGSQL.5432")
    check((sock.st_gid, stat.S_IMODE(sock.st_mode)) == (10014, 0o770), "the socket is group db, mode 0770")

    # S 5.4: every setting of the file is what the server runs with.
    wanted = {}
    for line in open(f"{CONF}/postgresql.conf"):
        line = line.split("#", 1)[0].strip() if not line.lstrip().startswith("#") else ""
        if line:
            name, _, value = line.partition("=")
            wanted[name.strip()] = value.strip().strip("'")
    check(len(wanted) >= 16, f"{len(wanted)} settings read from the file")
    for name, value in wanted.items():
        got = psql("postgres", "postgres", f"select current_setting('{name}')").stdout.rstrip("\n")
        ok = got.strip() == value.strip() or (name == "log_connections" and got in ("", "off"))
        check(ok, f"setting {name} = {value!r} (server says {got!r})")
    for name, value in (("listen_addresses", ""), ("allow_alter_system", "off"), ("fsync", "on"),
                        ("unix_socket_permissions", "0770"), ("unix_socket_group", "")):
        got = psql("postgres", "postgres", f"select current_setting('{name}')").stdout.rstrip("\n")
        check(got == value, f"setting {name} = {value!r} (server says {got!r})")
    refused = psql("postgres", "postgres", "alter system set work_mem = '1GB'")
    check(refused.returncode != 0, "ALTER SYSTEM is refused")

    # The libc collation of a 0.6.0 cluster opens (the image has en_US.utf8).
    result = psql(
        "postgres", "postgres",
        "create database libc_check template template0 encoding 'UTF8' locale_provider libc "
        "lc_collate 'en_US.utf8' lc_ctype 'en_US.utf8'",
    )
    check(result.returncode == 0, f"a database with the libc locale en_US.utf8: {result.stderr.strip()[-150:]}")

    for sql in (
        "create role brievie_owner login",
        "create role brievie_app login",
        "create role brievie_backup login bypassrls",
        "create database brievie owner brievie_owner",
    ):
        result = psql("postgres", "postgres", sql)
        check(result.returncode == 0, f"{sql}: {result.stderr.strip()[-150:]}")

    # S 5.5, every pair: a uid reaches exactly the roles of the table.
    allowed = {
        ("api", "brievie_app"), ("worker", "brievie_app"), ("intake", "brievie_app"),
        ("keeper", "brievie_app"), ("keeper", "brievie_backup"),
        ("init", "brievie_owner"), ("init", "brievie_backup"), ("init", "postgres"),
        ("postgres", "postgres"),
    }
    roles = ("brievie_app", "brievie_owner", "brievie_backup", "postgres")
    for user in ("api", "worker", "intake", "keeper", "init", "postgres"):
        for role in roles:
            result = psql(user, role)
            got = result.stdout.strip() == role and result.returncode == 0
            check(got == ((user, role) in allowed), f"peer {user} as {role}: {'connected' if got else 'refused'}")
    for user in ("parser", "caddy"):
        result = psql(user, "brievie_app")
        check(result.returncode != 0, f"{user} cannot reach the socket: {(result.stderr.strip().splitlines() or [''])[-1][:90]}")
    for role in roles:
        result = subprocess.run(
            [f"{PG}/psql", "-h", "/run/postgresql", "-U", role, "-d", "postgres", "-Atq", "-c", "select current_user"],
            capture_output=True, text=True, timeout=60,
        )
        check(result.stdout.strip() == role, f"peer root as {role}")

    # Ruling 3: pg_dump as the keeper, with the conninfo apps.backup.database builds from the
    # socket URL of S 5.5 (the real functions, not a copy of them).
    KEEPER = (
        "import os, subprocess, sys\n"
        "sys.path.insert(0, '/app')\n"
        "import environ\n"
        "from apps.backup import database\n"
        "config = environ.Env.db_url_config('postgres://brievie_backup@//run/postgresql/brievie')\n"
        "conninfo = database._conninfo(config, 'backup_role_missing', None)\n"
        "database.require_backup_role(conninfo)\n"
        "database.require_client_for(conninfo)\n"
        "env = {'PATH': os.environ['PATH'], **database.libpq_env(conninfo)}\n"
        "result = subprocess.run(['pg_dump', '--format=custom', '--no-password', '--schema-only'],\n"
        "                        env=env, capture_output=True)\n"
        "print('pg_dump exit', result.returncode, 'bytes', len(result.stdout), result.stderr.decode()[-200:])\n"
        "sys.exit(result.returncode)\n"
    )
    result = run_as("keeper", [sys.executable, "-I", "-c", KEEPER])
    print(result.stdout.strip(), result.stderr.strip()[-300:])
    check(result.returncode == 0, "pg_dump as keeper through the conninfo of apps.backup.database")
finally:
    stop()
print(open(f"{SCRATCH}/log").read()[-600:])
if problems:
    print("PROBLEMS:", *problems, sep="\n  ")
    sys.exit(1)
print("the image: numbers, locale, no setuid file, configuration and peer authentication: ok")
PY
    fail "image-postgres: the checks above failed"
  passed "the image: uids and gids, en_US.utf8, no setuid, the server runs on its configuration, peer authentication, pg_dump as keeper"
}

# The compressed size of the image against the published 0.6.0 image (plan T2, S 4.2): both
# are pushed to a throwaway registry (the daemon's own gzip) and the layer sizes read from
# the manifests. The base layers differ (the backend image changed: pinned client, archive
# source), so totals are compared, not layers by position.
image_size() {
  local label=$1 base=$2 image=$3 base_json image_json total_base total_image delta
  if ! docker inspect one-registry >/dev/null 2>&1; then
    docker run --detach --name one-registry --publish 127.0.0.1:5000:5000 registry:2 >/dev/null
    for _ in $(seq 1 30); do curl -fsS "http://$REGISTRY/v2/" >/dev/null 2>&1 && break; sleep 1; done
  fi
  docker tag "$base" "$REGISTRY/one/$label-base:t"
  docker tag "$image" "$REGISTRY/one/$label-image:t"
  docker push --quiet "$REGISTRY/one/$label-base:t" >/dev/null
  docker push --quiet "$REGISTRY/one/$label-image:t" >/dev/null
  base_json=$(registry_manifest "one/$label-base" t)
  image_json=$(registry_manifest "one/$label-image" t)
  total_base=$(jq '[.layers[].size] | add' <<<"$base_json")
  total_image=$(jq '[.layers[].size] | add' <<<"$image_json")
  delta=$((total_image - total_base))
  echo "layers: 0.6.0 $(jq '.layers | length' <<<"$base_json"), this commit $(jq '.layers | length' <<<"$image_json"); media type $(jq -r '.layers[0].mediaType' <<<"$image_json")"
  echo "the last layers of this commit's image (bytes): $(jq -c '[.layers[-9:][].size]' <<<"$image_json")"
  measured "size_$label base_0.6.0_compressed_bytes=$total_base image_compressed_bytes=$total_image"
  measured "size_${label}_delta_bytes=$delta size_${label}_delta_mib=$(awk -v n="$delta" 'BEGIN { printf "%.1f", n / 1048576 }')"
  docker rmi "$REGISTRY/one/$label-base:t" "$REGISTRY/one/$label-image:t" >/dev/null || true
  [ "$delta" -lt $((100 * 1024 * 1024)) ] || fail "the $label image is $delta bytes over the 0.6.0 image (budget: 100 MB)"
  passed "compressed size $label: $delta bytes over 0.6.0 (budget 100 MB)"
}

proof_one() {
  case "${1:-}" in
    start) shift; proof_start "${1:?name}" "${2:?image}" "${3:?volume}" "${4:?mode}" "${@:5}" ;;
    info) proof_info "${2:?container}" ;;
    socket) proof_socket "${2:?container}" ;;
    caps) proof_caps "${2:?container}" ;;
    lock) proof_lock "${2:?container}" "${3:?image}" "${4:?volume}" ;;
    stop) proof_stop "${2:?image}" ;;
    grace) proof_grace "${2:?image}" ;;
    volume) proof_volume "${2:?image}" "${3:?compose file}" ;;
    claim) proof_claim "${2:?image}" ;;
    *) fail "usage: one-check.sh proof-one start|info|socket|caps|lock|stop|grace|volume|claim ..." ;;
  esac
}

case "${1:-}" in
  healthy) wait_healthy "${2:?container name}" ;;
  proof) proof "${2:?container name}" ;;
  stack) stack "${2:?container name}" ;;
  scan) scan "${2:?container name}" ;;
  keys) keys "${2:?container name}" ;;
  parser) parser "${2:?container name}" ;;
  refusals) refusals "${2:?image}" ;;
  owners) owners "${2:?image}" ;;
  idle) idle "${2:?container name}" "${3:?state}" ;;
  proof-one) proof_one "${@:2}" ;;
  image-postgres) image_postgres "${2:?image}" ;;
  image-size) image_size "${2:?label}" "${3:?base image}" "${4:?image}" ;;
  *) fail "usage: one-check.sh proof|keys|parser|stack|scan <container> | refusals|owners <image> | idle <container> <state> | proof-one <check> ... | image-postgres <image> | image-size <label> <base> <image>" ;;
esac
