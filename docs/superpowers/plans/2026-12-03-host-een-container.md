# Host "Brievie in one container" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user installs Brievie 0.7.0 by pasting a 21-line compose file with one service whose image also runs PostgreSQL 18. A 0.6.0 install moves by replacing the file, without losing data. The legacy forms (wrapper, nine-service file) are removed in the same release.

**Architecture:** `ghcr.io/stijnvandepol/brievie` gains the PGDG `postgresql-18` server (uid 999) and its configuration in `/etc/brievie/postgres/`. Before s6 starts, `entry` judges the volume on file level, takes a `flock` on `/var/lib/postgresql/brievie.lock`, and runs a start-step server for the gate, the emergency back-up and ownership. It then stops that server cleanly, and s6 runs `postgres` as the first longrun: unix socket only, peer authentication through `pg_ident`, no passwords. Management commands on a running server go through `docker compose exec brievie brievie-manage ...`.

**Tech Stack:** Python 3.13, Django 6.1, Procrastinate, PostgreSQL 18 (PGDG `postgresql-18`, pinned, with `apt-archive` fallback), s6-overlay 3.2.3.2, Caddy 2.11.9, restic, Docker Compose v2 (floor 2.20.2), GitHub Actions, Trivy. No new Python or npm package.

**Spec:** `docs/superpowers/specs/2026-12-03-een-container-design.md`, cited as "S 6.3" and so on. Read S 18 first: it holds the owner's decisions and the orchestrator's rulings, and they win over older text. Neighbour: `2026-12-01-twee-containers-design.md` ("2C S 3.4").

## Global Constraints

From `CLAUDE.md` (quoted where exact):

- "No new dependency without a line in `docs/DECISIONS.md`." The `postgresql-18` server package and `locales` get their line in Task 2, with the exact pinned version.
- "`mypy --strict` and `ruff check` clean. No `Any`, no bare `except`."
- "No document content, tokens, passwords or BSNs in logs." `entry`, the phases and `brievie-manage` print Dutch sentences, codes and counts only.
- "User-facing text ... in the backend always through `gettext`": every new refusal sentence is Dutch (B1) with its English (`make messages`).
- "`init` (`manage.py prepare_server`) runs the version gate (`apps.updates.gate`) before anything changes." In form `one`, the file-level checks of S 6.2 come before that.
- `apps.updates.gate`, `apps.updates.release`, `apps.installer.state` and every new judgement function stay pure: no Django, no database.
- Destructive file code goes through `apps.backup.safepaths`; its tests write and remove only under `tmp_path`.
- "Tests first for logic. Conventional commits." Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

From the environment and the spec:

- **Never run `docker`, `docker compose`, `./brievie`, `make dev`, `make test` or `pytest` on the owner's Mac, and never touch a local PostgreSQL.** The backend tests need PostgreSQL, so they run in CI (`backend-tests`), and every Docker test runs in a CI job. A step that says "Run" means: push, then read the named job with `gh pr checks <n> --watch`, once per push. Locally only `uv run ruff check`, `uv run ruff format --check` and `uv run mypy --strict`.
- Work only in a clone under the scratchpad, never in `/Users/stijnvandepol/Documents/GitHub/Brievie_host` (a live test server install).
- Every CI job that removes volumes keeps the guard "only on a GitHub-hosted runner".
- **`visibility-perf` stays green and its limits are never raised** (S 5.8: if parallel-off breaks it, change the query or the index, never the limits or the file).
- Exact values. Copy them; do not recompute:
  - uid `postgres` 999, new gid `db` 10014.
  - Members of `db`: `keeper`, `api`, `worker`, `intake`, `init`. Not `postgres`, `caddy`, `publish` or `parser`.
  - `PGDATA=/var/lib/postgresql/18/docker`. Socket directory `/run/postgresql`, `postgres:db 2750`, `unix_socket_permissions=0770`, no `unix_socket_group`.
  - Lock `/var/lib/postgresql/brievie.lock`, owner 999, `0600`. Claim line `include '/etc/brievie/postgres/claimed'  # brievie: one container`.
  - `BRIEVIE_COMPOSE_REVISION` `"3"`, `BRIEVIE_LAYOUT=one`, `ACCEPTED_REVISIONS = {"one": frozenset({3})}`.
  - Container capabilities: `CHOWN DAC_OVERRIDE FOWNER SETUID SETGID KILL SETPCAP`. PID 1 after `entry`: `KILL SETGID SETUID`, `CapBnd` `00000000000000e0`. Every service: none.
  - `S6_KILL_GRACETIME=3000`, `stop_grace_period: 100s`. `S6_SERVICES_GRACETIME` is not set (measured in Task 1: s6-overlay 3.2.3.2 reads it only for the legacy `/etc/services.d` bundle, so it has no effect on s6-rc services).
  - Database URLs are socket URLs without a password in the form `postgres://<role>@//run/postgresql/<db>` (an empty host, the directory as the start of the path): django-environ gives `HOST=/run/postgresql`, `NAME=<db>`, `USER=<role>`, empty `PORT` and `PASSWORD`. The `%2F` form and `?host=` do not parse for Brievie (measured in Task 1).
  - `timeout-kill` (ms): `worker` and `keeper` 60000, `postgres` 25000, `api`, `intake`, `parser`, `caddy` and `publish` 10000. `postgres` has `down-signal` `SIGINT`.
  - `HEALTHCHECK` start period 10 minutes, interval 5 s, 20 retries.
