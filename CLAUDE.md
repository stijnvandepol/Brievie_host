# Brievie host

Self-hosted Django server for Brievie. The product spec is `docs/SPEC.md` (read
sections 11, 12, 14, 18 and 19 before changing architecture). Decisions live in
`docs/DECISIONS.md`, Dutch-English terms in `docs/GLOSSARY.md`.

## Commands (from the repo root)

- `make dev`: start PostgreSQL 18 (creates `deploy/.env` from the example first)
- `make test`: pytest (runs as the non-superuser `brievie_owner` role)
- `make lint`: `ruff check` + `ruff format --check`
- `make typecheck`: `mypy --strict`
- `make migrate`: apply migrations as the owner role
- `make openapi`: write `docs/api/openapi.json`
- `make messages`: update the English catalogue `backend/locale/en` from the Dutch texts (fill the empty `msgstr`, run it again for the `.mo`)
- `uv run python manage.py configure_ai --workspace <id> --mode off|external|local [--supplier mistral|openai|claude] [--accept-external-ai]`: AI per workspace (`external` asks to type `akkoord`)
- `uv run python manage.py set_server_admin --email <address> [--remove]` and `reset_password --email <address>`: server admin and a lost password (development). On an installation the same commands run as `docker compose exec brievie brievie-manage <command> ...`, a closed list (`manage_exec.COMMANDS`, SELFHOST section 24)

Web (`web/`, from the repo root through `cd web &&`; Node 24+ and pnpm):

- `pnpm test`: Vitest (queries by role); `pnpm build`: `tsc --noEmit` + Vite build
- `pnpm lint`: Biome; `pnpm typecheck`: `tsc --noEmit`
- `pnpm gen:api`: regenerate `src/api/schema.d.ts` from `docs/api/openapi.json` (after `make openapi`)
- `pnpm extract`: update the text catalogues (`nl` source, `en`) after changing visible strings

## Rules in short

- Code, comments, commits, table and field names in English. User-facing text exists
  in Dutch (B1, the source) and English: in the backend always through `gettext`, in
  `web/` always through Lingui (`t` macros). A new string needs both: write the Dutch,
  then add the English (`make messages` / `pnpm extract`, terms from `docs/GLOSSARY.md`
  "English in the interface"); tests fail otherwise.
- Every table: UUID `id`, `created_at`, `updated_at`. Every workspace content table:
  `workspace_id` (subclass `WorkspaceModel`) and RLS enabled **and forced**.
- `mypy --strict` and `ruff check` clean. No `Any`, no bare `except`.
- Money is `Decimal`; datetimes are timezone-aware.
- API only under `/api/v1`, additive changes only. Every endpoint: typed schemas and an
  explicit camelCase `operation_id`. Endpoints without auth say `auth=None`.
- Every non-2xx body: `{"code": "<snake_case>", "message": "<Dutch sentence>"}` via
  `apps.common.errors.ApiError`.
- Thin endpoints: validate, call one function in the app's `services.py`, return.
- Every mutating service function is wrapped in `transaction.atomic`, so raising inside
  it rolls back its own writes. An error response (`ApiError`, Ninja `HttpError`,
  `Http404`) does not roll back the request transaction; only a 500 does.
- No document content, tokens, passwords or BSNs in logs.
- The AI of mode `local` connects only through `apps.pipeline.own_network` (the pinned client of
  `apps.common.outbound`): the name is looked up once per request and only an address on the own
  network is dialled. An address is judged by one rule when saved and when dialled
  (`outbound.may_be_on_own_network`, `judge_own_network`); a name is judged only when dialled.
- In the Caddyfile a general body is at most 64 KiB and complete before the api hears of it. An
  operation that needs more gets its own handle, only when its auth runs before the body is read:
  the uploads and `confirmDocument` (`tests/test_common_unread_body.py`).
  Caddy serves `/assets/*` itself, only on the routes of `BRIEVIE_WEB_ROUTES` (`entry.web_routes`):
  `PublicRouteGate` does not see those requests.
- Text goes to an external AI service only with a recorded consent for that address
  (`AISettings.consented_base_url`, written only by `apps.pipeline.settings_service.configure`;
  the history `AIConsentEvent`, written only by `configure` and by `_agree`, for
  `configure_privacy` and `configure_tasks`). An AI API key is write-only: no response
  or log line holds it. It is sealed with its workspace and address in the AAD
  (`_key_aad`) and opens nowhere else.
