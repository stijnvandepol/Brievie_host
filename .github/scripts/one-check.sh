#!/usr/bin/env bash
# The checks of the brievie image on a CI runner, against a running `brievie` container
# (jobs one-stack, one-oldest and the other one-* jobs): one-container plan Task 6 made them the one-container
# form's (postgres in the process table, four vault files, `stack` also asks the database).
#
#   one-check.sh proof <container>   plan T1: the process model (spec S 3.3, 3.6); plan T3:
#                                    the keys and the environment per process (S 3.4, 3.5),
#                                    a second start, nothing of a key in any output
#   one-check.sh keys <container>    plan T3 only: the keys and environments of a running start
#   one-check.sh refusals <image>    plan T3: never a key over existing data (a database with
#                                    no vault and no back-up settings; no pgdata mount), in
#                                    the one-container form (Task 9, job one-gate); no
#                                    process of uid 999 after either
#   one-check.sh sql <container> <image> <volume> <role> <statement>  Task 9: a query through
#                                    the container's server, or offline when none answers
#   one-check.sh offline-sql <image> <volume> <statement>  Task 9: a query on a stopped
#                                    install's database, by a throwaway server of the image
#   one-check.sh parser <container>  plan T5: the parser runs with no key and no socket, the
#                                    filter works in the image, the api's uid gets answers
#   one-check.sh stack <container>   the database (S 5, S 16.2: no TCP, the socket for group db,
#                                    peer per uid, capabilities, modes) and the documents tree
#                                    shared by its writers and the keeper, closed to Caddy/parser
#   one-check.sh quiet <container> <jar>  plan T8: the log holds no planted search term or address, no
#                                    control-socket error, no ERROR but the queueing lock's
#   one-check.sh facts <container> <jar>  plan T8: flags/postgres-version and the status page's
#                                    postgres_version
#   one-check.sh scan <container>    plan T6: only intake reads the scan share (SCAN_GID)
#   one-check.sh manage <container>  plan T7: brievie-manage on the running server (S 10.1)
#   one-check.sh proof <container>   runs on the real services since T6 (job one-stack): the
#                                    probes of T1 are gone
#   one-check.sh idle <container> <state>  plan T7: a refused or failed start stays up, idle,
#                                    unhealthy, without a restart (job one-update)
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

SECRET = "/run/brievie/keys/keeper/backup_password"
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


EXPECTED = ("postgres", "api", "worker", "intake", "courier", "keeper", "caddy", "publish", "parser")


def service_of(argv: list[bytes], uid: int) -> str | None:
    """Which service a process is the main process of, by its command line and uid."""
    if argv[0] == b"/bin/sh" and argv[1:2] == [b"-c"]:
        return None  # a run script's shell, before it execs the service
    if uid == ids.POSTGRES and os.path.basename(argv[0].split(b" ")[0]) == b"postgres":
        return "postgres"
    if uid == ids.API and any(a.endswith(b"gunicorn") for a in argv[:2]):
        return "api"
    if b"procrastinate" in argv:
        for name, queue in (
            ("worker", b"pipeline"), ("intake", b"intake"), ("courier", b"outbound,mail"),
            ("keeper", b"backup"),
        ):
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
# One container S 12.1: the container has CAP_SETPCAP, so `entry` shrank the bounding set to
# the supervisor's three (CapBnd e0, where 0.6.0 measured eb).
expect("PID 1 CapBnd", one["CapBnd"], supervisor)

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
  .github/scripts/compose-secrets-check.sh one "$container"
  local before
  before=$(vault_digest "$container")

  # (e) a stop ends the container with exit code 0 (never 137, Docker's SIGKILL), well
  # within the grace of the user's file (stop_grace_period 100 s) for services at rest.
  local start elapsed code
  start=$(date +%s)
  docker stop --time 100 "$container" >/dev/null
  elapsed=$(($(date +%s) - start))
  code=$(docker inspect --format '{{.State.ExitCode}}' "$container")
  echo "docker stop took ${elapsed}s, ExitCode $code"
  [ "$elapsed" -le 30 ] || fail "docker stop took ${elapsed}s"
  [ "$code" = 0 ] || fail "the container exited with $code"
  # PostgreSQL stopped fast (S 7: SIGINT): the last request is followed by the last shutdown
  # (the start step's own server wrote an earlier pair).
  local log fast down
  log=$(docker logs "$container" 2>&1)
  fast=$(grep -n 'received fast shutdown request' <<<"$log" | tail -n 1 | cut -d: -f1)
  down=$(grep -n 'database system is shut down' <<<"$log" | tail -n 1 | cut -d: -f1)
  [ -n "$fast" ] && [ -n "$down" ] && [ "$fast" -lt "$down" ] ||
    fail "no fast shutdown of PostgreSQL in the log (request at '$fast', shut down at '$down')"
  if grep -n 'terminating connection\|was interrupted\|automatic recovery' <<<"$log" | tail -n 3 | grep -q .; then
    echo "note: the log mentions an interrupted database or recovery (the start of a recovery, if any, is shown above)"
  fi

  # (g) a second start makes no new key and places the same ones again (the tmpfs is new).
  docker start "$container" >/dev/null
  wait_healthy "$container"
  keys "$container"
  [ "$(vault_digest "$container")" = "$before" ] || fail "the second start changed the vault"
  .github/scripts/compose-secrets-check.sh one "$container"
  echo "the second start made no new key"
}