- PostgreSQL settings are exactly the table of S 5.4 and the command-line list of S 5.3. That includes `max_parallel_workers_per_gather=0`, `max_parallel_maintenance_workers=0`, `log_min_error_statement=panic`, `log_error_verbosity=terse`, `allow_alter_system=off` and `jit=off`.
- Refusal codes, exact: `pgdata_read_only`, `pgdata_layout_unknown`, `pgdata_owner_differs`, `database_missing`, `database_in_use`, `old_database_running`, `external_database_unsupported`, `locale_missing`, `compose_too_old_one`, `brievie_not_ready`. Existing: `pgdata_not_mounted`, `postgres_major_differs`. New failed steps: `failed:database`, `failed:claim`.
- Compose floor 2.20.2: no `include`, `subpath` or inline `configs`. The user's file is exactly S 12.1: 21 lines, no comments.
- Every doc line about Synology, Portainer, Unraid or Container Manager says "Niet getest" until the owner's own test (decision O5).
- Do not add a key to `deploy/release.json` beyond what S 14.1 names for a later release (none in 0.7.0).

## Review Focus

1. **`docker stop` while the first update makes its emergency back-up.** Expected: the database is thawed, no PostgreSQL is left, the stop takes seconds, and the next start makes the back-up again. Tests: Task 5 `test_sigterm_during_backup_thaws_and_stops_server`, Task 9 `one-shutdown`.
2. **A 0.6.0 user pastes the new file unchanged over an install on port 443.** Expected: Brievie starts, and the admin checks warn that paired devices use another port; it does not refuse. Test: Task 8 `test_port_change_with_paired_devices_warns`.
3. **The old `postgres` container runs again after a NAS reboot, next to the new container.** Expected: Brievie refuses `old_database_running` when the old one runs first; when the old one starts later, it stops on the claim. Data intact either way. Test: Task 9 `one-orphan`.
4. **A full disk while the claim line is written, or during `initdb`.** Expected: no half line in `postgresql.conf` and no half cluster with a `PG_VERSION`. Tests: Task 4 `test_claim_is_written_whole_or_not_at_all` and `test_interrupted_initdb_leaves_no_pg_version`.
5. **A `pgdata` volume restored by a NAS back-up tool as root.** Expected: refused `pgdata_owner_differs` with a sentence that names the owner 999, never re-owned silently. Test: Task 4 `test_pgdata_owned_by_root_is_refused`.

## File Map

- `deploy/Dockerfile.brievie`, `deploy/Dockerfile`: PostgreSQL server and client pins, uid 999, locale, setuid strip, node digest.
- `deploy/brievie/postgres/` (new): `postgresql.conf`, `pg_hba.conf`, `pg_ident.conf`, `claimed`.
- `deploy/brievie/s6-rc.d/postgres/` (new), plus `timeout-kill` in every service directory.
- `deploy/brievie/env/postgres` (new), `deploy/brievie/ids`, `deploy/brievie/brievie-manage` (new), `deploy/brievie/docker-compose.yml`.
- `backend/apps/common/ids.py`, `backend/apps/installer/database_server.py` (new), `entry.py`, `init_secrets.py`, `placement.py`, `oneoff.py`, `database.py`, `settings_copy.py`, `prepare.py`, `restore_install.py`.
- `backend/apps/installer/manage_exec.py` (new), `backend/apps/updates/gate.py`, `backend/apps/access/status.py`, `backend/brievie/gunicorn_config.py`.
- `.github/workflows/ci.yml`, `release.yml`, `.github/scripts/one-check.sh` (renamed from `two-check.sh`), `.github/scripts/postgres-minor.py` (new).
- Tests: `backend/tests/test_one_*.py` (new; the `test_two_*` files are renamed in the task that changes them), `test_updates_gate.py`, `test_installer_*.py`, `test_ci_compose_jobs.py`.
- Docs: `docs/DECISIONS.md`, `docs/SELFHOST.md`, `docs/SPEC.md` S 11 and S 18, `docs/PRIVACY.md`, `CLAUDE.md`, `CHANGELOG.md`, `README.md`.

---

## Tasks

### Task 1: Proof spike of the unproven assumptions (CI only)

Nothing in the spec was run. This task measures each assumption that a later task builds on, then corrects the spec before any product code. No Brievie process changes.

**Files:**
- Create: `deploy/brievie/proof/Dockerfile.pgproof` (temporary; removed in Task 6), `.github/scripts/one-check.sh` (copy of `two-check.sh` plus a `proof-one` mode)
- Modify: `.github/workflows/ci.yml` (job `one-proof`), `docs/DECISIONS.md`, `docs/superpowers/specs/2026-12-03-een-container-design.md`

