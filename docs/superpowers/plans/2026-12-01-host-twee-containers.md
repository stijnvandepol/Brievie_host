# Host "Brievie in two containers" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A user installs Brievie by pasting a 41-line `docker-compose.yml` with two services, `brievie` and stock `postgres:18`; both existing install kinds move over without losing data; the nine-service files and `./brievie` stay for one release as legacy.

**Architecture:** A new image `ghcr.io/stijnvandepol/brievie` (`deploy/Dockerfile.brievie`: the backend image plus Caddy and s6-overlay). A root `entry` step makes and places the keys before anything else runs, gives up three of its six capabilities and starts s6, which runs each process under its own uid with its own key files (tmpfs) and its own environment. The api listens on a unix socket only Caddy may open; one `parser` process without keys and without sockets parses every stranger's file. The start gate accepts a set of compose revisions per layout; `prepare_server` runs in three phases so the keeper's uid makes the emergency back-up. The new form is built next to the old one; the default flips late and the old files leave in the next release.

**Tech Stack:** Python 3.13, Django 6.1, Procrastinate, PostgreSQL 18, restic, Caddy 2.11.9, s6-overlay v3 (new), Docker Compose v2 (floor 2.20.2), GitHub Actions. No new Python or npm package.

**Spec:** `docs/superpowers/specs/2026-12-01-twee-containers-design.md`, cited "S 3.4" and so on. Neighbours: `2026-11-23-installatie-met-compose-design.md` ("CI S 4.6").

## Global Constraints

From `CLAUDE.md` (quoted where exact):

- "No new dependency without a line in `docs/DECISIONS.md`." s6-overlay gets its line in T1, with version, licence (ISC) and the two tarball checksums.
- "`mypy --strict` and `ruff check` clean. No `Any`, no bare `except`."
- "No document content, tokens, passwords or BSNs in logs." No key is a process argument, an environment value, or in `/run/brievie/state`; `entry` and the phases print Dutch sentences and counts only.
- "User-facing text ... in the backend always through `gettext`": every new sentence in Dutch (B1) with its English (`make messages`); no invented person names.
- "API only under `/api/v1`, additive changes only"; a new field has a default, no `anyOf`.
- "`init` (`manage.py prepare_server`) runs the version gate (`apps.updates.gate`) before anything changes." Holds in both forms; in the new one `entry` checks the revision before it makes a key.
- "`deploy/docker-compose.yml` and the compose file stay equal (`tests/test_compose_parity.py`)": holds for the two legacy files until T14 of the next release; the two-container file is not part of the parity.
- "Each service's volume holds only its own files" becomes, for the new form, "each process's key directory holds only its own files" (S 3.4); T13 rewrites the CLAUDE.md lines.
- `apps.updates.gate` and `apps.updates.release` stay pure: no Django import, no database, no files.
- Destructive code goes through `apps.backup.safepaths`; its tests write and remove only under `tmp_path`.
- "Tests first for logic. Conventional commits." One commit per task step that says "Commit"; trailer as the session's attribution line says.

From the environment and the spec:

- **Never run `docker`, `docker compose`, `./brievie`, `make dev` or `make test` locally; never touch a local PostgreSQL.** A "run" step means: push, read the named CI job (`gh pr checks <n> --watch`, once per push). `ruff` and `mypy` run locally.
- Every CI job that removes volumes keeps the guard "only on a GitHub-hosted runner".
- **`visibility-perf` stays green and its limits are never raised.** No task changes a query, a policy or a database setting.
- Exact values (S 3.3): uids `keeper` 10001, `api` 10002, `worker` 10003, `intake` 10004, `caddy` 10005, `parser` 10006, `init` 10007; gids `data` 10010, `web` 10011, `parse` 10012, `authority` 10013; postgres 999. Ports inside: 8080, 8443. Sockets: `/run/brievie/api/api.sock`, `/run/brievie/parser/parser.sock`. Keys: `/run/brievie/keys/<process>/<name>`, directory `0500`, file `0400`. Vault `/vault`, `0700`/`0400` root. Revisions: nine-service file `1`, two-container file `2`.
- Capabilities of the container: `CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID, KILL`; of s6 after `entry`: `SETUID, SETGID, KILL`; of every service: none.
- Compose floor 2.20.2: no `include`, `subpath` or inline `configs` in a user-facing file.
- Not tried on real hardware; every doc line about Synology, Portainer or Unraid says "Niet getest".
- Do not add a key to `deploy/release.json` (`_RELEASE_KEYS`).

## Review Focus

1. **A second master key.** `entry` on an install whose vault is unreadable, half-written or on a full disk must refuse (`data_without_keys`, `vault_unsafe`), never make a key next to data. Test in T3 (`test_entry_makes_no_key_next_to_data`).
2. **An interrupted ownership pass.** Power loss halfway through re-owning 100,000 page files: the next start must finish it and no service may start before. Test in T4 (`test_a_pass_that_stopped_halfway_runs_again`).
3. **The wrong file with the right image, and the reverse.** Revision 1 on `brievie`, revision 2 on the backend image, no revision at all: refused before any write, and the container does not restart in a loop. Tests in T2 and T7.
4. **A user who mounts nothing at `/backup` and has no space for `update-backup`.** The update must refuse `no_space` before the freeze, as today. Asserted in T7's job.
5. **A process reading another's key or the api's socket.** Asserted per uid in T1 and T8; a new process added later without a key list must fail a test (T3: `test_every_process_has_a_key_list_and_an_env_list`).
6. **Old key copies left on disk** after a move where the user pasted the plain file instead of the moving variant: the admin is told until they are gone (T9).