- AI choices have one writer each in `settings_service`: `configure_privacy` (preset, categories),
  `configure_tasks` (`tasks` and the switch `labels`), `set_paused`. `privacy_label_names` also
  follows the preset (`configure_privacy`) and goes off under `strict` when AI leaves the own
  network (`configure`); `configure` with `off` ends a pause. Each takes the row lock and writes
  one audit row per change.
- `settings_service.applied` is the one place that turns the stored choices into what is asked and
  masked (`send_state` and the letter preview use it); `apps.pipeline.outgoing.prepare` is the one
  builder of a request, for sending and for both previews. The tasks and labels off hold on the
  own network too; the preset does not.
- What sends more to a service on the internet needs a yes with the `fingerprint` of the notice of
  exactly that choice (`previewAiPrivacyChange`, `previewAiSettings`); a yes without one is refused.
  It covers the whole stored choice. Sending less never asks. A notice that says more goes along
  raises `EXTERNAL_NOTICE_VERSION` (4), with a `*_FROM_NOTICE` constant for the new part, which
  stays back under an older agreement. Clearer wording that sends nothing more keeps the version.
- An answer without the summary, the actions or the invoice that was asked is unusable, never
  "none" (the person and label lists may be missing, but without `nieuwe_personen`, or
  without `op_naam_van` when the request listed persons, the autopilot never confirms); what was not asked is dropped before
  validation (`parse_answer`). A new task is off until an admin switches it on: no
  migration adds its code to `tasks`.
- A pause comes before every other check (`provider_for`, `send_state`), and a failure of the
  service during it does not fail the letter: it is read without AI (`Document.ai_kept_reason` `paused`), without a send log row for what did
  not leave, and cannot be read by the AI later. A letter that
  `exclusion` keeps anyway does not say `paused`. `autopilot_in_force` is all off then.
- Right before every `provider.extract` comes `steps._last_check`: it goes only when everything the
  request was made from still holds (`_Reading.still_holds`); else it is made anew once, then
  postponed. What a request is newly made from belongs in `_Reading`. No transaction is open while
  masking or during the call.
- `mask_label_list` keeps a label back that would give a code of the letter away: a value under
  `masked`, under `strict` also a word of any known person's name and a street. Forms of known
  names are made once per pass (`KnownEntities.once`), never per label.
- `listDocumentAiRequests` (whoever may read the letter) shows only requests that left, and no
  counts under `strict`: a count could tell of a sender known from a letter the reader may not see.
  `listAiRequestLog` stays for admins. `send_log.entries` takes the reader (`membership`) and leaves
  out every row that says nothing was sent (`NOT_SENT`; a new outcome is one until decided) about a
  letter outside their `visible_documents`: else an admin searches hidden post with a choice or rule.
- The choices "Nooit naar AI" (`AIExclusion`: person, sender, subject, scan folder) are written only by
  `apps.pipeline.exclusion_settings`, one audit row per change with the kind and never a name; no
  name in a log line or error either. `listAiExclusions` and `setAiExclusion` are for admins and
  session-only; a member learns only `exceptions` (`getAiChoices`). Off needs `confirmed`.
  Every writer of a person's names calls `exclusion_settings.note_names` (an audit row without a name).
- `exclusions.exclusion` is the one decision whether a letter may go. It returns `Kept`: `logged` for
  the send log (never which choice held) and `reason` for the letter only, which never goes to a log.
  It fails closed: a choice that cannot be read or judged raises, never lets the letter go.
- Whom a letter names is judged before the row lock (`NameReader`, `steps._read_names_ahead`): it masks
  the letter. `choice_rules`, `initials` and `subjects` stay pure and linear-time. Raise
  `SUBJECTS_VERSION` when a word list changes; the measured numbers in PRIVACY never go up without
  letters nobody tuned on.
- The web saves the preset, the categories and the tasks only through `useAgreedSave`
  (`web/src/components/ai-agreement.tsx`); the service form uses its general form `useAgreement`.
  A save sends only the pressed switch, or is built from a fresh read, never from the cache.