# After a refusal no process of uid 999 exists (S 6.1, S 6.4, S 18.4: the postgres service
# idles as nobody, uid 65534). For the jobs that start a refusal (one-gate, one-orphan).
no_database_process() {
  local container=$1 found
  found=$(docker exec -i "$container" sh -s <<'SH'
for p in /proc/[0-9]*; do
  uid=$(awk '/^Uid:/ { print $2 }' "$p/status" 2>/dev/null)
  if [ "$uid" = 999 ]; then
    echo "${p#/proc/}: $(tr '\000' ' ' <"$p/cmdline" | cut -c1-80)"
  fi
done
true
SH
)
  [ -z "$found" ] || fail "$container: a process of uid 999 after a refusal: $found"
  echo "$container: no process of uid 999"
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
    # The server forks a child per request, and a child shows the server's command line until
    # it execs its tool: only a process whose parent is none of them is a server.
    servers = []
    for pid in found:
        try:
            parent = int(status(pid)["PPid"])
        except (OSError, KeyError, ValueError):
            continue
        if parent not in found:
            servers.append(pid)
    return servers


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


EXPECTED = ("postgres", "api", "worker", "intake", "courier", "keeper", "caddy", "publish", "parser")


def service_of(argv: list[bytes], uid: int) -> str | None:
    """Which service a process is the main process of, by its command line and uid."""
    if argv[0] == b"/bin/sh" and argv[1:2] == [b"-c"]:
        return None  # a run script's shell, before it execs the service
    if uid == ids.POSTGRES and os.path.basename(argv[0].split(b" ")[0]) == b"postgres":
        return "postgres"
    if uid == ids.API and any(a.endswith(b"gunicorn") for a in argv[:2]):
        return "api"
    if b"procrastinate" in argv:
        for name, queue in (
            ("worker", b"pipeline"), ("intake", b"intake"), ("courier", b"outbound,mail"),
            ("keeper", b"backup"),
        ):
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

# The vault: root's, 0700, the four files of a fresh install 0400 (S 5.6: no database
# password is made in form one).
VAULT = ("backup_password", "installation_id", "master_key", "secret_key")
expect("vault", owner_mode("/vault"), (0, 0, 0o700))
expect("vault files", sorted(os.listdir("/vault")), sorted(VAULT))
for name in VAULT:
    expect(f"vault {name}", owner_mode(f"/vault/{name}"), (0, 0, 0o400))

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
  docker exec "$1" sh -c 'cd /vault && sha256sum secret_key installation_id backup_password master_key' | sha256sum | cut -d' ' -f1
}

# One start of <image> as the user's file (one container S 12.1) starts it, with fresh
# volumes named <prefix>-*; "$@" are extra docker run options (the pgdata mount or not).
start_like_the_file() {
  local name=$1 image=$2
  shift 2
  docker run --detach --name "$name" --read-only \
    --tmpfs /run:exec,mode=0755 --tmpfs /tmp:mode=1777 \
    --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER \
    --cap-add SETUID --cap-add SETGID --cap-add KILL --cap-add SETPCAP \
    --security-opt no-new-privileges:true \
    --env BRIEVIE_COMPOSE_REVISION=3 --env BRIEVIE_HOSTNAME=localhost \
    --volume "$name-secrets:/vault" \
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
  local image=$1 name
  # A database exists (PG_VERSION where Brievie keeps it, uid 999), the vault and the back-up's
  # settings are empty: a lost `secrets` volume. Never a new master key over it.
  docker run --rm --user 0 --network none --entrypoint sh \
    --volume one-refuse-pgdata:/p "$image" \
    -c 'mkdir -p /p/18/docker && echo 18 > /p/18/docker/PG_VERSION && chown -R 999:999 /p && chmod 0700 /p/18/docker'
  start_like_the_file one-refuse "$image" --volume one-refuse-pgdata:/var/lib/postgresql
  expect_refusal one-refuse data_without_keys "Er zijn al gegevens, maar de sleutels ontbreken."
  no_database_process one-refuse
  # A file without the pgdata line: the start cannot see a database, so it makes nothing.
  start_like_the_file one-nopg "$image"
  expect_refusal one-nopg pgdata_not_mounted "Zet 'pgdata:/var/lib/postgresql' terug in de regel volumes"
  no_database_process one-nopg
  for name in one-refuse one-nopg; do
    docker rm --force "$name" >/dev/null
    docker volume rm --force "$name-secrets" "$name-documents" "$name-backup-config" >/dev/null
  done
  docker volume rm --force one-refuse-pgdata >/dev/null
}

# A statement as the superuser on a stopped install's database (<project>_pgdata), by a
# throwaway server of <image> with the image's own configuration (uid 999, peer, the socket
# in a tmpfs). For a job whose container is refused or stopped: no server runs then, and
# none may (the lock). Prints the result rows, `-tA`.
offline_sql() {
  local image=$1 volume=$2 statement=$3
  docker run --rm --user 999:999 --network none \
    --tmpfs /run/postgresql:uid=999,gid=999,mode=0700 \
    --volume "$volume:/var/lib/postgresql" -e "STATEMENT=$statement" \
    --entrypoint sh "$image" -euc '
bin=/usr/lib/postgresql/18/bin
$bin/postgres -D /var/lib/postgresql/18/docker -c listen_addresses= \
  -c config_file=/etc/brievie/postgres/postgresql.conf \
  -c hba_file=/etc/brievie/postgres/pg_hba.conf -c ident_file=/etc/brievie/postgres/pg_ident.conf \
  -c unix_socket_directories=/run/postgresql -c lc_messages=C >/tmp/server.log 2>&1 &
server=$!
for _ in $(seq 1 120); do
  $bin/pg_isready -q -h /run/postgresql -U postgres -d postgres && break
  sleep 1
done
$bin/psql -h /run/postgresql -U postgres -d brievie -v ON_ERROR_STOP=1 -tAq -c "$STATEMENT"
kill -INT "$server"
wait "$server" || true
'
}

