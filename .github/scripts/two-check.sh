#!/usr/bin/env bash
# Checks of the two-container form, run on a CI runner against a running `brievie` container.
#
#   two-check.sh proof <container>   plan T1: the process model (spec S 3.3, 3.6); plan T3:
#                                    the keys and the environment per process (S 3.4, 3.5),
#                                    a second start, nothing of a key in any output
#   two-check.sh keys <container>    plan T3 only: the keys and environments of a running start
#   two-check.sh refusals <image>    plan T3: never a key over existing data (a database with
#                                    no vault and no back-up settings; no pgdata mount)
#   two-check.sh parser <container>  plan T5: the parser runs with no key and no socket, the
#                                    filter works in the image, the api's uid gets answers
#
# What a process may do is read from /proc inside the container (`docker exec` as root, with
# the container's capabilities), or tried as that process's uid in a forked child, never
# taken from the image's own claims. Nothing here prints a key or a setting's value: names,
# modes, owners, counts and errno names only. Needs PLANTED_TOKEN and PLANTED_REST_PASSWORD
# (planted by the job on `docker run`; they reach the api and the keeper only).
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

  # (f) plan T3: the keys and the environment per process; nothing of a key in any output.
  keys "$container"
  # (h) plan T5: no key and no socket for the parser.
  parser "$container"
  .github/scripts/compose-secrets-check.sh two "$container"
  local before
  before=$(vault_digest "$container")

  # (e) a stop ends the container within 15 s with exit code 0.
  local start elapsed code
  start=$(date +%s)
  docker stop --time 30 "$container" >/dev/null
  elapsed=$(($(date +%s) - start))
  code=$(docker inspect --format '{{.State.ExitCode}}' "$container")
  echo "docker stop took ${elapsed}s, ExitCode $code"
  [ "$elapsed" -le 15 ] || fail "docker stop took ${elapsed}s"
  [ "$code" = 0 ] || fail "the container exited with $code"

  # (g) a second start makes no new key and places the same ones again (the tmpfs is new).
  docker start "$container" >/dev/null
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

# The parser's filter in its children, measured by behaviour: the selftest under its uid.
selftest = as_process("parser", """
from apps.common import nosocket
print(" ".join(nosocket.selftest()) or "ok")
""")
expect("the selftest as the parser's uid", selftest, "ok")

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

PROBES = ("keeper", "api", "caddy")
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


def probe_pids() -> dict[str, int]:
    found: dict[str, int] = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as handle:
                argv = handle.read().split(b"\0")
        except OSError:
            continue
        if b"/app/deploy/brievie/probe" in argv:
            found[argv[argv.index(b"/app/deploy/brievie/probe") + 1].decode()] = int(pid)
    return found


deadline = time.monotonic() + 90
while time.monotonic() < deadline:
    if set(probe_pids()) == set(PROBES) and all(
        os.path.exists(f"/tmp/probe-{name}/ready") for name in PROBES
    ):
        break
    time.sleep(1)
else:
    sys.exit(f"the probes did not all start: {sorted(probe_pids())}")

expect("state", entry.read_state(), "ok")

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

# Each probe's environment: only its names, read as its own uid; another uid may not read it.
for name, pid in sorted(probe_pids().items()):
    read_end, write_end = os.pipe()

    def environment(pid: int = pid, write_end: int = write_end) -> int:
        with open(f"/proc/{pid}/environ", "rb") as handle:
            os.write(write_end, handle.read())
        return 0

    code = as_process(name, environment)
    os.close(write_end)
    data = b""
    while chunk := os.read(read_end, 65536):
        data += chunk
    os.close(read_end)
    expect(f"{name} reads its own environment", code, 0)
    found = dict(e.decode().partition("=")[::2] for e in data.split(b"\0") if e)
    allowed = entry.allowed_names(name)
    if not set(found) <= allowed:
        problems.append(f"{name}'s environment holds {sorted(set(found) - allowed)}")
    for holder, value in PLANTED.items():
        expect(f"the planted value of {holder} in {name}'s environment",
               value in found.values(), holder == name)
    print(f"probe {name}: {len(found)} variables, all on its list")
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
  docker logs "$name" 2>&1 | grep -qF "$sentence" || fail "$name: the log does not say why"
  [ -z "$(docker exec "$name" ls -A /vault)" ] || fail "$name: a key was made"
  if docker exec "$name" test -e /run/brievie/keys; then fail "$name: keys were placed"; fi
  sleep 5
  [ "$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' "$name")" = "running 0" ] ||
    fail "$name: not up, or restarted"
  if docker exec "$name" sh -c 'cat /proc/[0-9]*/cmdline 2>/dev/null' | tr '\0' ' ' |
    grep -q /app/deploy/brievie/probe; then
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
  expect_refusal two-nopg pgdata_not_mounted "pgdata:/var/lib/postgresql:ro"
}

case "${1:-}" in
  proof) proof "${2:?container name}" ;;
  keys) keys "${2:?container name}" ;;
  parser) parser "${2:?container name}" ;;
  refusals) refusals "${2:?image}" ;;
  *) fail "usage: two-check.sh proof|keys <container> | refusals <image>" ;;
esac