## File Map

- `deploy/Dockerfile.brievie` (new), `deploy/brievie/` (new): `entry` (Python, `-I`), `ids`, `s6-rc.d/<service>/{type,run,up,dependencies.d/}`, `env/<process>`, `health`, `docker-compose.yml` (the user's file), `docker-compose.move.yml` (the moving variant), `ci.override.yml`.
- `backend/apps/common/ids.py` (new, pure), `backend/apps/common/nosocket.py` (new, pure, `ctypes`), `backend/apps/common/secrets.py`.
- `backend/apps/installer/`: `entry.py` (new: what `deploy/brievie/entry` calls), `placement.py` (new), `ownership.py` (new), `legacy_keys.py` (new), `init_secrets.py`, `prepare.py`, `runtime.py`, `restore_install.py`, `management/commands/prepare_server.py`.
- `backend/apps/updates/gate.py`, `backend/apps/intake/sandbox.py`, `backend/apps/parser/` (new: `server.py`, `client.py`, `__main__.py`; not a Django app), `backend/brievie/gunicorn_config.py`.
- `deploy/Caddyfile`, `brievie` (wrapper: `move`), `.github/workflows/ci.yml`, `release.yml`, `.github/scripts/{release-check.py,routes-check.sh,compose-secrets-check.sh,two-check.sh (new)}`.
- Tests: `backend/tests/test_two_*.py` (new), `test_updates_gate.py`, `test_installer_*.py`, `test_intake_sandbox.py`, `test_compose_flag.py`, `test_ci_compose_jobs.py`.
- Docs: `docs/DECISIONS.md`, `docs/SELFHOST.md`, `CLAUDE.md`, `CHANGELOG.md`, `README.md`, `docs/SPEC.md` S 11, `docs/PRIVACY.md`.

---

## Tasks

### T1: The process model, proven in CI (image, s6, capabilities, read-only root)

Nothing of the spec's S 3 was run. This task builds the smallest thing that proves or corrects it; no Brievie process starts yet.

**Files:** `deploy/Dockerfile.brievie` (new), `deploy/brievie/{entry,ids}` (new), `deploy/brievie/s6-rc.d/probe-{keeper,api,caddy}/` (new, temporary), `backend/apps/common/ids.py` (new), `backend/apps/installer/entry.py` (new), `backend/tests/test_two_image.py` (new), `.github/workflows/ci.yml` (job `two-proof`, new), `.github/scripts/two-check.sh` (new), `docs/DECISIONS.md`.

**Interfaces (produces):**
- `apps.common.ids`: `KEEPER = 10001`, `API = 10002`, `WORKER = 10003`, `INTAKE = 10004`, `CADDY = 10005`, `PARSER = 10006`, `INIT = 10007`, `DATA_GID = 10010`, `WEB_GID = 10011`, `PARSE_GID = 10012`, `AUTHORITY_GID = 10013`, `POSTGRES = 999`; `PROCESSES: dict[str, Process]` with `Process(uid: int, gid: int, groups: tuple[int, ...])` for the nine rows of S 3.3. `deploy/brievie/ids` is the same table as `NAME=number` lines.
- `apps.installer.entry.drop_capabilities(keep: frozenset[int]) -> None` (`prctl(PR_CAPBSET_DROP)` for every other capability, then `capset`; raises `OSError` when the kernel refuses) and `main(argv: Sequence[str], environ: Mapping[str, str]) -> int`, which in this task only drops to `{CAP_SETGID=6, CAP_SETUID=7, CAP_KILL=5}` and `exec`s `/init`.
- `Dockerfile.brievie`: `ARG BACKEND=brievie/backend:ci`, `FROM ${BACKEND}`, `USER root`, s6-overlay by `ADD --checksum`, Caddy binary `COPY --from=caddy:2.11.9@sha256:4851e54a46b206517c574821bb5cc67f170d2156041e9fbc4c9193b45e84a75b /usr/bin/caddy`, users and groups from `ids`, `ENV BRIEVIE_LAYOUT=two S6_READ_ONLY_ROOT=1 S6_BEHAVIOUR_IF_STAGE2_FAILS=0 S6_SERVICES_GRACETIME=60000 S6_KILL_GRACETIME=3000` (T1 measured: a long KILL_GRACETIME is waited out on every stop), `ENTRYPOINT ["/app/deploy/brievie/entry"]`.

- [ ] Write `test_two_image.py` (text tests, no Docker): the Dockerfile pins s6-overlay by two checksums and Caddy by the digest of `Dockerfile.proxy`; has no `USER` other than root after the `FROM`; sets `BRIEVIE_LAYOUT=two`; `deploy/brievie/ids` equals `apps.common.ids` (every name and number); the backend `Dockerfile` does not mention `BRIEVIE_LAYOUT`.
- [ ] Write job `two-proof` (GitHub runner guard): build backend then `brievie`; `docker run` with exactly the compose options of S 8 (`--read-only`, the two tmpfs, `--cap-drop ALL`, the six `--cap-add`, `--security-opt no-new-privileges:true`); then `two-check.sh proof` asserts: (a) `/proc/1/status` `CapEff`, `CapPrm` and `CapBnd` equal `00000000000000e0`; (b) each probe process runs with its uid, gid and groups from `ids` and `CapEff` `0000000000000000`, `NoNewPrivs: 1`; (c) a file `0400` of uid 10001 is unreadable for the probe of 10002 and for PID 1 (`s6-setuidgid` not used); (d) writing `/app/x` fails with `EROFS`; (e) `docker stop` ends within 15 s with exit code 0.
- [ ] Push; read `two-proof`: it fails because nothing exists.
- [ ] Implement. If (a) cannot hold (s6-overlay needs `CHOWN` or more to start), keep what it needs, change the expected mask in the check **and in S 3.6 of the spec**, and say so in DECISIONS; do not weaken (b) to (d).
- [ ] DECISIONS: new section "2026-12: Brievie in two containers" with the s6-overlay line, the capability masks measured, and what differed from the spec.
- [ ] `ruff`, `mypy`; push; `two-proof`, `image`, `backend` green.
- [ ] Commit: `feat(deploy): image and supervisor for the two-container form, proven in CI`.

### T2: The gate accepts a set of revisions; outcome `adopt`

**Files:** `backend/apps/updates/gate.py`, `backend/apps/installer/{prepare.py,runtime.py}`, `backend/tests/test_updates_gate.py`, `backend/tests/test_compose_file.py` (it pins the revision constant), `backend/tests/test_installer_adopt.py`, `.github/scripts/release-check.py`, its test.

**Interfaces (produces):**
- `gate.ACCEPTED_REVISIONS: dict[str, frozenset[int]] = {"services": frozenset({1}), "two": frozenset({2})}`; `gate.accepted_for(layout: str) -> frozenset[int]` (unknown layout: `"services"`). `COMPOSE_REVISION` is removed.
- `decide_start(..., compose_revision: int, accepted_revisions: frozenset[int], ...)` replaces `image_compose_revision`. `GateDecision.outcome: Literal["fresh", "same", "update", "adopt", "refused"]`.
- `gate.revision_refusal(compose_revision: int, accepted: frozenset[int]) -> str` returns `""`, `"compose_too_old"` or `"compose_too_new"`; `entry` (T3) calls it without a database.
- `runtime.build_deps` reads the layout from `BRIEVIE_LAYOUT`.

- [ ] Failing tests: accepted `{2}`: 2 passes, 1 is `compose_too_old`, 3 is `compose_too_new`, 0 (missing or `"abc"`) is `compose_too_old`; accepted `{1}`: 2 is `compose_too_new`; accepted `{1, 3}` with 2 is `compose_too_old`; rule order unchanged (a downgrade still wins over a revision); `installed is None`, `has_data`, `adopt_version == image` gives `adopt` (was `same`) and `adopt_differs`/`adopt_needed` as before; `adopt` with `free_bytes < needed_bytes` is `no_space`.
- [ ] `prepare.py`: `adopt` runs the back-up step with label `pre-adopt-X.Y.Z` and then records the version; test with the fake `deps.backup` that the label is exactly that and that a failing back-up starts nothing.
- [ ] `release-check.py`: the nine-service file's revision must be in `ACCEPTED_REVISIONS["services"]`, the two-container file's (when it exists) in `["two"]`; update its regex and test.
- [ ] The Dutch sentence of `compose_too_old` gets a second form for layout `two` ("Dit bestand hoort bij de oude vorm van Brievie. Gebruik het nieuwe bestand van brievie.com/nl/install. Er is niets veranderd."), English beside it.
- [ ] Push; `backend`, `compose-update`, `adopt` green (the legacy `adopt` job now also sees a `pre-adopt` back-up; assert it there).
- [ ] Commit: `feat(updates): accept a set of compose revisions and back up before adopting`.

### T3: Keys per process in memory, the environment per process, `entry`

**Files:** `backend/apps/installer/{placement.py (new),init_secrets.py,entry.py}`, `backend/apps/common/secrets.py`, `deploy/brievie/env/*` (new), `deploy/brievie/entry`, `backend/tests/{test_two_placement.py,test_two_entry.py,test_two_env_lists.py}` (new), `test_common_secrets.py`, job `two-proof`.

**Interfaces:**
- Consumes: `ids.PROCESSES`, `gate.revision_refusal`, `nosocket.deny_sockets` (T5; until then `entry` calls a stub that T5 replaces, and the job asserts the filter only from T5 on).
- `placement.PROCESS_FILES: dict[str, tuple[str, ...]]`, exactly the table of S 3.4 (`caddy`, `parser`, `publish`: `()`).
- `placement.place(vault: Path, keys_root: Path, *, chown: Callable[[int, int, int], None] = os.fchown) -> int`: reads the vault through a directory descriptor, writes `keys_root/<process>/<name>` (`0400`, directory `0500`, owner the process), removes any other file there, returns the number written. Refuses `vault_unsafe` on a link, a mode other than `0400`, or an empty file.
- `init_secrets.CONTAINER_LAYOUT_TWO: Layout`: vault `/vault` owned `(0, 0)`, `out={"postgres": Path("/out/postgres")}`.
- `entry.main`: order of S 3.7: revision check → key step in a forked child after `deny_sockets("all")` → vault to root, `place` → check phase as `init` and back-up phase as `keeper` (T7; `entry.run_as(process: str, argv: Sequence[str], environ: Mapping[str, str]) -> int` forks, sets groups, gid and uid from `ids`, replaces the environment by the process's list, `exec`s) → ownership (T4) → legacy wipe (T9) → drop capabilities → `exec /init`. **Nothing but the vault's owner changes before the check and the back-up are done.** With arguments (`restore_install ...`, `import-keys <file>`, `ownership --legacy`, any `manage.py` command): key step and placement, then the command, no s6. Exit code 0 only from `exec`; a refusal writes `refused:<code>` to `/run/brievie/state` and continues into s6 with no service enabled (T7 defines the idle state).
- `secrets.read_secret`: new refusal `not_own` when `BRIEVIE_STRICT_SECRET_FILES=true` and the file's uid is not `os.geteuid()`.
- `deploy/brievie/env/<process>`: closed lists of variable names.

- [ ] Failing tests (all under `tmp_path`, `chown` injected): each process directory holds exactly its files; the keeper's has no `master_key`, the api's no `owner_password` or `postgres_password`, init's no `master_key` and no `backup_password`; a file from an earlier start that is no longer listed is removed; a vault file of mode `0440` or a symlink refuses and writes nothing; `test_entry_makes_no_key_next_to_data` (documents present, vault empty: `data_without_keys`, zero files made, state `refused:data_without_keys`); a revision of 1 stops before `init_secrets` is called (spy); `test_every_process_has_a_key_list_and_an_env_list` (the keys of `ids.PROCESSES`, `PROCESS_FILES` and the files in `deploy/brievie/env/` are the same set).
- [ ] `test_two_env_lists.py`: for `api`, `worker`, `intake`, `keeper`, `init`, `caddy`, the list equals the environment keys of that service in `deploy/compose/docker-compose.yml` minus the fixed ones the run script writes (the test names them: `DATABASE_URL`, every `*_FILE`, `BRIEVIE_PROXY_COUNT`, `BRIEVIE_BEHIND_CADDY`, `BRIEVIE_COMPOSE_INSTALL`, `BRIEVIE_STRICT_SECRET_FILES`, `BRIEVIE_*_DIR_SET`, `BRIEVIE_DB_ROLE`, `BRIEVIE_INIT_WRITABLE`, `BRIEVIE_PUBLIC_HOST_MATCH`); `BRIEVIE_SETUP_TOKEN` only in `api`; the two plain back-up secrets only in `keeper`; `parser` is exactly `PATH`, `LANG`.
- [ ] `test_common_secrets.py`: `not_own` for a file of another uid (injected `stat`), not raised without the strict flag.
- [ ] Extend `two-proof`: after the start, `/run/brievie/keys/<p>` per process has the listed names, mode and owner; `/proc/<pid>/environ` of each probe holds only its list; the vault is `0700 0:0`; a second start makes no new key (checksums equal); no key value appears in `docker inspect`, the log or any `/proc/*/cmdline` (`compose-secrets-check.sh` gets a mode `two`).
- [ ] Implement; `ruff`, `mypy`; push; green.
- [ ] Commit: `feat(installer): place each process's keys in memory and start it with its own environment`.

### T4: Ownership of the volumes (idempotent, safe to interrupt)

**Files:** `backend/apps/installer/ownership.py` (new), `backend/apps/documents/storage.py`, `backend/apps/backup/{services.py,restore.py}`, `backend/apps/installer/restore_runtime.py`, `backend/tests/test_two_ownership.py` (new), `entry.py`.

**Interfaces:**
- `ownership.PLAN: tuple[Rule, ...]` with `Rule(root: Path, uid: int, gid: int, dir_mode: int, file_mode: int | None, recursive: bool)`: `/vault` `(0, 0, 0o700, 0o400, True)`; `/caddy-data` `(CADDY, CADDY, 0o700, None, True)`; `/data/authority` `(CADDY, AUTHORITY_GID, 0o2750, 0o640, True)`; `/data/backup-config` and `/update-backup` `(KEEPER, KEEPER, 0o700, None, True)`; `/data/documents` `(API, DATA_GID, 0o2770, 0o660, True)`.
- `ownership.apply(plan: Sequence[Rule] = PLAN, *, legacy: bool = False) -> Report` (`Report(changed: int, skipped_roots: int)`): for each root, skip when the root directory already has the rule's owner, group and mode; else walk bottom-up through directory descriptors (`safepaths`), never following a link, clearing setuid/setgid bits on files, and set the root directory **last**. `legacy=True` uses `(10001, 10001, 0o755, 0o644)` for documents, authority and backup-config (the way back, S 7.5).
- `KEEPER_UID`, `SERVICE_UID`, `OWNER` become `ids.KEEPER` (legacy layout) or the rule's owner (`BRIEVIE_LAYOUT=two`): `ownership.owner_of(root: Path, layout: str) -> tuple[int, int]`.

- [ ] Failing tests (`tmp_path` as the one test root, `chown` recorded by a fake): a tree owned by 10001 becomes `API:DATA_GID` with the modes; a right root is skipped without a walk (zero `chown` calls); `test_a_pass_that_stopped_halfway_runs_again` (the fake raises after N calls; the root is still old; a second `apply` finishes); a symlink inside the tree is not followed and its target untouched; a path outside the fixed roots raises `unsafe_path`; `/backup`, `/scan` and `/run/backup-secrets` appear in no rule; `legacy=True` restores 10001.
- [ ] Storage: new page and original files are made `0660` in `2770` directories under layout `two` (`documents/storage.py`: mode from `ownership`, not the umask alone); test that a file written by the worker's uid is readable by the keeper's (CI, T6's job).
- [ ] `test_entry_changes_nothing_before_the_gate` (spies in call order): with a refusing check, `ownership.apply` and `legacy_keys.wipe` are never called; with an update, the order is check, back-up, `apply`, wipe.
- [ ] Implement; wire into `entry` after the back-up phase; push; `backend`, `two-proof` (asserts the owners after a start on volumes pre-filled as uid 10001) green.
- [ ] Commit: `feat(installer): re-own Brievie's own volumes for the per-process uids`.

### T5: No sockets: the filter, and the parser process

**Files:** `backend/apps/common/nosocket.py` (new), `backend/apps/parser/{__init__.py,server.py,client.py,__main__.py}` (new), `backend/apps/intake/{sandbox.py,ocr.py}`, `deploy/brievie/s6-rc.d/parser/`, `backend/tests/{test_common_nosocket.py,test_parser_protocol.py}` (new), `test_intake_sandbox.py`, job `image`.

**Interfaces:**
- `nosocket.deny_sockets(mode: Literal["unix_only", "all"]) -> None`: S 5.2 exactly (architectures, the x32 check, numbers 41/42/53, 198/199/203, 425; `EPERM`; `unix_only` compares the first argument of `socket` with `AF_UNIX = 1`). Raises `NoSocketError` when `prctl` fails or the machine is neither x86-64 nor aarch64. `nosocket.program(mode, machine: str) -> list[tuple[int, int, int, int]]` is pure and unit-tested.
- Wire format, one request per connection: 4-byte big-endian header length, a JSON header `{"op": "count" | "render" | "ocr", "kind": str, "max_pages": int, "timeout": float, "size": int}`, then `size` bytes; the answer is 4-byte length plus the JSON object `parsers.py` writes today. Limits: header 4 KiB, body `BRIEVIE_MAX_UPLOAD_BYTES`, answer `sandbox.ANSWER_BYTES_MAX`.
- `parser.server.serve(socket_path: Path, *, backlog: int = 8) -> None`: `deny_sockets("unix_only")` before `bind`; per connection a forked child: `deny_sockets("all")`, `parsers.set_limits`, run, answer; the parent kills the child's process group after `timeout` and on disconnect; at most 2 children at once.
- `parser.client.ask(header: Mapping[str, object], data: bytes, *, timeout: float, answer_limit: int) -> dict[str, object]`, raising `sandbox.IsolationError("")` on any failure. `sandbox.execute` calls it when `BRIEVIE_LAYOUT == "two"`, else starts the child as today. `sandbox.count_pdf_pages` and `sandbox.render` keep their signatures. `ocr.TesseractEngine.read(jpeg, *, timeout) -> str` asks the parser with `op: "ocr"` under layout `two` (the child `exec`s `tesseract stdin stdout -l <LANGUAGES>` after the filter and the limits; the answer is `{"ok": true, "text": str}`, cut to `BRIEVIE_MAX_PAGE_TEXT_CHARS` by the worker as today) and starts Tesseract itself otherwise.

- [ ] Failing unit tests: `program("all", "x86_64")` begins with the architecture check and contains a compare for each of 41, 42, 53, 425; `aarch64` for 198, 199, 203, 425; `"riscv64"` raises; the protocol round-trips a count and a render through a real unix socket under `tmp_path` with a fake parser function; a header of 5 KiB, a body longer than `size`, an answer over the limit and a silent peer all give `IsolationError("")`; nothing of the file or answer is logged (caplog empty).
- [ ] Behaviour test in the image (job `image`, amd64 and `--platform linux/arm64` under QEMU): `python -I -m apps.common.nosocket --selftest` forks, calls `deny_sockets("all")`, and exits 0 only when `socket(AF_INET)` and `socket(AF_UNIX)` raise `PermissionError` and reading `/etc/hostname` works; with `unix_only`, `AF_UNIX` works and `AF_INET` does not.
- [ ] `test_intake_sandbox.py`: the existing cases pass in both layouts (parametrised over the child and the socket path).
- [ ] s6 service `parser`: uid `PARSER`, no groups, socket directory `parser:parse 0750`, socket `0660`; when `serve` raises `NoSocketError` the service writes `parser_unavailable` to `/run/brievie/state.parser` and stays down (S 5.1). `getHealth`-side: none; the server-admin status gains the check code `parser_unavailable` (an open string list; sentence "Brievie kan nu geen post lezen. Nieuwe post wordt wel bewaard.", English beside it). A pipeline job that finds no parser fails as a retryable error, never as `file_unreadable`: test that the letter stays `processing` and is read once the parser answers.
- [ ] Replace the T3 stub in `entry`; `two-proof` asserts the key step's child cannot open a socket (the selftest run in its place).
- [ ] Push; `image`, `backend`, `ocr-gate` green.
- [ ] Commit: `feat(parser): parse a stranger's file in a process without keys or sockets`.

### T6: The services: api on a socket, Caddy on 8080/8443, worker, intake, keeper, publish

**Files:** `deploy/brievie/s6-rc.d/{api,worker,intake,keeper,caddy,publish}/` (the probes of T1 go), `deploy/brievie/health`, `deploy/Caddyfile`, `backend/brievie/{gunicorn_config.py,settings.py}`, `deploy/caddy-publish-root.sh`, `deploy/brievie/{docker-compose.yml,ci.override.yml}` (new), `backend/tests/{test_two_compose_file.py,test_two_services.py}` (new), `test_compose_parity.py`, `test_compose_flag.py`, `.github/scripts/routes-check.sh`, jobs `two-stack`, `two-oldest`, `two-scan` (new; `two-proof` is folded into `two-stack`).

**Interfaces:**
- `deploy/Caddyfile`: `http_port {$BRIEVIE_CADDY_HTTP:80}`, `https_port {$BRIEVIE_CADDY_HTTPS:443}`, `servers :{$BRIEVIE_CADDY_HTTPS:443}`, `reverse_proxy {$BRIEVIE_API_UPSTREAM:api:8000}`. Nothing else changes.
- Run scripts: `s6-applyuidgid -u <uid> -g <gid> -G <groups>` then `env -i` with the process's list and the fixed values, `umask 0007` for `api`, `worker`, `intake`, `keeper`. `api`: gunicorn `--bind unix:/run/brievie/api/api.sock`, `umask` for the socket `0o117`, directory `api:web 0750`; `BRIEVIE_COMPOSE_INSTALL=true`. `caddy`: `XDG_DATA_HOME=/caddy-data`, `XDG_CONFIG_HOME=/run/brievie/caddy-config`, `BRIEVIE_CADDY_HTTP=8080`, `BRIEVIE_CADDY_HTTPS=8443`, `BRIEVIE_API_UPSTREAM=unix//run/brievie/api/api.sock`, `BRIEVIE_PUBLIC_HOST_MATCH` derived as the nine-service file does. `intake`: enabled only when `/scan` is a mount point; groups `data`, `parse`, `$BRIEVIE_SCAN_GID` (digits only, else the service refuses with a sentence). `publish`: today's script with the directories and owners as parameters (`/run/brievie/ca/root.crt` `0644`; `/data/authority` files `0640 caddy:authority`), run as `caddy`.
- `settings`: `BRIEVIE_BACKUP_DIR_SET` and `BRIEVIE_SCAN_DIR_SET` are `os.path.ismount("/backup")` / `("/scan")` under layout `two`; the fallback volume is `/update-backup`.
- `deploy/brievie/docker-compose.yml`: byte for byte the block of S 8.
- `deploy/brievie/health`: as uid `caddy`, GET `/api/v1/health` over the socket, `Host` as today's healthcheck derives it; `Dockerfile.brievie` gets `HEALTHCHECK --interval=5s --timeout=5s --retries=20 --start-period=30s`.

- [ ] `test_two_compose_file.py` (text rules, no PyYAML): exactly the services `brievie` and `postgres`; at most 41 lines (40 plus `stop_grace_period`, T6); only `brievie` has `ports`, and they map to `8080` and `8443`; `postgres` is only on `db`, `db` is `internal: true`; `read_only: true`, `cap_drop: [ALL]`, the six capabilities and no other, `no-new-privileges:true`; no `${`; no line holds a secret; the lines marked `<--` are exactly the seven of S 8 (the header comment aside); revision `"2"` is in `ACCEPTED_REVISIONS["two"]`; the version equals `pyproject.toml`; no `include`, `subpath`, `configs`, `container_name`, `latest`; `postgres:18` (the client-major test covers it).
- [ ] `test_two_services.py`: every s6 service directory has `type` and `run`; each `run` names its uid from `ids` (no number literal) and uses `env -i`; no `run` script is longer than 25 lines; `caddy` depends on `api`, every service on `init`.
- [ ] `test_compose_parity.py`: the legacy Caddyfile test still holds; add: the three new placeholders have the defaults `80`, `443`, `api:8000`.
- [ ] `test_compose_flag.py`: the backend image and both legacy files as before; the flag is true under `BRIEVIE_LAYOUT=two` only through the api's run script.
- [ ] Job `two-stack` = the steps of `compose-stack` on the new file, plus `two-check.sh stack`: the process table (each process its uid, `CapEff` zero, `NoNewPrivs: 1`); `routes-check.sh` unchanged; `routes-check.sh isolation-two` (the four assertions of S 4); the recovery sheet through the web is 200 with `no-store`; a file written by the worker is readable by the keeper; a restart makes no new secret. `two-oldest` = `compose-oldest` on the new file. `two-scan` = `scan-folder-proof` on the new file, plus: a read of the share as uid `api`, `worker`, `caddy` and `parser` fails with `EACCES`.
- [ ] `test_ci_compose_jobs.py`: add the three jobs to its lists.
- [ ] Push; the three new jobs and every legacy job green.
- [ ] Commit: `feat(deploy): the two-container stack, api behind a socket only Caddy may open`.

### T7: `init` in phases, the idle state on a refusal, updates

**Files:** `backend/apps/installer/{prepare.py,runtime.py,entry.py}`, `management/commands/prepare_server.py`, `deploy/brievie/s6-rc.d/{init-migrate,idle}/`, `deploy/brievie/health`, `backend/tests/test_installer_phases.py` (new), `.github/scripts/update-releases.py`, job `two-update` (new).

**Interfaces:**
- `prepare_server --phase {check,backup,migrate}`; without `--phase` unchanged. `prepare.run_phase(phase: Literal["check", "backup", "migrate"], deps: Deps, state: StateFile) -> int`.
- `StateFile(path: Path = Path("/run/brievie/state"))`: `write(value: str)`, `read() -> str`; values `ready`, `outcome:<fresh|same|update|adopt>`, `refused:<code>`, `failed:<check|backup|migrate>`. Never a version's secret, never a path.
- `entry` runs `check` as `INIT` and `backup` as `KEEPER` (`entry.run_as`, T3) with that process's keys; `backup` gets `BRIEVIE_INIT_WRITABLE=true` and does nothing unless the state is `outcome:update` or `outcome:adopt`; when it fails `entry` runs `prepare_server --phase check --thaw` as `INIT` (the keeper has no superuser password). The s6 one-shot `init-migrate` runs `migrate` as `INIT`. `check` waits for PostgreSQL up to 120 s (`failed:check` after that).
- First step of this task, before any code: read `runtime._backup`, `backup.services.run_update_safety` and `run_update_fallback` and write down which role and which passwords the back-up uses while frozen. If the keeper's four files are not enough, stop and record the needed change to S 3.4 in DECISIONS before building.
- On `refused:*` or `failed:*` no longrun starts; a longrun `idle` (uid `init`, `sleep infinity`) keeps the container up; `health` exits 1 unless the state is `ready`.

- [ ] Failing tests with the fake `Deps`: the three phases in order give the same calls, in the same order, as today's single run for `fresh`, `same`, `update`; `backup` with state `outcome:same` calls nothing; a refusal in `check` leaves the state `refused:<code>` and `migrate` then does nothing and returns 1; the review rules of PR #45 point 3 and the re-review (a failure before the mark thaws; a resume that fails stays frozen; no second back-up while `brievie.migrating` stands) each as a phase test; the `Deps` of the `check` and `migrate` phases hold no back-up password (constructing them with only init's files succeeds).
- [ ] Job `two-update`: the steps of `compose-update` on the new file (`update-releases.py` gains `--layout two`), asserting state, health `unhealthy` and the Dutch sentence in `docker compose logs brievie` where the old job asserts `init`'s exit code; plus: the container's restart count stays 0 across a refusal; `no_space` refuses before the freeze; with the old number back the same server answers with the same pages, device and authority.
- [ ] Push; `two-update`, `compose-update`, `backend` green.
- [ ] Commit: `feat(installer): gate, back-up and migrations as phases under their own uids`.

### T8: Restore and one-off commands in the new form

**Files:** `backend/apps/installer/{restore_install.py,restore_runtime.py,entry.py}`, `backend/tests/test_installer_restore.py`, `docs/SELFHOST.md` (S 7 and 24, the commands only), job `two-restore` (new).

**Interfaces:**
- `restore_install.restore_commands(layout: str) -> tuple[str, ...]`: for `two` exactly `docker compose stop brievie`, `docker compose run --rm brievie restore_install --replace`, `docker compose start brievie`; else today's lines.
- `entry` with a command: key step, placement, the command as root, then `ownership.apply()`; never s6. `import-keys <file>` is `init_secrets --import <file>`.
- `restore_install` refuses while a database session of the app role exists (unchanged), which is what a running `brievie` has.

- [ ] Failing tests: both command lists equal the fenced blocks in SELFHOST (the existing comparison, per layout); the printed way back of a failed migration uses the list of the running layout.
- [ ] Job `two-restore`: the steps of `compose-restore` on the new file; **plus** a back-up made by the nine-service form of the same commit, restored onto an empty two-container machine (sheet's key by `import-keys` first): same pages, device, authority; owners as `ownership.PLAN`; it backs up again without handwork; a restore while `brievie` runs is refused.
- [ ] Push; green.
- [ ] Commit: `feat(installer): restore and one-off commands in the two-container form`.

### T9: Moving a compose-only install (nine services to two)

**Files:** `backend/apps/installer/legacy_keys.py` (new), `entry.py`, `deploy/brievie/docker-compose.move.yml` (new), `backend/tests/{test_two_legacy_keys.py,test_two_move_file.py}` (new), `backend/apps/access/status.py` or the status module that holds the admin checks, job `two-switch` (new).

**Interfaces:**
- `legacy_keys.ROOT = Path("/legacy-keys")`, `ROLES = ("api", "keeper", "init", "intake")`.
- `legacy_keys.wipe(root: Path = ROOT, *, vault_complete: bool) -> int`: does nothing unless `vault_complete`; in each mounted role directory removes only regular files (or links, unlinked not followed) whose name is in `init_secrets.VAULT_NAMES`, through a directory descriptor; writes `emptied`; returns the number removed; when all four were mounted and are empty writes `/vault/legacy-wiped`. `entry` publishes that marker at every start as `/run/brievie/flags/legacy-wiped` (`0644`, empty), which is what the api reads.
- Admin check `old_key_copies` (open string): shown while `/run/brievie/flags/legacy-wiped` is absent **and** the installed-version history shows a version below 0.6.0; sentence "Er kunnen nog oude kopieën van je sleutels in Docker-volumes staan. Lees in de handleiding hoe je ze verwijdert.", English beside it.
- `docker-compose.move.yml`: the user's file plus the four mounts and four volume names; a test holds it equal to the user's file otherwise.

- [ ] Failing tests (`tmp_path`): only listed names go, an unknown file stays; a symlink named `master_key` is unlinked and its target untouched; `vault_complete=False` removes nothing; unmounted roles are skipped and no marker is written; the marker is written only when all four are empty.
- [ ] Job `two-switch` (GitHub runner guard): build a throwaway release N (the nine-service file) and N+1; start N from the nine-service file, seed (pages, a paired device, the authority), stop with `down` (no `-v`); start N+1 from the moving variant with `--remove-orphans`; assert: same pages, device and authority; a `pre-update-<N+1>` back-up exists and passed its check; no key was made (vault checksums equal); the four old volumes hold no file of `VAULT_NAMES`; the admin check is gone. Second scenario: N+1 with a deliberately refused gate (a jump too large): the documents are still `10001:10001`, the old role volumes still hold their files, no back-up was made; then the nine-service file with N, **without any other command**: the old server answers again with the same pages. Third scenario: the container is killed right after the re-own; `ownership --legacy` and the old file bring the old server back.
- [ ] Push; `two-switch` and every legacy job green.
- [ ] Commit: `feat(installer): move a nine-service install to two containers and wipe the old key copies`.

### T10: Moving a `./brievie` install

**Files:** `brievie` (command `move`), `backend/tests/test_brievie_move.py` (new, as `test_brievie_update.py` tests the script), job `two-adopt` (new).

**Interfaces:**
- `./brievie move`: refuses unless a successful back-up of the last 24 hours exists (`./brievie status` data); prints the five steps of S 7.4 with this installation's hostname, ports and back-up folder filled into a ready `docker-compose.yml` written to `deploy/.move/docker-compose.yml`; changes nothing else. `./brievie start` and `update` print one line that this way of installing ends with the next release.
- `./brievie update <tag>` refuses, before any change, a tag whose tree has no `deploy/docker-compose.yml`, with a sentence that names `./brievie move`.

- [ ] Failing script tests: `move` without a recent back-up exits non-zero and writes no file; with one, the written file differs from `deploy/brievie/docker-compose.yml` only in the marked lines; no secret from `deploy/.env` is in it; `update` to a tag without the legacy file changes neither the marker nor `deploy/.env`.
- [ ] Job `two-adopt`: the steps of `adopt` towards the new file: wrapper install with data → `./brievie backup`, `move`, `stop` → without keys the new file refuses (`data_without_keys`, idle, no key made) → `import-keys` from a file → start with `BRIEVIE_ADOPT_VERSION`: a `pre-adopt-X.Y.Z` back-up exists, the same server answers with the same authority, pages and device; the keys were imported, not made; nothing leaks.
- [ ] `test_ci_compose_jobs.py`: `two-adopt` imports from a file, never from the environment.
- [ ] Push; green.
- [ ] Commit: `feat(wrapper): ./brievie move, towards the two-container form`.

### T11: Release workflow and scans

**Files:** `.github/workflows/{release.yml,ci.yml}` (job `image`), `.github/scripts/release-check.py`, `.trivyignore.yaml`, `backend/tests/test_ci_release.py` (or the existing release-workflow test).

- [ ] `image`: hadolint `Dockerfile.brievie`; build; Trivy with the same severity rules and `.trivyignore.yaml` (the Caddy finding accepted there applies to the same binary; no new ignore without a DECISIONS line and an end date).
- [ ] `release.yml`: a job `publish-brievie` after `publish` (it builds `FROM` the pushed backend digest, `linux/amd64,linux/arm64`), scanned, pushed as `ghcr.io/<owner>/brievie:X.Y.Z` (never `latest`), attested as the other two.
- [ ] `release-check.py`: the version in `deploy/brievie/docker-compose.yml` and in `docker-compose.move.yml` equals `pyproject.toml`.
- [ ] Text test: the three images are scanned before they are pushed; the new job has `attestations: write` and nothing wider than `publish` has.
- [ ] Push; `image`, `workflows` green.
- [ ] Commit: `ci: build, scan and publish the brievie image`.

### T12: The new form becomes the default (docs)

**Files:** `docs/SELFHOST.md` (S 21, 24, a new "Moving to two containers"), `README.md`, `docs/SPEC.md` S 11 (the container table), `docs/PRIVACY.md` (where the keys live), `CHANGELOG.md`, `docs/DECISIONS.md`.

- [ ] SELFHOST: the 41-line file as the install; the moving steps of S 7.1 and 7.4 with **never `-v`** in bold; `--remove-orphans`; the way back (S 7.5); the restore lines (tested in T8); uid 10001 for the back-up folder (unchanged sentence); the scan folder by mount and `BRIEVIE_SCAN_GID`; Synology ports 8080/8443 with `BRIEVIE_HTTPS_PORT`; every NAS line "Niet getest".
- [ ] DECISIONS: the six accepted risks of S 12 word for word, the owner's answers to O1 to O6, what T1 measured, the uid table and why the keeper keeps 10001, the legacy period.
- [ ] CHANGELOG entry for 0.6.0; a text test that SELFHOST's fenced compose block equals `deploy/brievie/docker-compose.yml`.
- [ ] Push; `backend` green.
- [ ] Commit: `docs: two containers as the way to install Brievie`.

### T13: CLAUDE.md and the rules that changed

**Files:** `CLAUDE.md`.

- [ ] Replace the compose-only paragraph: the vault and `/run/brievie/keys/<process>` (each process only its own files; the keeper no master key, the api no superuser or owner password, the parser none); `entry` checks the revision before it makes a key; only `apps.installer.placement` writes key copies; only `apps.installer.ownership` changes owners of volumes; every parse of a stranger's file goes through `apps.intake.sandbox` and, in the two-container form, the `parser` process; the api binds no TCP port there; the parity rule holds for the two legacy files until they are removed.
- [ ] Commit: `docs: project rules for the two-container form`.

### T14 (next release, not 0.6.0): remove the legacy form

Listed so the order is known; it gets its own PR after the owner's answer to O4.

**Files:** remove `deploy/docker-compose.yml`, `deploy/compose/`, `deploy/Dockerfile.proxy`, `deploy/init-env.sh`, `deploy/postgres-init/` (dev keeps its own copy), the wrapper's `start`, `update`, `restore` commands, `test_compose_parity.py`, the legacy jobs; `deploy/release.json` `min_upgrade_from` `0.6.0`; `ACCEPTED_REVISIONS` without `"services"`; `sandbox.execute` without the child branch; `docker-compose.dev.yml` self-contained; the `two-` jobs take the old names; `dast` runs on the two-container stack; `two-switch` stays one release more.

- [ ] One commit per removed piece, each leaving CI green: `chore(deploy): remove the nine-service form`.

## Order and coordination

1. T1 first and alone: it may correct S 3.6. T2 can run beside it (no shared file).
2. Then T3, T4, T5 (T5 beside T3/T4; it shares only the stub in `entry.py`), then T6, T7.
3. T8, T9 and T10 after T7; they share `entry.py` (land in that order). Migration is proven (T9, T10) before anything is published or documented.
4. T11, T12, T13 last. Main is releasable after every task: until T12 the new files exist next to the old ones and no document points at them.
5. After the last task: one whole CI run, then a person tries the file on a Synology before any "Niet getest" label changes.