# A statement on an install's database as <role> (root is mapped to each by pg_ident): through
# the running container's server when it answers, else (a refused, idle or stopped container:
# no server runs, and none may beside it) by a throwaway server of <image> on <volume> after
# the container is stopped. Prints the rows, `-tA`.
db_sql() {
  local container=$1 image=$2 volume=$3 role=$4 statement=$5
  local bin=/usr/lib/postgresql/18/bin
  if [ "$(docker inspect --format '{{.State.Running}}' "$container" 2>/dev/null)" = true ] &&
    docker exec "$container" $bin/pg_isready -q -h /run/postgresql -U postgres -d postgres; then
    docker exec "$container" $bin/psql -h /run/postgresql -U "$role" -d brievie \
      -v ON_ERROR_STOP=1 -tAq -c "$statement"
    return
  fi
  docker stop "$container" >/dev/null 2>&1 || true
  if [ "$role" != postgres ]; then
    statement="set role $role; $statement"
  fi
  offline_sql "$image" "$volume" "$statement"
}

# Carry-forward of Task 6 (plan Task 9, job one-restart): how many `s6-notifyoncheck` pollers
# run in <container> (each readiness check starts one; none may be left after a start).
pollers() {
  local container=$1
  docker exec "$container" sh -c 'for p in /proc/[0-9]*; do tr "\000" " " < "$p/cmdline" 2>/dev/null; echo; done' |
    awk '$1 ~ /(^|\/)s6-notifyoncheck$/' | wc -l | tr -d ' '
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
  # Docker's own verdict within a minute (0.9.4: the image's `health --wait` answers a stopped
  # start at once; before, Docker said "starting" for ten minutes).
  local health="" waited=0
  for waited in $(seq 1 60); do
    health=$(docker inspect --format '{{.State.Health.Status}}' "$container")
    [ "$health" = unhealthy ] && break
    sleep 1
  done
  [ "$health" = unhealthy ] || fail "$container: Docker says '$health' 60 s after $want"
  echo "$container: $want, up, idle, unhealthy (Docker: after about ${waited} s more)"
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
  echo "$container: the health check says: $(docker exec "$container" /app/deploy/brievie/health 2>&1 | head -c 400)"
  for name in postgres caddy worker keeper intake; do
    echo "$container: $name: $(docker exec "$container" /command/s6-svstat "/run/service/$name" 2>&1 | head -c 200)"
  done
  fail "$container: health '$health' after 300 s"
}

# One container S 13.1 (`one-stack`): the database as the running container has it. Every
# assertion is made from /proc, the filesystem and real connections inside the container, as
# the uid concerned; nothing is read from what the image claims. Prints names, modes and
# errno names only.
database() {
  local container=$1
  docker exec -i "$container" /opt/venv/bin/python -I - <<'PY' || fail "the database is not as spec S 5 and S 16 say"
import errno
import os
import socket
import stat
import subprocess
import sys

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402

PSQL = "/usr/lib/postgresql/18/bin/psql"
SOCKET_DIR = "/run/postgresql"
problems: list[str] = []


def expect(what: str, got: object, want: object) -> None:
    ok = got == want
    print(("ok   " if ok else "FAIL ") + f"{what}: {got!r}" + ("" if ok else f", expected {want!r}"))
    if not ok:
        problems.append(what)


def status(pid: int | str) -> dict[str, str]:
    fields = {}
    with open(f"/proc/{pid}/status") as handle:
        for line in handle:
            name, _, value = line.partition(":")
            fields[name] = value.strip()
    return fields


# (1) Only Caddy listens on TCP: 8080 and 8443 (state 0A = LISTEN in /proc/net/tcp and tcp6);
# Docker's own resolver on 127.0.0.11 belongs to dockerd, not to a process of the container.
ports = set()
for table in ("/proc/net/tcp", "/proc/net/tcp6"):
    with open(table) as handle:
        next(handle)
        for line in handle:
            fields = line.split()
            if fields[3] == "0A" and fields[1].split(":")[0] != "0B00007F":
                ports.add(int(fields[1].rsplit(":", 1)[1], 16))
expect("TCP listeners", sorted(ports), [8080, 8443])


def psql(uid: int, gid: int, role: str, sql: str) -> subprocess.CompletedProcess[str]:
    """psql over the socket as that uid (root: uid 0), as the database role `role`."""
    return subprocess.run(
        [PSQL, "-h", SOCKET_DIR, "-U", role, "-d", "brievie", "-Atq", "-c", sql],
        user=uid, group=gid, extra_groups=[gid] if uid else [],
        env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60, check=False,
    )


def setting(name: str) -> str:
    row = ids.PROCESSES["postgres"]
    result = psql(row.uid, row.gid, "postgres", f"show {name}")
    return result.stdout.strip() if result.returncode == 0 else f"error: {result.stderr.strip()[-80:]}"


# (2) The server's own settings (S 5.3, S 5.4), asked of the running server.
for name, want in (("listen_addresses", ""), ("fsync", "on"), ("full_page_writes", "on"),
                   ("data_checksums", "on"), ("allow_alter_system", "off"),
                   ("synchronous_commit", "on"), ("unix_socket_permissions", "0770"),
                   ("unix_socket_group", ""), ("jit", "off"),
                   ("max_parallel_workers_per_gather", "0"), ("log_min_error_statement", "panic")):
    expect(f"SHOW {name}", setting(name), want)


# (3) EACCES on the socket for the parser, Caddy and publish (not in group db); the rest of
# the processes of the table that connect are in it.
def connect_errno(name: str) -> int:
    row = ids.PROCESSES[name]
    child = os.fork()
    if child == 0:
        code = 0
        try:
            os.setgroups([row.gid, *row.groups])
            os.setgid(row.gid)
            os.setuid(row.uid)
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.connect(f"{SOCKET_DIR}/.s.PGSQL.5432")
        except OSError as error:
            code = error.errno or 255
        os._exit(code)
    _, wait = os.waitpid(child, 0)
    return os.waitstatus_to_exitcode(wait)


for name in ("parser", "caddy", "publish"):
    expect(f"{name} on /run/postgresql", errno.errorcode.get(connect_errno(name)), "EACCES")
for name in ("api", "worker", "intake", "courier", "keeper", "init"):
    expect(f"{name} on /run/postgresql", connect_errno(name), 0)

# (4) The peer matrix of S 5.5: a uid reaches exactly the roles of the table; root (one-off
# commands only) reaches all four.
roles = ("brievie_app", "brievie_owner", "brievie_backup", "postgres")
allowed = {
    "api": {"brievie_app"}, "worker": {"brievie_app"}, "intake": {"brievie_app"},
    "courier": {"brievie_app"},
    "keeper": {"brievie_app", "brievie_backup"},
    "init": {"brievie_owner", "brievie_backup", "postgres"},
    "postgres": {"postgres"},
}
for user, may in allowed.items():
    row = ids.PROCESSES[user]
    groups = [row.gid, *row.groups]
    for role in roles:
        result = subprocess.run(
            [PSQL, "-h", SOCKET_DIR, "-U", role, "-d", "brievie", "-Atq", "-c", "select current_user"],
            user=row.uid, group=row.gid, extra_groups=groups,
            env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=60, check=False,
        )
        got = result.returncode == 0 and result.stdout.strip() == role
        expect(f"peer {user} as {role}", got, role in may)
for role in roles:
    result = psql(0, 0, role, "select current_user")
    expect(f"peer root as {role}", result.stdout.strip(), role)

# (5) Capabilities. PID 1: the supervisor's three (CapBnd e0). Every process that is not
# root holds none. What `docker exec` starts (this program) has at most the container's
# seven (CHOWN DAC_OVERRIDE FOWNER SETUID SETGID KILL SETPCAP) and no_new_privs.
one = status(1)
for field in ("CapEff", "CapPrm", "CapBnd"):
    expect(f"PID 1 {field}", one[field], "00000000000000e0")
mine = status("self")
expect("docker exec CapBnd (seven)", mine["CapBnd"], "00000000000001eb")
expect("docker exec NoNewPrivs", mine["NoNewPrivs"], "1")
held = 0
for entry in os.listdir("/proc"):
    if not entry.isdigit() or int(entry) == 1:
        continue
    try:
        st = status(int(entry))
    except OSError:
        continue
    if int(st["Uid"].split()[0]) != 0 and (st["CapEff"] != "0" * 16 or st["CapPrm"] != "0" * 16):
        held += 1
        problems.append(f"pid {entry} ({st['Name']}) holds capabilities")
expect("non-root processes holding a capability", held, 0)


# (6) Modes and owners of S 16.2 and of the socket (S 5.3), read from the running container.
def owner_mode(path: str) -> tuple[int, int, int]:
    info = os.lstat(path)
    return info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)


