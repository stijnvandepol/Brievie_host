# Brievie in one container

Date: 2026-12-03. Branch `docs/one-container-design` (host). Design only; no product code.
Target release: **0.7.0**, together with the removal of the legacy forms (plan T14 of
`docs/superpowers/plans/2026-12-01-host-twee-containers.md`).
Builds on `2026-12-01-twee-containers-design.md` (cited as "2C S 3.4" and so on), the
DECISIONS entries under "2026-12: Brievie in two containers" (T1 to T12, the review fixes of
PR #74, #87, #88, O1 to O6) and `2026-11-23-installatie-met-compose-design.md` (CI S 4.6).

Nothing in this design was run. Every claim about PostgreSQL's lock file across namespaces,
s6-rc's stop timing, package sizes and Debian's PostgreSQL packages is **from knowledge** and
is proven or corrected by Task 1 of the plan (S 16) before anything else is built. As in 2C,
no form of Brievie has been tried on a real Synology.

Marked **(builder/owner may revisit)**: choices made by this design rather than by the owner.
Everything under S 2 "Decided" is the owner's decision of 2026-12-03 and is not reopened here.

## 1. Why

Owner decision of 2026-12-03: the `ghcr.io/stijnvandepol/brievie` image also contains
PostgreSQL 18, so an install is **one compose service**. Installing must be as easy as
Uptime Kuma: paste one short file, start, open a page.

The evidence: on the owner's Synology (DSM, Container Manager, no SSH comfort) the 0.6.0
two-container start stayed at `outcome:fresh`. `brievie` waited for PostgreSQL; PostgreSQL
waited for the password file that `brievie` writes into the shared volume `secrets-postgres`
(2C S 3.8, accepted risk 6). The same file starts on GitHub's runners (amd64, arm64, Compose
2.5.1, 2.20.1 and the plugin), so the cause on the NAS is unknown. One container removes the
whole class: no second container, no shared password file, no network between them, no
start order across containers.

PocketBase/SQLite was considered and rejected: row-level security, Procrastinate's queue
(`LISTEN/NOTIFY`, `SELECT ... FOR UPDATE SKIP LOCKED`) and the full-text and trigram search
need PostgreSQL.

## 2. Decided, goals, non-goals, anti-goals

### Decided (owner, 2026-12-03)

- PostgreSQL 18 runs inside the image as **its own s6 service under its own uid (999)**. It is
  up before the migrations and stops last, cleanly, within `stop_grace_period`.
- **No TCP listener**: a unix socket in `/run` (tmpfs) only. **No database password**: peer
  authentication, each process uid mapped to its role through `pg_ident`. The roles
  `brievie_owner`, `brievie_app`, `brievie_backup` and `postgres` stay; forced RLS stays. The
  volume `secrets-postgres` and its password file go.
- **Upgrade from 0.6.0 without data loss**: replace the compose file, keep the `pgdata`
  volume. Same major, same layout as the official image (`/var/lib/postgresql/18/docker`),
  uid 999. The start gate recognises the switch and refuses clearly when something does not fit.
- **CI releases a patched image** when a PostgreSQL 18 minor or security update appears.
- PocketBase/SQLite: rejected (S 1).

### Goals

1. One compose service, about 15 lines of YAML, published port 8443 only.
2. The first start on a NAS needs nothing but the pasted file: no terminal, no folder to
   make, no password to choose.
3. A 0.6.0 install moves by replacing the file; data, paired iPhones, back-ups and the
   recovery sheet stay valid.
4. No process gains a right it does not have in 0.6.0; two of 0.6.0's accepted risks go (S 15).
5. Every start, stop and refusal is visible in the container log (Container Manager's
   "Log" tab) and in the health state.

### Non-goals (0.7.0)

- An external database (`BRIEVIE_DATABASE_URL`). The hook is described (S 14.2).
  **(builder/owner may revisit)**
- A PostgreSQL major upgrade (18 to 19). How a future one works is described (S 14.1).
  **(builder/owner may revisit)**
- A kernel without seccomp filters (Synology, decision O3: the parser refuses). Unchanged,
  out of scope here.
- A restore started from the web or by a variable (2C S 11 still holds).
- The strict office variant of O5 (a parser or intake in a container of its own).

### Anti-goals (what this work must never do)

- Make an install longer or harder than today's quickstart file
  (`deploy/brievie/quickstart.yml` on `feat/compact-compose`, 36 lines): no extra step,
  variable or folder to prepare.
- Make any database port reachable from outside the container, or from any process in it that
  is not a database client (S 5.3).
- Start two PostgreSQL servers on one data directory (S 6.3).
- Re-own, re-initialise or "repair" an existing cluster silently. A cluster that does not fit
  is refused, never adjusted.
- Change a 0.6.0 volume before the gate and the emergency back-up have passed (2C S 2 point 4).

## 3. What must stay true

The seven points of 2C S 2 hold as written, with point 5 extended: **PostgreSQL's uid reads
no key, and no other uid reads PostgreSQL's files.** Point 6 (paired iPhones stay paired) and
point 2 (back-up paths) are unchanged, because `caddy-data`, `caddy-authority`, `documents`,
`backup-config` and `update-backup` keep their names and mount points.

## 4. The image

### 4.1 PostgreSQL in `deploy/Dockerfile.brievie`

- The server comes from the **same PGDG repository and the same package** the official
  `postgres:18` image uses (`postgresql-18`, which carries contrib and so `pg_trgm`), added to
  the backend image's existing PGDG layer (`deploy/Dockerfile`, which already installs
  `postgresql-client-18` from it). It is installed in `Dockerfile.brievie` so that the backend
  image of the legacy files does not grow during the one release in which both exist; after
  T14 the two Dockerfiles may merge.
- **Pinned exactly**: `postgresql-18=<18.N-1.pgdg13+1>` and `postgresql-client-18` at the same
  version, as a build argument `POSTGRES_PACKAGE_VERSION`. Server and `pg_dump` are then the
  same build (today the client follows PGDG and the server follows the `postgres:18` tag). The
  pin is what the patch trigger changes (S 13.2).
- **uid and gid 999** for `postgres`, created by `groupadd --gid 999` and `useradd --uid 999`
  *before* the package is installed, so the package's maintainer scripts reuse them. The
  official image does the same; `deploy/brievie/ids` already says `POSTGRES=999`. A build test
  asserts `id -u postgres` is 999 and that no other account has 999.
