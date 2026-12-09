# Host "Export, integration and intake" Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A reader exports everything they may see in an open, documented form; an admin connects Paperless-ngx and a signed webhook; a member forwards a letter by mail; Brievie fetches PDFs from one mailbox; an admin applies a rule to chosen letters.

**Architecture:** One guarded way out (`apps.common.outbound`, consent per address in `apps.integrations`, write-only secrets, an outbox `OutboundDelivery` retried by Procrastinate) used by every outgoing call, run by a new s6 process `courier` (uid 10008, queues `outbound` and `mail`). Mail MIME is split by the parser (new op `mail`); attachments take `create_document_from_file`. Rules gain the action `send_to`.

**Tech Stack:** Python 3.13, Django 6.1, Django Ninja, Procrastinate, httpx/httpcore, stdlib `imaplib`/`smtplib`/`email`/`hmac`, React 19 + Lingui. No new Python or npm package.

**Spec:** `docs/superpowers/specs/2026-12-09-export-integratie-inname-design.md`, cited "S 5.2". The owner's answers to B1–B12 win over the spec; until they are given, build only Tasks 1 and 2.

## Global Constraints

- Everything in `CLAUDE.md`; in particular: RLS forced on every new workspace table, `ApiError` with Dutch + English, `session_auth` and closed on the public route for every endpoint of S 12, audit only through `record()` with codes from the closed list, no secret in any response after it is set, no address, subject or body in logs.
- Never run `docker`, `make test` or `pytest` on the owner's Mac. Backend tests and every Docker proof run in CI; locally only `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict`, and `pnpm lint`/`pnpm typecheck`/`pnpm test` in `web/`.
- Exact values (copy): uid `courier` 10008, groups `data`, `parse`, `db`; queues `outbound`, `mail`; `timeout-kill` 10000. Retry delays 1, 5, 15, 60, 240 minutes, then 12 h (6 attempts). Response read cap 64 KiB; connect 5 s; call 60 s. Max 10 integrations; a manual rule run waits (next batch +5 min) at 200 waiting deliveries per integration, an automatic one is refused `queue_full` at 1000; 100 mail senders, 50 fixed recipients, 20 messages and 25 MB per mail round, 10 attachments, forwards 20/member/hour and 100/workspace/hour, `runRuleOnDocuments` 1–500 ids. Webhook signature `t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>`, window 5 minutes. AAD prefixes `paperless-secret-v1|`, `webhook-secret-v1|`, `mail-secret-v1|`, `mail-recipient-v1|`.
- Each slice adds its DECISIONS entry and GLOSSARY lines (S 21) in the same PR.

## Review Focus

1. An admin enters `https://127.0.0.1:8443`, the container's own address, `http://169.254.169.254`, a name that resolves to loopback on the second lookup. Expected: `address_refused` / `refused_address`, no connection. Tests: Task 3 `test_judge_address_table`, `outbound-pin`.
2. A letter is made private after a rule queued its Paperless delivery. Expected: `skipped` with `no_longer_allowed`. Test: Task 5 `test_private_after_queue_is_skipped`.
3. A mail with a forged `Authentication-Results` below the provider's own. Expected: refused `sender_unknown`. Test: Task 7 `test_forged_lower_header_ignored`, `mail-proof`.
4. A token, secret or password in any response, log line or audit row. Expected: none. Test: Task 3 `test_no_secret_leaves`.

## File Map

- `backend/apps/documents/export.py`, `export_schema.json` (new): export version 3.
- `backend/apps/rules/` (`engine.py`, `definition.py`, `executor.py`, `services.py`, `jobs.py`, `api.py`, `schemas.py`): `send_to`, `runRuleOnDocuments`, the throttle.
- `backend/apps/common/outbound.py` (new): `judge_address`, the pinned client.
- `backend/apps/integrations/` (new app): `models.py` (`Integration`, `OutboundConsentEvent`, `OutboundDelivery`), `settings_service.py` (the only consent writer), `deliveries.py`, `paperless.py`, `webhook.py`, `jobs.py` (queue `outbound`), `api.py`, `schemas.py`, migrations (REVOKE).
- `backend/apps/mail/` (new app): `models.py` (`MailAccount`, `MailSender`, `MailRecipient`, `MailMessage`), `imap.py`, `smtp.py`, `forward.py`, `jobs.py` (queue `mail`), `api.py`, `schemas.py`.
- `backend/apps/parser/server.py`, `client.py`: op `mail`.
- `backend/apps/audit/codes.py`, `backend/apps/documents/models.py` (event kinds, origin `mail`), `backend/apps/workspaces/models.py` (`forward_free_address`).
- `deploy/brievie/ids`, `backend/apps/common/ids.py`, `deploy/brievie/s6-rc.d/courier/`, `deploy/brievie/user-bundles.d/`, `deploy/Dockerfile.brievie`: the `courier` process.
- `.github/workflows/ci.yml`: `outbound-pin`, `paperless-proof`, `mail-proof`, `one-stack` additions.
- `web/src/routes/`: `integrations.tsx` (Koppelingen), `mail-settings.tsx`, `rule-editor.tsx`, `document.tsx`; catalogues `nl`/`en`.
- `docs/DECISIONS.md`, `docs/GLOSSARY.md`, `docs/SELFHOST.md`, `docs/api/openapi.json`.

## Tasks

### Task 1: Export version 3 (slice 1, S 6)

Files: `backend/apps/documents/export.py`, `backend/apps/documents/export_schema.json` (new; the same file copied to `docs/api/brievie-export.schema.json`); tests `backend/tests/test_export_v3.py`.