P = ids.POSTGRES
for path, want in (
    ("/vault", (0, 0, 0o700)),
    ("/vault/master_key", (0, 0, 0o400)),
    ("/var/lib/postgresql", (P, P, 0o700)),
    ("/var/lib/postgresql/18/docker", (P, P, 0o700)),
    ("/var/lib/postgresql/brievie.lock", (P, P, 0o600)),
    (SOCKET_DIR, (P, ids.DB_GID, 0o2750)),
    (f"{SOCKET_DIR}/.s.PGSQL.5432", (P, ids.DB_GID, 0o770)),
    ("/data/documents", (ids.API, ids.DATA_GID, 0o2770)),
    ("/data/backup-config", (ids.KEEPER, ids.KEEPER, 0o700)),
    ("/caddy-data", (ids.CADDY, ids.CADDY, 0o700)),
    ("/data/authority", (ids.CADDY, ids.AUTHORITY_GID, 0o2750)),
    ("/update-backup", (ids.KEEPER, ids.KEEPER, 0o700)),
):
    expect(f"owner and mode of {path}", owner_mode(path), want)

# (7) The lock (S 6.3) is held by the running server: a second flock fails at once, and
# /proc/locks lists a FLOCK on the lock file's inode for a process of uid 999.
lock_path = "/var/lib/postgresql/brievie.lock"
second = subprocess.run(["flock", "-n", lock_path, "true"], capture_output=True, check=False)
expect("a second flock on brievie.lock (1 = taken)", second.returncode, 1)
inode = os.stat(lock_path).st_ino
holders = []
with open("/proc/locks") as handle:
    for line in handle:
        fields = line.split()
        if "FLOCK" in fields and fields[5].split(":")[-1] == str(inode):
            holders.append(int(fields[4]))
expect("a FLOCK on brievie.lock is held", bool(holders), True)
for pid in holders:
    expect(f"the holder (pid {pid}) is uid 999", int(status(pid)["Uid"].split()[0]), P)

if problems:
    print("PROBLEMS:", *problems, sep="\n  ", file=sys.stderr)
    sys.exit(1)
print("the database: no TCP, the socket for group db only, peer per uid, no capability, owners and modes")
PY
}

# Task 8 (one container S 11, S 9.3): the container's one log is quiet. After a failing search
# and a unique violation made on the database (planted term and e-mail address), neither value
# is in any line of `docker logs`; gunicorn has no control-socket error; and the only ERROR
# line PostgreSQL may write is the unique index of a queueing lock (Procrastinate, ruling of
# the Task 8 review: the locks stay, the line is named in docs/PRIVACY.md). Also: the check
# phase's facts reached the flags (`postgres-version`).
PLANTED_TERM="planted-search-term-7f3a91"
PLANTED_ADDRESS="planted-7f3a91@example.test"
QUEUEING_LOCK_CONSTRAINT="procrastinate_jobs_queueing_lock_idx_v1"

