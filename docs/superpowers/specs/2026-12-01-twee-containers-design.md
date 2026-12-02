# Brievie in two containers

Date: 2026-12-01. Branch `docs/two-containers-plan` (host). Design only; no product code.
Plan: `docs/superpowers/plans/2026-12-01-host-twee-containers.md`.
Builds on `2026-11-23-installatie-met-compose-design.md` ("CI", cited as CI S 4.4 and so on),
`2026-11-21-externe-toegang-design.md`, `2026-11-20-inname-zonder-iphone-design.md`, and the
DECISIONS entries "Installing with only a compose file" (PR #45), "Van buiten bereikbaar"
(PR #53), "Remote access is the user's own tool" (PR #65), "Intake" (PR #58, #64), U1 and B1.

## 1. Why

Owner decision of 2026-11-26: Brievie becomes **two containers**, `brievie` and the stock
`postgres:18`, so a NAS user pastes a short `docker-compose.yml` into Synology Container
Manager or Portainer, or types `docker compose up -d`. Today's compose-only file has nine
services and 405 lines (306 without comments); its length comes from telling nine services
where everything is. The advice behind the decision is
`.superpowers/advies-een-container.md` (option B with the separation of C).

Nothing in this design was run. Every claim about s6-overlay, capabilities, seccomp and a
read-only root is **from knowledge** and is proven or corrected by plan Task 1 before
anything else is built. No form of Brievie has been tried on a real Synology (CI D6).

## 2. What must stay true

1. No data is lost by switching, from either install kind; an emergency back-up exists
   before anything changes.
2. Old back-ups restore on the new form and new back-ups have the same paths inside
   (`/data/documents`, `/data/authority`, `/data/backup-config`).
3. The public-route rules of PR #53 and #65 do not change: Caddy is the only judge,
   by Host and proxy headers, fail closed.
4. The update gate keeps refusing before anything changes.
5. A process reads only its own keys. The keeper has no master key; the api has no owner
   or superuser password; the parser of a stranger's file has no key at all.
6. Paired iPhones stay paired (the CA in `caddy-data` is kept).
7. No Redis, no Celery, no Node runtime, no Docker socket.

## 3. The process model

### 3.1 The image

A new image **`ghcr.io/stijnvandepol/brievie:<version>`**, built from
`deploy/Dockerfile.brievie`: `FROM` the backend image of the same commit, plus the Caddy
binary (copied from the pinned `caddy:2.11.9@sha256:4851e54a...` base that
`Dockerfile.proxy` uses), `deploy/Caddyfile`, the supervisor and the files of
`deploy/brievie/`. It sets `BRIEVIE_LAYOUT=two` and `BRIEVIE_IN_CONTAINER=1`, has no
`USER` line (it starts as root) and `ENTRYPOINT ["/app/deploy/brievie/entry"]`.

`brievie-backend` and `brievie-proxy` keep being built for one more release (S 9). One image
serving both forms was rejected: the old files rely on the image's `USER brievie` and its
default `CMD` (the api), so changing either breaks an install that only raised its version.

### 3.2 The supervisor: s6-overlay (new dependency)

**s6-overlay v3** (ISC licence), the two release tarballs (`noarch` and the architecture's)
added by `ADD --checksum=sha256:...`, the version pinned exactly (the newest v3 at build time;
3.2.x is known). It is what Paperless-ngx and the linuxserver images use. It gets a DECISIONS
line. Rejected: supervisord (a Python package with an optional control socket, one more
thing running as root that can listen), tini plus a shell loop (no restart, no ordering, no
one-shots), and a supervisor of our own (signal handling and reaping are where such code is
wrong).

Rules for it, each tested:

- It listens on nothing and reads no input from any process it starts.
- Services are defined in `deploy/brievie/s6-rc.d/`; each `run` script is at most a few lines:
  set the uid, gid and groups (`s6-applyuidgid`), replace the environment (S 3.5), `exec`.
- `S6_READ_ONLY_ROOT=1`, `S6_BEHAVIOUR_IF_STAGE2_FAILS=0` (S 6.3 explains why the container
  does not exit on a refusal), `S6_SERVICES_GRACETIME=60000` (the worker's and keeper's minute) and
  `S6_KILL_GRACETIME=3000` (corrected by T1: this is the wait before the last processes are
  killed, and s6 sits it out in full on every stop; at 60000 a `docker stop` always took
  longer than Docker's grace and ended in `SIGKILL`, exit 137).

### 3.3 Processes and uids

Fixed numbers, baked into the image (`deploy/brievie/ids`, read by the shell scripts and by
`apps.common.ids`).

| Process | uid | Groups | What it is | Listens |
|---|---|---|---|---|
| `entry` then s6 | 0 | - | first-start step, then only starts the others | nothing |
| `keeper` | **10001** | `data`, `authority` | Procrastinate queue `backup`; the emergency back-up | nothing |
| `api` | 10002 | `data`, `parse` | gunicorn | `/run/brievie/api/api.sock` |
| `worker` | 10003 | `data`, `parse` | Procrastinate queue `pipeline` | nothing |
| `intake` | 10004 | `data`, `parse`, the scan gid | Procrastinate queue `intake` | nothing |
| `caddy` | 10005 | `web` | Caddy | `:8080`, `:8443` |
| `parser` | 10006 | - | parses a stranger's file (S 5) | `/run/brievie/parser/parser.sock` |
| `init` | 10007 | - | gate, roles, migrations (run once per start) | nothing |
| `publish` | 10005 | `authority` | copies the CA for the api and the back-up | nothing |

Groups: `data` 10010 (the documents tree), `web` 10011 (may open the api's socket: only
Caddy), `parse` 10012 (may open the parser's socket), `authority` 10013 (the keeper reads the
CA copy through it; members `keeper`).

**Why the keeper keeps 10001** (the open point of the advice): what carries uid 10001 today
is the back-up folder on the host, the files in `BRIEVIE_BACKUP_SECRETS_DIR` (0400, uid
10001), the documents volume and the scan share's group. Brievie can re-own its own Docker
volumes from inside the container; it cannot reliably re-own a folder on a NAS share, an SMB
or NFS mount or a USB disk, and SELFHOST tells every user "owner uid 10001". So the process
that uses those folders, the keeper, keeps the number, every sentence in SELFHOST stays
true, and the documents volume (ours) is the one that changes owner (S 7.3). The constants
`backup.services.KEEPER_UID`, `backup.restore.SERVICE_UID` and
`installer.restore_runtime.OWNER` become names from `apps.common.ids`.

**The documents tree** has three writers (api, worker, intake) and one reader (keeper).
Owner `api`, group `data`, directories `2770`, files `0660`, umask `0007` for the four
processes. Honest consequence: plain file modes cannot give the keeper read-only access
while three other uids write, so **the keeper can now change or remove sealed page files**,
where today its mount is `:ro`. It still cannot read them (no master key), a changed file
fails its AEAD check, and the keeper could already ruin the back-ups. Recorded as accepted;
the alternative was open question O2 (decided 2026-12-02: accepted).

### 3.4 Keys: one vault, placed per process in memory

- The vault is the existing volume **`secrets`**, mounted at `/vault`: directory `0700`
  root, files `0400` root, the same eight names (`init_secrets.VAULT_NAMES`). No process
  but root reads it.
- At every start the first-start step copies each process's own files to
  **`/run/brievie/keys/<process>/`** on the tmpfs: directory `0500`, files `0400`, owner that
  process. A key copy therefore no longer lies on disk five times; it is gone when the
  container stops.
- Who gets what (`init_secrets.ROLE_FILES`, changed):

| Process | Files |
|---|---|
| `api` | `secret_key`, `app_password`, `master_key`, `backup_password` (the recovery sheet) |
| `worker` | `secret_key`, `app_password`, `master_key` |
| `intake` | `secret_key`, `app_password`, `master_key` |
| `keeper` | `secret_key`, `app_password`, `backup_db_password`, `backup_password` |
| `init` | `secret_key`, `postgres_password`, `owner_password`, `app_password`, `backup_db_password` (plan T6: it sets the back-up role's password) |
| `caddy`, `parser`, `publish` | none |

  `init` loses the restic password: the emergency back-up moves to the keeper's uid (S 6.2).
  It keeps the back-up role's database password, which it sets (DECISIONS, plan T6).
- `secrets-postgres` stays as a second, tiny volume with only `postgres_password` (uid 999):
  the stock postgres image must read its password from a file, and mounting the vault into it
  would show it the master key. A volume `subpath` would avoid the second volume but needs a
  newer Compose than 2.20.2 (`compose-oldest`). "One vault volume" therefore means: one
  volume with Brievie's keys, plus this one file for PostgreSQL.
- `BRIEVIE_STRICT_SECRET_FILES=true` is set by every run script; the reader also refuses a
  key file whose owner is not the reading process (new check, `not_own`).

### 3.5 The environment per process

A run script starts its process with an **empty environment plus the names of that
process's list** (`deploy/brievie/env/<process>`, one name per line, closed). The container's
environment is not inherited: `BRIEVIE_SETUP_TOKEN` reaches only the api, the plain
`BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY` and `BRIEVIE_BACKUP_REST_PASSWORD` only the keeper,
nothing reaches the parser but `PATH` and `LANG`. A test compares the lists with the
environment keys of today's services, so no variable is silently dropped. The fixed values
the nine-service file spells out (`DATABASE_URL`, the `_FILE` paths, `BRIEVIE_PROXY_COUNT`,
`BRIEVIE_BEHIND_CADDY`, `BRIEVIE_COMPOSE_INSTALL`) are written by `entry` into each process's
environment file (plan T6: the run scripts cannot see the user's settings; DECISIONS); that
is where the 103 setting lines go.

### 3.6 Capabilities, read-only root, no-new-privileges

- Compose: `cap_drop: [ALL]`, `cap_add: [CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID, KILL]`,
  `security_opt: ["no-new-privileges:true"]`, `read_only: true`,
  `tmpfs: /run (exec), /tmp`. `no-new-privileges` blocks gaining rights through a setuid
  binary; it does not block root giving rights up, which is all the supervisor does.
- **`entry` gives three of the six back.** After the first-start step it sets
  `no_new_privs` itself, clears the ambient and inheritable sets and drops `CHOWN`,
  `DAC_OVERRIDE` and `FOWNER` from its permitted and effective sets (`prctl` and `capset`
  through `ctypes`; no new dependency), and only then `exec`s s6. The root process that
  lives as long as the container keeps `SETUID`, `SETGID` and `KILL`: enough to start and
  stop processes under their uids, not enough to read another uid's file directly.
  **Corrected by plan T1 (measured in `two-proof`):** the *bounding* set cannot shrink, as
  `PR_CAPBSET_DROP` needs `CAP_SETPCAP`, which the six do not include (`EPERM`). PID 1
  measures `CapEff` = `CapPrm` = `00000000000000e0`, `CapBnd` = `00000000000000eb` (the
  six), `CapInh` = `CapAmb` = 0, `NoNewPrivs` 1. What holds the three is `no_new_privs`: an
  exec never raises the permitted set above what the process had, so a root run script or
  s6 itself never regains `CHOWN`, `DAC_OVERRIDE` or `FOWNER`. `entry` sets it itself, so
  this does not depend on the compose line. (Alternative for the owner: add `SETPCAP` to
  `cap_add` and let `entry` drop it with the rest, for a bounding set of `e0`; one more
  capability in the user's file, no change in what any process can do.)
- Every other process has no capability at all (a non-root uid after `setuid`).
- Caddy listens on 8080 and 8443 inside the container, so it needs no
  `NET_BIND_SERVICE` and is no longer root.
- Fallback, if Task 1 shows s6-overlay cannot start with three capabilities: keep the six
  for the supervisor and say so in DECISIONS; nothing else in this design depends on it.

### 3.7 What replaces `init-secrets`, and the honest loss

`entry` runs **before s6 starts any process**, as the only process in the container:

1. Check `BRIEVIE_COMPOSE_REVISION` against the revisions this image accepts (S 6.1; pure,
   no database). A wrong file stops here, before a key is made or a file is re-owned.
2. Run the key step, `python -I -m apps.installer.init_secrets` (the existing code and
   refusals: never a new master key next to data without keys, `data_without_keys`,
   `data_unreadable`, `--import`), **in a child that first forbids itself every socket**
   (the seccomp filter of S 5.2). So the keys are still made by a process that cannot reach
   a network, enforced by the kernel, although the container has one. On a kernel that
   refuses the filter the key step runs **without** it, and `entry` says so once in the log
   (ruling of the review of PR #74, DECISIONS): its own code opens no socket, so the filter
   is depth there, and refusing would leave such a server unable to start at all, where the
   parser, which reads a stranger's file, refuses (S 5.1) and only reading stops.
3. Give the vault to root (`0700`, files `0400`) and place the keys (S 3.4); write
   PostgreSQL's password to `/out/postgres`. This is the only change made before the gate.
   It is harmless to the old form: the old `init-secrets` reads the vault as root and does
   not look at the owner.
4. Run the **check** as uid `init` (wait for PostgreSQL, the gate, the freeze for an
   update; S 6.2). A refusal stops here: nothing was re-owned, nothing was wiped.
5. For an update or an adoption, run the **emergency back-up** as uid `keeper`. It is 10001,
   the owner of the documents in the old form, so it reads the tree as it is.
6. Only now: the ownership step (S 7.3) and the wipe of the old role volumes (S 7.2).
7. Drop the three capabilities and `exec` s6, whose first one-shot is the migration.

So the order on a moving installation is gate, back-up, re-own, migrate: the promise of S 2
points 1 and 4 holds, and the way back after a refusal needs no command (S 7.5).

**The loss, recorded as an accepted risk.** Today the whole vault is mounted only into a
container without a network (`init-secrets`) and into `admin` on request. From now on the
vault is mounted, for as long as Brievie runs, into a container that has a network and
that contains a root process. Whoever becomes that root process has every key: it can
change to any uid (`SETUID`), and the vault's files are root's. Mitigations:

- the root process takes no input: no socket, no pipe from a service, no file it parses
  after the first-start step; its code is s6 plus a few lines of shell per service;
- no service runs as root and none has a capability; `no-new-privileges` closes setuid
  binaries; the root filesystem is read-only, so a service cannot replace a run script;
- the per-process key copies are in memory only;
- the recovery sheet and the back-up of the settings are unchanged.

Not mitigated: a kernel bug that turns a service's uid into root now yields the vault,
where before it yielded that one container's keys. A user who wants the old separation
keeps the nine-service file for the one release it still exists (S 9); after that the
answer is O5.

### 3.8 Start order

`entry` (keys, check, back-up, ownership; S 3.7) → s6: `init-migrate` (one-shot) →
`parser`, `api`, `worker`, `intake`, `keeper` → `caddy` (after the api's socket answers) and
`publish`. `intake` starts only when `/scan` is a mount point.

The first-start cycle with PostgreSQL: the stock image needs the password file `brievie`
writes, and `brievie` needs PostgreSQL. `entry` writes the file within the first second;
until then the postgres container exits on the missing file and `restart: unless-stopped`
starts it again. This happens once per installation and costs no compose line. The image
carries its own `HEALTHCHECK` (the api's health through its socket, as uid `caddy`), so the
compose file needs none.

## 4. Networking and the public route

- Two networks: `db` (`internal: true`, PostgreSQL and `brievie`) and the default one.
  PostgreSQL is only on `db` and publishes nothing. The only published ports are Caddy's:
  `<http>:8080` and `<https>:8443`.
- **The api listens on a unix socket**, `/run/brievie/api/api.sock`, in a directory
  `api:web 0750` (plan T6: gunicorn gives the socket its own uid and gid after the bind, so
  the directory is the gate and the socket is `0666`; DECISIONS); gunicorn binds no TCP port.
  The api believes Caddy's headers only from Caddy's uid at the other end (`SO_PEERCRED`). Only Caddy's uid can
  open it. This is the control against "any process in the container reaches the api on
  loopback and writes its own `X-Brievie-Route`", the hole the `scan` network closed in the
  review of PR #64, and it is stricter than today, where the worker and keeper can reach
  `api:8000`.
- `deploy/Caddyfile` stays **one file for both forms**, with three variables whose defaults
  are today's values: `{$BRIEVIE_CADDY_HTTP:80}`, `{$BRIEVIE_CADDY_HTTPS:443}` (global
  `http_port`/`https_port` and the `servers` block) and `{$BRIEVIE_API_UPSTREAM:api:8000}`.
  The two-container run script sets `8080`, `8443` and `unix//run/brievie/api/api.sock`.
  Every matcher, every `vars` and the `to_api` headers are untouched; the existing test that
  the proxy image carries the repository's Caddyfile keeps holding.
- **The classification does not change.** A request for `BRIEVIE_PUBLIC_HOSTNAME`, one with
  Cloudflare's headers, or one with a proxy's headers from an address outside
  `BRIEVIE_TRUSTED_PROXIES` is public; an unknown Host fails closed; pairing is 403
  `pair_at_home` outside. One thing to state: a process inside the container that calls
  Caddy on `127.0.0.1:8443` comes from the default trusted address `127.0.0.1/32` and is
  therefore classified **public** (`via proxy`), the most restricted route. It could set
  `X-Forwarded-For`, which only changes the address in throttling and the log. That default
  stays; a "trust nobody" default would make such a caller private. **Every other local
  source is public too** (review of PR #74, L2): a process inside can bind any loopback
  address (`127.0.0.2`, `::1`) or the container's own address as its source, so `entry`
  writes `BRIEVIE_LOCAL_ADDRESSES` for Caddy (`127.0.0.0/8 ::1/128` and the addresses read
  from `/proc/net` at the start) and the Caddyfile's `@local` makes each public, whatever
  `BRIEVIE_TRUSTED_PROXIES` holds. Not distinguishable, and so not covered: a process that
  goes out through the host to a published port comes back from Docker's gateway, as a
  device of the home network may.
- Lost: per-service networks. The intake process can reach the internet (today it reaches
  PostgreSQL only), and every process can reach PostgreSQL's port, without a password.
  The first matters less than it looks, because the reason for the rule was the PDF checker
  inside intake, and that now runs in the parser without any socket (S 5). Accepted, recorded.

**How tests prove it** (job `two-stack`, S 10): `routes-check.sh` runs unchanged against
the two-container stack (the same assertions as `stack` and `compose-stack`: HSTS per
route, forged route headers overwritten, the public name from any source, the web closed on
the public route, pairing refused). New assertions, `routes-check.sh isolation-two`:

1. no TCP listener in the container but 8080 and 8443 (`/proc/net/tcp`, read as root);
2. connecting to the api's socket as uid `worker`, `intake`, `keeper` and `parser` fails
   with `EACCES`; as `caddy` it answers;
3. a request to `https://127.0.0.1:8443` from inside, with a forged `X-Brievie-Route:
   private`, reaches the api as `public`; so does one from the source `127.0.0.2`, one to
   the container's own address and one to `[::1]` where the container has it, also with
   `BRIEVIE_TRUSTED_PROXIES` set to another address;
4. `docker compose config` shows no port on `postgres` and `internal: true` on `db`.

## 5. Parsing a stranger's file

Today: the api counts a PDF's pages in a child of its own process (`files.py`), the worker
renders PDFs and images in a child of its own (`render.py`), intake counts in a child too.
All three children run as their parent's uid, with its network, and could read its key
files (`sandbox.py` says so itself). Three weaknesses found on 2026-11-26 are closed here.

### 5.1 One parser process for all parsing

A supervised process **`parser`** (uid 10006, no keys, no group) listens on
`/run/brievie/parser/parser.sock` (owner `parser`, group `parse`, `0660`). The api, the
worker and intake no longer start a parser child; `apps.intake.sandbox.execute` sends the
bytes and the request (`count`, `render` or `ocr`, kind, `max_pages`, the time limit) over
the socket and reads one JSON answer, checked field by field as today. For each request the
parser forks a child that sets the existing limits (`parsers.set_limits`), runs the existing
`parsers.py`, answers and is killed by its pid and its process group (a group leader may move
itself into another group of the session; review of PR #74, M2).

**Tesseract moves there too.** `apps/intake/ocr.py` starts `tesseract` in the worker for
every page, also for a scan from the iPhone: C code (Leptonica) decoding a stranger's JPEG
with the worker's uid, keys and network. In the new form the worker asks the parser
(`ocr`), whose child `exec`s Tesseract under the same limits and filter. Checked in the
code: nothing else decodes untrusted bytes with C code (`documents/jpeg.py` reads JPEG
headers in pure Python; Pillow and PDFium are only in `intake/parsers.py`).

- **No key:** the key files are `0400` of other uids in `0500` directories; the parser's uid
  owns nothing but its socket directory. `/proc/<pid>` of other uids is closed to it.
- **No look into another request** (review of PR #74, M1): the parser process is undumpable
  (`hardening.forbid_inspection`), so its own uid cannot list its descriptors, read its
  memory or attach to it; it runs **one child at a time** (an exec makes a process dumpable
  again, so a second child would be a sibling whose `/proc/<pid>/fd/0` is another letter);
  each filter also refuses `ptrace`, `process_vm_readv`, `process_vm_writev` and
  `pidfd_getfd`.
- **No network:** at start the parser sets `no_new_privs` and installs a seccomp filter
  (S 5.2) that allows `socket()` only for `AF_UNIX`; the per-request child adds a filter
  that forbids `socket`, `socketpair`, `connect` and `io_uring_setup` entirely. This holds
  for rendering too, where `RLIMIT_NOFILE` cannot be used because PDFium opens fonts.
- **Fail closed:** if the filter cannot be installed, the parser does not start. Then
  nothing is read: a file upload is refused, and a scan from the iPhone is stored sealed
  but stays "being read" until the parser works (the pipeline's retry), with
  `parser_unavailable` on the admin's status page. That is the whole product's reading
  stopped, so whether a Synology kernel refuses the filter must be known before the release
  (O3).
- In the nine-service form `sandbox.execute` keeps starting a child as today
  (`BRIEVIE_LAYOUT` is not `two`); that form's weakness is not fixed, it is retired.

A hijacked parser can still: answer wrong pages (the parent checks shape, size and the JPEG
start, not truth), use its memory and CPU within the limits, and talk to PostgreSQL's port
if it had a socket, which it has not.

### 5.2 The filter (no new dependency)

`apps/common/nosocket.py`, standard library `ctypes` only: `prctl(PR_SET_NO_NEW_PRIVS)`
then `prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ...)` with a classic-BPF program that
(1) kills the process on an architecture other than `AUDIT_ARCH_X86_64` or
`AUDIT_ARCH_AARCH64`, (2) on x86-64 refuses the x32 numbers (`nr >= 0x40000000`),
(3) returns `EPERM` for the listed calls, `socket` only when its first argument is not
`AF_UNIX` in the "unix only" mode. Numbers: x86-64 `socket` 41, `connect` 42, `socketpair`
53; aarch64 `socket` 198, `socketpair` 199, `connect` 203; `io_uring_setup` 425 on both.
Needs Linux 3.5 and a kernel built with seccomp filters, which Docker itself uses. Tested
by behaviour, on both architectures (the arm64 run under QEMU in the `image` job): after
`deny_sockets()` a `socket(AF_INET)` raises `PermissionError` and reading a file still
works. The key step (S 3.7) uses the same function.

## 6. The update gate

### 6.1 Revisions

`BRIEVIE_COMPOSE_REVISION` is `"2"` in the two-container file; the nine-service file stays
`"1"`. `gate.COMPOSE_REVISION = 1` becomes

```python
ACCEPTED_REVISIONS: dict[str, frozenset[int]] = {"services": frozenset({1}), "two": frozenset({2})}
```

and `decide_start` takes `accepted_revisions: frozenset[int]` instead of
`image_compose_revision`: a revision below the lowest accepted is `compose_too_old`, above
the highest `compose_too_new`, and anything else not in the set `compose_too_old` (there is
no gap today). The layout comes from the image (`BRIEVIE_LAYOUT`, set in
`Dockerfile.brievie`, never in a compose file). So the `brievie` image accepts 2 and refuses
1 and every unknown number; the backend image accepts 1 and refuses 2. A missing or
non-numeric value is 0, refused. The sentence of `compose_too_old` on the `brievie` image
names the new file and where to get it. `release-check.py` compares each compose file with
the set of its layout.

### 6.2 `init` in phases, and the emergency back-up

`prepare_server` today does everything in one process as uid 10001 with every password:
the back-up runs inside it (`runtime._backup` calls `backup.services.run_update_safety` or
`run_update_fallback`), between a freeze and a thaw made over the superuser connection. In
the new form it runs in three phases, because the back-up must be written by the keeper's
uid (the back-up folder is 10001's) and `init` should not hold back-up passwords. The first
two are started by `entry` (S 3.7), the third by s6:

1. `prepare_server --phase check` (uid `init`): roles' existence judged, the gate, the
   freeze when the outcome is an update. Writes the outcome to `/run/brievie/state`.
2. `prepare_server --phase backup` (uid `keeper`, only for an update or an adoption): the
   emergency back-up `pre-update-X.Y.Z` to `/backup` when it is a mount, else to the volume
   `update-backup`, then restic's check, as CI S 4.6. `BRIEVIE_INIT_WRITABLE` for this
   invocation only. The keeper's uid has no superuser password, so it cannot thaw: when
   this phase fails, `entry` runs `--phase check --thaw` as `init`. **To verify in plan
   T7:** that the back-up code writes its `BackupRun` rows as the app role under
   `BRIEVIE_INIT_WRITABLE` with only the keeper's keys; if it needs more, the keeper's key
   list changes in DECISIONS, not silently.
3. `prepare_server --phase migrate` (uid `init`): sets `brievie.migrating`, migrates,
   records, thaws.

The rules of the review of PR #45 hold unchanged and are re-proven in `two-update`: a
refusal changes nothing; a failure before the first migration thaws; after one it stays
frozen with the way back printed; a resume needs the first back-up; no second back-up while
the mark stands. Without a phase argument the command behaves as today (the nine-service
file).

**New trigger: an adoption makes the emergency back-up too.** Today the outcome for
`BRIEVIE_ADOPT_VERSION` equal to the image is `same`, so a wrapper install that moves over
at the same version gets no back-up. `decide_start` gains the outcome `adopt`, which runs
phase 2 with the label `pre-adopt-X.Y.Z`. A compose-only install always switches form
together with a version (`brievie:0.5.0` does not exist), so it is an `update` and gets
`pre-update-X.Y.Z` as always.

### 6.3 A refusal with `restart: unless-stopped`

Today `init` exits 1 and stays down. If the `brievie` container exited on a refusal, Docker
would restart it for ever and the gate would run every few seconds. So: when a one-shot
refuses or fails, **no service starts and the container stays up, idle**. The reason (the
Dutch sentence, never a value) is printed once and written to `/run/brievie/state`
(`refused:<code>`, `failed:<phase>`); the health check reports unhealthy;
`docker compose logs brievie` shows why. Nothing listens, so the phone sees "not
reachable", as today. The user puts the old number (or file) back and starts again.

## 7. Moving an existing installation

Both kinds keep the project name `brievie` and their volume names, so moving is: back up,
stop, replace the file, start. Nothing is copied between volumes.

| Volume | Old use | New |
|---|---|---|
| `pgdata`, `documents`, `backup-config`, `caddy-data`, `caddy-authority`, `update-backup` | same | same name, same data |
| `secrets` | vault | vault (files re-owned to root) |
| `secrets-postgres` | PostgreSQL's password | same |
| `secrets-api`, `-keeper`, `-init`, `-intake` | key copies | **wiped, then removable** (S 7.2) |
| `caddy-ca`, `caddy-config` | public root for the api; Caddy's autosave | not used (tmpfs); removable, hold no secret |
| `backup-unset`, `scan-unset`, `backup-secrets-unset` | placeholders | not used |

### 7.1 A compose-only install (nine services, 0.5.x)

1. In the web interface: "Nu back-uppen" and print the recovery sheet (advice, not a gate).
2. Stop the old stack (`docker compose down`, or "Stop" in the NAS's interface). **Never
   `-v`.** The old containers must be gone before the new file starts: they are orphans
   under the same project name and hold ports 80/443. The new file is started with
   `--remove-orphans` from a terminal; Portainer and Container Manager remove them when the
   stack is updated in place (not tested, CI D6).
3. Replace the file by the **moving variant** of the two-container file (S 8: the same file
   plus four lines that mount the old role volumes) with the new version number.
4. Start. `entry` checks the revision, finds the vault complete (no key is made), runs the
   gate (an update: freeze), makes `pre-update-X.Y.Z` and checks it, and only then re-owns
   the volumes and wipes the old role volumes; s6 migrates and starts the services.
5. After the first good start the four lines may go and the volumes may be removed.

### 7.2 Wiping the old key copies

Docker never removes a named volume by itself, and `secrets-api`, `-keeper`, `-init` and
`-intake` hold copies of the master key and passwords. The moving variant mounts them at
`/legacy-keys/{api,keeper,init,intake}`. `entry` removes from each **only files whose name
is in `VAULT_NAMES`** (through a directory descriptor, no link followed, as
`init_secrets._remove_stale` does today), and only **after** the vault has been read
complete and placed. It writes `emptied` into each and logs one sentence saying the four
lines and volumes can go. Without the mounts nothing happens and the status page of a
server admin keeps saying that old key copies may still exist (Brievie cannot see
unmounted volumes). The marker is `/vault/legacy-wiped`; the api cannot read the vault, so
`entry` publishes the fact at every start as `/run/brievie/flags/legacy-wiped` (`0644`,
empty). SELFHOST gives the alternative: `docker volume rm brievie_secrets-api ...`.

### 7.3 Ownership (idempotent, every start)

`entry`, as root with `CHOWN`: the vault's files to root; `caddy-data` to `caddy`;
`/data/authority` to `caddy:authority` `2750`; `/data/backup-config` and `/update-backup`
to `keeper`; `/data/documents` to `api:data` with `2770`/`0660`. The vault is done earlier
(S 3.7 step 3); everything else here runs after the gate and the back-up. The documents pass walks the tree only
when the root directory's owner or mode is not already right and finishes by setting the
root directory last, so an interrupted pass runs again. It goes through
`apps.backup.safepaths` (fixed list of roots, no link followed, no setuid bit kept), like
the restore's clean-up. It never touches `/backup`, `/scan` or `/run/backup-secrets`.

### 7.4 A `./brievie` install (the wrapper)

Its keys are in `deploy/.env`, its volumes have the same names.

1. `./brievie backup` (0.6.0's wrapper refuses to print the next steps without a back-up
   of today).
2. `./brievie stop`.
3. Import the keys: `docker compose -f docker-compose.yml run --rm --no-deps -v
   "$PWD/deploy/.env:/import/env:ro" brievie import-keys /import/env` (the existing
   `init_secrets --import`: from a file, never from the environment; `import_incomplete`
   when PostgreSQL's password is missing next to a database).
4. Start the two-container file with `BRIEVIE_ADOPT_VERSION=<the version>`: the gate's new
   outcome `adopt` makes `pre-adopt-X.Y.Z` and then starts.
5. Keep `deploy/.env` until the recovery sheet is printed, then remove it.

`./brievie move` prints these steps with the installation's own values filled in (ports,
hostname, back-up folder); it changes nothing itself.

### 7.5 The way back

- After a refusal or a failed back-up: put the old file and number back, nothing else.
  Only the vault's owner changed, and the old `init-secrets` (root, `DAC_OVERRIDE`) reads a
  root-owned vault and refills the role volumes. No terminal is needed. `two-switch` proves
  the round trip.
- After the re-own but before a migration finished (the container was stopped in between):
  the documents are 10002's and the old api (10001) cannot read them. Start the new file
  again (it resumes), or, to go back, run `docker compose run --rm brievie ownership
  --legacy` (documents back to `10001:10001`) and then the old file. This is the one case
  that needs a terminal.
- After a migration: the printed way back, as today: restore `pre-update-X.Y.Z` with the
  old file (`restore_install`), which re-owns what it restores to 10001.

### 7.6 Back-ups and restore

Paths inside a back-up do not change, so a back-up of 0.5.0 restores on the new form and
the ownership step fixes the owners at the next start. The restore command is the existing
`restore_install`, run as a one-off in the same image:

```
docker compose stop brievie
docker compose run --rm brievie restore_install --replace
docker compose up -d
```

(`up -d`, corrected by plan T8: `start` finds no container on a new machine and would run the
failed version again on the way back; DECISIONS.)
`entry` with a command does the key step and runs the command as root with the six
capabilities (as `admin` today, which has more) and starts no service.
`restore_install.restore_commands` prints these three lines for `BRIEVIE_LAYOUT=two` and
the old ones otherwise; the test that compares them with SELFHOST covers both. A new
machine: sheet's master key into the vault first (`import-keys`), as today.

## 8. The file a user pastes

41 lines counted (37 of YAML, 2 header comments and the 2 optional folder lines; the nine-service file has 405). `stop_grace_period` was added by plan T6: Docker's own 10 s would kill the worker and the keeper in the middle of their minute (T1). A user
always changes three lines (version on update, hostname, ports) and at most four more.

```yaml
# Brievie. Paste this file, change the lines marked  <--  and start it.
# No secret is in this file: Brievie makes its keys on the first start.
name: brievie
services:
  brievie:
    image: ghcr.io/stijnvandepol/brievie:0.6.0 # <-- the version; change it only to update
    restart: unless-stopped
    stop_grace_period: 70s # the services get a minute to stop
    environment:
      BRIEVIE_HOSTNAME: verander-mij.local # <-- the name or IP address your iPhone uses
      BRIEVIE_HTTPS_PORT: "443" # <-- the left number of the second port below
      # BRIEVIE_SCAN_GID: "100" # <-- the scan folder's group, only when it is not 100 (users)
      BRIEVIE_COMPOSE_REVISION: "2"
    ports: ["80:8080", "443:8443"] # <-- on a Synology: "8080:8080", "8443:8443"
    volumes:
      - secrets:/vault
      - secrets-postgres:/out/postgres
      - documents:/data/documents
      - backup-config:/data/backup-config
      - caddy-data:/caddy-data
      - caddy-authority:/data/authority
      - update-backup:/update-backup
      - pgdata:/var/lib/postgresql:ro # only read: so Brievie sees a database
      # - /volume1/brievie-backup:/backup # <-- your back-up folder (owner uid 10001)
      # - /volume1/scans/brievie:/scan # <-- your scan folder
    networks: [default, db]
    read_only: true
    tmpfs: ["/run:exec,mode=0755,size=2g", "/tmp:mode=1777,size=512m"]
    cap_drop: [ALL]
    cap_add: [CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID, KILL]
    security_opt: ["no-new-privileges:true"]
    logging: { driver: json-file, options: { max-size: "10m", max-file: "3" } }
  postgres:
    image: postgres:18
    restart: unless-stopped
    environment: { POSTGRES_PASSWORD_FILE: /run/brievie/postgres_password }
    volumes: ["pgdata:/var/lib/postgresql", "secrets-postgres:/run/brievie:ro"]
    networks: [db]
    logging: { driver: json-file, options: { max-size: "10m", max-file: "3" } }
networks: { db: { internal: true } }
volumes: { pgdata: {}, documents: {}, secrets: {}, secrets-postgres: {}, backup-config: {}, caddy-data: {}, caddy-authority: {}, update-backup: {} }
```

- **Literal values, no `${...}`**: a pasted stack has no `.env` beside it, and one number
  written twice (`BRIEVIE_HTTPS_PORT` and the port) is easier than a variable a NAS screen
  must set elsewhere. Every other setting of today (`BRIEVIE_PUBLIC_HOSTNAME`,
  `BRIEVIE_TRUSTED_PROXIES`, `BRIEVIE_BACKUP_REPOSITORY`, ...) still works when a user adds
  it under `environment:`; the file does not list them, SELFHOST does.
- **The back-up and scan folders are a mount, not a variable.** `/backup` or `/scan` being a
  mount point is what `BRIEVIE_BACKUP_DIR_SET` and `BRIEVIE_SCAN_DIR_SET` say today; the
  placeholder volumes disappear. The recovery sheet names the host folder only when the
  optional `BRIEVIE_BACKUP_DIR_HOST` is set.
- Every line fits Compose 2.20.2: no `include`, no `subpath`, no inline `configs`.
- **The moving variant** (S 7.1) is this file plus four lines
  (`- secrets-api:/legacy-keys/api` and so on) and their four names under `volumes:`.
- **Scan folder:** the share is mounted into `brievie`; only the `intake` process gets the
  supplementary group `BRIEVIE_SCAN_GID`, so the api, worker and Caddy cannot read it
  unless the share is open to everyone. Same rules as today (`scan-folder-proof`: a share
  owned by another uid, links pointing outside it).
- **Synology and Portainer:** DSM uses 80 and 443 itself, so the page advises
  `"8080:8080", "8443:8443"` and `BRIEVIE_HTTPS_PORT: "8443"` (the port is part of the QR
  code's address). Container Manager: Project > Create > paste. Portainer: Stacks > Add
  stack > Web editor. A shared folder for back-ups gets write permission for uid 10001; the
  scan folder for group `users` (gid 100). All of it stays labelled "Niet getest" until
  someone has done it on the hardware.

## 9. What happens to the nine-service files and the wrapper

- **0.6.0 (this plan):** the two-container file is the install page's default.
  `deploy/compose/docker-compose.yml` (nine services) and `deploy/docker-compose.yml` with
  `./brievie` stay, as **legacy for exactly one release**: they get 0.6.0's code, their CI
  jobs stay as they are, their parity test stays, they get no new feature. `./brievie`
  gains `move` and prints at `start` and `update` that this way of installing ends with
  the next release.
- **The release after (0.7.0):** both files, `Dockerfile.proxy`, the images `brievie-backend`
  and `brievie-proxy`, `deploy/compose/ci.override.yml`, the parity test and the wrapper's
  install and update commands are removed. `deploy/release.json` of 0.7.0 gets
  `min_upgrade_from: 0.6.0`, so an older wrapper or compose install is told to go to 0.6.0
  first (the existing `jump_too_large`). 0.6.0's wrapper refuses an update to a tag without
  `deploy/docker-compose.yml`, before anything changes, with the sentence that names `move`.
  The revision-1 entry leaves `ACCEPTED_REVISIONS`.
- `make dev` keeps starting only PostgreSQL (`docker-compose.dev.yml` becomes
  self-contained in the removal task).
- PR #66 (the 275-line slimmed file) is closed unmerged.

## 10. CI

During 0.6.0 both forms are proven; the legacy jobs do not change. New jobs carry the prefix
`two-`; at the removal they take the old names (branch protection lists job names).

| Job today | In 0.6.0 | After the removal |
|---|---|---|
| `image` (hadolint, build, Trivy) | also builds and scans `brievie`; runs the socket-filter test on amd64 and arm64 | only `brievie` |
| Trivy in `release.yml` | three images scanned, pushed, attested | one |
| `stack` (wrapper) | unchanged | replaced by `two-stack` |
| `compose-stack` | unchanged; **`two-stack`** added: process table (uid per process, no capability), key files per uid, read-only root, no listener but 8080/8443, the routes, the recovery sheet, no secret in `config`/`inspect`/logs/argv/environment of any process | `two-stack` renamed |
| `compose-oldest` | **`two-oldest`** added (Compose 2.20.2, by checksum) | renamed |
| `compose-update` | unchanged; **`two-update`** added (the same refusals and the freeze, asserted on `/run/brievie/state`, health and the log instead of `init`'s exit code) | renamed |
| `compose-restore` | unchanged; **`two-restore`** added, and it restores **a back-up made by the nine-service form** onto the two-container form | renamed |
| `adopt` (wrapper → nine services) | unchanged; **`two-adopt`** added (wrapper → two containers, `pre-adopt` back-up asserted) | renamed |
| - | **`two-switch`**: nine-service 0.5.0-like release → moving variant: same pages, device and authority; `pre-update` back-up exists; old role volumes hold no key; the way back before a migration | kept one release, then removed |
| `update`, `restore` (wrapper) | unchanged | removed with the wrapper |
| `scan-folder-proof` | **`two-scan`** added: only the intake process can read the share | renamed |
| `dast` | unchanged (wrapper stack) | runs on the two-container stack |
| `visibility-perf` | untouched. It measures SQL against PostgreSQL, not the stack; nothing here changes a query or a policy. **Its limits are never raised by this work**; a task that touches `settings.py` triggers it and must leave it green as it is |
| `backend`, `backend-tests`, `web`, `audit-*`, `secrets`, `workflows`, `ocr-gate` | untouched |

`test_ci_compose_jobs.py` gets the `two-` jobs in its lists (GitHub runner only, volumes
removed at the end, no literal secret). The CI override for the new file is
`deploy/brievie/ci.override.yml` (one image name).

## 11. Not in this round

- A restore started by a variable or from the web (the advice's "one variable and
  restart"): the three terminal lines of S 7.6 stay.
- A separate `intake` or `parser` container as an option (O5).
- Trying it on a Synology, Unraid, Portainer or a Raspberry Pi: done by a person, after the
  build, before any "Niet getest" label goes.
- The website's install page: a site task after the release that carries the image.

## 12. Accepted risks (go into DECISIONS)

1. The vault lives in a container with a network and a root process (S 3.7).
2. Process boundaries are Linux users, not containers; `/tmp` and the network namespace
   are shared (S 4).
3. The intake process can reach the internet (S 4).
4. The keeper can change or remove sealed page files, not read them (S 3.3).
5. Every process can reach PostgreSQL's port; the passwords are what protects it (S 4).
6. PostgreSQL restarts a few times on the very first start (S 3.8).

## 13. Open questions for the owner

Answered by the owner on 2026-12-02: all six as recommended below (docs/DECISIONS.md,
"The owner's questions O1 to O6").

- **O1. Image name.** A new package `ghcr.io/stijnvandepol/brievie` (recommended; you make
  it public once), or reuse `brievie-backend` with another entrypoint?
- **O2. Keeper and the documents.** Accept that the keeper can change sealed files
  (recommended, simplest), or let api, worker and intake share one uid so the keeper reads
  through a read-only group?
- **O3. A NAS kernel without seccomp filters.** Then the parser cannot forbid itself the
  network. Fail closed means Brievie reads nothing on that NAS (letters are stored, not
  read). Refuse (recommended only if your Synology test shows the filter works), or read
  with the uid separation only and say so on the status page?
- **O4. How long the old form lives.** Removed in 0.7.0 as written, or one release longer?
  Your own test server is a wrapper install and moves with `./brievie move`.
- **O5. A strict variant for offices** (parser or intake as a third container) later, or
  never?
- **O6. First start of PostgreSQL.** Accept the few restarts (0 lines), or add one line that
  makes it wait for its password file?