**Interfaces:**
- Produces: a DECISIONS section "2026-12: Brievie in one container, Task 1 measured", holding the numbers later tasks copy:
  - the compressed size delta per architecture;
  - the stop timings;
  - `postmaster.pid` line 5 and 6 values for both servers;
  - the owner and mode of a 0.6.0 volume root;
  - the capability masks.
- Produces: `one-check.sh proof-one`, extended by later tasks.

- [ ] **Step 1: Write job `one-proof`.** It builds the current `brievie` image plus `Dockerfile.pgproof` (`FROM` it, installing `postgresql-18` from PGDG with uid 999 created first) for amd64, and arm64 under QEMU for the build only. It runs the container with exactly the S 12.1 options. `one-check.sh proof-one` asserts, each as its own named check:
  - (a) **flock across containers:** a second container on the same volume gets `EWOULDBLOCK` on `brievie.lock` while a postmaster started with the lock fd open runs. After `kill -9` of the postmaster alone, the lock stays held while a backend lives, and is free within 1 s after the last backend exits.
  - (b) **socket group:** with `/run/postgresql` `postgres:db 2750` and no `unix_socket_group`, the postmaster starts. The socket is group 10014 mode `0770`. As uid 10006 (parser) `connect` gives `EACCES`; as uid 10002 peer authentication gives `brievie_app`.
  - (c) **stop timing:** two longruns sleep through `SIGTERM` with `timeout-kill` 60000, and `postgres` (`down-signal` `SIGINT`, `timeout-kill` 25000) depends on nothing and is depended on by both. `docker stop --time 100` exits 0, and postgres's log shows "database system is shut down" after the other two ended. Record the wall time and whether `S6_SERVICES_GRACETIME` applies per service or in total.
  - (d) **0.6.0 volume:** start the published 0.6.0 two-container stack, stop it, and record the owner and mode of the volume root and of `18/docker`, plus `postmaster.pid` line 5 and 6 of the official image while it runs.
  - (e) **the claim:** the official `postgres:18` started on a volume whose `postgresql.conf` carries the claim line exits non-zero with `FATAL` and leaves `PGDATA` unchanged (checksum).
  - (f) **capabilities:** PID 1 `CapBnd` `00000000000000e0`, and a `docker exec` shell has `CapEff` ⊆ the seven and `NoNewPrivs` 1.
  - (g) **size:** `docker image inspect` compressed size delta.
- [ ] **Step 2: Run** `one-proof`. Expected: FAIL at (a), because nothing takes the lock yet.
- [ ] **Step 3: Make the proof container do what S 6.1 and S 6.3 describe**, with shell only inside `Dockerfile.pgproof`. Then iterate until each check passes or shows the spec wrong.
- [ ] **Step 4: Correct the spec** wherever a check disagreed (S 5.3, S 6.3, S 7, S 4.2). Write the measured values into DECISIONS. Do not weaken (a), (b), (e) or (f) to make them pass; a failure there is a stop-and-ask to the orchestrator.
- [ ] **Step 5: Run** `one-proof`, `image` and `backend`. Expected: green.
- [ ] **Step 6: Commit:** `test(ci): prove the one-container assumptions (lock, socket, stop, claim)`.

### Task 2: The image carries PostgreSQL

**Files:**
- Modify: `deploy/Dockerfile.brievie`, `deploy/Dockerfile`, `deploy/brievie/ids`, `backend/apps/common/ids.py`, `.github/workflows/ci.yml` (job `image`)
- Create: `deploy/brievie/postgres/{postgresql.conf,pg_hba.conf,pg_ident.conf,claimed}`, `deploy/brievie/env/postgres`
- Test: `backend/tests/test_one_image.py` (renamed from `test_two_image.py`), `backend/tests/test_one_postgres_config.py`

**Interfaces:**
- Produces: `apps.common.ids.DB_GID = 10014`. `PROCESSES["postgres"] = Process(uid=999, gid=999, groups=())`. `db` is added to the groups of `keeper`, `api`, `worker`, `intake` and `init`. `deploy/brievie/ids` gets the same lines (`DB_GID=10014`, `POSTGRES_GROUPS=`).
- Produces: `ARG POSTGRES_PACKAGE_VERSION` in both Dockerfiles (one value), `/etc/brievie/postgres/*` in the image, `ENV BRIEVIE_LAYOUT=one`.