quiet_logs() {
  local container=$1 jar=${2:?cookie jar} log pids cancel_pid unique_pid work workspace token status
  work=$(mktemp -d)
  # (1) The real app path (review of Task 8, N1): the server admin's session searches for the
  # planted term through the web API, which is what a member does; the term must then be in no
  # line of the container's log (Django, gunicorn, PostgreSQL). A copy of the jar, read only.
  cp "$jar" "$work/jar"
  workspace=$(curl --fail --silent --show-error --insecure --cookie "$work/jar" \
    https://localhost/api/v1/workspaces |
    python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["id"])') ||
    fail "the workspaces of the admin session could not be listed"
  token=$(awk '$6 == "csrftoken" { print $7 }' "$work/jar" | tail -n 1)
  test -n "$token" || fail "no CSRF cookie in the admin session's jar"
  status=$(curl --silent --show-error --insecure --cookie "$work/jar" --output /dev/null \
    --write-out '%{http_code}' --request POST --header "X-CSRFToken: $token" \
    --header 'Content-Type: application/json' --header "Referer: https://localhost/" \
    --data "{\"q\": \"$PLANTED_TERM\"}" \
    "https://localhost/api/v1/workspaces/$workspace/documents/search")
  test "$status" = 200 || fail "the planted search through the app answered $status, not 200"
  rm -rf "$work"
  # (2) Two failures made on the database itself, each in a session whose process id is
  # printed: a cancelled statement that mentions the term, and a unique violation whose DETAIL
  # would hold the address. psql's own answer is thrown away: the point is what the SERVER
  # logs. The line of each is looked for by that process id (the positive control: the check
  # cannot pass because the connection failed).
  pids=$(docker exec -i -e "TERM_VALUE=$PLANTED_TERM" -e "ADDRESS_VALUE=$PLANTED_ADDRESS" "$container" \
    /opt/venv/bin/python -I - <<'PY'
import os
import re
import subprocess
import sys

PSQL = "/usr/lib/postgresql/18/bin/psql"
term, address = os.environ["TERM_VALUE"], os.environ["ADDRESS_VALUE"]


def run(script: str, role: str) -> tuple[int, str]:
    done = subprocess.run(
        [PSQL, "-h", "/run/postgresql", "-U", role, "-d", "brievie", "-Atq", "-v", "ON_ERROR_STOP=1", "-f", "-"],
        input=script, env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True,
        timeout=60, check=False,
    )
    match = re.match(r"(\d+)\n", done.stdout)
    if done.returncode == 0 or match is None:
        sys.exit("a planted failure did not happen as planned")
    return int(match.group(1)), done.stderr


cancel_pid, _ = run(
    "select pg_backend_pid();\nset statement_timeout = 200;\n"
    f"select pg_sleep(5) from generate_series(1, 1) where '{term}' = '{term}';\n",
    "brievie_app",
)
# One transaction: the table is made, the second row fails, nothing is kept.
unique_pid, _ = run(
    "begin;\nselect pg_backend_pid();\ncreate table planted (email text unique);\n"
    f"insert into planted values ('{address}');\ninsert into planted values ('{address}');\n",
    "brievie_owner",
)
print(cancel_pid, unique_pid)
PY
  ) || fail "the planted failures could not be made"
  read -r cancel_pid unique_pid <<<"$pids"
  sleep 2
  log=$(docker logs "$container" 2>&1)
  if printf '%s\n' "$log" | grep -F -e "$PLANTED_TERM" -e "$PLANTED_ADDRESS" >/dev/null; then
    fail "a planted search term or e-mail address is in the container log"
  fi
  if printf '%s\n' "$log" | grep -F "Control server error" >/dev/null; then
    fail "the container log holds a gunicorn \"Control server error\" line"
  fi
  # The positive control: the two planted ERROR lines ARE in the log.
  printf '%s\n' "$log" | grep -E "^postgres .*\[$cancel_pid\] ERROR: +canceling statement due to statement timeout" >/dev/null ||
    fail "the planted cancelled statement left no ERROR line (is the log read at all?)"
  printf '%s\n' "$log" | grep -E "^postgres .*\[$unique_pid\] ERROR: +duplicate key value violates unique constraint \"planted_email_key\"" >/dev/null ||
    fail "the planted unique violation left no ERROR line (is the log read at all?)"
  # Every other ERROR of PostgreSQL: only the queueing lock's index is allowed. The two
  # planted ones are told by their process id, not by a bare substring.
  local others
  others=$(printf '%s\n' "$log" | grep -E '^postgres .*ERROR:' |
    grep -v -e "\[$cancel_pid\] ERROR: *canceling statement" \
      -e "\[$unique_pid\] ERROR: *duplicate key value violates unique constraint \"planted_email_key\"" \
      -e "violates unique constraint \"$QUEUEING_LOCK_CONSTRAINT\"" || true)
  if [ -n "$others" ]; then
    echo "$others" | head -n 20 >&2
    fail "PostgreSQL logged an ERROR line that is not allowed"
  fi
  echo "the log: a search through the app and two planted failures left no value; no control-socket error; no ERROR but the planted two and the queueing lock's"
}

# The check phase's facts reach the status page (S 9.3): the flag entry publishes, and the
# server admin's answer (the cookie jar of the recovery-sheet step) lists the code.
facts() {
  local container=$1 jar=${2:?cookie jar} version answer
  version=$(docker exec "$container" cat /run/brievie/flags/postgres-version) ||
    fail "flags/postgres-version is not there"
  case "$version" in 18.[0-9]*) ;; *) fail "flags/postgres-version is not 18.N" ;; esac
  answer=$(curl --fail --silent --show-error --insecure --cookie "$jar" \
    https://localhost/api/v1/server/external-access)
  printf '%s' "$answer" | python3 -c '
import json, sys
checks = json.load(sys.stdin)["checks"]
found = [c for c in checks if c["code"] == "postgres_version"]
assert found and found[0]["value"].startswith("18."), checks
print("the status page lists postgres_version", found[0]["value"])
' || fail "the status endpoint does not list postgres_version"
}