- No new dependency without a line in `docs/DECISIONS.md`.
- The install is the one-container file `deploy/brievie/docker-compose.yml` (one `brievie`
  service with PostgreSQL 18 inside; image `deploy/Dockerfile.brievie`, `BRIEVIE_LAYOUT=one`,
  `BRIEVIE_COMPOSE_REVISION` 3; spec S 12.1). It is the only form: the nine-service stack, the
  two-container file and the `./brievie` wrapper are gone (`tests/test_one_release.py`,
  `test_no_legacy_form_left`). Every secret is a file: a
  secret setting `X` also reads `X_FILE` (`apps.common.secrets`; `X` wins). The keys live in
  one vault (volume `secrets` at `/vault`, root only; the split between processes is uids
  and modes inside one container, so an escape or a `run-as` bug exposes all of it, see SECURITY.md)
  and each process gets only its own files
  in memory under `/run/brievie/keys/<process>` (the keeper no master key, the api no
  superuser or owner password, the parser, caddy and publish none); a new process needs a key
  list and an env list (`deploy/brievie/env/<process>`) or a test fails.
- `entry` (`apps.installer.entry`) checks `BRIEVIE_COMPOSE_REVISION` against
  `gate.ACCEPTED_REVISIONS` before it makes a key or changes an owner; then the key step (in a
  child without sockets), the check as `init`, the emergency back-up as `keeper`, the
  ownership pass, the old-key wipe, and only then s6. A refusal or a failed start leaves the
  container up and idle with the reason in its log, never restarting (`entry.idle_forever`
  when s6 cannot start). `init` (`manage.py prepare_server`) runs the version gate
  (`apps.updates.gate`) before the database, the volumes' owners or the old key copies change;
  in the image the key step runs before it and may only give the vault to root (the roles of
  the database have no password: PostgreSQL's passwords stay dormant files in the vault).
- In the image only `apps.installer.placement` writes the key copies under
  `/run/brievie/keys`; only `apps.installer.ownership` re-owns the volumes' trees (`PLAN`, at
  every start and after a one-off; never `/backup`, `/scan` or `/run/backup-secrets`), apart
  from the restore, which hands what it restored to `ownership.owner_of` (`backup.restore`),
  and `placement.secure_vault`, which gives the vault to root; only
  `apps.installer.legacy_keys` removes the old key copies of the nine-service form (last in a
  start, from a complete vault). One-off commands are the closed list of
  `apps.installer.oneoff` (`restore_install`, `import-keys`, `manage`, `database --release`, `ownership`).
- PostgreSQL is inside the container and has no network port: a unix socket in
  `/run/postgresql` (`999:db`, mode 2750, made by `entry`) that only group `db` can open
  (`parser`, `caddy` and `publish` get `EACCES`). **The peer map**
  `deploy/brievie/postgres/pg_ident.conf` says who connects as which role by uid: `api`,
  `worker` and `intake` as `brievie_app`; `keeper` as `brievie_app` and `brievie_backup`;
  `init` as owner, backup and superuser; `root` and `postgres` only in one-offs. No URL holds a
  password and no process may ask for another role; change a role of a process only in that
  file, with its test.
- **The lock.** Every Brievie PostgreSQL (the s6 service, the start-step server, a one-off's
  server) takes `flock` on `/var/lib/postgresql/brievie.lock` and the postmaster and its
  backends keep it, so two servers never share a directory (`database_in_use`;
  `old_database_running` for a stale `postmaster.pid` of another kind). **The claim**, one include
  line in the volume's `postgresql.conf`, keeps a stock `postgres:18` off the data; it is written
  only after the gate, the back-up and the ownership pass, and only `database --release` removes
  it. A refusal at the volume's file facts (`apps.installer.database_server.judge_volume`) runs
  before any PostgreSQL starts and changes nothing.
- **Only `apps.installer.database_server` starts, stops or claims PostgreSQL** (and judges the
  volume before it does). `entry` runs a start-step server for the check, the emergency
  back-up and the ownership pass and stops it (fast shutdown) on every way out, a `SIGTERM`
  included; the s6 service starts the postmaster through `run-as`, which calls the same lock.
  The marker `database-initialised` (backup-config) is written by this start's `initdb` and by
  `claim_step`, after the gate; never on a refused start. An empty `PGDATA` next to the marker
  or a document is `database_missing`; only `restore_install` may make a new cluster then.