- [ ] **Step 1: Write the failing text tests** in `test_one_image.py`:
  - `test_postgres_pinned_in_both_dockerfiles`: the same `POSTGRES_PACKAGE_VERSION` default in both files, used for `postgresql-18` and `postgresql-client-18`.
  - `test_apt_archive_is_a_second_source`: the sources list names `apt-archive.postgresql.org` and `trixie-pgdg-archive` with the pinned key.
  - `test_postgres_uid_is_999_before_install`: `groupadd --gid 999` and `useradd --uid 999` come before `apt-get install`.
  - `test_only_en_us_locale`: `localedef`/`locale-gen` of `en_US.UTF-8`, no `locales-all`.
  - `test_no_setuid_left`: a build `RUN` that strips `-perm /6000` and fails if one is left.
  - `test_node_stage_pinned_by_digest`.
  - `test_layout_one`.
  - `test_ids_equal`: `deploy/brievie/ids` equals `apps.common.ids`, `DB_GID` included.

  In `test_one_postgres_config.py`:
  - `test_hba_is_one_peer_line`: the file equals `local all all peer map=brievie`.
  - `test_ident_map_is_s_5_5`: the map equals the table of S 5.5 row for row.
  - `test_conf_has_the_s_5_4_values`: every setting of S 5.4 present with its value.
  - `test_claimed_is_one_comment_line`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL (missing files and pins).
- [ ] **Step 3: Implement** the Dockerfile changes, config files and ids. Set `create_main_cluster = false` before install. The image job asserts `id -u postgres` = 999 and the size budget from Task 1 plus at most 100 MB compressed over 0.6.0. Add the DECISIONS dependency line.
- [ ] **Step 4: Run** `backend-tests`, `image` and `one-proof`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(deploy): PostgreSQL 18 in the brievie image`.

### Task 3: Keys and roles in form `one` (no database passwords)

**Files:**
- Modify: `backend/apps/installer/init_secrets.py`, `placement.py`, `oneoff.py`, `entry.py` (`FIXED_VALUES`, `IMAGE_VALUES`, `LAYOUT`), `database.py`
- Test: `backend/tests/test_one_keys.py`, `test_installer_database.py`, `test_one_placement.py` (renamed)

**Interfaces:**
- Produces: `init_secrets.CONTAINER_LAYOUT_ONE: Layout`, with `out={}`, `pgdata=Path("/var/lib/postgresql")` and `pgdata_must_be_mounted=True`. `Layout` gains `required_names: tuple[str, ...]`, which for form `one` is `("secret_key", "installation_id", "backup_password", "master_key")`.
- Produces: `placement.PROCESS_FILES` for form `one`, as S 16.1's key column: `api` `secret_key, master_key, backup_password`; `worker` and `intake` `secret_key, master_key`; `keeper` `secret_key, backup_password`; `init` `secret_key`; the others none.
- Produces: `database.ensure_roles_and_database(connect: Connect, passwords: Passwords | None, names: Names = Names()) -> None`. `None` means no `PASSWORD` clause on an existing role and `PASSWORD NULL` on a new one.
- Produces: `entry.FIXED_VALUES` socket URLs `postgres://<role>@%2Frun%2Fpostgresql/<db>` for `DATABASE_URL`, `DATABASE_OWNER_URL`, `DATABASE_BACKUP_URL` and `DATABASE_SUPERUSER_URL`, and no `_FILE` password variable.