stack() {
  local container=$1
  database "$container"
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
    for name in ("keeper", "api", "intake", "courier"):
        if as_process(name, read) != 0:
            problems.append(f"{name} cannot read the worker's file")
    for name in ("caddy", "parser", "publish", "init"):
        if as_process(name, read) != 100 + errno.EACCES:
            problems.append(f"{name} is not refused the worker's file")
    os.unlink(NAME)


# courier judges every outgoing address against the container's own (apps.common.outbound,
# export-integration S 5.2): it reads them from /proc/net as its own uid, or refuses every call.
from apps.installer.entry import own_addresses as read_own  # noqa: E402


def own_addresses() -> int:
    return 0 if read_own() else 1


if as_process("courier", own_addresses) != 0:
    problems.append("courier cannot read its own addresses from /proc/net")
else:
    print("courier reads its own addresses from /proc/net")
if problems:
    print("\n".join(problems), file=sys.stderr)
    sys.exit(1)
print("the documents tree: shared by its writers and the keeper, closed to the others")
PY
}

# --- brievie-manage (plan Task 7; one container S 10.1, owner decision E2) ---------------------
# Management commands on the running server, by `docker exec <container> brievie-manage ...`:
# refused before the start is `ready` and for a command that is not on the list; each listed
# command works and runs as its process. While `reset_password` waits at its prompt, its
# process is read from /proc: the borrowed uid, gid and groups, no capability in any set (the
# bounding set too) and no_new_privs. The `docker exec` side (at most the container's seven
# capabilities, NoNewPrivs 1) is `database` step (5). It uses the account recovery-sheet-check.sh
# made and resets its password, which ends every session of it: the job runs this after every
# step that uses its cookie jar. Prints names, ids and exit codes only; the password is masked
# and asserted absent from the output.
MANAGE_EMAIL="ci@example.invalid"