- The package's own cluster and service files are not used: `postgresql-common`'s
  `/etc/postgresql` and `pg_ctlcluster` play no part, the package's default cluster is not
  created (`create_main_cluster = false` before install), and the server binaries are run
  from `/usr/lib/postgresql/18/bin` directly.
- **Locale.** The official image initialises with `LANG=en_US.utf8` (libc provider). A 0.6.0
  cluster's `datcollate` is therefore `en_US.utf8`, and PostgreSQL refuses to open a database
  whose locale the OS lacks. The image generates exactly `en_US.UTF-8` (`locales`,
  `localedef`; not `locales-all`). A build test reads the locale list.
- **glibc must equal the official image's.** `python:3.13-slim` and `postgres:18` are both
  Debian 13 (trixie) today. A collation change between glibc versions silently breaks text
  indexes. A test (next to `test_pg_client_major_matches_the_server`) asserts that
  `Dockerfile.brievie`'s base and the `postgres:18` digest in CI have the same Debian
  `VERSION_CODENAME`; the start checks `pg_database.datcollversion` against the OS
  (`pg_database_collation_actual_version`) and reports a difference on the admin status page
  (S 9.3). It does not refuse: the data is readable, a `REINDEX` is the fix.
- **Fresh clusters use the builtin provider** (`initdb --locale-provider=builtin
  --builtin-locale=C.UTF-8 --encoding=UTF8`, PostgreSQL 17+), so a fresh install never depends
  on glibc's collation again. Sorting is code-point order; Brievie's sorting of names happens in
  Python or the web, not by collation. **(builder/owner may revisit: verify no `ORDER BY` on a
  text column depends on Dutch collation; if one does, fresh clusters use `en_US.UTF-8` like
  the official image.)**
- **JIT/LLVM.** Debian's `postgresql-18` depends on LLVM for JIT, which Brievie switches off
  on every connection (`settings.py`, `jit=off`; DECISIONS 2026-11-20). The server is also
  started with `jit=off` (S 5.4). LLVM stays installed in 0.7.0 (removing a dependency against
  dpkg is fragile and Trivy would report a broken package state); its weight is measured.
  **(builder/owner may revisit)**

### 4.2 Image size

Estimates, measured by Task 1 and recorded in DECISIONS:

| Part | Compressed, per architecture (estimate) |
|---|---|
| PostgreSQL 18 server and contrib | +15 to 25 MB |
| LLVM (JIT dependency) | +30 to 40 MB |
| `en_US.UTF-8` locale | +1 MB |

The `image` job fails when `brievie` grows more than 100 MB compressed over the 0.6.0 image.
A new user downloads less in total than in 0.6.0, because `postgres:18` (about 150 MB
compressed) is no longer pulled.

## 5. Processes, uids, keys and the database

### 5.1 The table

2C S 3.3 holds; one process and one group are added.

| Process | uid | Groups | Listens |
|---|---|---|---|
| `postgres` (new) | **999** | - | `/run/postgresql/.s.PGSQL.5432` only |
| `keeper` | 10001 | `data`, `authority`, **`db`** | nothing |
| `api` | 10002 | `data`, `parse`, **`db`** | `/run/brievie/api/api.sock` |
| `worker` | 10003 | `data`, `parse`, **`db`** | nothing |
| `intake` | 10004 | `data`, `parse`, scan gid, **`db`** | nothing |
| `caddy`, `publish` | 10005 | `web` / `authority` | `:8080`, `:8443` |
| `parser` | 10006 | - | `/run/brievie/parser/parser.sock` |
| `init` | 10007 | **`db`** | nothing |

New group **`db` 10014**: may open PostgreSQL's socket. Caddy, publish and the parser are
not in it. Added to `deploy/brievie/ids` and `apps.common.ids` (the test that keeps them
equal covers it).

### 5.2 Where keys live, and what each uid can read

- The vault (`/vault`, root `0700`, files `0400`) and the per-process copies
  (`/run/brievie/keys/<process>`, `0500` dirs, `0400` files, owner that process) are
  unchanged (2C S 3.4). `postgres` gets **no** entry in `placement`: no key, no environment
  file beyond its list (S 5.5).
- `pgdata` (`/var/lib/postgresql`, the volume root) is `999:999 0700`, and `PGDATA` is
  `999:999 0700` (PostgreSQL itself refuses a looser mode). No other uid can list it.
- `postgres` is in no group, so it cannot read the documents tree (`api:data 2770`), the
  back-up settings (`keeper 0700`), Caddy's data or the authority copy.
- `/proc/<pid>` of other uids is closed to it, and its own is closed to them (different uids,
  `ptrace` needs the same uid).
- The only root step that reads `pgdata` is the key step's "is there a database" look
  (`init_secrets._has_pg_version`), as in 0.6.0, and the pre-database checks (S 6.2), before
  the capabilities are dropped.

### 5.3 The socket, and nothing else

PostgreSQL is started with these settings **on its command line** (S 5.4 says why), which
override `postgresql.conf` and `postgresql.auto.conf` alike:

- `listen_addresses=''`: no TCP socket at all, not even loopback.
- `unix_socket_directories=/run/postgresql`; the directory is made by `entry`
  (`RUN_DIRECTORIES`) as `postgres:db 0750`; `unix_socket_group=10014`,
  `unix_socket_permissions=0770`. Only members of `db` reach the socket; the parser, whose
  seccomp filter allows `AF_UNIX`, gets `EACCES` on the directory.
- `hba_file` and `ident_file` from the image (`/etc/brievie/postgres/`, read-only root).

`pg_hba.conf` of the image, the whole file:

```
local   all   all   peer   map=brievie
```

No `host` line, so even a mistaken `listen_addresses` would accept nobody over TCP.

### 5.4 Configuration comes from the image, not the volume

A 0.6.0 volume carries the official image's `postgresql.conf` (`listen_addresses='*'`) and a
`pg_hba.conf` with `host all all all scram-sha-256`. Neither is read: `hba_file` and
`ident_file` point into the image, and the security settings of S 5.3 are command-line flags,
which beat every file. The tuning settings live in `/etc/brievie/postgres/brievie.conf`,
included as S 6.3 describes. So an upgraded and a fresh install run the same configuration,
and the volume's files stay byte for byte what the official image wrote, except the one
include line of S 6.3.

Server settings (tuning for a small NAS; Task 1 measures, `visibility-perf` judges):