- [ ] **Step 1: Write the failing tests:**
  - `test_fresh_one_vault_starts_twice`: run `_run` with `CONTAINER_LAYOUT_ONE` on `tmp_path`, add a `PG_VERSION`, run again. Expected: no refusal, and none of the four database password files made.
  - `test_one_keeps_dormant_passwords`: a vault with all eight names is left byte for byte.
  - `test_import_incomplete_does_not_need_postgres_password_in_one`.
  - `test_no_role_has_a_database_password_in_one`.
  - `test_socket_urls_parse`: `env.db_url_config` of each URL gives host `/run/postgresql` and no password.
  - `test_roles_without_password_statement`: `ensure_roles_and_database(..., None)` emits no `PASSWORD` literal for an existing role and `PASSWORD NULL` for a new one, checked against a recording connection.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement** in the files listed. The two-container layout and its tests leave with Task 11, not here.
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(installer): keys and roles without database passwords in one container`.

### Task 4: `database_server`: judge, lock, initdb, start, stop, claim

The judgements are pure functions over paths and file text, so the review-focus tests run in `backend-tests` on `tmp_path`. Starting a real server is proven in Task 6's job.

**Files:**
- Create: `backend/apps/installer/database_server.py`
- Test: `backend/tests/test_one_database_server.py`

**Interfaces:**
- Produces, in `apps.installer.database_server`:
  - `PGROOT = Path("/var/lib/postgresql")`, `PGDATA = PGROOT / "18" / "docker"`, `LOCK = PGROOT / "brievie.lock"`, `CLAIM_LINE: str` (exact, from Global Constraints), `SOCKET_DIR = Path("/run/postgresql")`.
  - `judge_volume(root: Path, *, has_brievie_data: bool, is_mount: Callable[[Path], bool], writable: Callable[[Path], bool]) -> str`. Returns `""` or one code of S 6.2's file rows, in that table's order. Never follows links.
  - `PidFile(socket_dir: str, listen: str)` and `read_pid_file(path: Path) -> PidFile | None`.
  - `judge_pid_file(pid: PidFile | None) -> Literal["start", "remove_then_start", "old_database_running"]`. The values are Brievie's `"/run/postgresql"` with an empty listen line; anything else is old.
  - `take_lock(path: Path) -> int`: returns the fd, raises `DatabaseInUseError` on `EWOULDBLOCK`, no `O_CLOEXEC`.
  - `initdb(root: Path, run: Callable[[Sequence[str]], int]) -> None`: into `18/docker.initdb-<token>`, then `fsync`, then `os.rename` to `18/docker`. `remove_stale_initdb(root: Path) -> int` removes only names matching `docker.initdb-*`, through `safepaths`. The `initdb` arguments are `--username=postgres --auth-local=peer --auth-host=reject --locale-provider=builtin --builtin-locale=C.UTF-8 --encoding=UTF8 --data-checksums` (S 4.1, S 6.1).
  - `network_filesystem(root: Path) -> bool` (`statfs` type `nfs`, `cifs` or `smb2`); a warning only, never a refusal (S 6.3).
  - `write_claim(pgdata: Path) -> None`: the whole `postgresql.conf` written to a temp file in the same directory, `fsync`ed and renamed; a second call is a no-op. `release_claim(pgdata: Path) -> bool` removes exactly that line.
  - `StartStepServer`, a context manager with `__enter__` (starts as uid 999 with the lock fd passed, waits for the socket) and `stop()` (`SIGINT`, wait, `failed:database` on timeout). `stop()` is idempotent and is called by `__exit__` on every path.
  - `postgres_argv() -> list[str]`: the command line of S 5.3, shared with the s6 run script.

- [ ] **Step 1: Write the failing tests:**
  - `test_pgdata_owned_by_root_is_refused`: `pgdata_owner_differs`.
  - `test_kept_ro_mount_is_refused`: `pgdata_read_only`.
  - `test_pg_version_at_volume_root_is_layout_unknown`.
  - `test_17_docker_only_is_major_differs`.
  - `test_empty_pgdata_with_documents_is_database_missing`.
  - `test_data_link_is_not_followed`: a `data -> .` link is ignored, not removed.
  - `test_official_pid_file_is_old_database_running`: line 5 `/var/run/postgresql`, line 6 `*`.
  - `test_brievie_pid_file_is_removed_then_started`.
  - `test_empty_listen_but_official_socket_dir_is_old`.
  - `test_lock_refuses_second_taker` (two fds on one `tmp_path` file).
  - `test_interrupted_initdb_leaves_no_pg_version`: the `run` stub writes `PG_VERSION` and raises, so `18/docker` must not exist and the temp dir is removed by the next `remove_stale_initdb`.
  - `test_claim_is_written_whole_or_not_at_all`: patch `os.rename` to raise, and the original file must be unchanged.
  - `test_claim_twice_is_one_line`.
  - `test_release_claim_removes_only_that_line`.
  - `test_postgres_argv_has_s_5_3_flags`: contains `-c listen_addresses=`, `-c config_file=/etc/brievie/postgres/postgresql.conf`, `-c hba_file=...`, `-c ident_file=...`, `-c unix_socket_directories=/run/postgresql`, `-c unix_socket_permissions=0770`, `-c fsync=on`, `-c full_page_writes=on`, `-c synchronous_commit=on`, `-c allow_alter_system=off`, and no `unix_socket_group`.
  - `test_initdb_argv_uses_builtin_provider_and_checksums`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `database_server.py` with the signatures above. Each refusal code gets its Dutch sentence through `gettext_lazy` in the same table as `init_secrets`' sentences, then `make messages` with the English.
- [ ] **Step 4: Run** `backend-tests`, `ruff`, `mypy`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(installer): judge, lock and claim the database volume`.

### Task 5: `entry` for form `one`: the start step, signals and the gate

**Files:**
- Modify: `backend/apps/installer/entry.py`, `backend/apps/updates/gate.py`, `backend/apps/installer/state.py` (words only), `backend/apps/installer/prepare.py` (`locale_missing`, `pg_db_role_setting` report, the collation report)
- Test: `backend/tests/test_one_entry.py` (renamed from `test_two_entry.py`), `test_updates_gate.py`

**Interfaces:**
- Consumes: Task 4's `database_server` functions.
- Produces:
  - `gate.ACCEPTED_REVISIONS = {"one": frozenset({3})}`.
  - `gate.reason_code("compose_too_old", "one") == "compose_too_old_one"`.
  - `Steps` gains `judge_volume`, `lock`, `start_server` and `stop_server` fields, so tests replace them.
  - `entry.handle_stop_signals(stop: Callable[[], None]) -> None`, installed at the top of `_start`.