brievie_manage() {
  local container=$1 image out rc command workspace password pid
  wait_healthy "$container"
  image=$(docker inspect --format '{{.Config.Image}}' "$container")

  # Before `ready`: a container of the image that never started has no state at all.
  rc=0
  out=$(docker run --rm --network none --read-only --cap-drop ALL \
    --entrypoint /usr/local/bin/brievie-manage "$image" backup_status 2>&1) || rc=$?
  [ "$rc" = 1 ] || fail "brievie-manage before ready ended with $rc, expected 1"
  grep -q brievie_not_ready <<<"$out" || fail "brievie-manage before ready did not say brievie_not_ready"
  passed "brievie-manage refuses before ready"

  for command in migrate shell dbshell restore_install createsuperuser; do
    rc=0
    out=$(docker exec "$container" brievie-manage "$command" 2>&1) || rc=$?
    [ "$rc" = 2 ] || fail "brievie-manage $command ended with $rc, expected 2"
    grep -q command_not_listed <<<"$out" || fail "brievie-manage $command was not refused"
  done
  passed "brievie-manage refuses commands that are not listed"

  # Every listed command on the running server, with arguments that change nothing lasting.
  workspace=$(docker exec -u 999 "$container" /usr/lib/postgresql/18/bin/psql -h /run/postgresql \
    -U postgres -d brievie -Atqc 'select id from workspaces_workspace order by created_at limit 1')
  [ -n "$workspace" ] || fail "no workspace to configure"
  docker exec "$container" brievie-manage backup_status >/dev/null || fail "backup_status (keeper)"
  docker exec "$container" brievie-manage backup_init --help >/dev/null || fail "backup_init (keeper)"
  docker exec "$container" brievie-manage sweep_storage >/dev/null || fail "sweep_storage (keeper)"
  docker exec "$container" brievie-manage set_server_admin --email "$MANAGE_EMAIL" >/dev/null ||
    fail "set_server_admin (api)"
  docker exec "$container" brievie-manage configure_ai --workspace "$workspace" --mode off >/dev/null ||
    fail "configure_ai (api)"
  passed "brievie-manage runs backup_status, backup_init, sweep_storage, set_server_admin, configure_ai"

  # reset_password: getpass reads stdin without a terminal (exec -i, no -t). The password comes
  # after a pause, so the process can be read while it waits.
  password=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
  echo "::add-mask::$password"
  out=$(mktemp)
  { sleep 8; printf '%s\n%s\n' "$password" "$password"; } |
    docker exec -i "$container" brievie-manage reset_password --email "$MANAGE_EMAIL" >"$out" 2>&1 &
  pid=$!
  docker exec -i "$container" /opt/venv/bin/python -I - <<'PY' || { wait "$pid" || true; fail "the borrowed process is not the api's, or holds a capability"; }
import os
import sys
import time

sys.path.insert(0, "/app")
from apps.common import ids  # noqa: E402

row = ids.PROCESSES["api"]
want = {
    "Uid": " ".join([str(row.uid)] * 4),
    "Gid": " ".join([str(row.gid)] * 4),
    "Groups": " ".join(str(g) for g in sorted({row.gid, *row.groups})),
    "CapInh": "0" * 16, "CapPrm": "0" * 16, "CapEff": "0" * 16,
    "CapBnd": "0" * 16, "CapAmb": "0" * 16,
    "NoNewPrivs": "1",
}
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    for entry in os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == os.getpid():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
            with open(f"/proc/{entry}/status") as handle:
                status = dict(line.rstrip("\n").split(":\t", 1) for line in handle if ":\t" in line)
        except OSError:
            continue
        if b"/app/manage.py" not in argv or b"reset_password" not in argv:
            continue
        if status["Uid"].split()[0] == "0":
            continue  # brievie-manage itself, waiting for its child as root
        got = {name: " ".join(sorted(status[name].split(), key=int)) if name == "Groups" else status[name].replace("\t", " ") for name in want}
        for name, value in want.items():
            print(("ok   " if got[name] == value else "FAIL ") + f"reset_password {name}: {got[name]}")
        sys.exit(0 if got == want else 1)
    time.sleep(0.2)
print("FAIL no reset_password process seen", file=sys.stderr)
sys.exit(1)
PY
  rc=0
  wait "$pid" || rc=$?
  [ "$rc" = 0 ] || { cat "$out" >&2; fail "brievie-manage reset_password ended with $rc"; }
  grep -q "Het wachtwoord is ingesteld" "$out" || { cat "$out" >&2; fail "reset_password did not say it was set"; }
  if grep -qF "$password" "$out"; then
    fail "the new password is in the output of reset_password"
  fi
  rm -f "$out"
  # The container log names the command and its exit code, never an argument.
  docker logs "$container" 2>&1 | grep -q "brievie-manage: reset_password as api, exit 0" ||
    fail "the container log does not name brievie-manage's command and exit code"
  if docker logs "$container" 2>&1 | grep -qF "$MANAGE_EMAIL"; then
    fail "an e-mail address of a brievie-manage command is in the container log"
  fi
  passed "brievie-manage reset_password works as the api's uid with no capability"

  # Without a terminal and without input (`docker exec` without -i, `docker compose exec -T`):
  # one sentence and a non-zero exit, never a traceback (0.9.5 test report); nothing changes.
  rc=0
  out=$(docker exec "$container" brievie-manage reset_password --email "$MANAGE_EMAIL" </dev/null 2>&1) || rc=$?
  [ "$rc" != 0 ] || fail "reset_password without input ended with 0"
  grep -q "Er kwam geen wachtwoord binnen" <<<"$out" || { echo "$out" >&2; fail "reset_password without input did not say so"; }
  if grep -q "Traceback" <<<"$out"; then
    echo "$out" >&2
    fail "reset_password without input printed a traceback"
  fi
  passed "brievie-manage reset_password without input says so in one sentence"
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


for name in ("intake", "api", "worker", "courier", "caddy", "parser"):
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

# --- the one-container form (spec S 5, S 13.1) ----------------------------------------------

PG_BIN=/usr/lib/postgresql/18/bin

measured() { echo "MEASURED $*"; }
passed() { echo "CHECK PASS $*"; }

# The options of S 12.1 (the file's `read_only`, `tmpfs`, `cap_drop`, `cap_add`,
# `security_opt`, `logging`) for a scratch container of the image.
container_options() {
  printf '%s\n' --read-only \
    --tmpfs /run:exec,mode=0755,size=2g --tmpfs /tmp:mode=1777,size=512m \
    --cap-drop ALL --cap-add CHOWN --cap-add DAC_OVERRIDE --cap-add FOWNER \
    --cap-add SETUID --cap-add SETGID --cap-add KILL --cap-add SETPCAP \
    --security-opt no-new-privileges:true \
    --log-driver json-file --log-opt max-size=10m --log-opt max-file=3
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
  mapfile -t options < <(container_options)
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
check(sorted(db.gr_mem) == ["api", "courier", "init", "intake", "keeper", "worker"], f"members of db: {sorted(db.gr_mem)}")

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
        ("courier", "brievie_app"), ("keeper", "brievie_app"), ("keeper", "brievie_backup"),
        ("init", "brievie_owner"), ("init", "brievie_backup"), ("init", "postgres"),
        ("postgres", "postgres"),
    }
    roles = ("brievie_app", "brievie_owner", "brievie_backup", "postgres")
    for user in ("api", "worker", "intake", "courier", "keeper", "init", "postgres"):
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

# --- the owners of the volumes (one container S 7.3, S 8.4): a 0.6.0 tree re-owned by the image ---------------------------------------------------

OWNER_VOLUMES="documents authority backup-config caddy-data update-backup backup secrets"

# One start as the user's file starts it: PostgreSQL is inside the image, so nothing runs
# beside it. /backup is mounted too, only so that the links planted below have a target the
# pass could wrongly follow.
owners_start() {
  start_like_the_file one-owners "$1" \
    --env BRIEVIE_HTTPS_PORT=8443 \
    --volume one-owners-pgdata:/var/lib/postgresql \
    --volume one-owners-authority:/data/authority \
    --volume one-owners-caddy-data:/caddy-data \
    --volume one-owners-update-backup:/update-backup \
    --volume one-owners-backup:/backup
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
    mounts+=(--volume "one-owners-$volume:/v/$volume:ro")
  done
  docker run --rm --user 0 --network none --entrypoint find "${mounts[@]}" "$image" /v \
    -mindepth 1 -printf '%U:%G %m %y %n %p -> %l\n'
}

# The volumes as the old form leaves them: everything 10001 (Caddy's data root's), owner-only
# modes, plus what the pass must leave alone: links out of the volume, a hard link, a fifo.
owners_fill_old_form() {
  local image=$1 mounts=() volume
  for volume in $OWNER_VOLUMES; do
    mounts+=(--volume "one-owners-$volume:/v/$volume")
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
    if volume == "authority" and path.endswith(".tmp"):
        # The publisher (caddy-publish-root.sh) is running while this listing is made and
        # copies a key through "<name>.tmp": 0600 until its chmod, then renamed. The files
        # it leaves behind are judged under their own names.
        continue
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
  docker volume inspect --format '{{.Mountpoint}}' one-owners-documents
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
  wait_state one-owners ready
  docker rm --force one-owners >/dev/null
  # 2. The volumes as the old form leaves them, and a documents root the kernel refuses to
  #    re-own: the pass changes everything below it (bottom-up) and stops at the root, as a
  #    power cut just before the last step would. EPERM stands in for the power cut.
  owners_fill_old_form "$image"
  sudo chattr +i "$(documents_root)"
  owners_start "$image"
  wait_state one-owners failed:ownership
  grep -qF "ownership stopped (EPERM)" <<<"$(docker logs one-owners 2>&1)" ||
    fail "one-owners: the log does not say the pass stopped"
  sleep 5
  [ "$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' one-owners)" = "running 0" ] ||
    fail "one-owners: not up, or restarted"
  [ "$(owners_running_services one-owners)" = "0" ] || fail "one-owners: a service started"
  docker rm --force one-owners >/dev/null
  owners_expect "$image" stopped
  # 3. The next start finishes the pass, root last, and starts the services.
  sudo chattr -i "$(documents_root)"
  owners_start "$image"
  wait_state one-owners ready
  owners_expect "$image" done
  for _ in $(seq 1 60); do
    [ "$(owners_running_services one-owners)" != "0" ] && break
    sleep 1
  done
  [ "$(owners_running_services one-owners)" != "0" ] || fail "one-owners: no service started"
  docker rm --force one-owners >/dev/null
  # 4. Every root right: the next start walks nothing.
  owners_start "$image"
  wait_state one-owners ready
  last=$(docker logs one-owners 2>&1 | grep -F "brievie entry: ownership:" | tail -n 1 || true)
  [ "$last" = "brievie entry: ownership: 0 changed, 7 volumes already right, 0 left alone" ] ||
    fail "one-owners: a third start changed something: $last"
  owners_expect "$image" done
  echo "one-owners: re-owned, a stopped pass finished by the next start, the third a no-op"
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

# --- audit ops #5: what the health check sees besides the api ---------------------------

# Caddy that does not answer (stopped, so s6 still calls it up) and a worker whose heartbeat is
# old or gone must turn the check red, each with its own words; with both back, it is healthy.
# The worker's heartbeat counts only once it has been up five minutes, so this waits for that.
health_signals() {
  local container=$1 up="" out
  wait_healthy "$container"
  for _ in $(seq 1 420); do
    up=$(docker exec "$container" /command/s6-svstat /run/service/worker | sed -n 's/^up (pid [0-9]*\( pgid [0-9]*\)\{0,1\}) \([0-9]*\) seconds.*/\2/p')
    [ "${up:-0}" -ge 305 ] && break
    sleep 1
  done
  [ "${up:-0}" -ge 305 ] || fail "$container: the worker was never up for 305 s (up '$up')"
  docker exec "$container" /app/deploy/brievie/health >/dev/null ||
    fail "$container: unhealthy though the worker has beaten for over five minutes"
  passed "health: a worker that beats keeps the container healthy"

  # An old heartbeat, then none, in one call each so the thread's next beat cannot come between.
  # The worker thread can still beat between the `touch`/`rm` and the health call, so each
  # check tries up to five times and fails only when every try was healthy: a real bug is
  # healthy every time, the race only now and then.
  unhealthy_without() {
    local shell_command=$1 attempt
    out=""
    for attempt in 1 2 3 4 5; do
      out=$(docker exec "$container" sh -c "$shell_command" 2>&1) || return 0
    done
    return 1
  }
  unhealthy_without 'touch -d "@$(( $(date +%s) - 600 ))" /run/brievie/worker-state/heartbeat && /app/deploy/brievie/health' ||
    fail "$container: healthy with a heartbeat ten minutes old (five tries)"
  echo "$out" | grep -q "heartbeat is" || fail "$container: an old heartbeat is not named: $out"
  unhealthy_without 'rm -f /run/brievie/worker-state/heartbeat && /app/deploy/brievie/health' ||
    fail "$container: healthy without a heartbeat (five tries)"
  echo "$out" | grep -q "no heartbeat" || fail "$container: a missing heartbeat is not named: $out"
  passed "health: an old or missing heartbeat is unhealthy"

  # Caddy stopped (SIGSTOP): s6 sees it up, the port accepts, but no handshake completes.
  docker exec "$container" sh -c 'for d in /proc/[0-9]*; do [ "$(cat "$d/comm" 2>/dev/null)" = caddy ] && kill -STOP "${d#/proc/}"; done; true'
  out=$(docker exec "$container" /app/deploy/brievie/health 2>&1) && {
    docker exec "$container" sh -c 'for d in /proc/[0-9]*; do [ "$(cat "$d/comm" 2>/dev/null)" = caddy ] && kill -CONT "${d#/proc/}"; done; true'
    fail "$container: healthy with Caddy stopped"
  }
  docker exec "$container" sh -c 'for d in /proc/[0-9]*; do [ "$(cat "$d/comm" 2>/dev/null)" = caddy ] && kill -CONT "${d#/proc/}"; done; true'
  echo "$out" | grep -q "caddy does not answer" || fail "$container: a stopped Caddy is not named: $out"
  passed "health: a Caddy that does not answer is unhealthy"
  wait_healthy "$container"
  passed "health: healthy again once the heartbeat and Caddy are back"
}

case "${1:-}" in
  health-signals) health_signals "${2:?container name}" ;;
  healthy) wait_healthy "${2:?container name}" ;;
  proof) proof "${2:?container name}" ;;
  stack) stack "${2:?container name}" ;;
  quiet) quiet_logs "${2:?container name}" "${3:?cookie jar}" ;;
  facts) facts "${2:?container name}" "${3:?cookie jar}" ;;
  scan) scan "${2:?container name}" ;;
  manage) brievie_manage "${2:?container name}" ;;
  keys) keys "${2:?container name}" ;;
  parser) parser "${2:?container name}" ;;
  refusals) refusals "${2:?image}" ;;
  offline-sql) offline_sql "${2:?image}" "${3:?volume}" "${4:?statement}" ;;
  pollers) pollers "${2:?container}" ;;
  sql) db_sql "${2:?container}" "${3:?image}" "${4:?volume}" "${5:?role}" "${6:?statement}" ;;
  idle) idle "${2:?container name}" "${3:?state}" ;;
  no-database-process) no_database_process "${2:?container name}" ;;
  image-postgres) image_postgres "${2:?image}" ;;
  owners) owners "${2:?image}" ;;
  image-size) image_size "${2:?label}" "${3:?base image}" "${4:?image}" ;;
  *) fail "usage: one-check.sh proof|keys|parser|stack|quiet|facts|scan <container> | refusals|owners <image> | idle <container> <state> | image-postgres <image> | image-size <label> <base> <image>" ;;
esac