| Setting | Value | Why |
|---|---|---|
| `max_connections` | 50 | api 2 workers x 4 threads, the worker, intake and keeper (Procrastinate's connections and `LISTEN`), the phases; with room |
| `shared_buffers` | 128MB | PostgreSQL's default; anonymous memory, not `/dev/shm` |
| `effective_cache_size` | 512MB | a planner hint, allocates nothing |
| `work_mem` / `maintenance_work_mem` | 8MB / 64MB | bounded per sort; a 2 GB NAS stays safe |
| `max_parallel_workers_per_gather` | 0 | S 12.2: no parallel query, so no large `/dev/shm` segments |
| `max_wal_size` | 1GB | fewer checkpoints on a slow disk |
| `jit` | off | Brievie already sets it per connection |
| `log_destination` / `logging_collector` | stderr / off | S 11 |
| `log_line_prefix` | `'postgres %m [%p] '` | its lines stand out in the one log |
| `log_min_error_statement` | panic | S 11: a failing statement (a search term) never reaches the log |
| `log_connections`, `log_disconnections` | off | no noise, no user names |

### 5.5 Peer authentication: who connects as what

`pg_ident.conf` of the image, map `brievie` (system user, database role):

| System user (uid) | Database role(s) | 0.6.0 equivalent |
|---|---|---|
| `api` (10002) | `brievie_app` | `app_password` |
| `worker` (10003) | `brievie_app` | `app_password` |
| `intake` (10004) | `brievie_app` | `app_password` |
| `keeper` (10001) | `brievie_app`, `brievie_backup` | `app_password`, `backup_db_password` |
| `init` (10007) | `brievie_owner`, `brievie_backup`, `postgres` | `owner_password`, `backup_db_password`, `postgres_password` |
| `root` (0, one-off commands only) | `postgres`, `brievie_owner`, `brievie_app`, `brievie_backup` | the `admin` service's vault access |
| `postgres` (999) | `postgres` | (the server's own) |

So each uid reaches exactly the roles whose passwords it holds in 0.6.0
(`init_secrets.ROLE_FILES`): nothing is widened. A uid that is taken over could already read
its password from `/run/brievie/keys/<process>`; peer authentication gives it nothing more.
Root's lines matter only for one-off commands (`restore_install` needs the superuser, as
2C S 7.6): the long-lived root process (s6) opens no connection, and root can become uid 999
anyway. The superuser stays named `postgres` (no install set `POSTGRES_USER`;
`deploy/docker-compose.yml`, `deploy/compose/docker-compose.yml`).

The database URLs that `entry` writes (`entry.FIXED_VALUES`) become socket URLs without a
password: `postgres://brievie_app@%2Frun%2Fpostgresql/brievie` and so on (django-environ's
form for a socket host; Task 1 confirms the parse, including `pg_dump`'s use of the same URL
in `apps.backup.database`). `DATABASE_SUPERUSER_URL` likewise. The `_FILE` password variables
are no longer written.

### 5.6 Passwords: dormant, not deleted

- **Fresh 0.7.0 installs** make roles without a password (`ALTER ROLE ... PASSWORD NULL`).
  `init_secrets` stops making `postgres_password`, `owner_password`, `app_password` and
  `backup_db_password`; `VAULT_NAMES` keeps the names (they are optional), so the
  "vault complete" rule (`master_key` last) is unchanged.
- **Upgraded 0.6.0 installs** keep the four vault files and the roles' stored SCRAM hashes
  untouched: `ensure_roles_and_database` no longer sets a password when the form is `one`.
  Peer-only `pg_hba` makes them inert. They are what makes "put the 0.6.0 file back" work
  after a refusal (S 8.3), and they are the door for an external database (S 14.2).
- The recovery sheet never carried database passwords; it is unchanged.
- `ROLE_FILES` drops the database passwords from every process's placement in the one form,
  so no process holds a password copy in memory any more.

### 5.7 The environment of `postgres`

A list `deploy/brievie/env/postgres` with `PATH` and `LANG` only, as the parser's. No
Brievie setting, no `PG*` variable from the container (a pasted `PGPASSWORD` or `PGOPTIONS`
never reaches the server). `PGDATA` is a fixed value written by `entry`.

## 6. Start

### 6.1 Who has PostgreSQL before s6

`entry` runs the check, the emergency back-up and the ownership pass **before** it drops its
capabilities and `exec`s s6 (`entry.after_keys`; 2C S 3.7). Those steps need a database, and
ownership needs `CAP_CHOWN`, which the supervisor gives up. So:

**`entry` runs a start-step server.** After the key step and the pre-database checks it
starts PostgreSQL itself, as uid 999 with the same command line and configuration, waits for
the socket, runs the phases as today (`check` as `init`, `backup` as the keeper, the ownership
pass, the old-key wipe), then stops that server with a **fast shutdown** and waits for it to
exit (`pg_ctl stop -m fast -w`, or `SIGINT` and a wait on the pid). Only then does it drop
capabilities and `exec` s6, whose first service is the long-lived `postgres`. Cost: one extra
server start and clean stop per container start, a few seconds. The alternative, moving the
phases into s6 one-shots, would leave the supervisor with `CAP_CHOWN`, `DAC_OVERRIDE` and
`FOWNER` for its whole life; rejected (2C S 3.6). One-off commands (`restore_install`,
`manage ...`) use the same start-step server around their command (S 10).

The fresh case: when `PGDATA` has no `PG_VERSION`, `entry` makes `/var/lib/postgresql/18`
(`999:999 0700`) and runs `initdb` as uid 999 (`--username=postgres --auth-local=peer
--auth-host=reject`, the provider of S 4.1, data checksums on as PostgreSQL 18's default). The
check phase then makes the roles and the database as today (`installer.database`), without
passwords.

### 6.2 What is judged before PostgreSQL starts

Starting PostgreSQL 18 on a volume is already a change (it writes WAL, may run recovery), so
these file-level facts are judged first, by `entry` as root, read-only. Each refusal writes
`refused:<code>`, changes nothing and idles (2C S 6.3):

| Fact | Refusal code |
|---|---|
| `/var/lib/postgresql` is a mount point (fail closed, as 0.6.0) | `pgdata_not_mounted` (exists) |
| The mount is writable (a kept `:ro` from the 0.6.0 file) | `pgdata_read_only` |
| Data, if any, is at `18/docker` (a `PG_VERSION` elsewhere, e.g. the volume root) | `pgdata_layout_unknown` |
| `18/docker/PG_VERSION` says 18 (another major, or `17/docker` only) | `postgres_major_differs` (exists; now judged before start) |
| `PGDATA` is owned by uid 999 and mode `0700` (refused, never re-owned) | `pgdata_owner_differs` |
| The cluster's `lc_collate` (from `pg_controldata`) is a locale the image has | `locale_missing` |
| No other server may be using the directory (S 6.3) | `database_in_use`, `old_database_running` |
| `BRIEVIE_DATABASE_URL` is not set (S 14.2) | `external_database_unsupported` |

All codes fit `apps.installer.state._WORD`; each gets a Dutch sentence (B1) and its English
in the catalogue, naming what to do. `health` prints the state word as today.

After the server is up, the check phase judges what it judges today (`server_version_num`,
installed version, unknown migrations, revision, space) through `gate.decide_start`.

### 6.3 Never two servers on one directory

PostgreSQL's own interlock (`postmaster.pid`) checks the pid in the file with `kill(pid, 0)`
and the shared-memory segment named in it. Both are per PID and IPC namespace, so **a server
in another container is invisible to it**. Two cases make that real:

1. **The 0.6.0 `postgres` container stays behind as an orphan.** Compose warns about orphans
   but leaves them running unless `--remove-orphans` is given; what Container Manager does
   when a project's file is replaced is unknown (Niet getest). It keeps
   `restart: unless-stopped`, so even when it is stopped now it starts again after the next
   NAS reboot, next to the new container, on the same volume.
2. **A one-off `docker compose run --rm brievie ...` while the service runs.**

Three guards, all in `entry`, all before any server start:

- **A lease.** Wherever Brievie runs a server (the s6 service, the start-step server, a
  one-off's server) a helper as uid 999 touches `/var/lib/postgresql/brievie-lease` every
  5 seconds (outside `PGDATA`, invisible to PostgreSQL and the official image). In s6 it is a
  longrun `postgres-lease` that depends on `postgres`.
- **The judgement of a `postmaster.pid`** found at start:
  - absent: start;
  - present, written by a Brievie server (its listen-address line is empty: only
    `listen_addresses=''` writes that) and a lease file exists: wait 15 seconds. If the lease
    moved, `refused:database_in_use` ("Brievie draait al op deze gegevens; stop die eerst").
    If not, the file is left from a crash of this container: remove it (as uid 999) and start;
    PostgreSQL recovers from its WAL;
  - present, written by another server (listen-address line `*`, the official image): 
    `refused:old_database_running`. The sentence says: the old PostgreSQL container is still
    running or was not stopped cleanly; stop the whole project and remove the `postgres`
    container (`docker compose up -d --remove-orphans`, or delete it in Container Manager). If
    it was killed rather than stopped, start the 0.6.0 file once and stop it, which shuts
    PostgreSQL down cleanly and removes its lock file. No terminal is needed for that way.
- **The claim.** After the gate and the emergency back-up passed (never before), `entry`
  appends one line to `PGDATA/postgresql.conf`:
  `include '/etc/brievie/postgres/brievie.conf'  # brievie: one container`.
  The file exists only in the Brievie image (it holds the tuning of S 5.4), so Brievie's server
  reads it; **the official image's server stops with `FATAL` on a missing include** and never
  opens the data. A forgotten orphan that starts after a reboot therefore crash-loops instead of
  corrupting the database. The line is the only change to a file the official image wrote. Its
  removal is a one-off (`docker compose run --rm brievie database --release`), needed only for
  the way back after a migration (S 8.3). **(builder/owner may revisit; see O2.)**

What is not covered: two copies of the one-container service on one volume started at the
same moment, each finding no lock file (two compose projects sharing an external volume). Not
a supported install; the lease narrows it to the same second.

### 6.4 The s6 tree and the states

```
entry (root): revision -> key step -> pre-database checks (S 6.2) -> start-step server
  -> check (init) -> back-up (keeper) -> ownership -> claim -> stop start-step server
  -> drop to KILL, SETGID, SETUID -> exec s6
s6: postgres (longrun, uid 999) -> postgres-lease
    -> init-migrate (one-shot, depends on postgres) -> parser, api, worker, intake, keeper
    -> caddy, publish
```

- Every database client (`init-migrate`, `api`, `worker`, `intake`, `keeper`) has
  `dependencies.d/postgres`. `postgres` is a longrun with a `notification-fd`: its run script
  signals readiness once the socket answers (a short wait loop as uid 999 on the socket), so
  s6-rc starts dependants only on a ready server.
- The state words of `apps.installer.state` keep their meaning: `outcome:<...>` after the check,
  `ready` after `init-migrate`, `refused:<code>`, `failed:<step>`. New steps:
  `failed:database` (initdb, the start-step server or its stop failed) and
  `failed:claim`. The health check (`deploy/brievie/health`) is unchanged: healthy only when
  the state is `ready` and the api answers `GET /api/v1/health` (which opens a database
  connection) through its socket.
- When the long-lived `postgres` dies, s6 restarts it; the services reconnect (Django opens a
  connection per request; Procrastinate's worker retries). Its run script removes a stale
  `postmaster.pid` only when the pid in it is not a live uid-999 process in this container (a
  left-over backend keeps it in place until it exits), so a reused pid never blocks a restart.

## 7. Stop

- s6-rc stops in reverse dependency order: Caddy and publish, then the services, then
  `postgres-lease`, then **`postgres` last**.
- `postgres` has `down-signal` = `SIGINT`: PostgreSQL's **fast shutdown** (sessions ended,
  checkpoint written, lock file removed). `SIGTERM` would be "smart" shutdown, which waits for
  every session.
- Time budget: the worker and the keeper keep their minute (2C S 3.2). Then PostgreSQL's
  checkpoint, which on a NAS hard disk can take seconds. `S6_SERVICES_GRACETIME` becomes
  **90000**, `postgres`'s `timeout-down` 25000, `S6_KILL_GRACETIME` stays 3000, and the file's
  `stop_grace_period` becomes **100s** (more than 90 + 3). Task 1 measures whether s6-overlay
  applies `S6_SERVICES_GRACETIME` to the whole s6-rc stop or per service, and sets the numbers
  from that measurement.
- If `postgres` outlives its `timeout-down`, s6-supervise sends `SIGKILL`. No committed
  transaction is lost (WAL is flushed on commit); the next start runs crash recovery. (Task 1
  may prefer a `SIGQUIT`, PostgreSQL's immediate shutdown, a few seconds before that, from the
  service's own stop script.) If Docker kills the container anyway, the same holds, and the lease rule of
  S 6.3 removes the stale lock file at the next start.

## 8. The update gate and moving

### 8.1 Revisions

The one-container file says `BRIEVIE_COMPOSE_REVISION: "3"`. `gate.ACCEPTED_REVISIONS`
becomes `{"one": frozenset({3})}` (T14 removes `"services"`; `"two"` goes with this change),
and the image sets `BRIEVIE_LAYOUT=one`. So:

- the 0.6.0 two-container file with only the version raised to 0.7.0 (revision 2) is refused
  `compose_too_old`, shown as a new `reason_code` `compose_too_old_one` whose sentence names
  the new file and where to get it. The refusal comes before the key step, so nothing changed;
  meanwhile the old `postgres` container of that file keeps running on its own, harmlessly;
- an unknown or missing revision is refused as today.

### 8.2 From 0.6.0 (two containers)

1. In the web interface: "Nu back-uppen" and print the recovery sheet (advice, not a gate).
2. Stop the project (Container Manager: Stop; CLI: `docker compose down`, **never `-v`**).
3. Replace the file with the one of S 12, version 0.7.0. Start it (CLI:
   `docker compose up -d --remove-orphans`).
4. `entry`: revision 3 accepted; key step finds the vault complete and makes nothing; the
   pre-database checks pass (`18/docker`, uid 999, a clean stop left no lock file); the
   start-step server starts with the image's configuration; the check finds 0.6.x data, so the
   outcome is `update`: freeze, emergency back-up `pre-update-0.7.0` by the keeper and its
   check, then ownership (`/var/lib/postgresql` to `999:999 0700`, not recursive; the rest as
   0.6.0), then the claim; the start-step server stops; s6 starts `postgres` and migrates.
5. Afterwards the volume `secrets-postgres` may be removed (`docker volume rm
   brievie_secrets-postgres`, or the Volume tab). Brievie no longer mounts it, so it cannot
   remove it itself; it holds only the old superuser password, which no longer opens anything
   (peer only).

Nothing is copied between volumes. The emergency back-up is the one any update makes; the
switch adds no second one.

### 8.3 The way back

- **After a refusal** (S 6.2, S 8.1, or a failed back-up): put the 0.6.0 file back and start
  it. Nothing in the volume changed: the claim, ownership and migrations come after the gate
  and the back-up. The roles' passwords and the vault's password files are untouched (S 5.6),
  so 0.6.0's PostgreSQL and `brievie` work as before.
- **After the claim but before a migration finished** (stopped in between): start the new file
  again (it resumes), or, to go back, `docker compose run --rm brievie database --release` (it
  removes the include line, matched exactly) and then the 0.6.0 file.
- **After a migration**: as today, restore `pre-update-0.7.0` with the old file
  (`restore_install`), after `database --release`. The restore's lines are printed by
  `prepare.way_back` with the release step first.

### 8.4 Older installs, given T14

T14 removes the wrapper (`./brievie`), the nine-service file, `Dockerfile.proxy` and the images
`brievie-backend` and `brievie-proxy`; `deploy/release.json` of 0.7.0 says
`min_upgrade_from: "0.6.0"`.

| Data from | With the 0.7.0 one-container file |
|---|---|
| 0.5.x, any form | `jump_too_large`, "go to 0.6.0 first" (existing code); 0.6.0's documented moves (SELFHOST 24a) do that |
| 0.6.x nine-service file (the legacy form) | Supported as an `update`: the same volume names, the version is recorded, the ownership pass already re-owns 10001 documents (2C S 7.3). Old role volumes with key copies are not mounted, so the status page keeps saying they may exist and SELFHOST names `docker volume rm` (2C S 7.2); the moving variant's four lines are not offered again |
| 0.6.x `./brievie` (wrapper) | Refused: the version is only derived, so the gate wants an adoption, and an adoption needs the same version (`adopt_differs`). The 0.7.0 sentence names `./brievie move` to 0.6.0's two containers first. Its keys are in `deploy/.env`, not in a vault, which only that move imports |

The gate needs no new way to tell the forms apart: a recorded version (nine-service, two
containers) is an update; a derived one (wrapper) is an adoption (`gate.decide_start`,
`derived`). The owner's own test server (a wrapper install on 0.5.0) goes 0.5.0 to 0.6.0 by
`./brievie move`, then to 0.7.0 by replacing the file.

## 9. Health, start states and the status page

### 9.1 States

As S 6.4. A refusal is visible three ways: the container is "unhealthy", the log has one Dutch
sentence (never a value), `/run/brievie/state` has the word.

### 9.2 Healthcheck

The image's `HEALTHCHECK` stays (interval 5 s, start period 30 s, 20 retries). A first start
now includes `initdb` and an update includes the start-step server; the start period counts
nothing against the container, so no change is needed.

### 9.3 Status page (server admin)

Three new lines, from facts the check phase writes into `/run/brievie/flags/` (the existing
mechanism of `legacy-wiped`): the PostgreSQL version that runs (`18.N`), a collation version
that differs from the OS (S 4.1, with the advice to run `manage reindex_text` in a later
release), and "the old `secrets-postgres` volume may still exist" until a fresh install or
the admin hides it.

## 10. Back-ups and restore

- **What a back-up holds does not change**: a logical dump (`pg_dump` by the keeper as
  `brievie_backup`) plus the documents, the settings copy and the authority copy, with the same
  paths (2C S 2 point 2). A back-up never contains `pgdata` files, so back-ups of every older
  form restore onto this one and the reverse.
- **The emergency back-up before an update** runs as today, by the keeper, during the
  start-step server (S 6.1), between freeze and thaw.
- **Restore** keeps its three lines (2C S 7.6):

  ```
  docker compose stop brievie
  docker compose run --rm brievie restore_install --replace
  docker compose up -d
  ```

  The one-off does the key step, the pre-database checks (a running service is
  `database_in_use` through the lease, which replaces the old "a session of the app role is
  open" check that cannot see across containers), its own start-step server, the restore as
  root (peer: `postgres`), a fast stop of its server, then the ownership pass over every tree.
  Roles are made without passwords when the form is `one`.
- **A new machine**: `import-keys` first (the sheet's master key), then the restore. On an
  empty `pgdata` the one-off runs `initdb` first (S 6.1).

## 11. Logs

- s6-overlay passes every service's stdout and stderr to the container's, so everything,
  PostgreSQL included, is in `docker compose logs brievie` and in Container Manager's Log tab
  (Niet getest on DSM). No `s6-log`, no log file on the read-only root.
- PostgreSQL's lines start with `postgres` (`log_line_prefix`, S 5.4), so they can be told
  apart from the others.
- **Privacy.** Until 0.6.0 PostgreSQL's own log could hold a failing statement, and so a search
  term (CLAUDE.md, `docs/PRIVACY.md`). It now sits in the same log as Brievie's. Server-wide
  `log_min_error_statement = panic` and `log_statement = none` stop statements from being
  logged at all; an error still logs its message, which never carries a parameter value.
  `docs/PRIVACY.md` is updated to say so, and the exception in CLAUDE.md's search rule can then
  go. A test greps the `one-stack` log for a planted search term after a deliberately failing
  search.
- **The gunicorn line** `Control server error: [Errno 30] Read-only file system:
  '/nonexistent'` (0.6.0). gunicorn 27 starts a control socket for `gunicornc` by default, at
  `$XDG_RUNTIME_DIR/gunicorn.ctl` or `$HOME/.gunicorn/gunicorn.ctl`; the api's home is
  `/nonexistent` on a read-only root. Fix: `control_socket_disable = True` in
  `backend/brievie/gunicorn_config.py` (gunicorn's `--no-control-socket`, since 25.1.0). Not a
  socket elsewhere: Brievie does not use `gunicornc`, and a control socket in the api's
  directory would be reachable by Caddy's group `web`. Tested: no such line in the `one-stack`
  log, and the api's uid owns no socket but `api.sock`.

## 12. The file a user pastes

### 12.1 `deploy/brievie/docker-compose.yml` (0.7.0)

```yaml
# Brievie. Paste this file, change the lines marked  <--  and start it.
# Brievie makes its keys and its database on the first start. Open https://<name>:8443
name: brievie
services:
  brievie:
    image: ghcr.io/stijnvandepol/brievie:0.7.0 # <-- the version; change it only to update
    restart: unless-stopped
    stop_grace_period: 100s
    environment:
      BRIEVIE_HOSTNAME: verander-mij.local # <-- the name or IP address your iPhone uses
      BRIEVIE_HTTPS_PORT: "8443" # <-- change it together with the left number below
      BRIEVIE_COMPOSE_REVISION: "3"
    ports: ["8443:8443"]
    volumes: ["secrets:/vault", "pgdata:/var/lib/postgresql", "documents:/data/documents",
      "backup-config:/data/backup-config", "caddy-data:/caddy-data",
      "caddy-authority:/data/authority", "update-backup:/update-backup"]
    read_only: true
    tmpfs: ["/run:exec,mode=0755,size=2g", "/tmp:mode=1777,size=512m"]
    logging: { driver: json-file, options: { max-size: "10m", max-file: "3" } }
volumes: { secrets: {}, pgdata: {}, documents: {}, backup-config: {}, caddy-data: {}, caddy-authority: {}, update-backup: {} }
```

Counted: **18 lines of YAML** (one statement, `volumes:`, wrapped over three lines) plus 2
comment lines; 0.6.0 had 37 of YAML. A user changes three values (version, name, port) and
nothing else. The back-up folder and the scan folder stay optional additions, documented in
SELFHOST, not in the file (`"/volume1/brievie-backup:/backup"` added to the list).

What changed and why:

- **Gone**: the `postgres` service, the `db` network, `networks:`, `secrets-postgres`,
  `:ro` on `pgdata`, the scan gid line (its default 100 is `entry`'s), the port 80 mapping.
- **Port 8443 only.** Caddy's HTTP listener (8080 inside) only redirects to HTTPS; the QR
  code, the recovery sheet and pairing use the HTTPS port. With 8443 as the default there is
  one file for every platform: DSM keeps 80 and 443 for itself, and the 0.6.0 page already
  told Synology users to use 8443. `entry.DEFAULTS["init"]` and the api's default become
  `BRIEVIE_HTTPS_PORT=8443` so a file without the line still matches. Caddy keeps listening
  on 8080 inside; publishing it is a documented option. Who typed `http://name` now gets no
  answer instead of a redirect; SELFHOST and the sheet say `https://name:8443`.
- **`cap_drop`, `cap_add` and `security_opt` move into the image.** **(builder/owner may
  revisit)** `entry` already sets `no_new_privs` itself (`set_no_new_privs`, first thing in
  `main`) and drops to `KILL SETGID SETUID` before s6. Without the compose lines the container
  starts with Docker's default set, which includes `CAP_SETPCAP`: `entry` then first shrinks
  the **bounding set** to the six it needs (`CHOWN DAC_OVERRIDE FOWNER SETUID SETGID KILL`)
  before anything else runs, and at the drop shrinks it to the three. That is stronger than
  0.6.0, where the bounding set stayed the six for the container's life (DECISIONS, T1:
  `CapBnd` `eb`), because 0.6.0's file did not give `SETPCAP`. If any step fails, the start
  is `failed:capabilities` and idles. The cost: until `entry`'s first lines run, root in the
  container has Docker's default set instead of six. A user who keeps the three lines from
  0.6.0 loses nothing (entry then cannot shrink the bounding set, as in 0.6.0). The
  `one-stack` job asserts `CapBnd` = `e0` for PID 1 and 0 for every service with the new file.
- **`stop_grace_period: 100s`** (S 7). Docker cannot take a stop timeout from an image.
- **`read_only` and `tmpfs` stay**: Docker cannot declare a tmpfs in an image, and the
  read-only root is what keeps a service from replacing a run script.
- **`logging` stays**: Docker's default `json-file` has no rotation, and a NAS disk fills.
  Whether Container Manager shows a `json-file` log is Niet getest; if it does not, the line
  goes (O4).
- Every line fits Compose 2.20.2 (`compose-oldest`); a flow sequence over several lines is
  plain YAML; the entries are quoted because a `:` inside an unquoted flow item is read differently by YAML 1.1 parsers.

### 12.2 Website and release assets

- **Release asset** `brievie-compose.yml`: this file with the version of the release. The
  nine-service assets (`docker-compose.yml` and its digest-pinned copy) go with T14. An optional
  second asset `brievie-compose.digest.yml` pins the image by digest, as today's nine-service
  copy does.
- **brievie.com install page** (a site task after the release, as 2C S 11): the file in one
  copy block, then three steps per platform. Container Manager: Project > Create > paste >
  start; Portainer: Stacks > Add stack > Web editor; a terminal: `docker compose up -d`. Then
  "open `https://<name>:8443`, accept the certificate once, scan the QR code". Each platform
  paragraph keeps "Niet getest" until someone has done it on the hardware. The page says no
  more about ports than "8443, change both numbers together".
- **SELFHOST** section 24 becomes this file; 24a becomes "from 0.6.0" (S 8.2, S 8.3) plus the
  table of S 8.4; the nine-service part goes with T14. `tests/test_two_compose_file.py` becomes
  `test_one_compose_file.py` (the fenced block equals the file, the version aside).
- **SPEC S 11** ("twee containers") and S 18 (where PostgreSQL is listed) are updated to one
  container; the line about an all-in-one image for Unraid in phase 4 is now this.

## 13. CI

### 13.1 Jobs

Named `one-*`; at the release they take the `two-*` names that branch protection lists (as 2C
S 10 did).

| Job | Proves |
|---|---|
| `image` | builds `brievie` (amd64, arm64 under QEMU), Trivy, the size budget (S 4.2), uid 999, the `en_US.UTF-8` locale, Debian codename equals `postgres:18`'s, `postgresql-18` and the client at the pinned version |
| `one-proof` | Task 1's measurements: start-step server and its fast stop, the s6 stop order and timing, `CapBnd`/`CapEff` per process without the compose cap lines, `SIGINT` gives "shut down" not "interrupted" in the next start's log |
| `one-stack` (was `two-stack`) | fresh start to `ready`; the process table (uid per process, no capability); no TCP listener but 8080 and 8443 (`/proc/net/tcp`, `tcp6`); the socket: as `parser`, `caddy` and `publish` connecting to `/run/postgresql` fails with `EACCES`; as `api` peer gives `brievie_app` and asking for `brievie_owner` fails; `routes-check.sh` unchanged; the recovery sheet; no secret in `config`/`inspect`/logs/argv/environment; no "Control server error"; a planted search term in no log line |
| `one-oldest` | the same file on Compose 2.20.2 |
| `one-restart` | write data (a workspace, a letter, a paired device), `docker compose restart`, `stop` and `up -d`: all present; then `docker kill` mid-upload: next start recovers, committed rows present, the stale lock file judged ours and removed |
| `one-shutdown` | `docker compose stop` while the worker runs a job: the job finishes or is retried, the log shows PostgreSQL's fast shutdown completed before the container exited, exit code 0 not 137 |
| `one-switch` (was `two-switch`) | a 0.6.0 two-container install **with real data** (seed of `restore-seed.py`: pages, devices, authority, tasks, audit rows) moved by replacing the file: same pages and device, `pre-update-0.7.0` exists and restores, the include line present, `secrets-postgres` no longer mounted; the way back after a refusal (0.6.0 file starts again); `database --release` then the 0.6.0 file after a claim |
| `one-orphan` | the same move with the old `postgres` container left running (no `--remove-orphans`): `refused:old_database_running`, nothing changed; the old container then restarted after the claim: it exits with `FATAL` on the include, the database is intact |
| `one-gate` | each refusal of S 6.2 and S 8.1 on a prepared volume: `pgdata_read_only`, `pgdata_layout_unknown`, `postgres_major_differs` (a `17/docker` cluster), `pgdata_owner_differs`, `locale_missing`, `database_in_use` (a one-off during a running service), `compose_too_old_one`, `external_database_unsupported`; after each the volume's checksum is unchanged |
| `one-update` (was `two-update`) | 0.7.0 to a 0.7.1-like image: freeze, back-up, migrate, the refusals of CI S 4.6, asserted on the state and health |
| `one-restore` (was `two-restore`) | restores a back-up made by the 0.6.0 two-container form and one made by the nine-service form onto the one container |
| `one-scan` | only the intake process reads the share (as `two-scan`) |
| `dast` | runs on the one-container stack |
| `visibility-perf` | runs its SQL against the image's server with the image's configuration (S 5.4: parallel query off). **Its limits are never raised by this work**; if they fail, the configuration changes (O3), not the limits |
| `backend`, `backend-tests`, `web`, `audit-*`, `secrets`, `workflows`, `ocr-gate`, `two-filter-arm64` (renamed `one-filter-arm64`) | untouched |

Removed with T14: `stack`, `compose-stack`, `compose-oldest`, `compose-update`,
`compose-restore`, `adopt`, `update`, `restore`, `scan-folder-proof`, the parity test.
`two-adopt` stays one release (it proves the 0.6.0 wrapper move that S 8.4 sends people to),
running against the published 0.6.0 image.

The amd64 jobs prove the stack; arm64 is proven by `image` and `one-proof` under QEMU (the
start-step server, initdb and a fast stop), as 2C did for the filter. A real arm64 runner is
used when the repository has one (`ubuntu-24.04-arm`), for `one-proof` only.

### 13.2 A patched image for every PostgreSQL 18 minor

- The scheduled run (`ci.yml`, Monday, Wednesday and Friday) gets a job `postgres-minor`: it
  reads PGDG's `Packages` index for `trixie-pgdg` (amd64 and arm64) and compares the newest
  `postgresql-18` with `POSTGRES_PACKAGE_VERSION` in `Dockerfile.brievie`. The index is
  fetched over HTTPS and its `Release` file checked against the pinned PGDG key, as the build
  does.
- On a newer minor it opens (or updates) a pull request `chore(release): X.Y.(Z+1),
  PostgreSQL 18.N` that changes only the pin, `backend/pyproject.toml`, `deploy/release.json`
  and a CHANGELOG entry ("PostgreSQL 18.N: security and bug fixes"). It uses a GitHub App
  token, so the normal CI runs on it (a `GITHUB_TOKEN` pull request starts no workflow).
- A guard job checks that the diff touches exactly those four places; then auto-merge is
  allowed. After the merge a job creates the tag `vX.Y.(Z+1)` on that commit, and the existing
  `release.yml` builds, scans, pushes and attests as for any release. Who may create that tag
  is O1.
- Always a **new patch version**, never the same tag pushed again: users and the attestation
  refer to one digest per version, and the gate's version logic (`update`, the emergency
  back-up) then works unchanged.
- The honest regression: in 0.6.0 a user got a PostgreSQL minor by pulling `postgres:18`;
  now only by raising Brievie's version. The admin status page already reports a newer release
  (`apps.updates`); its sentence names "security update" when the release notes say so.
- A Debian security update without a PostgreSQL change keeps today's path (the image job's
  Trivy finding on the schedule opens an issue; `audit-failed`).

## 14. Later, and the doors kept open

### 14.1 A PostgreSQL major upgrade (18 to 19), not in 0.7.0

How a future release would do it, so nothing now blocks it:

- The release that moves to 19 ships **both** server packages (`postgresql-18` and
  `postgresql-19`, one release only; about +20 MB) and says `postgres_major: 19` and
  `postgres_upgrade_from: [18]` in `deploy/release.json`.
- The gate gets an outcome `major`: data at `18/docker`, image for 19. Its order: the
  pre-database checks, a start-step server **18** for the check and the emergency back-up
  (`pre-update-X.Y.Z`, a logical dump, as always), its stop, then `initdb` of `19/docker` with
  the same provider and locale, then `pg_upgrade --link` from `18/docker` to `19/docker` (the
  official image's layout was made for exactly this: both in one volume, hard links, seconds).
  A refusal before `pg_upgrade` changes nothing. After it, the old cluster must not be started
  again; the way back is the restore of the logical back-up, as for any update after a
  migration.
- The space check counts the new cluster's catalog only (`--link`); `18/docker` is removed by a
  later release or a status-page action, never automatically in the same start.
- The release after drops `postgresql-18`.
- Why not a dump and restore inside the start: it needs twice the space and hours on a NAS
  disk for a large archive, and it is what the restore path already offers as the fallback.

### 14.2 An external database, not in 0.7.0

The hook, so it can come without a redesign:

- `BRIEVIE_DATABASE_URL` (a server address and, by `_FILE`, a password) would make `entry`
  leave `postgres` and `postgres-lease` out of the s6 bundle (they are a bundle of their own,
  `user-bundles.d/database`), skip the pre-database checks and the claim, and write TCP URLs
  with passwords into `FIXED_VALUES`, using the vault's dormant passwords (S 5.6).
- What it costs then: the roles' passwords matter again, the gate's PostgreSQL major comes
  from the server, and the emergency back-up still works (logical dump).
- In 0.7.0 the variable is refused (`external_database_unsupported`) rather than ignored, so
  nobody believes their data is elsewhere while it is not.

## 15. Accepted risks (go into DECISIONS)

The list of 2C S 12 becomes:

1. The vault lives in a container with a network and a root process (unchanged).
2. Process boundaries are Linux users, not containers; `/tmp` and the network namespace
   are shared (unchanged; PostgreSQL is now one of those users).
3. The intake process can reach the internet (unchanged).
4. The keeper can change or remove sealed page files, not read them (unchanged).
5. ~~Every process can reach PostgreSQL's port~~ **retired**: no port; the socket only for
   group `db`; peer maps per uid.
6. ~~PostgreSQL restarts a few times on the very first start~~ **retired**: no password file,
   no second container.
7. **New**: a PostgreSQL minor reaches a user only through a Brievie release (S 13.2).
8. **New**: the data directory can be opened by two servers when the guards of S 6.3 are
   bypassed (two projects on one external volume at the same second).
9. **New**: a database volume written by the official image is changed by one line (the
   claim), and going back after a migration needs one more command (S 8.3).
10. **New**: root in the container has Docker's default capabilities until `entry`'s first
    lines run, when the file has no `cap_drop` (S 12.1).
11. **New**: a 0.6.0 cluster keeps the official image's glibc collation; a future Debian
    release of the base image needs a collation check (S 4.1).

## 16. Order of the work (for the plan)

1. **Task 1, alone first**: the start-step server, `initdb`, peer authentication through
   the socket group, the stop order and timing under s6-overlay, `CapBnd` without the compose
   lines, the lock-file judgement and the claim against a real `postgres:18` orphan, the image
   size. It may correct S 6.3, S 7 and S 12.1.
2. Image and ids (S 4, S 5.1), then the configuration and peer map (S 5.3 to 5.7), then
   `entry` (S 6), then the gate and refusals (S 6.2, S 8.1), then the one-offs and restore (S 10).
3. The move from 0.6.0 and the way back (S 8.2, 8.3) are proven (`one-switch`, `one-orphan`)
   before anything is published or documented.
4. Logs and the gunicorn fix (S 11), the patch trigger (S 13.2), the docs (S 12.2), T14 last.

## 17. Open questions for the owner

Most important first.

- **O1. Who tags the automatic PostgreSQL patch release?** `release.yml` today says "the tag
  is the owner's step; nothing here creates one". Your decision that CI releases a patched
  image needs a bot that may push `v*` tags (a ruleset exception for the GitHub App, only on a
  merged commit whose diff is the four places). Recommended: yes, the bot tags; you get the
  release notification. The alternative: the bot opens the pull request, you merge and tag (a
  day of delay, no new right for a bot).
- **O2. The claim line in the volume's `postgresql.conf`** (S 6.3). It is the only guard
  against a forgotten 0.6.0 `postgres` container that starts again after a NAS reboot and
  would open the same files. Cost: one line in a file the official image wrote, and one extra
  command on the way back after a migration. Recommended: yes. The alternative: no change to
  the volume, the guard is only the refusal at start and the move's instructions (the orphan
  after a reboot is then not covered).
- **O3. `/dev/shm`**: parallel query off (recommended: no extra line, small NAS gains little
  from it, `visibility-perf` must stay green) or keep it on and add `shm_size: 256m` to the file
  (one line more).
- **O4. Hardening in the image instead of the file** (S 12.1): drop `cap_drop`, `cap_add` and
  `security_opt` from the file because `entry` does it (recommended: three lines shorter and a
  smaller bounding set than 0.6.0), or keep them as a second wall for the first milliseconds.
  The same question for the `logging` line once someone has looked at Container Manager.
- **O5. A real Synology test before the release**, by you, with the exact steps of S 8.2
  (`one-switch` cannot run DSM). Nothing in this design explains why the 0.6.0 start stuck at
  `outcome:fresh` on your NAS; one container removes the conditions, but the release notes
  should not claim "works on Synology" until it has.