- [ ] Test first: no `jsonschema` package is added. The test reads `export_schema.json` and checks a written export against it with a small walker in the test file that knows only the keywords the schema uses (`type`, `properties`, `required`, `items`); the schema stays within those keywords.
- [ ] Originals: `originals/<id>.<ext>`, opened sealed one at a time, SHA-256 checked (mismatch fails the export with `original_damaged`); `original` object in JSON; estimate adds `original_size`.
- [ ] `brievie-index.csv` with BOM, `;`, formula escaping; `label_refs`, task `id`/`assigned_to`, top-level `labels` and `people`; `version: 3`.
- [ ] LEESMIJ lines (nl + en).
- [ ] Leak tests: scope `mine` and `all` hold no letter the reader may not read (extend `test_leak_export.py`).

### Task 2: Rule on chosen letters (slice 2, S 8.2)

Files: `apps/rules/services.py`, `apps/rules/jobs.py`, `apps/rules/api.py`, `apps/rules/schemas.py`, `apps/audit/codes.py`, `web/src/routes/rule-editor.tsx`.

- [ ] Tests: ids the starter may not see are not touched; own documents and `processing` skipped; 501 ids → 422 `too_many_documents`; inactive → 409; audit `rule_run` with `count`.
- [ ] Job `apply_rule_to_documents(workspace_id, rule_id, user_id, document_ids)` in batches of 50, priority -1, re-reads the rule per batch.
- [ ] Web: ticks on the test result, "Toepassen op N gekozen brieven"; strings nl/en.
- [ ] `make openapi`, `pnpm gen:api`; access gate lists `runRuleOnDocuments` as closed.

### Task 3: Outbound base (slice 3, S 5)

Files: `apps/common/outbound.py` (new), `apps/integrations/` (new app: models, settings_service, deliveries, jobs), `deploy/brievie/ids`, `apps/common/ids.py`, `deploy/brievie/s6-rc.d/courier/`, user bundle, stop lists, `deploy/Dockerfile.brievie`, `.github/workflows/ci.yml` (`outbound-pin`, `one-stack` additions).

- [ ] Gate first: CI job `outbound-pin` proves the pinned-IP transport keeps SNI and verifies the name. If it fails, stop and report; do not weaken the pin.
- [ ] `judge_address` pure, table-tested (S 5.2 list).
- [ ] Models `Integration`, `OutboundConsentEvent` (REVOKE migration, tested as `brievie_app`), `OutboundDelivery` (key to the document; purge; 30-day sweep).
- [ ] `settings_service.configure` the only writer of consent (grep test).
- [ ] `deliver` job skeleton with the S 5.6 checks and the no-open-transaction assertion; retry policy; stalled-job retry.
- [ ] `courier` s6 service, uid and groups checked in `one-stack`.
- [ ] DECISIONS: httpcore direct import and pin.

### Task 4: Webhook and `send_to` (slice 4, S 7.3, S 8.1)

- [ ] Engine: action `send_to` (pure); definition: automatic only, active integration of the workspace.
- [ ] Executor: delivery only for `confirmed` and `manual`; skipped on a confirm with `confirmed_by_ai` (autopilot) and for private letters; history `sent_to` on success. Test `test_autopilot_confirm_sends_nothing`.
- [ ] Throttle: `apply_rule_batch` / `apply_rule_to_documents` defer their next batch by 5 minutes while an integration they feed has 200 waiting deliveries.
- [ ] Webhook sender: body, headers, signature vector test, 2xx success.
- [ ] Endpoints of S 12 for integrations; secret once with `no-store`; renew.
- [ ] Web: Instellingen → Koppelingen; rule action picker.
- [ ] SELFHOST: n8n example with signature check.

### Task 5: Paperless (slice 5, S 7.2)

- [ ] CI job `paperless-proof` first: record the real answers for name filters, create rights and duplicates in DECISIONS; adapt the client to them.
- [ ] Client: lookup/create correspondent, type, tags; `post_document`; `confirm_paperless` polling; failure codes.
- [ ] `sendDocument` with `private_confirmed`; `listDocumentDeliveries`; letter page menu and status line.
- [ ] Test `test_private_after_queue_is_skipped`.

### Task 6: Mail account and forwarding (slice 6, S 9.1, S 10)

- [ ] `apps.mail` models `MailAccount`, `MailRecipient`; `forward_free_address` setting with Thuis/Zakelijk defaults.
- [ ] SMTP sender over the guard (TLS, STARTTLS, plain only with tick); delivery kind `mail`; sealed typed address.
- [ ] `forwardDocument`: visibility, limits, size, history `forwarded`, audit `document_forwarded`.
- [ ] Web: Instellingen → Mail (SMTP part), fixed recipients, letter dialog.

### Task 7: Mail intake (slice 7, S 9.2–9.3; only after B5, B6, B8, B13 and the validation)

- [ ] Parser op `mail` with limits; fuzz-style tests on malformed MIME.
- [ ] `MailSender`, `MailMessage`; `fetch_mail` round; DMARC header check with `trusted_authserv_id` set only from the admin's test mail with its one-time code; `client_id` uuid5; MOVE/COPY filing; refusals list.
- [ ] History origin `mail`; preset addressee through `organise`.
- [ ] CI job `mail-proof`.
- [ ] Web: Mail page intake part; Inbox empty-state lines (S 9.4).

## Order and coordination

Tasks 1 and 2 are independent and can be built now. Task 3 gates 4–7. Task 7 waits for the owner's B5, B6, B8, B13 and the user conversations of spec S 20.
