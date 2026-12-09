# Host "From letter to done" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On every confirmed letter one card answers "Wat moet je doen?": explanation, tasks with the source of each date, payment details to copy (and later a QR code), the objection term, the retention date and notes. Around it: a heads-up N days before a deadline (web, iPhone, calendar link), retention defaults, compound words in search, and a nightly storage check.

**Architecture:** Everything date-related is derived on read (`apps.tasks.alerts`, pure); the server sends nothing and writes nothing when a date passes. The new workspace table `DocumentNote` has forced RLS that follows the letter; `CalendarFeed` is a server-level table found by token hash, like `Invitation`. Payment details live on the `pay` task, the IBAN sealed with the workspace key. The objection term is one rule in a typed table (`apps.tasks.nl_terms`). Retention stays on the one hook `apps.documents.retention.check_removal`. Search gets a second, app-written tsvector of compound parts. The storage check is a budgeted nightly worker job.

**Tech Stack:** Python 3.13, Django 6.1, Django Ninja, Procrastinate, PostgreSQL 18, React 19 + Lingui, `qrcode.react` (existing). No new Python or npm package.

**Spec:** `docs/superpowers/specs/2026-12-09-termijnen-uitleg-betalen-design.md`, cited as "S 5.2" and so on. Read "Besluiten voor Stijn" first: a task that depends on an open B-decision waits for the owner's answer (marked per task).

## Global Constraints

From `CLAUDE.md` (quoted where exact):

- "No new dependency without a line in `docs/DECISIONS.md`." This plan adds none; the EPC QR on the web uses `qrcode.react`, the ICS writer and the compound splitter are our own code.
- "Every workspace content table: `workspace_id` (subclass `WorkspaceModel`) and RLS enabled **and forced**." Applies to `DocumentNote`. `CalendarFeed` holds no letter content and is a server-level table like `Invitation` (S 5.2).
- "Every non-2xx body: `{"code": "<snake_case>", "message": "<Dutch sentence>"}` via `apps.common.errors.ApiError`." The error codes are exactly S 14.
- "A field added to an existing API schema has a default"; "Nullable fields in API schemas are primitives only"; the contract test forbids `anyOf`.
- "No document content, tokens, passwords or BSNs in logs." Also no note text, IBAN, payment reference, search term or feed token.
- "Text is BSN-masked (`apps.common.privacy.mask_bsns`) before it is stored": notes, the consequence, payee and reference.
- "`apps.audit.services.record()` is the only writer of audit rows" with codes from the closed list: add exactly the codes of S 13.
- "Endpoints that administer people ... use `auth=session_auth`": the calendar link management is session-only (S 5.2); `getCalendarFeed` is `auth=None`.
- "A member-facing read of documents starts from `apps.documents.visibility.visible_documents`" and "A trashed letter ... is out of every read": notes, the payment comparison, the retention filter and the storage report obey it.
- "`apps.pipeline.autopilot.decide_confirmation` and `mentions_term` stay pure" and unchanged: the autopilot never confirms a calculated deadline and never writes payment details.
- "Only `apps.documents.organise` adds or removes a document's labels": the retention update on a new label is called from `organise`, not beside it.
- "Tests first for logic. Conventional commits." Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

From the environment:

- **Never run `docker`, `make test` or `pytest` on the owner's Mac.** Backend tests run in CI (`backend-tests`); a step that says "Run" means push and read the job. Locally only `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict`, and in `web/` `pnpm lint`, `pnpm typecheck`, `pnpm test`.
- Work only in a clone under the scratchpad, never in the live install folder.
- `visibility-perf` stays green and its limits are never raised.

## Review Focus

- The calendar link: token hash only, uniform 404, route rule (S 5.3), revocation on every session-ending path.
- Notes RLS: a member who cannot see the letter learns nothing (list, detail, count, search, export, merge).
- Payment: IBAN sealed at rest, digest comparison only under the member's sight, autopilot never writes.
- Nothing date-driven writes state (grep for new periodic jobs: only `check_storage` and the parts backfill, neither depends on a date passing).

## File Map