- Management commands on a running server go through `brievie-manage`, which refuses before
  `ready` and accepts only `manage_exec.COMMANDS`, each as the uid of the process whose role it
  needs, with every capability dropped. `restore_install`, `import-keys`, `manage`,
  `database --release` and `ownership` are one-offs with Brievie stopped. SELFHOST lists the same
  commands (`tests/test_one_docs.py`).
- A PostgreSQL minor reaches a user only through a Brievie release: the pin in
  `deploy/Dockerfile.brievie` moves in a release, by hand or by the patch bot (spec S 13.2,
  SELFHOST section 26). The bot's tag is only for a merged pull request whose diff the guard
  accepts, and only when `main` is the last release; `.github/CODEOWNERS` names the maintainer
  for `/.github/` and `/.trivyignore.yaml` only.
- Every parse of a stranger's file goes through `apps.intake.sandbox`; in the image
  that is the `parser` process (no key, no group, `apps.common.nosocket` filter, fails
  closed). There the api binds no TCP port: a unix socket only Caddy's uid opens, and it
  believes Caddy's headers only from that uid (`SO_PEERCRED`).
- The move FROM 0.6.0 stays (`data_without_keys`, `import-keys`, `BRIEVIE_ADOPT_VERSION`,
  `ownership --legacy`, placement for nine-service vaults): `deploy/release.json` says
  `min_upgrade_from` 0.6.0, so an older install gets `jump_too_large` and goes to 0.6.0 first.
  Development (`make dev`) uses `deploy/docker-compose.dev.yml` and `tools/dev/`, not an install.
- Apps of phase 1c: `people` (persons, name matching), `labels`, `rules` (engine, executor,
  presets) and `tasks`; `documents.organise` and `documents.suggestions` order post.
- Only `apps.documents.organise` adds or removes a document's labels and addressees (it
  writes the history).
- A label or addressee proposal is a `DocumentSuggestion`; nothing automatic repeats a
  dismissed one.
- The AI autopilot (`auto_organise`, `auto_confirm`; both off by default) is switched on only by
  `apps.pipeline.settings_service.configure_autopilot` (only the switches that are sent change):
  admin, AI not `off`, `acknowledged` when a switch goes on, one audit row per changed switch. `configure` switches both off
  (audited) when AI goes off, the mode changes (external <-> local), or consent is granted
  for another address; another model in the same mode at the same address keeps them.
  Confirming needs the tasks `actions`, `payment` and `persons` (`CONFIRM_TASKS`):
  `configure_tasks` switches `auto_confirm` off (audited) when one goes off, it stays off when
  they come back, and the pipeline also checks the tasks of the request itself.
  `BRIEVIE_AI_AUTOPILOT_ALLOWED=false` stops it server-wide, also where a switch is stored
  as on.
- Every endpoint of `apps.pipeline.api` is session-only (`auth=session_auth`: a device token gets 401), except the
  reads `getAiStatus`, `getAiAutopilot` and `listAiSuppliers`.
- Automatic changes have no actor and are marked: `DocumentLabel`/`DocumentAddressee`
  `automatic`, `Document.confirmed_by_ai`, `Task.created_by_ai`, history origin `ai` or
  `name_match`. Never record a user for what nobody did.
- The pipeline applies only on a `processing` document under its row lock and reads
  `autopilot_in_force` at that moment. Nothing automatic happens (no apply, no confirm,
  whatever the switches) when processing failed or the organise step (`organise_processed`)
  failed; no confirm when applying failed; no confirm while the letter has an open
  duplicate pair (`duplicates.has_open_pair`) or the duplicate check failed.
- `apps.pipeline.autopilot.decide_confirmation` and `mentions_term` stay pure: no database.
  `mentions_term` blocks rather than guesses (linear-time regexes). A letter without at least
  one task that has a deadline is never confirmed (the hard rule). A letter is confirmed
  only when every term it names is the deadline of a task (`_leaves_a_term`): a term without
  a printed day ("binnen 14 dagen", "per omgaande") always stops it, a term with a day needs
  a task on that day, and a letter with an action without a deadline may name no term, no
  appointment and no other day in the future. An invoice due date
  needs a payment action, and every payment a deadline.
