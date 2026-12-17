# Brievie in one container

Date: 2026-12-03. Branch `docs/one-container-design` (host). Design only; no product code.
Target release: **0.7.0**, together with the removal of the legacy forms (plan T14 of
`docs/superpowers/plans/2026-12-01-host-twee-containers.md`).
Builds on `2026-12-01-twee-containers-design.md` (cited as "2C S 3.4" and so on), the
DECISIONS entries under "2026-12: Brievie in two containers" (T1 to T12, the review fixes of
PR #74, #87, #88, O1 to O6) and `2026-11-23-installatie-met-compose-design.md` (CI S 4.6).

Nothing in this design was run **until Task 1** (2026-12-03, CI job `one-proof`, numbers in
DECISIONS "2026-12: Brievie in one container, Task 1 measured"). Task 1 proved the lock across
containers, the socket group, the stop order, the claim and the capabilities, and corrected six
places: S 4.1 (gid 999, no LLVM), S 4.2, S 5.2, S 5.3 and S 6.1 (the order of `chmod` and
`chown`), S 5.5 (the socket URL) and S 7 (`S6_SERVICES_GRACETIME`); each says "Corrected by Task 1". As in 2C,
no form of Brievie has been tried on a real Synology.

Marked **(builder/owner may revisit)**: choices made by this design rather than by the owner.
Everything under S 2 "Decided" is the owner's decision of 2026-12-03 and is not reopened here.
Revised the same day after a builder check (defects D1 to D14): the orchestrator's rulings
and the owner's decisions on the open questions are in S 18 and marked where they apply.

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
- A kernel without seccomp filters (Synology, 2C's decision O3: the parser refuses). The parser
  fix is a follow-up release; 0.7.0 must start on DSM and say clearly that reading is not
  available (owner decision E1, S 18.1).
- A restore started from the web or by a variable (2C S 11 still holds).
- The strict office variant of 2C's O5 (a parser or intake in a container of its own).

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
  same build (today the client follows PGDG unpinned in `deploy/Dockerfile` and the server
  follows the `postgres:18` tag; the pin goes into both Dockerfiles). The pin is what the patch
  trigger changes (S 13.2).
- **The pin must stay buildable (orchestrator ruling, D6).** apt.postgresql.org lists only the
  newest version of a package; older ones move to `apt-archive.postgresql.org`. Without a
  second source every build would fail from the day PGDG publishes 18.N+1 until the bump is
  merged, a hotfix included, and old tags could not be rebuilt. So the sources list has both,
  `apt.postgresql.org/pub/repos/apt trixie-pgdg main` and
  `apt-archive.postgresql.org/pub/repos/apt trixie-pgdg-archive main`, signed by the same
  pinned key; apt picks the exact pinned version from whichever has it. At each release the pin
  is the newest minor (a release check compares it with PGDG's index), so a volume that the
  floating `postgres:18` of 0.6.0 last ran never meets an older minor than it had.
- **uid and gid 999** for `postgres`, created by `groupadd --gid 999` and `useradd --uid 999`
  *before* the package is installed, so the package's maintainer scripts reuse them. The
  official image does the same; `deploy/brievie/ids` already says `POSTGRES=999`. A build test
  asserts `id -u postgres` is 999 and that no other account or group has 999.
  **Corrected by Task 1:** gid 999 is not free in the backend image. Its `useradd --system
  --uid 10001 brievie` took the highest free system gid, 999, and `Dockerfile.brievie` only
  renamed the group, so the keeper is `keeper:x:10001:999` and `groupadd --gid 999 postgres`
  fails. The image first runs `groupmod --gid 10001 keeper && usermod --gid 10001 keeper`
  (the number of `deploy/brievie/ids`; the volumes already use 10001:10001) and asserts
  `id -g keeper` is 10001, then creates `postgres`. Files in the image that carry group 999
  from the backend build become `postgres`-group files; nothing reads them by group.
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
  the official image.) The cost of the choice: fresh and upgraded installs sort text
  differently in SQL (code points against `en_US`); the plain alternative is `en_US.UTF-8`
  everywhere.**
- **JIT/LLVM.** Brievie switches JIT off on every connection (`settings.py`, `jit=off`;
  DECISIONS 2026-11-20). The server is also started with `jit=off` (S 5.4).
  **Corrected by Task 1:** the PGDG `postgresql-18` package does not depend on LLVM. The JIT
  provider is the separate package `postgresql-18-jit`, only a Recommends, so
  `--no-install-recommends` leaves LLVM out (no `libllvm*` package is installed: the new
  packages are listed in DECISIONS). Nothing to remove. `jit=off` stays (a server without the
  provider only warns when JIT is asked for). `postgresql-common` does pull `systemd`,
  `libsystemd-shared` and `ssl-cert` (5.3 MB compressed, see DECISIONS); they are not used,
  and Trivy judges them with the rest.

### 4.2 Image size

Measured by Task 1 (compressed layers as a registry stores them, DECISIONS has the method):

| Part | Compressed, per architecture (estimate) | Measured amd64 / arm64 |
|---|---|---|
| PostgreSQL 18 server and contrib (with `postgresql-common`, `systemd`) | +15 to 25 MB | 14.5 / 14.3 MiB |
| LLVM (JIT dependency) | +30 to 40 MB | **0** (not installed, S 4.1) |
| `en_US.UTF-8` locale | +1 MB | **6.4 MiB** (the `locales` package's tables; Task 2 may trim `/usr/share/i18n` after `locale-gen`) |
| Whole delta over the current `brievie` image | 46 to 66 MB | **20.9 / 20.7 MiB** (21.86 / 21.66 MB) |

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
  **Corrected by Task 1 (measured on a stopped 0.6.0 volume made by the official image):** the
  root is `999:999 1777`, `18` is `root:root 0755` and `18/docker` is `999:root 0700` (group
  0). So a moved volume has a world-writable root until the ownership pass (S 8.2) makes it
  `0700`; `pgdata_owner_differs` judges the uid and the mode of `PGDATA`, never its group; and
  on a *fresh* volume `entry` (root) makes `18` and gives it to 999 before `initdb` writes
  `18/docker.initdb-*` (the official layout leaves `18` to root).
- `postgres` is in no group (not even `db`: the socket gets its group from the directory,
  S 5.3), so it cannot read the documents tree (`api:data 2770`), the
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
- `unix_socket_directories=/run/postgresql`; the directory is made by `entry` before the
  start-step server (S 6.1) as `postgres:db 2750`. The set-group-id bit gives the socket the
  group `db` when PostgreSQL creates it; `unix_socket_permissions=0770`. **Corrected by Task 1:
  the order is `mkdir`, `chmod 2750`, then `chown 999:10014`.** The container has no
  `CAP_FSETID` (S 12.1), and without it a `chmod` that sets the bit is silently undone when the
  caller (root, group 0) is not in the directory's group; `chown` keeps the bit on a
  directory. `chown` first gave `0750` and a socket of group 999 (measured). With the order
  above: directory `999:10014 2750`, socket group 10014 mode `0770`, the postmaster started
  with no `unix_socket_group`. **No
  `unix_socket_group`**: the postmaster would `chown` the socket to that group, which a
  process outside the group may not do (`EPERM`, PostgreSQL stops). The same pattern as the
  parser's directory today (`RUN_DIRECTORIES`, `0o2750`, `PARSER_GROUPS` empty). Only members
  of `db` reach the socket; the parser, whose seccomp filter allows `AF_UNIX`, gets `EACCES`
  on the directory.
- `hba_file` and `ident_file` from the image (`/etc/brievie/postgres/`, read-only root).
- `fsync=on`, `full_page_writes=on`, `synchronous_commit=on` and `allow_alter_system=off`,
  so neither a volume file nor `ALTER SYSTEM` can switch durability off or widen the
  configuration. `lc_messages=C` keeps the server's messages English whatever a volume's
  `postgresql.auto.conf` says (the check matches a missing locale by its message). A superuser could still `ALTER ROLE/DATABASE ... SET synchronous_commit`;
  only `init` and one-offs are superuser, and the check phase reports any such per-role or
  per-database setting (`pg_db_role_setting`) on the status page (S 16.9).

`pg_hba.conf` of the image, the whole file:

```
local   all   all   peer   map=brievie
```

No `host` line, so even a mistaken `listen_addresses` would accept nobody over TCP.

### 5.4 Configuration comes from the image, not the volume

A 0.6.0 volume carries the official image's `postgresql.conf` (`listen_addresses='*'`) and a
`pg_hba.conf` with `host all all all scram-sha-256`. Neither is read: `hba_file` and
`ident_file` point into the image, the security settings of S 5.3 are command-line flags,
which beat every file, and **`config_file=/etc/brievie/postgres/postgresql.conf`** (also a
command-line flag) holds the tuning below, so the volume's `postgresql.conf` is not read at
all. An upgraded and a fresh install therefore run the same configuration from their very
first server start, the start-step server included. The volume's files stay byte for byte
what the official image wrote, except the one claim line of S 6.3, which only the official
image reads.

Server settings (tuning for a small NAS; Task 1 measures, `visibility-perf` judges):

| Setting | Value | Why |
|---|---|---|
| `max_connections` | 50 | api 2 workers x 4 threads, the worker, intake and keeper (Procrastinate's connections and `LISTEN`), the phases; with room |
| `shared_buffers` | 128MB | PostgreSQL's default; anonymous memory, not `/dev/shm` |
| `effective_cache_size` | 512MB | a planner hint, allocates nothing |
| `work_mem` / `maintenance_work_mem` | 8MB / 64MB | bounded per sort; a 2 GB NAS stays safe |
| `max_parallel_workers_per_gather`, `max_parallel_maintenance_workers` | 0, 0 | S 5.8: no parallel query or parallel index build, so no large `/dev/shm` segments |
| `max_wal_size` | 1GB | fewer checkpoints on a slow disk |
| `jit` | off | Brievie already sets it per connection |
| `log_destination` / `logging_collector` | stderr / off | S 11 |
| `log_line_prefix` | `'postgres %m [%p] '` | its lines stand out in the one log |
| `log_min_error_statement` | panic | S 11: a failing statement (a search term) never reaches the log |
| `log_error_verbosity` | terse | S 11: no `DETAIL`, `CONTEXT` or `QUERY` lines |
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
in `apps.backup.database`). **Corrected by Task 1: that form does not parse.** django-environ 0.14.0 leaves the host as
`%2Frun%2Fpostgresql` and psycopg fails with "failed to resolve host". `?host=/run/postgresql`
is no better for Brievie: django-environ then leaves `HOST` empty (the directory only in
`OPTIONS["host"]`), and `apps.backup.database` and `apps.installer.runtime` read `config["HOST"]`.
The form is **`postgres://<role>@//run/postgresql/<db>`** (an empty host, the directory as the
start of the path): django-environ gives `HOST=/run/postgresql`, `NAME=<db>`, `USER=<role>`,
empty `PORT` and `PASSWORD`. Proven in `one-proof` (asserted, as `api`, peer): Django connects
and answers `brievie_app`; psycopg connects with a conninfo built as `apps.backup.database`
builds it (`make_conninfo` from the parsed HOST/NAME/USER/PASSWORD/PORT); and `pg_dump` run with
the `PG*` variables of `libpq_env` of that conninfo exits 0. The `DATABASE_URL` values of
`entry.FIXED_VALUES` use this form, and `DATABASE_SUPERUSER_URL` likewise (the socket form,
without a password). The `_FILE` password variables are no longer written.

### 5.6 Passwords: dormant, not deleted

- **Fresh 0.7.0 installs** make roles without a password (`ALTER ROLE ... PASSWORD NULL`).
- **"Vault complete" changes per form (D4).** Today `init_secrets._run` refuses data whose
  vault lacks any name of `VAULT_NAMES` that cannot be derived, and makes every missing name.
  In form `one` it gets a per-layout list: required and made are `secret_key`,
  `installation_id`, `backup_password` and `master_key` (still last); `postgres_password`,
  `owner_password`, `app_password` and `backup_db_password` are **kept when present, never
  made, never required, never deleted**. Without this a fresh 0.7.0 install would be refused
  `data_without_keys` at its second start. With it go: `import_incomplete` no longer requires
  `postgres_password` next to a database in form `one`; `ROLE_FILES` has no `postgres` entry
  and no database password; `oneoff.FIXED` writes no `_FILE` password variables; and
  `ensure_roles_and_database` takes the form and sets no password in `one`. `one-restart`
  starts a fresh install twice.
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

### 5.8 Read-only root, tmpfs, `/dev/shm` and memory

- **Where PostgreSQL writes** under `read_only: true`: `PGDATA` (the volume: data, WAL,
  `pgsql_tmp` for sorts that spill), `/run/postgresql` (tmpfs: the socket and its lock file)
  and `/dev/shm` (Docker's own tmpfs, not affected by `read_only`). Nothing in `/tmp`, nothing
  on the root; statistics live in shared memory since PostgreSQL 15. The configuration files
  are read from the image's read-only `/etc/brievie/postgres/`.
- **tmpfs sizes** stay as in 0.6.0: `/run` 2 GB (the keeper's restic cache, the parser's
  temporary files, now also PostgreSQL's socket, a few bytes), `/tmp` 512 MB. A tmpfs size is a
  ceiling, not a reservation: it costs memory only for what is written.
- **`/dev/shm`** is 64 MB by Docker's default. PostgreSQL's main shared memory
  (`shared_buffers`) is anonymous memory and does not use it; only dynamic shared memory does,
  which is what parallel query, parallel hash joins and **parallel index builds** (a migration
  that adds an index on a large table) allocate. With 64 MB a large parallel hash or index
  build fails with "could not resize shared memory segment". So both parallel settings are 0
  (S 5.4): no extra compose line, and a NAS with two to four cores gains little from parallel
  plans while OCR runs **(orchestrator ruling, O3: parallel off, no `shm_size`)**. If
  `visibility-perf` does not stay green with them, the query or index is changed, not its
  limits and not the file. `one-proof` builds an index on a
  100,000-letter table under the 64 MB `/dev/shm`.
- **Memory on a small NAS** (estimates, measured by Task 1; no `mem_limit` in the file, as a
  limit would kill Tesseract on a large page):

| Process | Resident, typical | Peak |
|---|---|---|
| PostgreSQL (128 MB buffers, ~15 sessions) | 200 MB | 350 MB |
| api (gunicorn, 2 workers) | 250 MB | 350 MB |
| worker | 150 MB | 300 MB |
| parser (one child at a time, Tesseract) | 30 MB | 400 MB (its own limits) |
| keeper (restic during a back-up) | 120 MB | 400 MB |
| intake, caddy, publish, s6 | 150 MB | 200 MB |
| **Together** | **about 0.9 GB** | **about 1.6 GB, not all at once** |

  The same as 0.6.0's two containers together; a 2 GB NAS runs it, with DSM's own share.
  SELFHOST keeps its stated minimum.

## 6. Start

### 6.1 Who has PostgreSQL before s6

`entry` runs the check, the emergency back-up and the ownership pass **before** it drops its
capabilities and `exec`s s6 (`entry.after_keys`; 2C S 3.7). Those steps need a database, and
ownership needs `CAP_CHOWN`, which the supervisor gives up. So:

**`entry` runs a start-step server.** After the key step and the pre-database checks it
starts PostgreSQL itself (a child that becomes uid 999, takes the volume lock of S 6.3 and
`exec`s `postgres` with the same command line and configuration), waits for the socket, runs
the phases as today (`check` as `init`, `backup` as the keeper, the ownership pass, the
old-key wipe), then stops that server with a **fast shutdown** (`SIGINT`, then a wait on the
pid). Only then does it drop capabilities and `exec` s6, whose first service is the
long-lived `postgres`. Cost: one extra server start and clean stop per container start, a few
seconds. The alternative, moving the phases into s6 one-shots, would leave the supervisor with
`CAP_CHOWN`, `DAC_OVERRIDE` and `FOWNER` for its whole life; rejected (2C S 3.6). One-off
commands (`restore_install`, `import-keys`, `ownership`, `database --release`) use the same
start-step server around their command (S 10); everyday management commands run inside the
running container instead (S 10.1).

**Before the start-step server**, `entry` makes `/run/postgresql` (outside `RUN_ROOT`, like
`_keeper_home` before the phases): `postgres:db 2750` (set-group-id; `chmod` before `chown`,
see S 5.3).

**The start-step server is stopped on every way out of `entry`**: after a refusal of the check,
a failed back-up, a failed ownership pass, an exception (`failed:entry`), **a `SIGTERM` or
`SIGINT` to PID 1** (a `docker stop` during the start step), and before PID 1 idles.
**(orchestrator ruling, D5)** `entry` installs its own `SIGTERM`/`SIGINT` handler for the whole
start step (today it has one only in `idle_forever`, and a Python PID 1 ignores `SIGTERM`
without one): it stops a running phase child, thaws when a freeze was set and the back-up has
not yet finished (as `--phase check --thaw` does today), stops the start-step server fast and
exits 0, so `docker stop` takes seconds, not the full grace period and a `SIGKILL`. A refusal
therefore leaves no PostgreSQL running and the volume closed. `one-gate` asserts that no
uid-999 process exists after each refusal; `one-shutdown` stops the container during the
start step.

**The fresh case.** When `PGDATA` has no `PG_VERSION`:

- If the vault is complete and Brievie's data already exists elsewhere (the marker
  `database-initialised` in `backup-config`, or any file in `documents`), the start refuses
  **`database_missing`** (owner decision E5, S 18.1): an empty database next to existing letters means a lost or
  wrong volume (another project name, a removed `pgdata`), and a silent fresh install would
  hide the letters. Only the one-off `restore_install` may then make a new cluster (S 10).
- Otherwise **(orchestrator ruling, D5)** `entry` runs `initdb` as uid 999 into a temporary
  directory `18/docker.initdb-<random>` (`--username=postgres --auth-local=peer
  --auth-host=reject`, the provider of S 4.1, `--data-checksums`), `fsync`s it and renames it
  to `18/docker` in one step. A stop or power cut during `initdb` therefore leaves a
  `18/docker.initdb-*` directory, never a half cluster with a `PG_VERSION`; the next start
  removes such a directory (it never held data: the name proves it) and starts again. The
  check phase then makes the roles and the database as today (`installer.database`), without
  passwords.
- The marker is written (keeper, `0400`) right after that rename, and on the first start that
  claims a cluster it found (`claim_step`, after the gate, the emergency back-up and the
  ownership pass; Task 9 fix round 1: not on every start, so a refused 0.6.0 volume does not
  carry it), so a 0.6.0 volume gets it on its first good start. The keys and the installation
  id never count as Brievie's data here: a first start writes them before its `initdb`, so a
  first start refused or failed before the cluster existed starts again as a first start
  (review of Task 5, Important 1).

### 6.2 What is judged before PostgreSQL starts

Starting PostgreSQL 18 on a volume is already a change (it writes WAL, a checkpoint and
`pg_control`, may run recovery), so these file-level facts are judged first, by `entry` as
root, read-only, links never followed (`_has_pg_version` already searches without following;
a `data -> .` link that the official image may leave in the volume is neither followed nor
removed). Each refusal writes `refused:<code>`, changes nothing and idles (2C S 6.3):

| Fact | Refusal code |
|---|---|
| `/var/lib/postgresql` is a mount point (fail closed, as 0.6.0) | `pgdata_not_mounted` (exists) |
| The mount is writable (a kept `:ro` from the 0.6.0 file) | `pgdata_read_only` |
| Data, if any, is at `18/docker` (a `PG_VERSION` elsewhere, e.g. the volume root) | `pgdata_layout_unknown` |
| `18/docker/PG_VERSION` says 18 (another major, or `17/docker` only) | `postgres_major_differs` (exists; now judged before start) |
| `PGDATA` is owned by uid 999 and mode `0700` (refused, never re-owned) | `pgdata_owner_differs` |
| An empty `PGDATA` next to existing Brievie data (S 6.1) | `database_missing` |
| No other server uses the directory (S 6.3) | `database_in_use`, `old_database_running` |
| `BRIEVIE_DATABASE_URL` is not set (S 14.2) | `external_database_unsupported` |

All codes fit `apps.installer.state._WORD`; each gets a Dutch sentence (B1) and its English
in the catalogue, naming what to do. `health` prints the state word as today.

The only write before the gate is the lock file of S 6.3 (`/var/lib/postgresql/brievie.lock`,
made empty by root when missing, owner 999, `0600`). It holds nothing; the official image
ignores it.

After the start-step server is up, the check phase judges what it judges today
(`server_version_num`, installed version, unknown migrations, revision, space) through
`gate.decide_start`, and one new fact: **`locale_missing`**, when the first connection fails
because a database's locale (`pg_database.datcollate`, which `pg_controldata` does not report)
is not in the image. The postmaster itself starts without checking locales, so this cannot be
judged earlier.

**What "nothing changed" means for these later refusals (D9).** A refusal of the check phase
(`jump_too_large`, `unknown_migrations`, `no_space`, `adopt_needed`, `locale_missing`, ...)
comes after Brievie's PostgreSQL 18 ran on the volume: WAL, a shutdown checkpoint and
`pg_control` were written by the same major from the same PGDG build family. What is promised
and tested (`one-gate`) is: **no Brievie table, no role, no owner, no key and no file outside
`PGDATA` changed** (the lock file aside). The 0.6.0 file starts on it as before.

### 6.3 Never two servers on one directory

PostgreSQL's own interlock (`postmaster.pid`) checks the pid in the file with `kill(pid, 0)`
and the shared-memory segment named in it. Both are per PID and IPC namespace, so **a server
in another container is invisible to it**. Two cases make that real:

1. **The 0.6.0 `postgres` container stays behind as an orphan.** Compose warns about orphans
   but leaves them running unless `--remove-orphans` is given; what Container Manager does
   when a project's file is replaced is unknown (Niet getest). Docker does not restart a
   container that was stopped by hand, but one that was running when the NAS rebooted comes
   back, and anyone can start it again ("start all", `docker start`, the old file).
2. **A one-off `docker compose run --rm brievie ...` while the service runs.**

**The lock (orchestrator ruling, E4: replaces the lease of the first draft).** Every Brievie
PostgreSQL (the s6 service, the start-step server, a one-off's server) is started by a step
that opens `/var/lib/postgresql/brievie.lock` and takes **`flock(LOCK_EX | LOCK_NB)`** on it,
then `exec`s `postgres` with that descriptor left open (no `O_CLOEXEC`). The postmaster holds
the lock, and every backend it forks inherits the descriptor, so the lock stays taken until
the last PostgreSQL process of that server is gone, also after a `SIGKILL` of the postmaster
alone. The kernel releases it at once on any exit or crash: no wait, no timer, no periodic
write that would keep a NAS disk awake. A `flock` on the same inode is seen across containers
(same kernel, same volume). The step that takes it runs as uid 999 (in `run-as` after the uid
change and before the `exec`, and in `entry`'s child for the start-step server), so the
supervisor needs no `DAC_OVERRIDE` for it.

- Lock not free: `refused:database_in_use` ("Brievie draait al op deze gegevens; stop die
  eerst"), at once. For the s6 service inside a running container this means a left-over
  backend of the previous server still lives: the run script exits, s6 retries a second later,
  and the next try succeeds once PostgreSQL's own processes are gone.
- Lock taken, no `postmaster.pid`: start.
- Lock taken, a `postmaster.pid` **written by a Brievie server** (socket directory line
  `/run/postgresql` *and* an empty listen-address line; the official image writes
  `/var/run/postgresql` and `*`): no Brievie PostgreSQL process lives anywhere (they would
  hold the lock), so the file is stale. It is removed (as uid 999) and the server starts;
  PostgreSQL recovers from its WAL. This is the only case in which Brievie removes a lock
  file, inside a running container (S 6.4) as at a start.
- Lock taken, any other `postmaster.pid`: `refused:old_database_running`. The sentence: the
  old PostgreSQL container is still running or was not stopped cleanly; stop the whole project
  and remove the `postgres` container (`docker compose up -d --remove-orphans`, or delete it in
  Container Manager). If it was killed rather than stopped, start the 0.6.0 file once and stop
  it, which shuts PostgreSQL down cleanly and removes its lock file. No terminal is needed.

The official image does not take Brievie's lock, so it is held off by two other things: the
refusal above at Brievie's start, and **the claim**, for a stock container that is started
*after* Brievie (owner decision O2, S 18.1: kept): after the gate and the emergency back-up
passed (never before), `entry` appends one line to `PGDATA/postgresql.conf`:
`include '/etc/brievie/postgres/claimed'  # brievie: one container`.
`/etc/brievie/postgres/claimed` exists only in the Brievie image (a file with one comment
line). **The official image's server reads `PGDATA/postgresql.conf` and stops with `FATAL` on
the missing include** before it touches the data; Brievie's server never reads that file
(`config_file` points into the image, S 5.4), so the line is purely a lock and the tuning has
one place, `/etc/brievie/postgres/postgresql.conf`. A later `pg_upgrade` (S 14.1) reads the
volume's file, and finds the include because it runs in the Brievie image. Its removal is a
one-off (`docker compose run --rm brievie database --release`), needed only for the way back
after a migration (S 8.3).

What is still not covered: a `pgdata` on a network filesystem (NFS, SMB), where `flock` may
not reach the other client. PostgreSQL on a network share is not supported anyway; `entry`
reads the volume's filesystem type (`statfs`) and logs a warning for `nfs`, `cifs` and `smb2`.

### 6.4 The s6 tree and the states

```
entry (root): revision -> key step -> pre-database checks (S 6.2) -> /run/postgresql
  -> start-step server (lock) -> check (init) -> back-up (keeper) -> ownership -> claim
  -> stop start-step server -> drop to KILL, SETGID, SETUID -> exec s6
s6: postgres (longrun, uid 999, lock)
    -> init-migrate (one-shot, depends on postgres) -> parser, api, worker, intake, keeper
    -> caddy, publish
```

- Every database client (`init-migrate`, `api`, `worker`, `intake`, `keeper`) has
  `dependencies.d/postgres`. `postgres` is a longrun whose run script ends in `exec postgres`
  (the postmaster is the supervised process, so `down-signal` reaches it). Readiness: the
  service has a `notification-fd` and is wrapped by s6's `s6-notifyoncheck` with a check script
  that connects to the socket as uid 999; s6-rc starts dependants only on a ready server.
- The state words of `apps.installer.state` keep their meaning: `outcome:<...>` after the check,
  `ready` after `init-migrate`, `refused:<code>`, `failed:<step>`. New steps:
  `failed:database` (initdb, the start-step server or its stop failed) and `failed:claim`.
  The health check (`deploy/brievie/health`) is unchanged: healthy only when the state is
  `ready` and the api answers `GET /api/v1/health` (which opens a database connection)
  through its socket.
- `postgres` starts through `run-as` like every service, and `become` gets one more rule: it
  runs when the state is an outcome or `ready`, and otherwise idles (`IDLE`, no environment) as
  the other services do. **After a refusal no PostgreSQL starts**; `one-gate` and `one-orphan`
  assert that no uid-999 process exists. This keeps today's behaviour of `_start` (on a
  refusal it still drops capabilities and starts s6 with idle services); the start-step server
  is gone before `drop_capabilities` (S 6.1).
- When the long-lived `postgres` dies, s6 restarts it; the services reconnect (Django opens a
  connection per request; Procrastinate's worker retries). The restart goes through the lock
  of S 6.3: while a left-over backend lives, the lock is not free and the run script exits;
  once it is free, a Brievie-written `postmaster.pid` is removed and the server starts.

## 7. Stop

- s6-rc stops in reverse dependency order: Caddy and publish, then the services, then
  **`postgres` last**.
- `postgres` has `down-signal` = `SIGINT`: PostgreSQL's **fast shutdown** (sessions ended,
  checkpoint written, lock file removed). `SIGTERM` would be "smart" shutdown, which waits for
  every session.
- **Every service gets a `timeout-kill`** **(orchestrator ruling, D10)**: in s6, `timeout-down`
  only makes s6-rc give up waiting; the `SIGKILL` comes from s6-supervise's `timeout-kill`.
  Today no service in `deploy/brievie/s6-rc.d/` has either, so a hanging worker would eat the
  whole grace period and `postgres` would never get its `SIGINT` in time. Values (in ms):
  `worker` and `keeper` 60000 (their minute, 2C S 3.2), `api`, `intake`, `parser`, `caddy`,
  `publish` 10000, `postgres` 25000 (the checkpoint on a NAS hard disk). With the services
  stopped in parallel, the worst case is 60 s + 25 s = 85 s.
- `S6_KILL_GRACETIME` stays 3000 and the file's `stop_grace_period` becomes **100s** (more
  than 60 + 25 + 3). **Corrected by Task 1:** `S6_SERVICES_GRACETIME` applies neither to the
  whole s6-rc stop nor per service: s6-overlay 3.2.3.2 reads it only in `services-down`, for
  the legacy `/etc/services.d` bundle (`s6-svwait -D -t`), and Brievie has no legacy service. A
  chain of three services that slept through `SIGTERM` for 20 s each, with the variable at
  15000, took 63.2 s: each ran its full `timeout-kill`. So the stop is bounded by the
  services' `timeout-kill` values and their dependency order alone, and the variable is not
  set (`Dockerfile.brievie` today sets 60000, which does nothing). Measured stop of the
  proof tree (two services of 60 s, `postgres` after them): `docker stop --time 100` took
  63.2 s and exited 0; postgres logged "received fast shutdown request" and "database system is
  shut down" after both services ended (`SIGINT` as `down-signal` reached the postmaster).
- If `postgres` outlives its `timeout-kill`, it is killed. No committed transaction is lost
  (WAL is flushed on commit, `fsync` and `synchronous_commit` on); the next start runs crash
  recovery, and the lock of S 6.3 makes the stale lock file safe to remove. If Docker kills the
  container anyway, the same holds.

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
   **Edit the existing project; do not make a new one.** A new project with another name gets
   new, empty volumes: a fresh install next to the old one. `database_missing` (E5) cannot
   catch that, because the new project does not see the old volumes.
3. Replace the file with the one of S 12, version 0.7.0, and **carry over your own values**:
   the `ports` line and `BRIEVIE_HTTPS_PORT` exactly as they were (0.6.0's default was
   `"443:8443"` with `"443"`; a Synology had `"8443:8443"`), the `/backup` and `/scan` lines and
   every `environment` line you added (the website shows where each goes). Paired iPhones reach the server at the address and port
   of their pairing; a changed port cuts them off until they are paired again. Start it (CLI:
   `docker compose up -d --remove-orphans`).
   **Admin checks (owner decision E6).** `entry` compares `BRIEVIE_HTTPS_PORT` with the value
   in the settings copy (`installer.settings_copy` already records it), and whether `/backup`
   is a mount with the last start (the settings copy gains `BRIEVIE_BACKUP_DIR_SET`, which
   `SETTINGS_COPY_KEYS` lacks today). When the port differs while devices are paired, or the
   back-up folder is gone, it says so once in the log and as a warning in the admin checks of
   the status page ("De back-upmap is niet meer gekoppeld; back-ups gaan nu naar de schijf van
   Brievie zelf"). It does not refuse: a deliberate change is allowed. The file has no
   comments (S 12.1); the website explains the optional `/backup` and `/scan` items.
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
  it. No Brievie table, role, owner or key changed: the claim, ownership and migrations come
  after the gate and the back-up. (A refusal of the check phase comes after Brievie's
  PostgreSQL ran, so WAL, a checkpoint and `pg_control` were written by the same major; S 6.2.) The roles' passwords and the vault's password files are untouched (S 5.6),
  so 0.6.0's PostgreSQL and `brievie` work as before.
- **After the claim but before a migration finished** (stopped in between): start the new file
  again (it resumes), or, to go back, `docker compose run --rm brievie database --release` (it
  removes the include line, matched exactly) and then the 0.6.0 file.
- **After a migration**: as today, restore `pre-update-0.7.0` with the old file
  (`restore_install`), after `database --release`. That is the older `pg_restore` of the 0.6.0
  image reading a dump of 0.7.0's `pg_dump` (custom format, same major): `one-switch` proves it
  with the published 0.6.0 image, and runs again for every PostgreSQL patch release. The restore's lines are printed by
  `prepare.way_back` with the release step first.

### 8.4 Older installs, given T14

T14 removes the wrapper (`./brievie`), the nine-service file, `Dockerfile.proxy` and the images
`brievie-backend` and `brievie-proxy`; `deploy/release.json` of 0.7.0 says
`min_upgrade_from: "0.6.0"`.

| Data from | With the 0.7.0 one-container file |
|---|---|
| 0.5.x, any form | `jump_too_large`, "go to 0.6.0 first" (existing code); 0.6.0's documented moves (SELFHOST 24a) do that |
| 0.6.x nine-service file (the legacy form) | Supported as an `update`: the same volume names, the version is recorded, the ownership pass already re-owns 10001 documents (2C S 7.3). Old role volumes with key copies are not mounted, so the status page keeps saying they may exist and SELFHOST names `docker volume rm` (2C S 7.2); the moving variant's four lines are not offered again. Proven by a leg of `one-switch` |
| 0.6.x `./brievie` (wrapper) | Its keys are in `deploy/.env` and the vault is empty, so the key step first refuses `data_without_keys` (never a new master key over data). The way is 2C S 7.4 with the one-container file: `import-keys` from `deploy/.env`, then a start with `BRIEVIE_ADOPT_VERSION: "0.7.0"`. The gate takes the derived 0.6.x version over (`derived`), judges the jump from it and makes `pre-adopt-0.7.0`. Without the variable it refuses `adopt_needed`. Proven by `one-adopt` (was `two-adopt`) |

The gate needs no new way to tell the forms apart: a recorded version (nine-service, two
containers) is an update; a derived one (wrapper) is an adoption (`gate.decide_start`,
`derived`). The owner's own test server (a wrapper install on 0.5.0) goes to 0.6.0 first
(`jump_too_large` otherwise), by `./brievie update` or `./brievie move`, then to 0.7.0.

## 9. Health, start states and the status page

### 9.1 States

As S 6.4. A refusal is visible three ways: the container is "unhealthy", the log has one Dutch
sentence (never a value), `/run/brievie/state` has the word.

### 9.2 Healthcheck

The image's `HEALTHCHECK` keeps interval 5 s and 20 retries; its **start period becomes
10 minutes** (D11). During the start period failures do not count and the first success marks
the container healthy at once, so a normal start shows "healthy" as soon as it is `ready`; an
update with its emergency back-up on a NAS disk, which takes longer than 30 s + 20 x 5 s, no
longer shows "unhealthy" in Container Manager while it works. A refusal shows "unhealthy" after
the start period; the log says why at once.

**0.9.4 (replaces the start period):** a refusal stayed "starting" for those ten minutes (seen
on a Synology; 11 min 44 s in a simulation), so nobody saw it fail. The check is now
`health --wait` with interval 5 s, 3 retries and a 10-minute timeout, and no start period.
Docker shows "starting" while a check has not answered, so the check holds its answer while a
start works (at most until the old 9 minutes, after which a long update is healthy as before)
and answers at once for `refused:*`, `failed:*` or an api that keeps restarting: "unhealthy"
follows within seconds. A running server's hitch is waited out for 30 s per answer, so three
failed answers take about as long as the twenty of before. A plain `health` (a person, CI)
answers at once. The container still idles on a refusal (no exit: under `restart:
unless-stopped` an exit would repeat the check and the back-up every round, and Docker shows a
restarting container as "Up" most of the time).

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
  `database_in_use` through the lock of S 6.3, which replaces the old "a session of the app
  role is open" check that cannot see across containers), its own start-step server, the restore as
  root (peer: `postgres`), a fast stop of its server, then the ownership pass over every tree.
  Roles are made without passwords when the form is `one`.
- **A new machine**: `import-keys` first (the sheet's master key), then the restore. On an
  empty `pgdata` the one-off runs `initdb` first (S 6.1); the restore is the one command for
  which an empty `PGDATA` next to a complete vault is not `database_missing`.

### 10.1 Management commands on a running server (owner decision E2)

In 0.6.0, `docker compose run --rm brievie manage reset_password ...` (and `set_server_admin`,
`backup_init`, `sweep_storage`) worked while Brievie ran, over the network to `postgres`
(SELFHOST). In one container a `run` container has its own `/run`, cannot reach the socket and
is refused `database_in_use` by the lock. So these commands get a **supported path inside the
running container**:

```
docker compose exec brievie brievie-manage reset_password --email <adres>
```

(Container Manager: the container's Terminal tab, command `brievie-manage ...`; Niet getest.)

- `/usr/local/bin/brievie-manage` (Python `-I`, in the image, root-owned `0755`). `docker exec`
  runs it as root with the container's capabilities (at most the seven of S 12.1) and
  `no_new_privs`; it never goes through `entry`.
- It refuses unless `/run/brievie/state` is `ready` (`brievie_not_ready`), and accepts only a
  closed list of commands, each bound to the process whose identity it borrows:

| Command | Runs as | Why |
|---|---|---|
| `reset_password`, `set_server_admin`, `configure_ai`, `prepare_setup_token` | `api` | account and workspace rows, app role (the installation code: 0.9.3) |
| `backup_init`, `backup_status` | `keeper` | the back-up folder and its keys |
| `sweep_storage` | `keeper` | the documents tree (group `data`) and every page path as the back-up role (BYPASSRLS); the worker has no such role |

- It then does what `run-as` does for a service: the process's environment from
  `/run/brievie/env/<process>` (root reads it), the process's uid, gid and groups, its key
  files in `/run/brievie/keys/<process>`, all capabilities dropped (bounding set included,
  through `SETPCAP`), `exec manage.py <command>`. So a command can do exactly what that process
  can, through peer authentication as that process's role, and no more.
- `restore_install`, `import-keys`, `ownership` and `database --release` stay one-offs with
  Brievie stopped (S 10): they replace data or keys under a running server's feet.
- Output goes to the terminal; the container's log gets one line per call with the command
  name, the process whose identity it borrowed and the exit code (128 + the signal for a
  command killed by one), never an argument or a value.
- Tested in `one-stack`: each listed command works on a running server, an unlisted one and a
  call before `ready` are refused, and the process table during the call shows the borrowed
  uid with no capability.

## 11. Logs

- s6-overlay passes every service's stdout and stderr to the container's, so everything,
  PostgreSQL included, is in `docker compose logs brievie` and in Container Manager's Log tab
  (Niet getest on DSM). No `s6-log`, no log file on the read-only root.
- PostgreSQL's lines start with `postgres` (`log_line_prefix`, S 5.4), so they can be told
  apart from the others.
- **Privacy (orchestrator ruling, D8).** Until 0.6.0 PostgreSQL's own log could hold a
  failing statement, and so a search term (CLAUDE.md, `docs/PRIVACY.md`). It now sits in the
  same log as Brievie's. Server-wide `log_min_error_statement = panic` and `log_statement =
  none` stop statements from being logged, and **`log_error_verbosity = terse`** drops the
  `DETAIL`, `CONTEXT` and `QUERY` lines. That is not enough to promise "no value": an error's
  own message can still quote one (`invalid input syntax for type uuid: "..."`, `syntax error
  in tsquery: "..."`), and a unique violation's key is in its `DETAIL` only. So **the
  exception in CLAUDE.md stays** ("PostgreSQL's own log can hold a failing statement; see
  PRIVACY"), reworded for one log, and `docs/PRIVACY.md` says which messages may still quote a
  value. Tests in `one-stack`: a planted search term after a deliberately failing search, and a
  planted e-mail address after a unique violation, appear in no log line.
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
name: brievie

# Brievie in one container. Paste this file into your Docker tool, or save it as
# docker-compose.yml and run: docker compose up -d
# Fill in part 1, start it, open https://<your name>:8443 and set it up with the installation
# code from the log. Every other value has a safe default; part 2 lists what you can change.
# A value written ${NAME:-default} is read from NAME (a .env file next to this file, or your
# Docker tool's variables); when NAME is not set the default after ":-" is used. Pasted without
# a .env: change the default in the line. A Synology on DSM 7 needs the parser container:
# that is the file brievie-compose-parser.yml (section 24b).
# It fails? docker compose logs brievie says why; the block after the start says the address,
# how letters are read and the back-up folder. The image checks its own health (no setting);
# a fixed network for a firewall: section 24.
# Explained: docs/SELFHOST.md, section 24.

services:
  brievie:
    # The version. Change it only to update (docs/SELFHOST.md, section 21).
    image: ghcr.io/stijnvandepol/brievie:0.7.0
    restart: unless-stopped

    # ---- 1. Fill in: the name, the port, and (advised) a back-up folder under volumes ----
    ports:
      # Left of the colon: the https port of this machine. Inside, Brievie listens on 8443.
      - "${BRIEVIE_PORT:-8443}:8443"
    environment:
      # The name or IP address your iPhone uses for this server: a fixed IP address, or a name
      # your network knows. The example name is refused.
      BRIEVIE_HOSTNAME: "${BRIEVIE_HOSTNAME:-verander-mij.local}"
      # The same number as the port above: it becomes part of the address in the QR code.
      BRIEVIE_HTTPS_PORT: "${BRIEVIE_PORT:-8443}"
      # Do not change: it says which form of this file this is.
      BRIEVIE_COMPOSE_REVISION: "3"

      # ---- 2. Optional: remove the # of a line to use it (without it: the default) -------
      # Away from home (section 25). The public name of your own tunnel or reverse proxy,
      # only the name, no https:// (default: none, home network only).
      # BRIEVIE_PUBLIC_HOSTNAME: "brievie.example.nl"
      # The address(es) your reverse proxy or tunnel connects from, CIDRs separated by spaces
      # (default: none). Never Docker's own address (often 172.x.0.1). A tunnel on this same
      # machine may leave it out.
      # BRIEVIE_TRUSTED_PROXIES: "192.168.1.5/32"
      # The web interface on the public name too, sign-in with two-step verification only
      # (default: false, the app only).
      # BRIEVIE_PUBLIC_WEB: "true"
      # The server's own VPN name, when the VPN runs on this server (Tailscale on a NAS).
      # BRIEVIE_VPN_HOSTNAME: "nas.tail1234.ts.net"
      # Docker Desktop or rootless Docker with no port forwarded from the internet: count
      # Docker's gateway as home (default: false).
      # BRIEVIE_TRUST_DOCKER_GATEWAY: "true"
      # Largest scan upload in bytes (default 33554432, 32 MB; behind Cloudflare at most 100 MB).
      # BRIEVIE_MAX_UPLOAD_BYTES: "100000000"
      # Back-ups (section 4): prepare an empty back-up folder at the start, once; never a
      # folder that holds anything or is on the disk of the data (default: false).
      # BRIEVIE_BACKUP_AUTO_INIT: "true"
      # The hour of the nightly back-up (default: 2).
      # BRIEVIE_BACKUP_HOUR: "3"
      # A restic REST server or S3 instead of a folder; its user name and password: section 24.
      # BRIEVIE_BACKUP_REPOSITORY: "rest:https://backup.example.nl/brievie"
      # Who must use two-step sign-in: none, server_admins or everyone (default: none; a server
      # admin always needs it).
      # BRIEVIE_REQUIRE_SECOND_FACTOR: "everyone"
      # May a workspace switch the AI autopilot on (default: true).
      # BRIEVIE_AI_AUTOPILOT_ALLOWED: "false"
      # Days the log of who did what keeps its rows, at least 90 (default: 365).
      # BRIEVIE_AUDIT_RETENTION_DAYS: "730"
      # The group that may use the scan folder (default 100, "users"), if you mount one below.
      # BRIEVIE_SCAN_GID: "100"
      # Your own installation code instead of the one in the log: BRIEVIE_SETUP_TOKEN, 16
      # characters or more, before the first start (section 24). Every other setting: section 25.

    volumes:
      # Data. Keep them: "docker compose down" keeps them, "down -v" removes all of it.
      - secrets:/vault
      - pgdata:/var/lib/postgresql
      - documents:/data/documents
      - backup-config:/data/backup-config
      - caddy-data:/caddy-data
      - caddy-authority:/data/authority
      - update-backup:/update-backup
      # Advised (part 1; remove the # and use your own folder on the left): a back-up folder,
      # owned by uid 10001, on another disk than the data. Brievie writes only into a folder it
      # prepared: set BRIEVIE_BACKUP_AUTO_INIT (part 2) for an empty one, or run once
      # docker compose exec brievie brievie-manage backup_init. Optional: a scan folder.
      # - /volume1/brievie-backup:/backup
      # - /volume1/brievie-scan:/scan

    # ---- 3. Do not change: the hardening of the container -------------------------------
    stop_grace_period: 100s
    read_only: true
    tmpfs:
      - /run:exec,mode=0755,size=2g
      - /tmp:mode=1777,size=512m
    cap_drop:
      - ALL
    cap_add:
      - CHOWN
      - DAC_OVERRIDE
      - FOWNER
      - SETUID
      - SETGID
      - KILL
      - SETPCAP
    security_opt:
      - no-new-privileges:true
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

volumes:
  secrets:
  pgdata:
  documents:
  backup-config:
  caddy-data:
  caddy-authority:
  update-backup:
```

*Superseded 2026-12-15 (docs/DECISIONS.md, "The compose file explains itself"): the file above is the current one, in block style with comments and two variables.* Counted then: **21 lines of YAML, no comment lines** (orchestrator ruling, 2026-12-03, after the
owner's earlier wish for a compact file without comments; 0.6.0 had 37 of YAML and comments).
The explanation of every line lives on the website and in SELFHOST: the three values a user
changes (version, name, port, the last two always together with the left number of `ports`),
and the two optional folders, each a quoted item added to the `volumes` list:
`"/volume1/brievie-backup:/backup"` (owner uid 10001) and `"/volume1/scans/brievie:/scan"`.
The owner's decision E6 is covered by the admin-check warnings of S 8.2, not by comments.

What changed and why:

- **Gone**: the `postgres` service, the `db` network, `networks:`, `secrets-postgres`,
  `:ro` on `pgdata`, the scan gid line (its default 100 is `entry`'s), the port 80 mapping.
- **Port 8443 only.** Caddy's HTTP listener (8080 inside) only redirects to HTTPS; the QR
  code, the recovery sheet and pairing use the HTTPS port. With 8443 as the default there is
  one file for every platform: DSM keeps 80 and 443 for itself, and the 0.6.0 page already
  told Synology users to use 8443. `entry.DEFAULTS["init"]` and the api's default become
  `BRIEVIE_HTTPS_PORT=8443` so a file without the line still matches. Caddy keeps listening
  on 8080 inside; publishing it is a documented option. Who typed `http://name` now gets no
  answer instead of a redirect; SELFHOST and the sheet say `https://name:8443`. A moving
  install keeps its own port (S 8.2).
- **`cap_drop`, `cap_add` and `security_opt` stay, and `SETPCAP` is added (orchestrator
  ruling, D1).** An image cannot set a container's capabilities or `no-new-privileges`.
  `entry` can narrow only its own process tree; `docker exec` (S 10.1) and the `HEALTHCHECK`
  (root, every 5 seconds) get the set of the container's configuration. Without the lines that
  is Docker's full default set (14 capabilities) without `no_new_privs`, for the container's
  whole life, and CIS 5.3 and 5.25 (read by `docker-bench` from `docker inspect`) fail. With
  them: exec and the health check get at most seven capabilities and `no_new_privs`. `SETPCAP`
  is the second wall: `entry` first shrinks its **bounding set** to the six it needs, keeps
  `SETPCAP` in its permitted set until the last drop, and at the drop shrinks the bounding set
  to `KILL SETGID SETUID` (`CapBnd` `e0`, where 0.6.0 measured `eb`) and gives up `SETPCAP`
  itself. If a step fails the start is `failed:capabilities` and idles. A user who keeps
  0.6.0's six-capability line loses nothing but that second wall (as in 0.6.0). `one-stack`
  asserts `CapBnd` `e0` for PID 1, 0 for every service, and at most the seven for a
  `docker exec` shell.
- **`stop_grace_period: 100s`** (S 7). Docker cannot take a stop timeout from an image.
- **`read_only` and `tmpfs` stay**: Docker cannot declare a tmpfs in an image, and the
  read-only root is what keeps a service from replacing a run script.
- **`logging` stays**: Docker's default `json-file` has no rotation, and a NAS disk fills.
  Whether Container Manager shows a `json-file` log is Niet getest; the owner's Synology test
  (owner decision O5) checks it.
- Every line fits Compose 2.20.2 (`compose-oldest`). The flow lists are quoted because a `:`
  inside an unquoted flow item is read differently by YAML 1.1 parsers.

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

Named `one-*`. They keep those names at the release (amended in Task 11 fix round 1; the first
text said they would take the old names): the owner sets the `one-*` checks as required in the
ruleset "Protect main" before the release pull request, in place of `stack` and `restore`,
which no longer exist.

| Job | Proves |
|---|---|
| `image` | builds `brievie` (amd64, arm64 under QEMU), Trivy, the size budget (S 4.2), uid 999, the `en_US.UTF-8` locale, Debian codename equals `postgres:18`'s, `postgresql-18` and the client at the pinned version |
| `one-proof` | Task 1's measurements: start-step server and its fast stop, the s6 stop order and timing, `CapBnd`/`CapEff` per process without the compose cap lines, `SIGINT` gives "shut down" not "interrupted" in the next start's log |
| `one-stack` (was `two-stack`) | fresh start to `ready`; the process table (uid per process, no capability); no TCP listener but 8080 and 8443 (`/proc/net/tcp`, `tcp6`); the socket: as `parser`, `caddy` and `publish` connecting to `/run/postgresql` fails with `EACCES`; as `api` peer gives `brievie_app` and asking for `brievie_owner` fails; `routes-check.sh` unchanged; the recovery sheet; no secret in `config`/`inspect`/logs/argv/environment; no "Control server error"; a planted search term in no log line; `brievie-manage` (S 10.1): each listed command works on the running server, others and calls before `ready` are refused; a `docker exec` shell has at most the seven capabilities and `NoNewPrivs` 1 |
| `one-oldest` | the same file on Compose 2.20.2 |
| `one-restart` | write data (a workspace, a letter, a paired device), `docker compose restart`, `stop` and `up -d`: all present; then `docker kill` mid-upload: next start recovers, committed rows present, the stale lock file judged ours and removed; a fresh install started twice (D4); a `SIGKILL` of the postmaster alone while backends live: s6's restart waits on the lock, then recovers |
| `one-shutdown` | `docker compose stop` while the worker runs a job: the job finishes or is retried, the log shows PostgreSQL's fast shutdown completed before the container exited, exit code 0 not 137; and `docker compose stop` during the start step (the emergency back-up running, and during `initdb` of a fresh install): stopped in seconds, no PostgreSQL left, a frozen database thawed, the next start clean (a `18/docker.initdb-*` directory removed) |
| `one-switch` (was `two-switch`) | a 0.6.0 two-container install **with real data** (seed of `restore-seed.py`: pages, devices, authority, tasks, audit rows) moved by replacing the file with the ports carried over: same pages, the paired device still connects at its old address and port, `pre-update-0.7.0` exists and restores, the claim line present, `secrets-postgres` no longer mounted; the way back after a refusal (0.6.0 file starts again); `database --release` then the 0.6.0 file after a claim. A second leg starts from a 0.6.0 **nine-service** install |
| `one-adopt` (was `two-adopt`) | a 0.6.0 wrapper install: `data_without_keys` first, then `import-keys` and `BRIEVIE_ADOPT_VERSION`: `pre-adopt-0.7.0`, same pages and device |
| `one-orphan` | the same move with the old `postgres` container left running (no `--remove-orphans`): `refused:old_database_running`, no uid-999 process in the new container, nothing changed; then the old container stopped, the new one started and claimed, the old one started again by `docker start`: it exits with `FATAL` on the include, the database is intact |
| `one-gate` | each refusal of S 6.2 and S 8.1 on a prepared volume: `pgdata_read_only`, `pgdata_layout_unknown`, `postgres_major_differs` (a `17/docker` cluster), `pgdata_owner_differs`, `database_missing` (an empty `pgdata` next to existing documents), `database_in_use` (a one-off during a running service), `compose_too_old_one`, `external_database_unsupported`: after each the volume's checksum is unchanged and no uid-999 process runs. `locale_missing` (a cluster made with a locale the image lacks): refused, no Brievie table changed, no PostgreSQL left running |
| `one-update` (was `two-update`) | 0.7.0 to a 0.7.1-like image: freeze, back-up, migrate, the refusals of CI S 4.6, asserted on the state and health |
| `one-restore` (was `two-restore`) | restores a back-up made by the 0.6.0 two-container form and one made by the nine-service form onto the one container |
| `one-scan` | only the intake process reads the share (as `two-scan`) |
| `dast` | runs on the one-container stack |
| `visibility-perf` | runs its SQL against the image's server with the image's configuration (S 5.4: parallel query off). **Its limits are never raised by this work**; if they fail, the configuration changes (O3), not the limits |
| `backend`, `backend-tests`, `web`, `audit-*`, `secrets`, `workflows`, `ocr-gate`, `two-filter-arm64` (renamed `one-filter-arm64`) | untouched |

Removed with T14: `stack`, `compose-stack`, `compose-oldest`, `compose-update`,
`compose-restore`, `adopt`, `update`, `restore`, `scan-folder-proof`, the parity test. The
0.6.0 installs that `one-switch` and `one-adopt` start from are made with the published 0.6.0
images and files, not with code of this branch.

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
  `release.yml` builds, scans, pushes and attests as for any release. The tag is pushed by the
  GitHub App under a narrow ruleset exception (owner decision O1, S 18.1).
- **Amendment (Task 10 fix round 1, pending the owner's confirmation; DECISIONS):** the guard also
  accepts the files that only repeat the version number (`backend/uv.lock`, the user's compose
  file), changed in the version
  alone, line for line, because a version bump without them is a red tree. The bot only
  releases when `main` is the last release (the tree of the newest tag, nothing under
  "Onuitgebracht"): its tag must not carry other work.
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
  leave `postgres` out of the s6 bundle (a bundle of its own,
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
8. **New**: the data directory on a network filesystem (NFS, SMB), where the `flock` of S 6.3
   may not hold across clients; not supported, warned about at start.
9. **New**: a database volume written by the official image is changed by one line (the
   claim), and going back after a migration needs one more command (S 8.3).
10. **New**: `docker compose exec` (the supported `brievie-manage` path, S 10.1) runs as root
    with the container's seven capabilities until `brievie-manage` drops them; a shell opened
    by hand in Container Manager's Terminal keeps them (with `no_new_privs`).
11. **New**: a 0.6.0 cluster keeps the official image's glibc collation; a future Debian
    release of the base image needs a collation check (S 4.1).

## 16. Structure, operability and conformance

The owner asked (2026-12-03) for enterprise standards and container best practice. This
section gives the overview a reviewer needs and then checks the design against named
references, point by point. Where a practice conflicts with "paste one file on a NAS", the
trade-off is stated and a choice is made.

### 16.1 The process tree

```
container (one compose service, read-only root, published :8443)
└─ PID 1  entry (root, Python)  ── first-start step, then exec ──┐
                                                                 v
   PID 1  s6-svscan (root; keeps KILL SETGID SETUID; no input, no socket)
   ├─ postgres        uid 999    -> PGDATA rw; /run/postgresql (socket, group db); holds brievie.lock
   ├─ init-migrate    uid 10007  one-shot: migrate, record, thaw     [needs postgres]
   ├─ parser          uid 10006  no key, no network (seccomp)        [after init-migrate]
   ├─ api             uid 10002  /run/brievie/api/api.sock           [needs postgres]       
   ├─ worker          uid 10003  documents rw (group data)           [needs postgres]
   ├─ intake          uid 10004  /scan, documents rw                 [needs postgres]
   ├─ keeper          uid 10001  documents (group data), /backup     [needs postgres]
   ├─ caddy           uid 10005  :8080 :8443 -> api.sock             [after api answers]
   └─ publish         uid 10005  CA public root -> /run/brievie/ca, /data/authority
Stop: the reverse; postgres last, by SIGINT (fast shutdown).
```

| Process | Reads | Writes | Keys (in `/run/brievie/keys/<p>`) | DB roles (peer) |
|---|---|---|---|---|
| entry (root, before s6) | vault, every volume | vault, owners, run dirs, the claim line | all (vault), only during the first step | `postgres` (one-offs) |
| postgres | `PGDATA`, `/etc/brievie/postgres` | `PGDATA`, `/run/postgresql`, `/dev/shm` | none | (server) |
| init | release file | the state file, the database | `secret_key` | owner, backup, `postgres` |
| api | documents, CA copy | documents | `secret_key`, `master_key`, `backup_password` | `brievie_app` |
| worker, intake | documents (intake: `/scan`) | documents | `secret_key`, `master_key` | `brievie_app` |
| keeper | documents, authority copy, back-up settings | `/backup` or `update-backup`, back-up settings | `secret_key`, `backup_password` | `brievie_app`, `brievie_backup` |
| parser | nothing of Brievie's | its own tmp dir | none | none (no socket access) |
| caddy, publish | `caddy-data`, `/etc/caddy` | `caddy-data`, CA copy, authority | none | none |

### 16.2 The volumes

| Volume | Mount | Holds | Owner, mode | In a back-up |
|---|---|---|---|---|
| `secrets` | `/vault` | the master key, `secret_key`, installation id, back-up password, dormant DB passwords of a 0.6.0 install | root `0700`, files `0400` | no (the recovery sheet carries what is needed) |
| `pgdata` | `/var/lib/postgresql` | the cluster at `18/docker`, `brievie.lock` (empty) | 999 `0700` | as a logical dump |
| `documents` | `/data/documents` | sealed page files | `api:data` `2770`/`0660` | yes |
| `backup-config` | `/data/backup-config` | back-up settings, settings copy, installation id | keeper `0700` | yes |
| `caddy-data` | `/caddy-data` | Caddy's CA and certificates (paired iPhones pin the CA) | caddy `0700` | through the authority copy |
| `caddy-authority` | `/data/authority` | the CA copy the keeper backs up | `caddy:authority` `2750` | yes |
| `update-backup` | `/update-backup` | the emergency back-up when no `/backup` is mounted | keeper `0700` | is one |
| (optional) host folder | `/backup` | restic repository | uid 10001 | is one |
| (optional) host folder | `/scan` | the scan share | the share's group | no |
| tmpfs | `/run`, `/tmp` | sockets, key copies, state, environments | per process | never |

### 16.3 Where it lives in the repository

One place per kind of thing; after T14 nothing else describes an install:

| Path | What |
|---|---|
| `deploy/Dockerfile` | the backend build (web, Python, OCR, client tools); after T14 merged into the next line's file as its build stages |
| `deploy/Dockerfile.brievie` | the image: s6-overlay, Caddy, PostgreSQL, users, mount points, `HEALTHCHECK`, `ENTRYPOINT` |
| `deploy/brievie/s6-rc.d/<service>/` | one directory per s6 service (`run`, `type`, `dependencies.d`, new `postgres/`), each `run` a few lines ending in `run-as` |
| `deploy/brievie/postgres/` (new) | `postgresql.conf`, `pg_hba.conf`, `pg_ident.conf`, `claimed`, copied to `/etc/brievie/postgres/` |
| `deploy/brievie/env/<process>` | each process's closed environment list (new `postgres`) |
| `deploy/brievie/ids` + `backend/apps/common/ids.py` | uids and gids, kept equal by a test |
| `deploy/brievie/docker-compose.yml` | the one file users paste (the release asset) |
| `backend/apps/installer/` | `entry` and its steps; new `database_server.py` (start-step server, initdb, the lock and lock-file judgement, the claim); `deploy/brievie/brievie-manage` (S 10.1) |
| `backend/apps/updates/gate.py` | the gate, pure |
| `.github/scripts/one-check.sh` | the in-container assertions of the `one-*` jobs (was `two-check.sh`) |

Naming: s6 service names are the process names of S 5.1; state words, refusal codes and
one-off commands are `snake_case`; new files and jobs carry `one`, never `two`, and the old
`two-*` names go with the release (S 13.1).

### 16.4 Health and readiness

- **Live and ready are one signal** for Docker: `HEALTHCHECK` is healthy only when the state is
  `ready` and the api answers `GET /api/v1/health` through its socket (which needs the
  database). Starting, migrating, refused and failed are all "unhealthy", with the reason in
  the state word and the log.
- A refusal or failure **idles instead of exiting**, so `restart: unless-stopped` does not loop
  the gate or the back-up (2C S 6.3); a crash of a single service is restarted by s6, not by
  Docker.

### 16.5 Back-up, disaster recovery, upgrade and rollback

| Situation | What exists | What the user does |
|---|---|---|
| Nightly | restic back-up by the keeper (logical dump, documents, settings, authority) | nothing; the status page shows the last result |
| Before every update | `pre-update-X.Y.Z`, checked, made before any change (S 6.1) | nothing |
| Disk or NAS lost | a back-up off the machine and the printed recovery sheet | new machine, the same file, `import-keys`, the three restore lines (S 10) |
| Update refused | nothing changed | the old file or version back (S 8.3) |
| Update failed after a migration | `pre-update-X.Y.Z` | `database --release`, the old file, the restore (S 8.3) |
| Container killed | WAL | nothing: recovery at the next start, the stale lock file is judged ours (S 6.3) |

### 16.6 CIS Docker Benchmark (v1.6/v1.7 numbering, sections 4 and 5)

| Control | Status | How, or why not |
|---|---|---|
| 4.1 Create a user for the container | **Partly, chosen** | The image starts as root because one supervisor must start eleven processes under seven uids and set the owners of the user's volumes; no service runs as root (`CapEff` 0, own uid). PID 1 keeps three capabilities and takes no input (2C S 3.7). The alternative, one container per process, is the nine-service form this release removes. |
| 4.2 Trusted base images | Yes | `python:3.13-slim` and `caddy` pinned by digest; restic by digest; s6-overlay tarballs by SHA-256; PGDG by a key pinned by checksum. **Gap**: the web build stage `node:26.13-slim` is pinned by tag only; pinned by digest in this work (it leaves no file in the image, but it runs the build). |
| 4.3 No unnecessary packages | Yes, measured | `--no-install-recommends`; pip removed; no `locales-all`; no LLVM (S 4.1, measured). |
| 4.4 Scan and rebuild for patches | Yes | Trivy HIGH/CRITICAL gate in CI and before every push (`release.yml`, `exit-code 1`), the scheduled scan opens an issue, the PostgreSQL patch trigger (S 13.2). |
| 4.5 Content trust / signing | Yes, by provenance | Every pushed digest gets a GitHub build-provenance attestation (Sigstore-signed, SLSA provenance; `actions/attest-build-provenance`); SELFHOST shows `gh attestation verify`. Docker Content Trust (Notary v1) is not used: deprecated in practice and not offered by GHCR. |
| 4.6 HEALTHCHECK | Yes | In the image (S 16.4); the compose file needs none. |
| 4.7 No `update` alone | Yes | `apt-get update` and `install` in one layer, lists removed. |
| 4.8 Remove setuid/setgid | **Added** | Today only s6's tree is checked. The final stage strips every setuid and setgid bit in the image (`find / -xdev -perm /6000`), and the build fails if one is left. `no_new_privs` makes them inert anyway. |
| 4.9 `COPY` not `ADD` | Yes, with one reason | `ADD` only for remote files with `--checksum` (s6-overlay, the PGDG key), which is the checked form. |
| 4.10 No secrets in Dockerfiles | Yes | Keys are made at the first start into the vault; the build's `SECRET_KEY` is a marked dummy for `collectstatic`. |
| 4.11 Verified packages | Yes | apt verifies PGDG and Debian signatures; the PostgreSQL version is pinned exactly. |
| 5.2 / 5.21 SELinux/AppArmor, default seccomp | Host's | Docker's default profiles apply; the file does not weaken them (no `unconfined`). On a kernel without seccomp the parser refuses (O3). |
| 5.3 Restrict capabilities | Yes, justified | `cap_drop: [ALL]` and seven added back. Needed only by `entry` before s6: `CHOWN` (owners of volumes and run directories), `DAC_OVERRIDE` (read the vault and judge `pgdata` whatever their owner), `FOWNER` (set modes on files of other uids), `SETUID`/`SETGID` (start each process as its uid), `KILL` (signal processes of other uids), `SETPCAP` (to shrink the bounding set, then dropped). After the first step PID 1 keeps `KILL SETGID SETUID` with that bounding set; services keep nothing; `docker exec` and the health check get at most the seven, with `no_new_privs`. |
| 5.4 Not privileged | Yes | No `privileged`, no devices. |
| 5.5 / 5.6 No sensitive host dirs, no sshd | Yes | Named volumes only; optional `/backup` and `/scan` are folders the user chooses. |
| 5.7 / 5.13 Ports | Trade-off, chosen | One port, 8443, bound on all host interfaces: the iPhones on the home network must reach it. Binding to one address is a documented option, not the default. |
| 5.10 / 5.11 Memory and CPU limits | **Not set, chosen** | A limit would kill Tesseract or the emergency back-up on a large letter, and the right number differs per NAS. S 5.8 gives the budget; SELFHOST shows `mem_limit` as an option. |
| 5.12 Read-only root | Yes | `read_only: true`; writes go to volumes and two tmpfs (S 5.8). |
| 5.15–5.20 Host namespaces, mount propagation | Yes | None shared; no `pid: host`, `network_mode: host`, `ipc: host`. |
| 5.25 No new privileges | Yes | `security_opt: no-new-privileges:true` in the file (also for `docker exec` and the health check), and `entry` sets `no_new_privs` itself as a second wall (S 12.1). |
| 5.26 Health at runtime | Yes | S 16.4. |
| 5.28 PIDs limit | Not set | Same reason as 5.10; the parser's children have their own limits (`parsers.set_limits`). |
| 5.31 No Docker socket | Yes | Never mounted (2C S 2 point 7). |
| Secrets not in environment | Yes | No secret in the file, the image, `docker inspect` or any process's environment (the `one-stack` assertion); key files `0400` per process in memory. Optional remote back-up credentials come by `_FILE` from a read-only folder. |

### 16.7 OWASP Docker Security Cheat Sheet and NIST SP 800-190

| Rule or risk | Answer |
|---|---|
| OWASP 0/1: keep host and Docker updated; never expose the Docker socket | The user's NAS; SELFHOST says so. No socket. |
| OWASP 2: set a user | S 16.6, 4.1. |
| OWASP 3: limit capabilities | S 16.6, 5.3. |
| OWASP 4: no new privileges | Yes. |
| OWASP 5: inter-container connectivity | Gone: one container, no network to a database. Inside, the boundaries are uids and socket groups (accepted risk 2). |
| OWASP 6: security modules | Host defaults kept; the parser adds its own seccomp filter. |
| OWASP 7: limit resources | Not set, chosen (5.10). |
| OWASP 8: read-only filesystem | Yes. |
| OWASP 9: scan images in CI | Trivy gate. |
| OWASP 10: logging at info level | Container stdout; nothing sensitive logged (S 11, CLAUDE.md log rules). |
| OWASP 11: rootless Docker | Not required: users install on DSM or stock Docker. It works where the host offers it, but is not tested. |
| NIST 4.1 image vulnerabilities, configuration defects | Trivy gate, pinned versions, patch trigger; configuration from the image, never from the volume (S 5.4). |
| NIST 4.1 embedded malware, untrusted images | Only pinned, checksummed upstreams; provenance attestation on each release digest. |
| NIST 4.1 embedded secrets | None (4.10). |
| NIST 4.2 registry: insecure connections, stale images | GHCR over TLS; versions are fixed tags and never `latest`; the status page reports newer releases. |
| NIST 4.3 orchestrator | Not applicable (Compose on one host). |
| NIST 4.4 runtime vulnerabilities, unbounded network access | Read-only root, no capabilities, the parser without network; the database has no TCP socket at all. |
| NIST 4.4 app vulnerabilities, rogue containers | Per-process uids and keys; the lock, the lock-file judgement and the claim stop a rogue old database container (S 6.3). |
| NIST 4.5 shared kernel, host OS | The user's; on kernels without seccomp the parser refuses (O3). |

### 16.8 Supply chain

- **Provenance and signing**: the existing release flow (scan by digest, then tag, then
  `attest-build-provenance` per image) carries over to the one image. Each attestation is a
  signed SLSA provenance statement in Sigstore's public log, verifiable with
  `gh attestation verify oci://ghcr.io/stijnvandepol/brievie:X.Y.Z --owner stijnvandepol`.
- **SBOM (added)**: `release.yml` makes an SPDX SBOM of the scanned digest with Trivy (already
  pinned; no new tool) and attests it with `actions/attest-sbom`. It is also attached to the
  GitHub release (`brievie-X.Y.Z.spdx.json`). Pinned like the other actions.
- **Scan gate**: no digest gets a version tag before Trivy (HIGH, CRITICAL, fixed) passes on
  both architectures from the registry (`release.yml`). Accepted findings live in
  `.trivyignore.yaml` with a date.
- **Reproducible versions**: base images by digest, PGDG and Debian signatures checked by apt,
  `postgresql-18` and `postgresql-client-18` at one exact version, s6-overlay and restic by
  checksum or digest, Python by `uv.lock`, the web by `pnpm-lock.yaml`. Debian's own packages
  follow the digest of the base plus `apt-get upgrade` at build time; that layer is the one
  part that is not byte-reproducible, a deliberate choice so security fixes land without
  waiting for the base image.

### 16.9 PostgreSQL hardening

| Practice | Setting |
|---|---|
| No network | `listen_addresses=''` on the command line; `pg_hba.conf` has no `host` line (S 5.3) |
| Authentication | `peer` only, through `pg_ident` (S 5.5). `scram-sha-256` is not needed: there is no password and no network. It returns only with an external database (S 14.2) |
| Least-privilege roles | `brievie_app`: no superuser, no `BYPASSRLS`, no DDL, RLS forced; `brievie_owner`: owns the schema, used only by `init`; `brievie_backup`: `BYPASSRLS` and `pg_read_all_data`, used only by the keeper; `postgres` only by `init` and one-offs. Unchanged (`installer.database.role_attributes`) |
| Configuration cannot be widened from inside | Security settings on the command line beat both config files; `allow_alter_system = off` (PostgreSQL 17+), so even the superuser cannot write `postgresql.auto.conf` |
| Durability | `fsync = on`, `full_page_writes = on`, `synchronous_commit = on`, set on the command line so no file can switch them off |
| Data checksums | On for every fresh cluster (PostgreSQL 18's `initdb` default, also asked for explicitly); clusters of 0.6.0 were made by the PostgreSQL 18 image and have them too. The start writes `data_checksums` to the status page; a cluster without them is reported, not refused |
| Logs without content | `log_min_error_statement = panic`, `log_statement = none`, `log_error_verbosity = terse`, no connection logging, no `auto_explain`. An error's own message can still quote a value, so the CLAUDE.md exception for PostgreSQL's log stays and PRIVACY names it (S 11) |
| Safe shutdown | fast shutdown by `SIGINT`, stopped last, inside the grace period (S 7) |
| Process isolation | its own uid, no keys, no group, an empty environment but `PATH`, `LANG`, `PGDATA` (S 5.2, 5.7) |
| Extensions | only `pg_trgm` (contrib, from the same package); no `shared_preload_libraries` |

### 16.10 How tests prove each property

| Property | Test |
|---|---|
| No TCP listener but Caddy's | `one-stack`: `/proc/net/tcp` and `tcp6` list only 8080 and 8443; `SHOW listen_addresses` is empty |
| Socket only for `db` | `one-stack`: connect as parser, caddy, publish gives `EACCES`; `stat` of `/run/postgresql` is `999:10014 2750` |
| Peer map is exact | `one-stack`: each uid connects to its own roles and is refused every other (a matrix of S 5.5) |
| Uids and capabilities | `one-stack`: process table, `CapEff`/`CapPrm`/`CapBnd`/`NoNewPrivs` per process from `/proc/<pid>/status` |
| File modes | `one-stack`: vault, key copies, `pgdata`, `PGDATA`, documents, run directories against S 16.2 |
| Read-only root, no setuid | `image` and `one-stack`: a write to `/` fails; `find / -xdev -perm /6000` is empty |
| No secrets leak | `one-stack`: none in `docker inspect`, `config`, argv, environments, the log (existing check) |
| Logs hold no statement | `one-stack`: a failing search with a planted term, then grep of the whole log |
| Durability settings | `one-stack`: `SHOW fsync, full_page_writes, data_checksums, allow_alter_system` |
| Never two servers | `one-orphan`, `one-gate` (`database_in_use`) |
| Clean stop, crash recovery | `one-shutdown`, `one-restart` |
| Upgrade and rollback | `one-switch`, `one-adopt`, `one-update`, `one-restore` |
| Supply chain | `release.yml`: the scan gate, `gh attestation verify` of provenance and SBOM after publishing |

## 17. Order of the work (for the plan)

1. **Task 1, alone first**: the start-step server, `initdb`, peer authentication through
   the socket group, the stop order and timing under s6-overlay, `CapBnd` without the compose
   lines, the lock-file judgement and the claim against a real `postgres:18` orphan, the image
   size. It may correct S 6.3, S 7 and S 12.1.
2. Image and ids (S 4, S 5.1), then the configuration and peer map (S 5.3 to 5.7), then
   `entry` (S 6), then the gate and refusals (S 6.2, S 8.1), then the one-offs and restore (S 10).
3. The move from 0.6.0 and the way back (S 8.2, 8.3) are proven (`one-switch`, `one-orphan`)
   before anything is published or documented.
4. Logs and the gunicorn fix (S 11), the patch trigger (S 13.2), the docs (S 12.2), T14 last.

## 18. Rulings and decisions

### 18.1 Decided by the owner, 2026-12-03

The owner approved every recommended default ("ja akkoord"). The plan proceeds on them.

- **O1. The automatic PostgreSQL patch release is tagged by a bot.** A GitHub App gets a
  ruleset exception to push `v*` tags, only on a merged commit whose diff is exactly the
  PostgreSQL pin, `backend/pyproject.toml`, `deploy/release.json` and one CHANGELOG entry
  (checked by the guard job of S 13.2). The owner gets the release notification.
  `release.yml`'s header ("the tag is the owner's step") is changed to name this exception.
- **O2. The claim line stays** (re-judged after the `flock` of S 6.3). The lock keeps
  Brievie's own servers apart, but a stock `postgres:18` container does not take it. The line
  is the only guard against such a container started *after* Brievie (by a NAS interface's
  "start all", `docker start` or the 0.6.0 file); it costs one line in a file only the official
  image reads and one command on the way back after a migration.
- **E1. Synology without seccomp filters.** 0.7.0 counts as done when it starts on DSM and the
  app says clearly that reading is unavailable: the parser keeps refusing (decision O3 of
  2C, `WITHOUT_FILTER = "refuse"`), and the web and the status page show "Brieven lezen is op
  deze server niet beschikbaar" with the reason, instead of letters that stay "being read"
  without explanation. The parser fix (for instance a parser container without network, or
  another filter) is a follow-up release with its own design.
- **E2. Management commands on a running server**: a supported `docker exec` path
  (`brievie-manage`, S 10.1).
- **E5. An empty `PGDATA` next to existing Brievie data is refused** (the marker of an
  earlier cluster or documents; `database_missing`, S 6.1); only `restore_install` may make a
  new cluster then.
- **E6. Moving from 0.6.0**: the admin checks (status page) warn when the back-up folder or
  the HTTPS port differs from the last start (S 8.2). The `/backup` and `/scan` lines are
  explained on the website and in SELFHOST, not as comments in the file (orchestrator ruling,
  S 12.1).
- **O5. The owner tests on his Synology before the release**, with the steps of S 8.2,
  including whether Container Manager shows the log and what it does with an orphan. Nothing
  in this design explains why 0.6.0 stayed at `outcome:fresh` there; the release notes do not
  say "works on Synology" before that test.

### 18.2 Orchestrator rulings, 2026-12-03 (after the builder check)

- **E4/D2**: the `flock` of S 6.3 replaces the lease (no wait, no periodic write, inherited by
  every backend).
- **D1/O4**: `cap_drop`, `cap_add` (plus `SETPCAP`) and `security_opt` stay in the file;
  `entry` still shrinks its own bounding set as a second wall (S 12.1).
- **Compose file**: one flow list for the volumes and no comment lines: 21 lines (S 12.1).
- **O3**: parallel query and parallel index builds off, no `shm_size` line (S 5.8).
- **D5**: `initdb` into a temporary directory and a rename; a `SIGTERM` handler in `entry`
  for the whole start step (S 6.1).
- **D10**: a `timeout-kill` for every service, the worker and keeper included (S 7).
- **D8**: `log_error_verbosity = terse`, and the CLAUDE.md exception for PostgreSQL's own log
  stays (S 11).
- **D6**: `apt-archive.postgresql.org` as a second source for the exact PostgreSQL pin (S 4.1).
- **Task 7, `sweep_storage` runs as `keeper`, not `worker`** (S 10.1): the sweep reads every
  page path as the back-up role (BYPASSRLS, `row_security = off`), which only the keeper's
  uid maps to (`pg_ident`); the keeper is in group `data` and can list and remove in the
  documents tree. Giving the worker, which handles every letter, a role that bypasses RLS
  would widen the riskiest process. one-stack showed `backup_role_missing` as the worker.

### 18.3 Builder-check questions answered in the text

1. "Vault complete" in form `one`: a per-layout required list; the four database passwords are
   neither required nor made, kept when present (S 5.6).
2. `/run/postgresql` is made by `entry` before the start-step server, outside `RUN_ROOT` (S 6.1).
3. `postgres` stays in no group; the socket directory is set-group-id `db` (S 5.3).
4. The owner and mode of a 0.6.0 volume root are not assumed: Task 1 measures them; nothing in
   the design needs to write the root but the lock file, which root makes (S 6.2).
5. `timeout-kill` for every service, `timeout-down` only as s6-rc's own wait (S 7).
6. The part of the key step that fills `/out/postgres` goes in form `one`: `ROLE_FILES["postgres"]`,
   the `Layout` field, `oneoff.FIXED`'s `_FILE` variables, and `entry.FIXED_VALUES`,
   `IMAGE_VALUES` and `LAYOUT` become `one` (S 5.5, S 5.6).
7. A refused start still drops capabilities and starts s6 with idle services, as `_start` does
   today; the start-step server is stopped before that (S 6.1, S 6.4).

### 18.4 Builder calls (small, decided by the builder)

- The name of the claim's include target: `/etc/brievie/postgres/claimed` (S 6.3).
- Readiness of `postgres` through `s6-notifyoncheck`, with the postmaster as the supervised
  process (S 6.4).
- The lock-file judgement runs as uid 999 (PID 1 has no `DAC_OVERRIDE` after the drop).
- The django-environ form of the socket URL and `pg_dump` with the same URL: proven in Task 1 (S 5.5: the form changed).
- The health check's start period: 10 minutes (S 9.2).
- The warning for a network filesystem under `pgdata` (S 6.3).
- (Task 6 review, ruling) S 6.4 "idles as the other services do" and "no uid-999 process exists after a refusal" are reconciled as: after a refusal the `postgres` service idles as **nobody** (uid and gid 65534, a `sleep infinity` built in `become`, no row in `apps.common.ids`), so no process of uid 999 exists. `one-check.sh no-database-process` asserts it for the refusal jobs.
- (Task 6 review) The volume root `/var/lib/postgresql` becoming `999:999 0700` on a moved 0.6.0 volume (S 8.2) is the ownership pass's job and belongs to the moving task; a fresh named volume gets it from the image.