| File | New / changed | Task |
|---|---|---|
| `backend/apps/tasks/alerts.py` | new, pure | 2 |
| `backend/apps/accounts/models.py` (`User.alert_days`), `schemas.py`, `api.py` | changed | 2 |
| `backend/apps/tasks/schemas.py` (`alert_due`, `deadline_rule`, payment fields) | changed | 2, 4, 5 |
| `web/src/routes/tasks.tsx`, `web/src/routes/my-post.tsx`, `web/src/routes/settings.tsx` | changed | 2 |
| `web/src/components/action-card.tsx` | new | 3 |
| `backend/apps/tasks/nl_terms.py`, `backend/apps/documents/review.py` | new / changed | 4 |
| `backend/apps/pipeline/schema.py`, `prompts/extract_nl.txt`, `validation.py` | changed | 5, 6 |
| `backend/apps/documents/payment.py` | new, pure | 5 |
| `backend/apps/documents/models.py` (`DocumentNote`, retention, parts, check columns) | changed | 6, 7, 8, 9, 11 |
| `backend/apps/documents/notes.py` | new (service) | 7 |
| `backend/apps/documents/retention.py`, `trash.py`, `organise.py` | changed | 8 |
| `backend/apps/workspaces/models.py`, `backend/apps/labels/models.py` (`retention_years`) | changed | 8 |
| `backend/apps/documents/compounds.py`, `compounds_nl.py`, `search.py` | new / changed | 9 |
| `backend/apps/tasks/ics.py`, `backend/apps/tasks/calendar_feed.py` | new | 10 |
| `backend/apps/documents/integrity.py`, `jobs.py` | new / changed | 11 |
| `docs/GLOSSARY.md`, `docs/DECISIONS.md`, `docs/PRIVACY.md`, `docs/SPEC.md` | changed | 1 and each task |

## Tasks

### Task 1: Glossary, DECISIONS and the search measurement (slice 0)

- [ ] Add the words of S 4 to both tables of `docs/GLOSSARY.md`.
- [ ] DECISIONS: one entry "2026-12: From letter to done" listing the owner's answers to B1..B15 (filled in as they come) and mijn keuzes (S 7 rule as a typed table instead of YAML; S 11 option D; S 8.2 sealed IBAN with digest).
- [ ] CI measurement only (no product code): in the search performance job, add a throwaway `parts_vector` column on the 10,000-letter fixture, fill it with a stub splitter, and time the exact searches with `search_vector @@ q OR parts_vector @@ q`. Record the numbers in DECISIONS. Gate: exact searches under 100 ms, gated lists under 250 ms. If red, stop Task 9 and report.

### Task 2: Heads-up (slice 1; waits for B4, B15)

- [ ] Tests first: `alerts.alert_due(deadline, today, alert_days)` and `next_alert` (each lead, overdue stays due, no deadline, empty set).
- [ ] `User.alert_days` (small-int array, default `[7, 2, 0]`, check: subset of {0,1,2,3,7,14}, at most 4). `getMe` gains `alert_days: list[int] = []` and `has_alert_setting: bool = False` (a new server always sends true; S 5.1); `updateMyAlerts` (session or device) with 422 `alert_days_invalid`.
- [ ] `TaskItemOut.alert_due: bool = False`, computed in `my_tasks` for part `mine` only; false for waiting and snoozed tasks.
- [ ] Web: group "Binnenkort" on Mijn taken, one line on Mijn post, a setting under Instellingen, Jouw account. Lingui strings nl + en.
- [ ] Run: CI `backend-tests`, web tests. Commit `feat(tasks): heads-up days before a deadline`.
- [ ] iOS (in `Brievie_ios`, separate PR): `ReminderPlanner` reads `alert_days` when present.

### Task 3: The card with existing data (slice 2)

- [ ] `getDocument` gains `retain_until_source: str = ""` (set in Task 8; empty until then).
- [ ] Web `ActionCard`: summary with "Uitleg door AI", tasks with the date source line and "Waar staat dit?", "Bewaren tot" with its source. Accessibility: no colour alone, VoiceOver order, largest text wraps.
- [ ] Tests by role (Vitest). Commit `feat(web): what to do card on a letter`.

### Task 4: Objection term (slice 3; waits for B9)

- [ ] Tests first: `nl_terms.RULES["awb_6_7"]`, `objection_deadline(letter_date, today)` (None without date, future date, or end in the past); the bezwaar text matcher is linear-time (bounded, a 100,000-character input test).
- [ ] Review proposal: a `decision`/`assessment` letter naming bezwaar without an in-document `object` deadline gets the calculated proposal with `deadline_rule`.
- [ ] Confirm input: `deadline_source="calculated"` only with `deadline_rule="awb_6_7"`; server recomputes; 422 `deadline_rule_mismatch`. DECISIONS line lifting the 1b restriction for this rule only.
- [ ] Prove the autopilot still refuses such a letter (existing `decide_confirmation` test extended, function untouched).
- [ ] Card block "Bezwaar" with the sentence of S 7. Commit `feat(tasks): objection term as a calculated proposal`.

### Task 5: Payment details (slice 4; waits for B8)

- [ ] Tests first (`payment.py`, pure): IBAN normalise and mod-97; 16-digit reference check digit (builder finds and cites the published algorithm; if none can be confirmed, accept any 16 digits and record that); more-than-one-IBAN and incasso detection; `epc_payload` byte fixture; `mask_bsns` keeps every printed IBAN and reference form (new tests in the privacy suite).
- [ ] Extraction schema: `factuur.iban`, `begunstigde`, `betalingskenmerk` with `bron`; validation (quote in text, checks); new `Extraction.Field` values. Run the AI trial set with each provider's strict output before merge.
- [ ] `Task.payee_name`, `payment_reference`, `iban_sealed`, `iban_digest`; a derived key for the digest (`crypto` helper like `derive_recovery_code_key`, workspace id in the info). Never logged.
- [ ] Confirm input fields (defaulted) and `confirmTaskPayment`; 422 `iban_invalid`, `payment_reference_invalid`, `payment_not_on_pay_task`. The autopilot path writes none of them (test).
- [ ] IBAN comparison per sender under the member's sight: `iban_check: str = ""` (`seen`, `first`, `differs`).
- [ ] Card block "Betalen" with copy buttons and the warnings of S 8.3; no QR yet. Commit `feat(tasks): payment details to copy`.