- [ ] **Step 1: Write the failing tests** (the `Steps` stubs as in today's `test_two_entry.py`):
  - `test_order_is_judge_lock_server_check_backup_ownership_claim_stop_drop`: the recorded call order.
  - `test_refusal_before_server_starts_no_server`.
  - `test_check_refusal_stops_server_before_drop`.
  - `test_sigterm_during_backup_thaws_and_stops_server`: signal raised inside the `backup` stub. Expected: `check --thaw` run, `stop_server` called, exit 0, no `execve`.
  - `test_exception_stops_server_then_idles`.
  - `test_run_dir_postgresql_made_before_server`: `postgres:db` `0o2750`.
  - `test_revision_2_is_compose_too_old_one`.
  - `test_external_database_url_refused`.
  - `test_database_in_use_refused_without_waiting`.
  - In `test_updates_gate.py`: `test_one_accepts_only_3`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement.** The state words fit `state._WORD`; `failed:database` and `failed:claim` are added to the documented list.
- [ ] **Step 4: Run** `backend-tests`, `ruff`, `mypy`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(installer): start PostgreSQL inside entry and gate form one`.

### Task 6: The s6 service `postgres`, timeouts and the stack job

**Files:**
- Create: `deploy/brievie/s6-rc.d/postgres/{type,run,down-signal,notification-fd,timeout-kill,data/check}`, `timeout-kill` files in every other service directory, `dependencies.d/postgres` for `init-migrate`, `api`, `worker`, `intake` and `keeper`
- Modify: `deploy/Dockerfile.brievie` (`S6_SERVICES_GRACETIME=90000`, `HEALTHCHECK --start-period=10m`), `backend/apps/installer/entry.py` (`become`: `postgres` runs on an outcome or `ready`, and takes the lock as uid 999 before `exec`), `.github/workflows/ci.yml` (job `one-stack`, renamed from `two-stack`), `.github/scripts/one-check.sh`
- Remove: `deploy/brievie/proof/`
- Test: `backend/tests/test_one_services.py` (renamed)

**Interfaces:**
- Consumes: `database_server.postgres_argv()`, `take_lock`, `judge_pid_file`.
- Produces: the user bundle with `postgres`, so `run-as postgres` exists for Task 7.

- [ ] **Step 1: Write the failing tests:**
  - `test_every_service_has_timeout_kill`, with the values of Global Constraints.
  - `test_postgres_down_signal_is_sigint`.
  - `test_db_clients_depend_on_postgres`.
  - `test_postgres_runs_only_on_outcome_or_ready` (`become` with the state stubs).
  - `test_postgres_run_execs_postmaster` (the run script ends in `exec` through `run-as`).

  Extend `one-check.sh stack` with the S 13.1 `one-stack` row:
  - only 8080 and 8443 in `/proc/net/tcp*`, and `SHOW listen_addresses` is empty;
  - `EACCES` for parser, caddy and publish on `/run/postgresql`;
  - the peer matrix of S 5.5;
  - the capability masks;
  - file modes per S 16.2;
  - `SHOW fsync, full_page_writes, data_checksums, allow_alter_system`.
- [ ] **Step 2: Run** `backend-tests` and `one-stack`. Expected: FAIL.
- [ ] **Step 3: Implement.** Readiness is `s6-notifyoncheck` with `data/check` connecting as uid 999.
- [ ] **Step 4: Run** `backend-tests`, `one-stack`, `one-oldest` (renamed) and `routes-check.sh` inside `one-stack`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(deploy): PostgreSQL as an s6 service with stop timeouts`.

### Task 7: One-offs, restore, `database --release` and `brievie-manage`

**Files:**
- Modify: `backend/apps/installer/oneoff.py`, `restore_install.py`, `prepare.py` (`way_back` lines)
- Create: `backend/apps/installer/manage_exec.py`, `deploy/brievie/brievie-manage`
- Test: `backend/tests/test_one_oneoff.py` (renamed), `backend/tests/test_one_manage_exec.py`

**Interfaces:**
- Consumes: Task 4's `StartStepServer` and `release_claim`; Task 6's environments and key directories.
- Produces:
  - `oneoff.resolve(["database", "--release"])` with `SETTLE_NONE`.
  - `manage_exec.COMMANDS: dict[str, str]`, exactly the S 10.1 table:
    - `reset_password`, `set_server_admin`, `configure_ai` → `api`;
    - `backup_init`, `backup_status` → `keeper`;
    - `sweep_storage` → `keeper` (it reads as the back-up role; Task 7 found the worker has none).
  - `manage_exec.main(argv: Sequence[str], state: Path = STATE) -> int`.

- [ ] **Step 1: Write the failing tests:**
  - `test_restore_on_empty_pgdata_runs_initdb_not_database_missing`.
  - `test_oneoff_takes_lock_and_stops_server_on_every_path`.
  - `test_database_release_removes_claim`.
  - `test_way_back_after_migration_starts_with_release`.
  - `test_manage_exec_refuses_before_ready`: `brievie_not_ready`.
  - `test_manage_exec_refuses_unlisted_command`.
  - `test_manage_exec_becomes_the_listed_process`: the recorded uid, gid, groups and environment file name, all capabilities dropped (stubbed `drop_capabilities` called with `frozenset()`).
  - `test_manage_exec_prints_no_value`.

  Extend `one-check.sh stack`: `docker compose exec brievie brievie-manage reset_password --email ...` works on a running server, and an exec shell has at most the seven capabilities with `NoNewPrivs` 1.
- [ ] **Step 2: Run** `backend-tests` and `one-stack`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `backend-tests`, `one-stack` and `one-restore` (renamed). The last restores a 0.6.0 two-container back-up and a nine-service back-up. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(installer): one-offs, restore and brievie-manage in one container`.

### Task 8: Logs, privacy and the admin checks

**Files:**
- Modify: `backend/brievie/gunicorn_config.py`, `backend/apps/installer/settings_copy.py`, `backend/apps/access/status.py`, `backend/apps/installer/entry.py` (flags), `web/` status page strings (Lingui), `docs/PRIVACY.md`
- Test: `backend/tests/test_one_status.py`, `backend/tests/test_one_logging.py`

**Interfaces:**
- Produces:
  - `settings_copy.SETTINGS_COPY_KEYS` gains `BRIEVIE_BACKUP_DIR_SET`.
  - New status codes in `access.status`: `https_port_changed`, `backup_folder_gone`, `collation_differs`, `postgres_version`, `secrets_postgres_may_exist`, `reading_unavailable` (owner decision E1: the sentence "Brieven lezen is op deze server niet beschikbaar" with the reason).
  - Flags read from `/run/brievie/flags/` as `legacy-wiped` is today.

- [ ] **Step 1: Write the failing tests:**
  - `test_port_change_with_paired_devices_warns`: an old copy with `443`, current `8443`, one paired device. Expected: the code is present and the start is not refused.
  - `test_port_change_without_devices_is_silent`.
  - `test_backup_folder_gone_warns`.
  - `test_parser_refusing_shows_reading_unavailable`.
  - `test_gunicorn_control_socket_disabled`: `control_socket_disable is True`.

  Extend `one-check.sh stack`:
  - a planted search term after a failing search, and a planted e-mail address after a unique violation, appear in no `docker logs` line;
  - no "Control server error" line.
- [ ] **Step 2: Run** `backend-tests`, `web` and `one-stack`. Expected: FAIL.
- [ ] **Step 3: Implement.** Add the Dutch and English strings (`make messages`, `pnpm extract`). Reword the PRIVACY paragraph per S 11; the CLAUDE.md exception stays.
- [ ] **Step 4: Run** `backend-tests`, `web` and `one-stack`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(status): admin checks and quiet logs for one container`.

### Task 9: The user's file and the moving jobs

**Files:**
- Modify: `deploy/brievie/docker-compose.yml` (exactly S 12.1), `deploy/brievie/ci.override.yml`, `.github/workflows/ci.yml`, `.github/scripts/one-check.sh`, `backend/tests/test_ci_compose_jobs.py`
- Remove: `deploy/brievie/docker-compose.move.yml`
- Test: `backend/tests/test_one_compose_file.py` (renamed)

**Interfaces:**
- Consumes: everything above. Produces the job names that branch protection will list: `one-stack`, `one-oldest`, `one-switch`, `one-orphan`, `one-adopt`, `one-gate`, `one-restart`, `one-shutdown`, `one-update`, `one-restore`, `one-scan`.

- [ ] **Step 1: Write the failing test** `test_compose_file_is_s_12_1`: the file equals the spec's block byte for byte, the version aside; 21 lines; no `#`; Compose 2.20.2 keywords only.
- [ ] **Step 2: Write the jobs**, each asserting its S 13.1 row:
  - `one-switch`: from the **published** 0.6.0 two-container images and file with seed data, and a second leg from a 0.6.0 nine-service install. Ports are carried over, the paired device connects at its old port, `pre-update-0.7.0` restores with the published 0.6.0 image, and `database --release` comes before the old file.
  - `one-orphan`: the old container left running, then started again after the claim.
  - `one-adopt`: a 0.6.0 wrapper install. Expected: `data_without_keys`, then `import-keys` with `BRIEVIE_ADOPT_VERSION`.
  - `one-gate`: every code of Global Constraints on a prepared volume. After each, no Brievie table, role, owner or key changed, and no uid-999 process runs.
  - `one-restart`: a fresh install started twice, and `kill -9` of the postmaster alone.
  - `one-shutdown`: a stop during a worker job, during the emergency back-up and during `initdb`.
  - `one-update`, `one-scan`, plus `dast` and `visibility-perf` on the image's server and configuration.
- [ ] **Step 3: Run** all `one-*` jobs. Expected: FAIL at least in the file test.
- [ ] **Step 4: Replace the file** with S 12.1; fix what the jobs find in the owning task's code and add each fix's test there.
- [ ] **Step 5: Run** every `one-*` job, plus `visibility-perf`, `dast` and `backend-tests`. Expected: PASS, with `visibility-perf` limits unchanged.
- [ ] **Step 6: Commit:** `feat(deploy): the 21-line one-container file and its moving jobs`.

### Task 10: Release, supply chain and the PostgreSQL patch trigger

**Files:**
- Modify: `.github/workflows/release.yml`, `.github/workflows/ci.yml` (job `postgres-minor`), `.github/scripts/release-check.py`
- Create: `.github/scripts/postgres-minor.py`, `.github/workflows/postgres-patch.yml` (the bot's PR, guard and tag)
- Test: `backend/tests/test_one_release.py`

**Interfaces:**
- Produces:
  - Release assets `brievie-compose.yml`, `brievie-compose.digest.yml` and `brievie-X.Y.Z.spdx.json`.
  - `postgres-minor.py newest(index_text: str) -> str` and `postgres-minor.py diff_is_patch_only(paths: Sequence[str]) -> bool`. The allowed paths are exactly `deploy/Dockerfile`, `deploy/Dockerfile.brievie`, `backend/pyproject.toml`, `deploy/release.json` and `CHANGELOG.md`.

- [ ] **Step 1: Write the failing tests:**
  - `test_release_publishes_only_brievie`.
  - `test_sbom_attested_and_attached` (Trivy `--format spdx-json`, `actions/attest-sbom` pinned by SHA).
  - `test_release_check_pin_is_newest_minor` (a fixture PGDG `Packages` index).
  - `test_newest_minor_from_index`.
  - `test_patch_diff_guard_refuses_other_paths`.
  - `test_tag_job_runs_only_after_merge_of_guarded_pr`.
  - `test_release_header_names_the_bot_exception` (owner decision O1).
- [ ] **Step 2: Run** `backend-tests` and `workflows`. Expected: FAIL.
- [ ] **Step 3: Implement.** The GitHub App and its ruleset exception are the owner's setup step; write the exact settings into SELFHOST's maintainer section and into the PR description, without making them.
- [ ] **Step 4: Run** a `workflow_dispatch` of `release.yml` (builds and scans, publishes nothing), plus `backend-tests` and `workflows`. Expected: PASS.
- [ ] **Step 5: Commit:** `ci(release): one image, SBOM and the PostgreSQL patch release`.

### Task 11: Remove the legacy forms (plan T14 of 2C)

**Files:**
- Remove:
  - `deploy/docker-compose.yml`, `deploy/compose/`, `deploy/Dockerfile.proxy`, `deploy/init-env.sh`;
  - `deploy/postgres-init/` (dev keeps a self-contained copy in `docker-compose.dev.yml`);
  - the wrapper's `start`, `update` and `restore` commands;
  - `test_compose_parity.py`, the legacy and `two-*` CI jobs, `CONTAINER_LAYOUT_TWO`, the `"two"` and `"services"` revision entries, `sandbox.execute`'s child branch.
- Modify: `deploy/release.json` (`min_upgrade_from: "0.6.0"`), `release.yml` (no backend or proxy push)
- Test: existing suites; `test_no_legacy_form_left` (new)

- [ ] **Step 1: Write the failing test** `test_no_legacy_form_left`: none of the removed paths exists, and `ACCEPTED_REVISIONS` has only `"one"`. Also `test_jump_from_05_names_060`: a 0.5.x install gets `jump_too_large` with `go_first` 0.6.0.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Remove** one piece per commit, each leaving CI green (`chore(deploy): remove the nine-service form`, `chore(deploy): remove the wrapper install`, ...).
- [ ] **Step 4: Run** all of CI. Expected: PASS.

### Task 12: Documentation

**Files:**
- Modify:
  - `docs/SELFHOST.md`: section 24 is the file; 24a the move from 0.6.0 and the S 8.4 table; the `brievie-manage` commands; the optional `/backup` and `/scan` items; "Niet getest".
  - `docs/SPEC.md` S 11 and S 18.
  - `CLAUDE.md`: rules for form `one`, replacing the two-container ones (the peer map; the lock; "only `apps.installer.database_server` starts, stops or claims PostgreSQL"; the log exception kept).
  - `docs/DECISIONS.md`: section "2026-12: Brievie in one container" with S 15's risks word for word and S 18.
  - `CHANGELOG.md`, `README.md`.
- Test: `backend/tests/test_one_docs.py` (SELFHOST's fenced block equals the file; every Synology, Portainer, Unraid or Container Manager paragraph says "Niet getest"; the `brievie-manage` lines equal `manage_exec.COMMANDS`).

- [ ] **Step 1: Write the failing test** `test_one_docs.py`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Write the docs.**
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS.
- [ ] **Step 5: Commit:** `docs: one container in SELFHOST, SPEC, CLAUDE.md and DECISIONS`.

## Order and coordination

1. Task 1 alone first; it may change the spec. Nothing else starts before its DECISIONS entry.
2. Tasks 2, 3 and 4 may run in parallel (no shared file but `ids.py`, which Task 2 owns: Tasks 3 and 4 use `ids.DB_GID` after it lands).
3. Task 5, then Task 6, then Tasks 7 and 8 (parallel), then Task 9.
4. Task 10 after Task 9; Task 11 after Task 10; Task 12 last.
5. After the last task: one full CI run, then the owner's Synology test (decision O5) before the release tag.