- The autopilot applies `ai` picks from `AUTO_APPLY_FROM`, `name_match` picks from
  `PRESELECT_FROM`, and a rule's label proposal (history origin `rule_autopilot`) only
  when `rule_labels_to_apply` names it: the rule holds on settled facts alone
  (`apps.rules.engine.holds_on_settled`: letterhead, confirmed sender and type, labels and
  persons on the letter; never an open proposal or the AI's guess), or the AI's own pick
  of that label has `ai_confidence` >= `AUTO_APPLY_FROM`. None when a matching rule's
  label was dismissed on the letter, more than `RULE_LABELS_MAX` qualify, or the admin
  agreed to a notice older than `RULE_LABELS_FROM_NOTICE`. Never a rule's addressee
  proposal. An `ai` pick of a person only when its quote names that person (`quote_names`).
- A person's confirm with `sets_organisation` clears `automatic` on the links that stay; the
  autopilot's change (`ai`, `name_match`, `rule_autopilot`) is then no longer undoable.
  Hand edits leave the flag alone.
- Raise `AUTOPILOT_NOTICE_VERSION` when the autopilot notice promises more; a switch
  agreed to under an older version reports `notice_outdated` and keeps the older scope.
- The rules engine (`apps.rules.engine`) stays pure: no Django import.
- No Redis, no Celery, no Node runtime container. Background jobs: Procrastinate, in an
  app's `jobs.py`; a job takes ids only and enters `workspace_context` itself, in short
  transactions (none open during an external call).
- Text is BSN-masked (`apps.common.privacy.mask_bsns`) before it is stored, logged or sent
  to an AI service. Document files are sealed (`apps.common.crypto`) before they touch disk.
- A field added to an existing API schema has a default (never newly required; the
  contract test compares with the snapshots in `RELEASED`: `backend/tests/fixtures/openapi_1b.json`,
  `openapi_1c.json` and one per release from `openapi_0_10_2.json` on; CONTRIBUTING "After a release").
- Nullable fields in API schemas are primitives only, and nullable inputs have a default
  (the iOS generator needs both); the contract test forbids `anyOf`.
- Apps of phase 1d part A: `audit` (the log), `accounts` (sessions, resets, notices, account
  state), `devices` (pairing, proof, expiry) and `workspaces` (members, invitations).
- `apps.audit.services.record()` is the only writer of audit rows. It takes only a code of
  the closed list and the value keys that code allows, and a name only for people, devices,
  invitations and workspaces; a label, rule, document, export or session is an id.
  `brievie_app` may not UPDATE or DELETE audit rows or `AIConsentEvent` (a migration
  REVOKE, tested as that role); old rows go only through the purge functions.
- `apps.accounts.sessions.start_session` is the only sign-in path (the only caller of
  Django's `login`); a web session without a `UserSession` row is signed out.
- Only `apps.accounts.signin` calls `start_session`: `begin_sign_in` for every way in
  (password, setup, invitation, reset, later SSO) and `complete_sign_in` after the second
  step. `start_session` refuses a sign-in without a `SecondFactorPassed` (made only by
  `apps.accounts.second_factor`) where the account has a factor or must have one by now. A
  pending step lives in the anonymous session (no session before the code), bound to the
  factor and the password; clearing, removing or replacing the factor ends it.
- Second-factor secrets are sealed under a key derived from the master key, recovery codes
  are HMACs under another; neither is ever logged, audited, put in a notice or answered
  again (`Cache-Control: no-store` on the answers that show them). Code checks lock the
  `SecondFactor` row, refuse a used step and count per account (doubling lock); every
  password typed again goes through `services.check_own_password` (axes and
  `signin_limits`). With a factor, `createPairingCode` needs a session that passed the code, an admin
  clears another's factor only from such a session, and `reauthenticate` asks the code too.
- Endpoints that administer people (members, invitations, roles, accounts, sessions or
  devices of others, workspace settings, the log, exports, linking a person to a member)
  use `auth=session_auth`: a device token gets 401. A response that carries a secret once
  sets `Cache-Control: no-store`.
- On the public route (`apps.access.route.is_public_route`; unknown or missing is public) a
  password sign-in needs a confirmed factor: `login` and `verify_password` treat the right
  password of an account without one exactly as a wrong one (same 401, same counting);
  setup, a new account by invitation, a reset link and `reauthenticate` answer 403
  `second_factor_needed_outside` before any write; `begin_sign_in` refuses as the last wall.
  A web session counts there only when it passed the second step (`session_allowed`).
- Every password check of a sign-in path (`login`, `verify_password`) goes through
  `apps.accounts.signin_limits` (per-account slow-down) as well as axes. `createPairingCode`
  needs a session that signed in or called `reauthenticate` within 15 minutes, and every
  paired device leaves the owner a `device_paired` notice.
- Text is BSN-masked with `apps.common.privacy`; keep it linear-time (bounded quantifiers,
  no nesting, one pass over the label windows) and add every new missed form as a test.
- Only `apps.workspaces.members` changes a role or removes a membership (under the
  workspace's membership lock); only `apps.accounts.account_state` switches an account off or
  changes server-admin rights after setup (under `lock_active_server_admins`).
- Export files are made, read and removed only through the guarded functions in
  `apps/documents/export_files.py`.
- A member-facing read of documents starts from `apps.documents.visibility.visible_documents`
  (the one place that says which letters a member may see).
- Every member read or change of a duplicate pair starts from
  `apps.documents.duplicates.visible_pairs` (both letters through `visible_documents`); a
  merge never changes who sees a letter (409 `duplicate_visibility_differs`), trashes only
  through `trash.move_to_trash(reason="duplicate")`, and completes a twin task only when
  `complete_twin_tasks` is true (through `tasks.services.complete_task`). Detection runs only
  on arrival, as the system through the pipeline.
- A trashed letter (`Document.trashed_at`) is out of every read: through the seam, and off it
  every query filters `models.LIVE` (the policies do not know the trash). The trash itself is
  read only through `visibility.trashed_documents(membership)` (the same rights as the seam);
  a letter the member may not see answers as a missing one (`document_not_found`). A future
  agenda or reminder reads tasks through `apps.tasks.services` and so inherits the filter.
- Trash, restore, purge-now and empty go through `apps.documents.trash` as the caller;
  `apps.documents.purge` is the trash's only system caller and purges only under
  `backup_lock`. Only `apps/documents/page_files.py` removes a letter's page files, and it
  refuses on its own (all paths judged first, the storage root judged, no links followed);
  its tests make and remove files only under `tmp_path`. `DocumentStorage.delete` is for the
  upload rollback only. A retention term hooks in at `apps.documents.retention.check_removal`.
- Brievie never logs, audits or echoes a search term, nor puts it in a URL or an error
  message (PostgreSQL logs no failing statement, only an error's own message can quote a value; see PRIVACY). A BSN, also with
  other separators, the literal `[BSN]` and the words "bsn"/"burgerservicenummer" are removed
  from the term before use. Search is `POST searchDocuments`, never a `q` on a `GET`.
- "Mijn taken" is derived, never stored: `apps.tasks.services.my_tasks`/`count_my_tasks`
  run as the member under the task policy. `apps.tasks.mine` stays pure: no database.
- A task is given only to a member who can read its letter (`apps.tasks.assignment`).
  Every writer that narrows sight of a letter calls
  `tasks.assignment.release_unseeing_assignees` (or `release_member`);
  `tests/test_task_release_callers.py` lists them.
- Only `apps.tasks.letter_sync` writes `Document.task_open_count`, `task_wait_until`,
  `task_overdue_from`; every task writer calls `sync` under the letter's row lock (lock order:
  own membership, the letter, then the task; `tasks.services.get_for_update`). A letter's
  status (`new`, `open`, `waiting`, `handled`) and the marker `overdue` are derived
  (`apps.tasks.letter_state`, pure), never stored, and nothing happens when a date passes.
  The status "Nieuw" (not checked yet) is not "ongelezen" (per person). Status and counts
  start at `visible_documents`; `letter_handled`/`letter_reopened` lines have no actor
  except "Brief afhandelen". "Wacht op reactie" is shared (`Task.waiting_until`); "uitgesteld"
  (`TaskSnooze`) is personal, own rows only, in no history or audit log.
- Tests first for logic. Conventional commits.