### Task 6: QR code and consequence (slices 4b and 5; 4b waits for B7's bank test, 5 for B13)

- [ ] `payment_qr: str = ""` on the task answer, only for confirmed details; web renders with `qrcode.react` behind "Toon QR-code"; with `iban_check=differs` one extra tap.
- [ ] `gevolg` in the schema; shown only with a literal quote; `Document.consequence`, `consequence_quote`; the autopilot never confirms it (test). Commit per slice.

### Task 7: Notes (slices 6 and 6b; waits for B10, B11)

- [ ] Model `DocumentNote` with forced RLS (policy follows the letter; insert non-viewer; update author; delete author or admin who sees the letter). Migration tested as `brievie_app`.
- [ ] Service `notes.py` (`transaction.atomic`, BSN mask, 2,000 limit), history `note_added`/`note_removed` without text, API four operations, `getDocument.notes`.
- [ ] Merge moves notes; export includes them; purge cascades. Leak suite: `test_leak_notes.py`.
- [ ] Search: per-word `EXISTS` on the note's vector (6b). Commit per slice.

### Task 8: Retention defaults (slice 7; waits for B1, B2, B3)

- [ ] Tests first: `retention.default_until(letter_date, confirmed_on, years)`; max of label and workspace years; never shortens; `check_removal` allows the purge of a duplicate whose kept twin is retained as long or longer.
- [ ] Raise `AUTOPILOT_NOTICE_VERSION` with the sentence of S 9.1; an older agreement keeps the older scope (no default on automatic confirms; test). Defaults skip types `information` and `other` (test).
- [ ] `Workspace.retention_years`, `Label.retention_years`, `Document.retain_until_source`; set at confirm and on a label added through `organise`; history origin `system`; audit codes for the settings and the backfill run.
- [ ] Start-set label "Woning" / "Onroerend goed" for new workspaces; admin settings with the bookkeeper sentence; "Ook toepassen op bestaande brieven" job (batches, as the system, one audit row with the count).
- [ ] Archive filter "Bewaartermijn voorbij"; the trash sentence with the first date. Commit `feat(documents): retention defaults`.

### Task 9: Compound words (slice 8; waits for Task 1 green, B12)

- [ ] Tests first: `compounds.parts` per list word, linking letters, worst-case linear time.
- [ ] `compounds_nl.py` (the list; a short header says how to add a word).
- [ ] `Document.search_parts`, `parts_vector`, GIN index in a non-atomic migration; written with `ocr_text`/`summary`/`sender`/`title`; backfill job with `queueing_lock`.
- [ ] `search.py`: the OR per word, weight D. Search tests and the CI search measurement. Commit `feat(search): find parts of compound words`.

### Task 10: Calendar link (slice 9; waits for B5, B6)

- [ ] Tests first: `ics.render` (escaping, folding, CRLF, all-day, VALARM per lead, nothing but type/sender/description).
- [ ] `CalendarFeed` (server-level, `BaseModel`, lookup by `token_hash` as `invitations._usable`); management operations with the recent-sign-in and second-factor rules; notice and audit codes; revocation in every session-ending path with a list test.
- [ ] `getCalendarFeed`: throttle, uniform 404, route rule, `my_tasks` as the member, headers. A logging filter on the console handler redacts the token segment of `/calendar/` paths (`django.request` logs 4xx paths); `caplog` test for 404, 429 and 500. Contract test for the non-JSON answer (S 5.2).
- [ ] Settings page "Agenda" with the certificate and alarm sentences. e2e feed check in CI. Commit `feat(tasks): private calendar link`.

### Task 11: Storage check (slice 10; waits for B14)

- [ ] Tests first (under `tmp_path`): flipped byte, missing file, symlink, hash mismatch, purge during the run, budget stop and resume.
- [ ] `integrity.py`, the job (worker; confirm the worker holds the master key and say so in DECISIONS), the columns, `StorageCheckRound`.
- [ ] Report: Back-ups block (server admin), workspace settings list (visible letters plus a hidden count), the damaged-page sentence on the letter. Counts-only log line. Commit `feat(documents): nightly storage check`.

## Order and coordination

Task 1 first. Then 2 and 3 in parallel (different files), then 4, 5 (and 6), 7, 8 in any order that the owner's answers allow, then 9 (after the measurement), 10, 11. iOS follows each host task from the regenerated client in `Brievie_ios`. Each task is one pull request against `main`, CI green before review.
