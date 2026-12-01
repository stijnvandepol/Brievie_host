#!/usr/bin/env bash
# Checks of the two-container form, run on a CI runner against a running `brievie` container.
#
#   two-check.sh proof <container>   plan T1: the process model (spec S 3.3, 3.6); plan T3:
#                                    the keys and the environment per process (S 3.4, 3.5),
#                                    a second start, nothing of a key in any output
#   two-check.sh keys <container>    plan T3 only: the keys and environments of a running start
#   two-check.sh refusals <image>    plan T3: never a key over existing data (a database with
#                                    no vault and no back-up settings; no pgdata mount)
#   two-check.sh owners <image>      plan T4: volumes of the old form (uid 10001) re-owned per
#                                    process; a pass stopped halfway (EPERM on the documents
#                                    root) starts no service and is finished by the next start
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

# --- plan T4: the owners of the volumes ---------------------------------------------------

OWNER_VOLUMES="documents authority backup-config caddy-data update-backup backup secrets"

owners_start() {
  start_like_the_file two-owners "$1" \
    --volume two-owners-pgdata:/var/lib/postgresql:ro \
    --volume two-owners-authority:/data/authority \
    --volume two-owners-caddy-data:/caddy-data \
    --volume two-owners-update-backup:/update-backup \
    --volume two-owners-backup:/backup
}

wait_state() {
  local name=$1 want=$2 state=""
  for _ in $(seq 1 120); do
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

owners_running_probes() {
  docker exec "$1" sh -c 'cat /proc/[0-9]*/cmdline 2>/dev/null' | tr '\0' ' ' |
    grep -c /app/deploy/brievie/probe || true
}

owners() {
  local image=$1 last
  # 1. A first start makes the keys (the volumes are empty: a fresh install).
  owners_start "$image"
  wait_state two-owners ok
  docker rm --force two-owners >/dev/null
  # 2. The volumes as the old form leaves them, and a documents root the kernel refuses to
  #    re-own: the pass changes everything below it (bottom-up) and stops at the root, as a
  #    power cut just before the last step would. EPERM stands in for the power cut.
  owners_fill_old_form "$image"
  sudo chattr +i "$(documents_root)"
  owners_start "$image"
  wait_state two-owners failed:ownership
  docker logs two-owners 2>&1 | grep -qF "ownership stopped (EPERM)" ||
    fail "two-owners: the log does not say the pass stopped"
  sleep 5
  [ "$(docker inspect --format '{{.State.Status}} {{.RestartCount}}' two-owners)" = "running 0" ] ||
    fail "two-owners: not up, or restarted"
  [ "$(owners_running_probes two-owners)" = "0" ] || fail "two-owners: a service started"
  docker rm --force two-owners >/dev/null
  owners_expect "$image" stopped
  # 3. The next start finishes the pass, root last, and starts the services.
  sudo chattr -i "$(documents_root)"
  owners_start "$image"
  wait_state two-owners ok
  owners_expect "$image" done
  for _ in $(seq 1 60); do
    [ "$(owners_running_probes two-owners)" != "0" ] && break
    sleep 1
  done
  [ "$(owners_running_probes two-owners)" != "0" ] || fail "two-owners: no service started"
  docker rm --force two-owners >/dev/null
  # 4. Every root right: the next start walks nothing.
  owners_start "$image"
  wait_state two-owners ok
  last=$(docker logs two-owners 2>&1 | grep -F "brievie entry: ownership:" | tail -n 1 || true)
  [ "$last" = "brievie entry: ownership: 0 changed, 6 volumes already right, 0 left alone" ] ||
    fail "two-owners: a third start changed something: $last"
  owners_expect "$image" done
  echo "two-owners: re-owned, a stopped pass finished by the next start, the third a no-op"
}

case "${1:-}" in
  proof) proof "${2:?container name}" ;;
  keys) keys "${2:?container name}" ;;
  refusals) refusals "${2:?image}" ;;
  owners) owners "${2:?image}" ;;
  *) fail "usage: two-check.sh proof|keys <container> | refusals|owners <image>" ;;
esac
