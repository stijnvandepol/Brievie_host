# Host "Toegang tot je post" (helpers, looking along, substitutes) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person gives one member sight of the post on their name ("toegang tot je post"), at level *meekijken* (`see`) or *helpen* (`handle`), until an end date that the database enforces at the second it passes. A *hulp* is a member who sees only what was given. A *vervanger* is the `handle` preset with an end date. Every step is audited. After a restore, every grant pauses. A server admin can make a workspace in the web. The mailroom gets a validation slice only, with no code.

**Architecture:** One new workspace table, `people_postgrant`, under forced RLS. One new arm inside `brievie_my_post_ids(uid)`, with the end as a predicate (`ends_at > pg_catalog.now()`), so every policy, the seam `visible_documents`, `member_filter()`, `viewers()` and the preview inherit it without a second copy. Two new SQL functions that no policy uses, `brievie_own_post_ids(uid)` and `brievie_handle_post_ids(uid)`, answer "may edit" and "sees it only through someone's grant" in one query each, failing closed. The service is `apps/people/post_grants.py`. A job, `record_ended_grants`, keeps the books (audit, notices, releases) and never decides sight.

**Tech Stack:** Python 3.13, Django 6.1, django-ninja, Procrastinate, PostgreSQL 18, React + Lingui + Vitest (`web/`). No new Python or npm package.

**Spec:** `docs/superpowers/specs/2026-12-09-hulp-meekijken-postkamer-design.md`, cited as "S 4.3" and so on. Neighbours: the rights design `2026-11-19-zichtbaarheid-postkamer-inrichting-design.md` ("R S 4.1"), `2026-11-21-mensen-en-accounts-design.md` ("M"), `2026-11-21-mijn-taken-design.md` ("MT"), and the plan `2026-11-20-host-wie-ziet-wat.md` ("PW"), whose test files this plan extends.

**Decisions.** Stijn answered B1 to B13 *ja* on 2026-12-09, each exactly as recommended in S 16, and the "mijn keuze" items stand. So R43 is withdrawn (B1) and R40 changes (B12). The words are Meekijken, Helpen, Hulp and Vervanger (B2). "Namens" is a mention, not a level (B3). A hulp is never in arm 1 or arm 4 (B4). An end date is required for a hulp (at most 12 months) and for a vervanger (at most 90 days) (B5). Private post goes in only by the person's own tick, with the password typed again (B6), and never by an admin, care post included (B7). An admin never sets a vervanger for a person with an account (B8). A hulp creates the account at home or over the VPN (B9). Nothing seen through a grant goes to the phone's calendar or widget (B10). The mailroom is validated first (B11). Grants pause after a restore (B13).

## Global Constraints

From `CLAUDE.md` (quoted where exact):

- "Every table: UUID `id`, `created_at`, `updated_at`. Every workspace content table: `workspace_id` (subclass `WorkspaceModel`) and RLS enabled **and forced**." `PostGrant` is a `WorkspaceModel`.
- "A member-facing read of documents starts from `apps.documents.visibility.visible_documents`." The grant is an arm of the policy itself. No task adds a second query for "letters through a grant".
- "Every writer that narrows sight of a letter calls `tasks.assignment.release_unseeing_assignees` (or `release_member`); `tests/test_task_release_callers.py` lists them." This covers the grant service (end, lower level, private ticked off) and the job.
- "`apps.audit.services.record()` is the only writer of audit rows. It takes only a code of the closed list and the value keys that code allows, and a name only for people, devices, invitations and workspaces." Grant rows name the person (target) and the receiver (value `member`), never a letter, sender, subject or label.
- "Endpoints that administer people ... use `auth=session_auth`: a device token gets 401." This covers `previewPostGrant`, `createPostGrant`, `updatePostGrant` and `createWorkspace`. `listPostGrants` and `endPostGrant` take session or device (S 6).
- "Every mutating service function is wrapped in `transaction.atomic`." "Thin endpoints: validate, call one function in the app's `services.py`, return." The endpoints call `apps.people.post_grants`, re-exported from `apps.people.services` if the app's convention needs it.
- "Every non-2xx body: `{"code": ..., "message": "<Dutch sentence>"}` via `apps.common.errors.ApiError`." Error codes are exactly those of S 6, plus the slice-local `grant_level_unavailable` (P10).
- "A field added to an existing API schema has a default ... the contract test compares with `backend/tests/fixtures/openapi_1b.json` and `openapi_1c.json`." "Nullable fields in API schemas are primitives only, and nullable inputs have a default; the contract test forbids `anyOf`."
- "No document content, tokens, passwords or BSNs in logs." No grant log line holds a name, a letter id with a person, or a reason text (S 9, last row).
- "Text goes to an external AI service only with a recorded consent": untouched. A grant never changes what the AI sees.
- "No new dependency without a line in `docs/DECISIONS.md`": none is added.
- User-facing text is Dutch B1 first, then English. In the backend that goes through `gettext` (`cd backend && uv run python manage.py update_messages`, which is what `make messages` runs; fill `msgstr`, run it again for the `.mo`), in the web through Lingui `t` (`pnpm extract`). Terms come from `docs/GLOSSARY.md`, which gains S 17's lines in Task 1.
- "Tests first for logic. Conventional commits." Every commit ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

From the environment:

- **Never run `docker`, `make dev`, `make test`, `make migrate` or `pytest` on the owner's Mac, and never touch `/Users/stijnvandepol/Documents/GitHub/Brievie_host` (the live test server install).** Work in a clone under the scratchpad. Backend tests need PostgreSQL, so they run in CI. A step that says "Run" means: push, then read the named job with `gh pr checks <n>` in bounded stretches. Known flake: a runner port 443 "address already in use" gets `gh run rerun <id> --failed`. Locally you may run `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict` and, in `web/`, `pnpm lint`, `pnpm typecheck` and `pnpm test`.
- After every API change: write `docs/api/openapi.json` with what `make openapi` runs, `cd backend && uv run python manage.py export_openapi`, then `cd web && pnpm gen:api`, and commit both generated files with the change (as in the mijn-taken plan). `backend-static` checks it with `export_openapi --check`. If the command needs a database on the Mac, stop and ask the orchestrator; never hand-edit the schema.
- **`visibility-perf` stays green and its limits are never raised** (R S 4.9.5: median ≤ 250 ms, preview count ≤ 2 s). If the grant arm breaks it, change the query or add an index, never the limits.

Exact values. Copy them; do not recompute:

- Levels `see`, `handle`. Origins `person`, `admin`. End reasons `person`, `grantee`, `admin`, `expired`, `member_removed`, `person_deleted`, `person_activated`. Suspension reason `restore`.
- Longest end: a hulp 365 days, a vervanger 90 days, from the moment of giving or renewing. Between full members `ends_at` may be null (B5).
- The ending-soon notice goes out 3 days before `ends_at`. The bookkeeping job runs every 15 minutes. The reauthentication window is `REAUTHENTICATION_WINDOW` (15 minutes, `apps/accounts/sessions.py`); read it, do not copy the number.
- Reader reasons `grant_see`, `grant_handle`. Event kind `share_expired`.
- Audit codes `post_grant_created`, `post_grant_changed`, `post_grant_ended`, `post_grant_suspended`, with the value keys of S 7 only.
- Notice codes `post_grant_received`, `post_grant_given`, `post_grant_ending`, `post_grant_ended`, with values `person`, `member`, `level`, `until` only.

## Review Focus

1. **A grant whose end passed, with the job not run.** Expected: every read path of S 11's first bullet leaves the letter out or answers 404, also private letters through reader rows and an expired share. Tests: Task 6 `test_expired_grant_closed_everywhere_without_job` and Task 24 `test_expired_share_closed_without_job`.
2. **A full member with a `handle` grant (a vervanger) who shares a colleague's letter with themselves, makes it public, moves it to their own name or trashes it.** Expected: 403 `grant_not_allowed` on each, through `only_through_grant`, not through the hulp's endpoint gate. Tests: Task 4 and Task 12.
3. **A hulp in a Thuis workspace with "Iedereen ziet alle post" and "Beheerders lezen alle post" on.** Expected: arm 1 and arm 4 are false in SQL. The hulp sees only granted, shared and own-scanned letters, and every endpoint without `helpers=True` answers 403. Tests: Task 21 and Task 22.
4. **A revoked hulp's next request**, with the device token still valid. Expected: 404 on every letter, absent from every list, `listWorkspaces` unchanged until removal, removal gives 404 `workspace_not_found`. Test: Task 25.
5. **A restore of a back-up made while a since-ended grant was active.** Expected: the grant comes back suspended and closed in SQL before any service starts. A 0.7.0 dump without `people_postgrant` restores. Tests: Task 17.

## Plan rulings

Calls the spec leaves open or that the given slice order forces. Each one gets a `docs/DECISIONS.md` line in the task named.

- **P1. Read-only enforcement ships with the first slice (Task 4), not with `handle`.** Today `can_edit` means "can read, and not only through emergency". A `see` grant shipped alone would otherwise let the receiver edit, share with themselves, make the letter public and trash it. So `brievie_own_post_ids`, `only_through_grant`, `grant_read_only` and `grant_not_allowed` land in slice G. Slice V adds only `brievie_handle_post_ids` and the allowed writes.
- **P2. The three core audit codes ship with the service (Task 5).** The spec requires every step audited (G1), so a grant never exists without its row. Slice A (Tasks 15–16) completes the rest: `post_grant_suspended`, the notices and the no-content proof. The invitation `helper` key lands with slice H (Task 23).
- **P3. The calendar.** The phone's calendar is filled from `listTasks` (see `tests/test_leak_calendar.py`); there is no server-built feed. So B10 can only be held by the app. Slice G adds `through_grant` to `TaskOut` and `TaskItemOut`. The iOS rule (I-3) must ship **before slice H** is released. Until then, a full member's grant task may reach an old app's calendar. That is accepted for slice G, where both sides are household members.
- **P4. The audit of the restore pause is written after the fact.** `apps.backup.restore.close_interrupted_runs` runs as raw psycopg right after `pg_restore`, before any service starts, and only `record()` may write audit rows. So the restore step sets only `suspended_at` and `suspended_reason`. The bookkeeping job then writes `post_grant_suspended` and the notices for every suspended grant that has `suspension_recorded = false`.
- **P5. The module is `apps/people/post_grants.py`.** `apps.documents.visibility.record_grant` already exists and means something else (an `access_granted` history line on private letters). It keeps its name; the new code never says "record_grant".
- **P6. Care post follows S 4.5 and B7, not the last cell of S 9's third row.** A Zorg letter that someone scanned is private, so an admin-made grant does not show it to a hulp. The dialog names this. The S 9 cell ("care letters ... are not private") is corrected in Task 1.
- **P7. The `recompute` change, comparing `(user, reason, expires_at)` and updating a moved end, lands in slice H (Task 24, shares with an end date).** Slice H comes before slice P (private post), which reuses it.
- **P8. Renewing a suspended grant is `updatePostGrant` with the preview again.** A suspended grant counts as "higher" (S 6: a longer end or a higher level needs the preview). There is no extra operation.
- **P9. Order of slices.** As the orchestrator set: G (grant model and expiry), W (web), iOS notes, V (substitute), A (audit codes), R (post-restore pause), WS (workspace in the web). Slices H (hulp) and P (private post) are in the spec's build order but not in that list. They come last, after WS. H is gated on the H0 conversations and on iOS I-3. A and R do not depend on H or P: the helper-specific audit key and notice move into H's own invitation task. So the pause after a restore ships with the first grants, not after validation.
- **P10. One slice-local error code.** `grant_level_unavailable` (422, "Dit kan nog niet.") refuses `handle` until slice V and `includes_private` until slice P, so a slice never half-supports a level. It is not in S 6. Task 12 removes it for `handle` and Task 27 for private post. After slice P no caller is left, and the code is deleted.

## CI

No new CI job (S 11). Each task names the existing job it needs:

- `backend-tests` (in `.github/workflows/ci.yml`): every backend test. **CI-only by necessity**: the RLS proofs run as `brievie_app` against PostgreSQL, so they cannot run on the Mac.
- `backend-static`: ruff, mypy, the OpenAPI contract.
- `web`: Vitest, Biome, tsc, the catalogue check.
- `visibility-perf` (its own workflow, `.github/workflows/visibility-perf.yml`; it starts on changes to `visibility_sql.py`, `visibility.py`, `people/services.py` and any migration): the 100,000-letter measurement.
- `one-restore` (in `ci.yml`): a real restore in the container.

Tasks whose security proof only exists in CI are marked **[CI proof]**.

## File Map

- Create:
  - `backend/apps/people/post_grants.py`: the service.
  - `backend/apps/people/jobs.py` (new; `people` has no jobs module yet): `record_ended_grants`, registered the way the other apps' `jobs.py` are.
  - Migrations: `backend/apps/people/migrations/0007_postgrant.py`; `backend/apps/workspaces/migrations/0011_visibility_grants.py`, which depends on people 0007; later ones per slice.
- Modify:
  - `backend/apps/workspaces/visibility_sql.py`, `visibility_rules.py`, `policy_text.py`, `deps.py`, `models.py`, `services.py`, `api.py`, `schemas.py`.
  - `backend/apps/documents/visibility.py`, `models.py`, `member_export.py`, `api.py`, `schemas.py`, `trash.py`, `jobs.py`.
  - `backend/apps/tasks/schemas.py`, `services.py`.
  - `backend/apps/people/models.py`, `api.py`, `schemas.py`, `services.py`, `accounts.py`.
  - `backend/apps/audit/codes.py` (plus an audit migration per change of choices), `backend/apps/accounts/models.py` (`AccountNotice.Code`).
  - `backend/apps/backup/restore.py`.
- Tests:
  - New: `backend/tests/test_post_grants_*.py`.
  - Extended: `test_visibility_sql.py`, `test_visibility_rules.py`, `test_visibility_transitions.py` (+ `visibility_transitions.py`), `test_visibility_seams.py`, `test_visibility_viewers.py`, `test_policy_text_truth.py`, `test_task_release_callers.py`, `test_leak_calendar.py`, `test_leak_export.py`, `test_visibility_old_clients.py`, `test_openapi_contract.py`, `backend/tests/perf/**`.
- Web:
  - `web/src/routes/post-access.tsx` ("Wie kan mijn post zien?"), `people.tsx`, `people-detail.tsx`, `invitation.tsx`, `document.tsx`, `my-post.tsx`, `tasks.tsx`, `root.tsx` (menu), the server page.
  - A new `web/src/components/grant-dialog.tsx`.
  - `web/src/locales/{nl,en}/messages.po`, `web/src/api/schema.d.ts`.
- Docs: `docs/DECISIONS.md`, `docs/GLOSSARY.md`, `docs/SPEC.md` (S 4 and S 18), `docs/PRIVACY.md`, `CLAUDE.md`, `docs/api/openapi.json`, `CHANGELOG.md`.

---

## Validation (no code; gates slice H and the mailroom)

### V1: H0, five to ten conversations about helping (before slice H ships)

Not a code task. Owner or orchestrator; the result is a note in `.superpowers/` and, if it changes a ruling, a spec correction before Task 21.

- [ ] **Who:**
  - 3 regelaars or mantelzorgers;
  - 2 bewindvoerders or budget coaches;
  - 2 offices about a vervanger.
- [ ] **Show on paper** the dialog of S 8.1 ("Iemand toegang geven") and the "Wie kan mijn post zien?" block.
- [ ] **Script outline:**
  1. Who handles whose post today, and how does that person know what the helper saw?
  2. Should access stop by itself? After how long? Who renews it?
  3. Which letters must a bewindvoerder never see? Is "privé" the right line?
  4. Is "Anne namens Mama" in the history enough, or must something leave the house in the person's name (the B3 trigger)?
  5. For offices: is a vervanger set by the person enough, or must an admin set one during illness (B8)?
- [ ] **Stopping criteria for slice H** (the orchestrator decides):
  - if 2 or more of the bewindvoerders or coaches say they would not use a helper account without a feature that slice H leaves out, rework the spec first;
  - if offices say B8 blocks them, reopen B8 before slice V's web task.
  Slices G, W and V do not wait for V1 (S 15: meekijken at home is low risk and was asked for).

### V2: P0, the mailroom (B11; no code is planned)

The mailroom is not planned for code. Slice P1 (S 13.2) is planned only after P0 says yes, in a plan of its own.

- [ ] **Who:**
  - 2–3 small offices (accountancy, law, a GP practice);
  - 2 healthcare or care organisations;
  - 1–2 post rooms of municipalities or housing corporations;
  - 1 bewind or budget office.
  One hour each, at their desk, while the post comes in.
- [ ] **Script outline** (S 13.1):
  1. Who opens what today, what is never opened, and is there a written rule?
  2. How does an addressee learn post is waiting, and how long does it lie there?
  3. What happens to post for someone absent, someone who left, or an unknown name?
  4. What would stop you using an envelope scan: time per envelope, a works council, the privacy officer, the employees?
  5. Who would pay, and what do you pay now (PostNL Digitale postbus from € 15 a month)?
- [ ] **Kill criteria** (stop part B when any holds, S 13.1):
  - fewer than 3 of the organisations keep closed envelopes apart today;
  - registering takes them more than 20 seconds per envelope in a paper trial;
  - the privacy officer of 2 or more says no to an envelope photo.
- [ ] **Jurist, one hour:**
  - May an employer photograph the outside of a personally addressed envelope?
  - How long may the photo be kept?
  - Does "Persoonlijk" change that?
  - Does a bewindvoerder's post room differ?
  No claim in the product or on the site before the answer.
- [ ] **Optional paper trial** with today's Brievie: two weeks at one office.
  - The desk scans the envelope front as a letter for the addressee, in an Organisatie workspace with AI off.
  - Measure the time per envelope and whether addressees react.
  - It is a probe, not a product.
- [ ] **Result:** a go or no-go note for P1, written to `.superpowers/`. No code task follows from this plan.

---

## Slice G: the grant and its end, in the database (H1 backend, level `see` between full members)

Ships alone: after slice G and W, a person can let a full member look along, read-only, until a date.

### Task 1: Docs first: decisions, glossary, spec corrections

**Files:**
- Modify: `docs/DECISIONS.md`, `docs/GLOSSARY.md`, `docs/superpowers/specs/2026-12-09-hulp-meekijken-postkamer-design.md`
- Test: the existing docs and term checks (`backend-tests`)

- [ ] **Step 1:** Add a section "2026-12: Toegang tot je post" to DECISIONS:
  - B1–B13 answered *ja*, one line each;
  - R43 withdrawn;
  - R40 changed, to be filled in by Task 20;
  - rulings P1–P9;
  - "no new runtime dependency".
- [ ] **Step 2:** Add S 17's glossary lines (toegang tot je post, meekijken, helpen, hulp, vervanger, namens), with the English interface words View, Help, Helper, Substitute, for.
- [ ] **Step 3:** In the spec:
  - remove "No plan yet" from the header and point to this plan;
  - correct S 9 row 3's last cell per P6;
  - move the `can_edit` / `only_through_grant` items of S 15 row H2 to H1 per P1.
- [ ] **Step 4: Run** `backend-tests`, for the docs checks. Expected: PASS.
- [ ] **Step 5: Commit:** `docs: decisions and glossary for toegang tot je post`.

### Task 2: `PostGrant`, its policy and its constraints

**Files:**
- Modify: `backend/apps/people/models.py`
- Create: `backend/apps/people/migrations/0007_postgrant.py`
- Test: `backend/tests/test_post_grants_model.py`

**Interfaces:**
- Produces: `PostGrant(WorkspaceModel)`. Fields:
  - `person` (FK `Person`, `CASCADE`), `grantee` (FK user, `CASCADE`);
  - `level` (`Level.SEE`, `Level.HANDLE`), `includes_private` (bool, default false);
  - `ends_at` (nullable), `granted_by` (FK user, `SET_NULL`), `granted_by_name`;
  - `origin` (`Origin.PERSON`, `Origin.ADMIN`);
  - `ended_at`, `end_reason` (blank allowed);
  - `suspended_at`, `suspended_reason`, `suspension_recorded` (bool, default true).
  Constraints:
  - a partial unique index on `(person, grantee)` where `ended_at IS NULL`;
  - check: `level IN ('see','handle')`;
  - check: `ended_at IS NULL OR end_reason <> ''`.
- Produces: RLS enabled and forced. A restrictive select policy: the system, or `grantee_id = actor`, or the person's `user_id = actor`, or the actor is an admin of the workspace. Writes: the system only (the service enters `system_actor()` for writes, as `visibility.record_grant` does).
- Produces: an index on `(grantee_id) WHERE ended_at IS NULL AND suspended_at IS NULL`, for the SQL arm.

- [ ] **Step 1: Write the failing tests:**
  - `test_postgrant_has_base_fields_and_workspace`;
  - `test_rls_forced_on_postgrant` (as `brievie_app`);
  - `test_grantee_reads_own_rows_only`;
  - `test_person_reads_grants_on_own_name`;
  - `test_admin_reads_all_grants`;
  - `test_other_member_reads_none`;
  - `test_second_open_grant_same_pair_refused`;
  - `test_ended_grant_allows_new_one`;
  - `test_app_role_cannot_write_postgrant_directly`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement** the model and the migration (`rls` helpers, as people 0005).
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(people): the post grant table under forced RLS`.

### Task 3: The grant arm in SQL, with the end as a predicate

**Files:**
- Modify: `backend/apps/workspaces/visibility_sql.py`
- Create: `backend/apps/workspaces/migrations/0011_visibility_grants.py` (depends on `("people", "0007_postgrant")` and `0010`)
- Test: `backend/tests/test_visibility_sql.py`, `backend/tests/test_visibility_grant_sql.py` (new)

**Interfaces:**
- Produces: `_MY_POST_IDS_0009` (today's `_MY_POST_IDS`, frozen for `0009` as `_MY_POST_IDS_0007` was frozen for `0007`), and `managed_post_functions_sql()` rendering the frozen text.
- Produces: `_MY_POST_IDS` with the grant arm of S 5 (`ended_at IS NULL AND suspended_at IS NULL AND (ends_at IS NULL OR ends_at > pg_catalog.now())`).
- Produces: `_OWN_POST_IDS`, the function `public.brievie_own_post_ids(uid uuid) RETURNS uuid[]`, whose body is today's, with the same attributes. No policy uses it.
- Produces: `grant_functions_sql() -> list[str]` and `grant_functions_reverse_sql() -> list[str]` (`CREATE OR REPLACE`; same signature, no new overload).
- Produces: `document_condition(*, user, sees_all, my_ids, sorts, covered, table=..., reader_reasons_excluded: tuple[str, ...] = ())`. `my_ids` is already a parameter; the new keyword adds `AND r.reason <> ALL(...)` to the reader arm, so Task 4 can render the policy's own condition with another `my_ids` and without some reasons. With the default, `POLICY_CONDITION` renders byte for byte as today.

- [ ] **Step 1: Write the failing tests:**
  - `test_my_post_ids_has_one_signature` (`pg_proc` shows one overload);
  - `test_grant_arm_gives_person_ids_of_active_grant`;
  - `test_ended_grant_gives_nothing`;
  - `test_suspended_grant_gives_nothing`;
  - `test_grant_past_ends_at_gives_nothing_without_job` (`ends_at` written in the past as the system; `pg_catalog.now()` is the transaction start, so the test does not mock a clock);
  - `test_own_post_ids_has_no_grant_arm`;
  - `test_default_condition_text_unchanged` (render equals the pre-change text fixture);
  - `test_0009_text_frozen`;
  - `test_grant_never_covers_person` (`brievie_covered_post_ids` unchanged);
  - `test_migration_changes_no_sight` (S 12: the transition test on a migrated copy; with no grant, every member's sight equals the pre-migration sight).
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement** the migration (`RunSQL` forward and reverse, freezing as 0009 did).
- [ ] **Step 4: Run** `backend-tests` and `visibility-perf`. Expected: PASS, limits unchanged. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(workspaces): a grant is an arm of my post, ending by itself`.

### Task 4: Read-only by default: `can_edit` and `only_through_grant` (P1)

**Files:**
- Modify: `backend/apps/documents/visibility.py`, `backend/apps/documents/api.py` (the never-actions), `backend/apps/documents/trash.py`, `backend/apps/documents/services.py` (addressee change, AI retry)
- Test: `backend/tests/test_post_grants_edit.py`

**Interfaces:**
- Produces: `visibility.can_edit(document, user) -> bool`. It keeps its signature. It answers with the policy condition rendered with `my_ids := brievie_own_post_ids(uid)` (in slice V: `brievie_handle_post_ids`) and without reader reasons `grant_see`, `emergency`. One query, `False` on any database error.
- Produces: `visibility.only_through_grant(document) -> bool`. It is true when the full condition holds and the condition with `my_ids := brievie_own_post_ids(uid)`, without `grant_see`, `grant_handle` and `emergency`, does not.
- Produces: `visibility.require_not_through_grant(document) -> None`. It raises `ApiError(403, "grant_not_allowed", _("Dit mag je niet doen met toegang van een ander."))`.
- Produces: `require_editable` raising `ApiError(403, "grant_read_only", _("Je mag deze brief alleen bekijken."))` when the letter is readable only through a grant.
- Consumes: Task 3's `document_condition` fragments.

- [ ] **Step 1: Write the failing tests**, each as a member with a `see` grant (created as the system; the service comes in Task 5):
  - `test_see_grant_reads_letter`;
  - `test_see_grant_every_write_403_grant_read_only` (parametrised over the confirm, label, task and page operations);
  - `test_see_grant_never_actions_403_grant_not_allowed` (share, share with self, private, public, addressees, trash, purge, AI retry, export choice);
  - `test_member_who_sees_by_switches_keeps_rights` (Iedereen on: the grant changes nothing);
  - `test_can_edit_fails_closed_on_error`;
  - `test_only_through_emergency_unchanged`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement.** Every never-action calls `require_not_through_grant` before its first write, next to its `require_editable`.
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(documents): a letter seen through a grant is read-only and cannot be passed on`.

### Task 5: The service: give, change, end; the three core audit codes (P2)

**Files:**
- Create: `backend/apps/people/post_grants.py`
- Modify: `backend/apps/audit/codes.py` (+ the audit migration that alters choices), `backend/apps/people/services.py` (re-export if needed)
- Test: `backend/tests/test_post_grants_service.py`, `backend/tests/test_audit_record.py` (extend)

**Interfaces:**
- Produces:
  - `preview(*, workspace, person, grantee, level, ends_at, includes_private, actor) -> GrantPreview` (`categories`, `letter_count`, `private_count`, `token`);
  - `give(*, workspace, person, grantee, level, ends_at, includes_private, confirmed, preview_token, actor, request) -> PostGrant`;
  - `change(grant, *, level, ends_at, confirmed, preview_token, actor) -> PostGrant`;
  - `end(grant, *, reason, actor) -> None`;
  - `active_for(person) -> QuerySet[PostGrant]`.
  Every function is atomic.
- Produces: the audit codes `POST_GRANT_CREATED`, `POST_GRANT_CHANGED` and `POST_GRANT_ENDED`, with `ALLOWED_VALUES` exactly as S 7, all seven end reasons included (the cascades of Tasks 8 and 17 use them). Target kind `person`, named.
- Produces, in slice G: giver = the person (signed in, linked to `person`); receiver = a full member; level `see` only: 422 `grant_level_unavailable` for `handle` until slice V and for `includes_private` until slice P (P10).
- Errors:
  - `cannot_grant_self` 409;
  - `grant_exists` 409 ("Anne heeft al toegang; wijzig die.");
  - `grant_on_department` 409;
  - `grant_too_long` 422;
  - `confirmation_required`, `preview_outdated` (as R S 4.4);
  - `member_not_found` 404;
  - `grant_not_found` 404 (also for a grant the caller may not see).
- Narrowing: `end` and a lower level call `release_unseeing_assignees` for the grantee.

- [ ] **Step 1: Write the failing tests:**
  - `test_person_gives_see_grant`;
  - `test_cannot_grant_self`;
  - `test_grant_on_department_refused`;
  - `test_second_grant_409_grant_exists`;
  - `test_preview_required_and_outdated`;
  - `test_shorten_end_needs_no_preview`;
  - `test_longer_end_needs_preview`;
  - `test_person_receiver_and_admin_may_end`;
  - `test_other_member_404_grant_not_found`;
  - `test_end_releases_assignees`;
  - `test_each_step_one_audit_row_with_allowed_keys`;
  - `test_audit_row_holds_no_letter_data`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement**, and add the service to `tests/test_task_release_callers.py`'s list.
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(people): give, change and end a post grant, audited`.

### Task 6: The expiry proof on every read path **[CI proof]**

**Files:**
- Test: `backend/tests/test_post_grants_expiry.py` (new), `backend/tests/test_visibility_seams.py` (extend)

- [ ] **Step 1: Write the tests.** A grant is given, letters are seen, then `ends_at` is set in the past as the system and the job is **not** run. The next request leaves the letter out or answers 404 on:
  - the list, the counts and the letter;
  - pages and the original file;
  - history and search;
  - Mijn post, Mijn taken and `listTasks`;
  - duplicates (`visible_pairs`);
  - `viewers()` and `viewer_reasons()`.
  Name: `test_expired_grant_closed_everywhere_without_job`, parametrised by path.
  - Also `test_suspended_grant_closed_everywhere`.
  - `test_visibility_seams.py` gains the grant arm in its enumeration, so a new read path that skips the seam fails.
- [ ] **Step 2: Run** `backend-tests`. Expected: PASS on the Task 3 arm. A failure means a path skips the seam: fix the path, never the test.
- [ ] **Step 3: Commit:** `test(visibility): a grant past its end is closed on every path without the job`.

### Task 7: The mirrors and the transition table

**Files:**
- Modify: `backend/apps/workspaces/visibility_rules.py`, `backend/apps/workspaces/policy_text.py`, `backend/apps/documents/visibility.py` (`viewer_reasons`)
- Test: `backend/tests/test_visibility_rules.py`, `test_visibility_transitions.py` + `visibility_transitions.py`, `test_policy_text_truth.py`, `test_visibility_viewers.py`

**Interfaces:**
- Produces:
  - `MemberFacts.granted_ids: frozenset[UUID] = frozenset()`;
  - `_my_post_ids` including them;
  - `sight_categories` with category `grant:<person>` (`grant_category(person_id) -> str`, and `split_category` knows it);
  - `diff` reporting a gain or loss by grant.
- Produces: `viewer_reasons` line "Mama gaf toegang tot 12 januari" (no end: "Mama gaf toegang"), through `gettext` with the date formatted per language.

- [ ] **Step 1: Write the failing tests:**
  - the S 4.4 transition table gains rows: grant given, changed, ended, expired;
  - `expected_sight` equals the policy for every actor (the existing comparison, now with grants);
  - `test_policy_text_names_grants`;
  - `test_viewer_reasons_grant_line`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(workspaces): the pure mirror knows grants`.

### Task 8: The bookkeeping job and the cascades of slice G

**Files:**
- Create: `backend/apps/people/jobs.py`
- Modify: `backend/apps/documents/visibility.py` (`forget_member`), `backend/apps/people/services.py` (person delete)
- Test: `backend/tests/test_post_grants_job.py`

**Interfaces:**
- Produces: `record_ended_grants(timestamp: int) -> None`, a Procrastinate periodic job every 15 minutes, run as the system. It takes ids only and works in short transactions per workspace. It sets `ended_at` and `end_reason="expired"`, writes `post_grant_ended`, releases assignees and ends the receiver's running member exports. It never changes sight.
- Produces: the nightly `verify_visibility_job` also calls it (S 10, first row).
- Cascades:
  - `forget_member` ends the receiver's grants in the same transaction, recording `member_removed`;
  - deleting a person ends theirs before the delete, recording `person_deleted`.

- [ ] **Step 1: Write the failing tests:**
  - `test_job_records_expired_once`;
  - `test_job_idempotent`;
  - `test_job_does_not_change_sight` (sight before = after);
  - `test_member_removal_ends_grants`;
  - `test_person_delete_ends_grants_before_delete`;
  - `test_job_ends_running_member_export`;
  - `test_release_callers_lists_job`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `backend-tests`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(people): record ended grants every quarter hour`.

### Task 9: Exports, performance and the API

**Files:**
- Modify:
  - `backend/apps/documents/member_export.py`;
  - `backend/apps/people/api.py`, `schemas.py`;
  - `backend/apps/tasks/schemas.py`, `services.py`;
  - `backend/tests/perf/**`;
  - `docs/api/openapi.json`, `web/src/api/schema.d.ts`.
- Test: `backend/tests/test_post_grants_api.py`, `test_leak_export.py`, `test_leak_calendar.py`, `test_openapi_contract.py`, `test_ci_visibility_perf_job.py`

**Interfaces:**
- Produces the operations of S 6. In this slice:
  - `listPostGrants` (session or device);
  - `previewPostGrant`, `createPostGrant`, `updatePostGrant` (`auth=session_auth`);
  - `endPostGrant` (session or device).
  Every operation has a typed schema, a camelCase `operation_id` and `ApiError`s.
- Produces: `PostGrantOut` fields `id`, `person_id`, `person_name`, `grantee_id`, `grantee_name`, `level`, `includes_private: bool = False`, `ends_at: datetime | None = None`, `origin`, `suspended: bool = False`, `last_opened_at: datetime | None = None`. `last_opened_at` comes from `DocumentReadMark.opened_at` and is filled only for the person and admins.
- Produces: `TaskOut.through_grant: bool = False`, `TaskItemOut.through_grant: bool = False` (P3).
- Produces: `member_document_ids` and `admin_document_ids` leave out letters seen only through a grant (as for emergency).
- Perf: 25 grants and 5 future hulpen in the data set (hulpen as plain members until slice H).

- [ ] **Step 1: Write the failing tests:**
  - `test_operations_have_ids_and_auth` (a device gets 401 on the session-only ones);
  - `test_end_from_device_works`;
  - `test_last_opened_only_for_person_and_admin`;
  - `test_member_export_leaves_out_grant_letters`;
  - `test_admin_export_leaves_out_grant_only_letters`;
  - `test_through_grant_on_tasks`;
  - `test_contract_additive` (against `openapi_1b.json` and `openapi_1c.json`; no `anyOf`).
- [ ] **Step 2: Run** `backend-tests`, `backend-static`. Expected: FAIL.
- [ ] **Step 3: Implement**; `export_openapi` per Global Constraints; `pnpm gen:api`.
- [ ] **Step 4: Run** `backend-tests`, `backend-static`, `visibility-perf`. Expected: PASS, limits unchanged. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(people): the post grant API`.

---

## Slice W: web for slice G

### Task 10: "Wie kan mijn post zien?" gains the grant blocks

**Files:**
- Modify: `web/src/routes/post-access.tsx`, `post-access.test.tsx`, `web/src/locales/{nl,en}/messages.po`

- [ ] **Step 1: Write the failing Vitest tests** (queries by role):
  - the block "Toegang die jij gaf" lists one line per grant ("Anne kan je post bekijken tot 12 januari. Laatst geopend: 3 december."), with "Wijzigen" and "Stoppen";
  - the block "Toegang die jij kreeg" has "Ik stop met helpen";
  - stopping asks once, then calls `endPostGrant`;
  - a suspended grant shows "Gepauzeerd na herstel" (rendered when `suspended`; slice R fills it).
- [ ] **Step 2:** `pnpm test`. Expected: FAIL.
- [ ] **Step 3: Implement**, then `pnpm extract` and fill in the English.
- [ ] **Step 4:** `pnpm test`, `pnpm lint`, `pnpm typecheck`, and **Run** `web`. Expected: PASS.
- [ ] **Step 5: Commit:** `feat(web): who can see my post lists given and received access`.

### Task 11: The dialog "Iemand toegang geven" and the letter's sight line

**Files:**
- Create: `web/src/components/grant-dialog.tsx` (+ test)
- Modify: `web/src/routes/post-access.tsx`, `web/src/routes/document.tsx` ("Wie kan deze brief zien?"), `web/src/routes/visibility.tsx` (the shared sight line), catalogues

- [ ] **Step 1: Write the failing tests:**
  - choose a member;
  - the level as two cards (in slice G "Helpen" is shown disabled with "Binnenkort");
  - the end date, with "Geen einddatum" allowed between full members;
  - the preview sentence ("Anne ziet dan 214 brieven op jouw naam, geen privépost.");
  - the button names the effect ("Ja, Anne mag meekijken tot 12 januari");
  - the two-names line ("brieven op naam van Mama, ook als er nog iemand op staat");
  - `preview_outdated` shows the new preview;
  - the letter's sight line shows "Anne, toegang van Mama tot 12 januari".
- [ ] **Step 2–4:** As Task 10.
- [ ] **Step 5: Commit:** `feat(web): give someone access to your post`.

---

## iOS (requirements for `Brievie_ios`; not tasks in this repository)

These go to the iOS plan when that repository is next planned. The host does nothing for them beyond the defaulted fields above. **I-3 must ship before slice H is released** (P3).

- **I-1 (after slice G):** `make sync-api`, then the operations to add to `openapi-generator-config.yaml`: `listPostGrants`, `endPostGrant`. Settings show "Toegang die je gaf" / "Toegang die je kreeg" with "Stoppen". No give or change on the phone (session-only).
- **I-2 (after slice G):** the rules of S 8.3:
  1. a letter that answers 404 leaves every local store at once (list, pages, widget, reminders);
  2. each list sync drops local letters and tasks the server no longer returns;
  3. a workspace gone from `listWorkspaces`, or whose `is_helper` flips, is wiped locally;
  4. pages seen through a grant stay in memory only.
- **I-3 (before slice H ships; B10):** a task with `through_grant` never goes to EventKit or a widget. Local, content-free reminders may stay.
- **I-4 (after slice H):** a hulp's app shows the banner "Je helpt Mama tot 12 januari." and the granted persons as scopes, as the per-person scopes of the post screen do; menus follow `is_helper`.
- **I-5 (after slice V):** the history shows `on_behalf_of_name` ("Anne namens Mama").
- **Not verified:** the app's on-disk cache (S 3). The iOS plan starts by reading it and confirms I-2 against it.

---

## Slice V: helpen and the vervanger (H2)

### Task 12: Level `handle`: what a helper may change

**Files:**
- Modify: `backend/apps/workspaces/visibility_sql.py` (+ `backend/apps/workspaces/migrations/0012_handle_post_ids.py`), `backend/apps/documents/visibility.py`, `backend/apps/people/post_grants.py`
- Test: `backend/tests/test_post_grants_handle.py`, `test_visibility_grant_sql.py`

**Interfaces:**
- Produces: `public.brievie_handle_post_ids(uid uuid) RETURNS uuid[]` (own, managed and departments, plus grants with `level = 'handle'`). No policy uses it.
- `can_edit` now renders with `my_ids := brievie_handle_post_ids(uid)`.
- The `grant_level_unavailable` code from Task 5 is removed for `handle`.
- The role still caps: a `viewer` with `handle` reads only.

- [ ] **Step 1: Write the failing tests:**
  - `test_handle_allows_confirm_labels_tasks_and_scan` (each allowed write of S 4.3);
  - `test_handle_never_actions_403_grant_not_allowed_for_full_member` (Review Focus 2);
  - `test_viewer_with_handle_reads_only`;
  - `test_see_grant_still_read_only`;
  - `test_handle_post_ids_signature_single`.
- [ ] **Step 2: Run** `backend-tests`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `backend-tests`, `visibility-perf`. Expected: PASS. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(documents): a helping grant may handle the letter, never pass it on`.

### Task 13: "Namens" in the history

**Files:**
- Modify: `backend/apps/documents/models.py` (+ migration `0037_event_on_behalf_of.py`), `backend/apps/documents/visibility.py` (`_history`), the history schema (`DocumentEventOut`), `backend/apps/tasks/services.py` (task history lines), `web/src/routes/document.tsx`
- Test: `backend/tests/test_post_grants_on_behalf.py`, `document.test.tsx`

**Interfaces:**
- Produces: `DocumentEvent.on_behalf_of` (nullable FK `Person`, `SET_NULL`) and `on_behalf_of_name` (text, default `""`).
- Produces: `visibility.opened_by_grant(document, user_id) -> Person | None`. It answers per S 4.4's rule: the actor is not an addressee or a manager of one, and a grant covers an addressee; on two, the first by name.
- Produces: `DocumentEventOut.on_behalf_of_name: str = ""`.

- [ ] **Step 1: Write the failing tests:**
  - `test_write_through_grant_sets_on_behalf_of`;
  - `test_actor_stays_the_member`;
  - `test_addressee_actor_gets_no_on_behalf_of`;
  - `test_two_granted_persons_first_by_name`;
  - `test_task_change_line_carries_on_behalf_of`;
  - web: the line reads "Anne namens Mama: taak afgerond".
- [ ] **Step 2–4:** `backend-tests`, `web`; `export_openapi`, `pnpm gen:api`, `pnpm extract`.
- [ ] **Step 5: Commit:** `feat(documents): record who acted on behalf of whom`.

### Task 14: The vervanger preset and Mijn taken grouping

**Files:**
- Modify: `backend/apps/people/models.py` (`PostGrant.preset`, + migration), `backend/apps/people/post_grants.py` (the 90-day cap of B5 for a vervanger; see the Step 1 decision), the grant schemas (`preset: str = ""`), `web/src/components/grant-dialog.tsx`, `web/src/routes/tasks.tsx`, catalogues
- Test: `backend/tests/test_post_grants_service.py` (extend), `grant-dialog.test.tsx`, `tasks.test.tsx`

- [ ] **Step 1: Decide and write a DECISIONS line:** how the server knows "vervanger", for the 90-day cap of B5. My recommendation: a field `PostGrant.preset` (`""`, `substitute`), sent by the dialog. The cap holds when it is set, and the web shows "Vervanger" by it. That needs no guess from the workspace kind.
- [ ] **Step 2: Write the failing tests:**
  - `test_substitute_requires_end_at_most_90_days` (422 `grant_end_required` / `grant_too_long`);
  - dialog: Organisatie preset "Vervanger", helpen, end in two weeks; Thuis preset "Meekijken", no end;
  - Mijn taken groups `through_grant` tasks under "Voor Mama".
- [ ] **Step 3–4:** Implement; `backend-tests`, `web`.
- [ ] **Step 5: Commit:** `feat: the substitute preset and tasks for someone else`.

---

## Slice A: audit codes and notices, completed

### Task 15: `post_grant_suspended` and the no-content proof

**Files:**
- Modify: `backend/apps/audit/codes.py` (+ migration), `backend/apps/people/post_grants.py`, `backend/apps/people/jobs.py`, `backend/apps/documents/visibility.py` (`forget_member`)
- Test: `backend/tests/test_post_grants_audit.py`, `test_audit_record.py`

**Interfaces:**
- Produces:
  - `POST_GRANT_SUSPENDED` (value keys `member`, `reason`), written in Task 17.
- Every code's label is Dutch through `gettext_lazy`, with its English.

- [ ] **Step 1: Write the failing tests:**
  - `test_each_end_reason_written_by_its_cascade` (the reasons of slice G; `person_activated` is tested in Task 23);
  - `test_allowed_values_closed` (an unknown key raises);
  - `test_no_grant_row_holds_sender_subject_label_or_letter_id`, over every grant code.
- [ ] **Step 2–4:** `backend-tests`; `update_messages`.
- [ ] **Step 5: Commit:** `feat(audit): the suspended code, and no letter data in any grant row`.

### Task 16: Notices

**Files:**
- Modify: `backend/apps/accounts/models.py` (`AccountNotice.Code`; migration), `backend/apps/people/post_grants.py`, `backend/apps/people/jobs.py` (the three-days notice), the web notice list, catalogues
- Test: `backend/tests/test_post_grants_notices.py`

**Interfaces:**
- Produces the codes `post_grant_received`, `post_grant_given`, `post_grant_ending` and `post_grant_ended`, with `workspace` set and the values `person`, `member`, `level`, `until` only. Recipients are as S 7: the person learns when an admin gives or changes. The admins' notice when a person gives access to a hulp comes with slice H (Task 23).
- The ending notice is sent once per grant and end date: a new end date sends a new one.

- [ ] **Step 1: Write the failing tests:**
  - `test_received_notice_to_grantee`;
  - `test_person_told_when_admin_grants`;
  - `test_ending_notice_three_days_before_once`;
  - `test_notices_content_free`;
  - `test_notice_only_in_its_workspace`.
- [ ] **Step 2–4:** `backend-tests`, `web`.
- [ ] **Step 5: Commit:** `feat(accounts): notices for given, received and ending access`.

---

## Slice R: pause after a restore (B13)

### Task 17: Suspend in the restore step, record afterwards (P4) **[CI proof]**

**Files:**
- Modify: `backend/apps/backup/restore.py` (`close_interrupted_runs`), `backend/apps/people/jobs.py`, `backend/apps/people/post_grants.py` (renew through `change`, P8)
- Test: `backend/tests/test_post_grants_restore.py`, the `one-restore` job's check script (one assertion added)

**Interfaces:**
- `close_interrupted_runs` runs, in the same transaction:
  - `UPDATE people_postgrant SET suspended_at = now(), suspended_reason = 'restore', suspension_recorded = false WHERE ended_at IS NULL`;
  - only when `to_regclass('public.people_postgrant')` is not null, so a 0.7.0 dump still restores.
  The function returns the count without logging names.
- `record_ended_grants` also writes `post_grant_suspended` (reason `restore`) and notices for every row with `suspension_recorded = false`, then sets it true.
- `change(...)` on a suspended grant needs the preview and confirmation, and clears `suspended_at`.

- [ ] **Step 1: Write the failing tests:**
  - `test_restore_suspends_every_open_grant`;
  - `test_suspended_closed_before_services_start`;
  - `test_dump_without_postgrant_table_restores`;
  - `test_job_records_suspension_once`;
  - `test_renew_needs_preview_and_restores_sight`;
  - `one-restore` asserts that a grant made before the back-up is suspended after the restore.
- [ ] **Step 2–4:** `backend-tests`, `one-restore`.
- [ ] **Step 5: Commit:** `feat(backup): grants pause after a restore`.

### Task 18: The restore checklist and the web state

**Files:**
- Modify: the restore checklist (R28) in `docs/SELFHOST.md` and wherever the web shows it after a restore (find it in Step 1), `web/src/routes/post-access.tsx`, `people.tsx`, catalogues
- Test: `post-access.test.tsx`, the SELFHOST docs test if it covers the checklist

- [ ] **Step 1:** Add the checklist lines "Toegang tot post staat op pauze; laat elke persoon of een beheerder hem opnieuw bevestigen" and "Controleer de hulpen in Mensen".
- [ ] **Step 2:** Web: "Gepauzeerd na herstel" with "Opnieuw bevestigen", which opens the dialog with the preview.
- [ ] **Step 3–4:** `web`, `backend-tests`.
- [ ] **Step 5: Commit:** `docs: the restore checklist names paused access`.

---

## Slice WS: a new workspace in the web (B12)

### Task 19: `createWorkspace` for a server admin

**Files:**
- Modify: `backend/apps/workspaces/api.py`, `schemas.py`, `services.py` (reuse `create_workspace`)
- Test: `backend/tests/test_workspace_create_api.py`

**Interfaces:**
- Produces: `createWorkspace`, POST `/api/v1/workspaces`, `auth=session_auth`, server admin only (403 `forbidden` otherwise). Input `name`, `kind` (`home`, `business`); 201 `WorkspaceOut`. It calls `services.create_workspace` with the caller as admin and writes the existing `workspace_created` audit row. With a second factor present, it needs a session that passed the code.

- [ ] **Step 1: Write the failing tests:**
  - `test_server_admin_creates_workspace`;
  - `test_non_admin_403`;
  - `test_device_token_401`;
  - `test_audit_row_workspace_created`;
  - `test_preset_applied` (as `create_workspace` does);
  - `test_name_required_422`.
- [ ] **Step 2–4:** `backend-tests`, `backend-static`; `export_openapi`, `pnpm gen:api`.
- [ ] **Step 5: Commit:** `feat(workspaces): a server admin can create a workspace in the web`.

### Task 20: "Nieuwe werkruimte" on the server page

**Files:**
- Modify: the server page in `web/src/routes/` (find it in Step 1), `web/src/components/workspace-switcher.tsx` (refresh after creating), catalogues, `docs/DECISIONS.md` (R40 changed, B12)

- [ ] **Step 1: Write the failing tests:**
  - the button is only for a server admin;
  - the form takes a name and a kind;
  - the page carries the sentence "Wil je post scheiden binnen je organisatie? Maak afdelingen.";
  - after creating, the switcher shows the new workspace and opens its Mijn post.
- [ ] **Step 2–4:** `web`; `pnpm extract`.
- [ ] **Step 5: Commit:** `feat(web): new workspace on the server page`.

Not planned: a colour per workspace and a phone for one workspace (S 14, items 2 and 3). Neither was a B-decision. Ask Stijn before adding either.

---

## Slice H: the hulp (H3; ships only after V1 and iOS I-3)

### Task 21: `Membership.is_helper` and arms 1 and 4 in SQL

**Files:**
- Modify:
  - `backend/apps/workspaces/models.py` (+ migration `0013_membership_is_helper.py`), `visibility_sql.py` (+ the functions migration, freezing the 0011 text);
  - the writers that link, manage, add to a department and flag a sorter (`apps.people.services`, `apps.workspaces.members`, `apps.people.accounts`);
  - `visibility_rules.py` (`MemberFacts.is_helper`);
  - `WorkspaceOut`.
- Test: `backend/tests/test_post_grants_helper.py`, `test_visibility_rules.py`, `test_visibility_transitions.py`

**Interfaces:**
- Produces:
  - `Membership.is_helper: bool = False`;
  - a check constraint `NOT (is_helper AND role = 'admin')`, plus a `save()` guard;
  - `brievie_sees_all_post` and `brievie_actor_sorts_post` gain `AND NOT m.is_helper`;
  - `WorkspaceOut.is_helper: bool = False`.
- Errors: `helper_not_allowed` 409 from each refusing writer (link to a person, manage, department, sorter, admin role, "Beheerd door").

- [ ] **Step 1: Write the failing tests:**
  - `test_helper_thuis_all_switches_on_sees_only_granted_shared_scanned` (Review Focus 3);
  - `test_helper_never_sorter_never_admin_in_sql`;
  - `test_each_writer_refuses_helper`;
  - `test_check_constraint_helper_not_admin`;
  - the transition table gains "hulp invited" and "hulp granted";
  - `test_old_client_sees_only_allowed` (`test_visibility_old_clients.py`).
- [ ] **Step 2–4:** `backend-tests`, `visibility-perf`. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(workspaces): a helper sees nothing by the switches`.

### Task 22: The endpoint gate, default deny **[CI proof]**

**Files:**
- Modify: `backend/apps/workspaces/deps.py`, every API module whose operations S 4.7 opens
- Create: `backend/tests/fixtures/helper_operations.json`
- Test: `backend/tests/test_post_grants_helper_gate.py`

**Interfaces:**
- Produces: `workspace_member(request, workspace_id, *, min_role=..., helpers: bool = False) -> Membership`. A hulp on a gate without `helpers=True` gets `ApiError(403, "helper_not_allowed", _("Dit kan een hulp niet doen."))`, before `enter_workspace_for_transaction`.

- [ ] **Step 1: Write the failing tests:**
  - `test_every_closed_operation_403_for_helper` (a route enumeration like `test_visibility_seams.py`; every workspace operation not in the fixture answers 403);
  - `test_opened_operations_equal_fixture` (the fixture is the list of S 4.7; a change shows in the PR diff);
  - `test_workspace_member_is_only_caller_of_enter_workspace`.
- [ ] **Step 2–4:** `backend-tests`.
- [ ] **Step 5: Commit:** `feat(workspaces): endpoints are closed to a helper unless opened`.

### Task 23: The invitation as hulp, and the admin's grant for a person without an account

**Files:**
- Modify: `backend/apps/workspaces/models.py` (`Invitation`; migration), `backend/apps/workspaces/services.py` (accept), `backend/apps/people/post_grants.py`, `backend/apps/people/accounts.py` (activation ends admin grants)
- Test: `backend/tests/test_post_grants_admin.py`, `test_visibility_invitations.py`

**Interfaces:**
- Produces: on `Invitation`:
  - `as_helper: bool = False`;
  - `grant_person` (nullable FK);
  - `grant_level: str = ""`;
  - `grant_ends_at` (nullable).
  `createInvitation` gains the same fields with defaults. Accepting sets `is_helper` and creates the grant in the same transaction.
- `give` with `origin=admin`:
  - only for a person without an account (409 `grant_person_has_account`);
  - an end is required (422 `grant_end_required`), at most 365 days for a hulp;
  - never private (409 `grant_private_needs_person`).
- Activation of the person ends admin-made grants (`person_activated`).
- A new account by invitation on the public route stays 403 `second_factor_needed_outside` (B9; tested unchanged).
- `invitation_created` and `invitation_accepted` gain the audit value key `helper` (bool); the audit migration alters nothing else.
- `post_grant_given` also goes to the admins when a person gives access to a hulp (S 7).

- [ ] **Step 1: Write the failing tests:**
  - `test_admin_grants_for_person_without_account`;
  - `test_admin_refused_for_person_with_account`;
  - `test_admin_cannot_include_private`;
  - `test_helper_end_required_and_capped_365`;
  - `test_accept_helper_invitation_creates_grant_atomically`;
  - `test_activation_ends_admin_grants`;
  - `test_helper_invitation_on_public_route_403`;
  - `test_managed_by_refused_for_helper`;
  - `test_invitation_rows_carry_helper`;
  - `test_admins_told_when_person_grants_helper`.
- [ ] **Step 2–4:** `backend-tests`; `export_openapi`, `pnpm gen:api`.
- [ ] **Step 5: Commit:** `feat: invite a helper and grant for a person without an account`.

### Task 24: Shares with an end date (P7)

**Files:**
- Modify: `backend/apps/documents/models.py` (`DocumentShare.expires_at`, `DocumentEvent.Kind.SHARE_EXPIRED`; migration), `visibility.py` (`set_shares`, `recompute`, `desired_readers`), `member_export.py`, `jobs.py` (nightly removal), the visibility schema (`share_ends_at`)
- Test: `backend/tests/test_post_grants_shares.py`, `test_visibility_sync.py`

**Interfaces:**
- Produces: `recompute` compares `(user, reason, expires_at)` and updates a moved end in place.
- A share with a hulp:
  - requires `share_ends_at` (422 `share_end_required`);
  - may be made only by an addressee, a manager of one, or an admin for a person without an account (403 `share_not_yours`);
  - counts as `grant_see` for `can_edit`.
- Expired shares are removed by the nightly check, with a `share_expired` history line (origin `system`) and `visibility_changed` with `share: expired`.
- A share with an end is not in the member export.

- [ ] **Step 1: Write the failing tests:**
  - `test_share_with_helper_needs_end`;
  - `test_share_with_helper_only_by_addressee`;
  - `test_expired_share_closed_without_job` (every path of Task 6);
  - `test_recompute_moves_end`;
  - `test_share_with_helper_read_only`;
  - `test_ended_share_history_line`;
  - `test_member_export_leaves_out_ending_shares`.
- [ ] **Step 2–4:** `backend-tests`. **[CI proof]**
- [ ] **Step 5: Commit:** `feat(documents): shares can end, and a helper's always does`.

### Task 25: The revoked-helper abuse cases **[CI proof]**

**Files:**
- Test: `backend/tests/test_post_grants_abuse.py`

- [ ] **Step 1: Write the tests**, one per row of S 9 that names a path:
  - `test_revoked_helper_device_token_gets_404_on_every_letter` (Review Focus 4);
  - `test_revoked_helper_lists_empty`;
  - `test_removed_helper_404_workspace_not_found`;
  - `test_helper_cannot_share_export_grant_or_publish`;
  - `test_substitute_share_with_self_refused`;
  - `test_admin_cannot_grant_self_or_for_person_with_account`;
  - `test_helper_cannot_list_people_or_members`;
  - `test_letter_made_private_drops_from_grant_without_private`;
  - `test_no_log_line_holds_name_or_letter_id` (caplog).
- [ ] **Step 2: Run** `backend-tests`. Expected: PASS. A failure is a bug in the owning task: fix it there and add the test there too.
- [ ] **Step 3: Commit:** `test: the abuse cases of a revoked or limited helper`.

### Task 26: Web for the hulp

**Files:**
- Modify: `web/src/routes/people.tsx`, `people-detail.tsx`, `invitation.tsx`, `root.tsx` (menu by `is_helper`), `my-post.tsx` ("Post van Mama" sections, banner), `grant-dialog.tsx` ("Nieuwe hulp uitnodigen", admin from a person's page, the care-post sentence of P6), catalogues

- [ ] **Step 1: Write the failing tests:**
  - the "Hulp" badge and the line "Ziet alleen post van Mama, tot 12 januari.";
  - the invitation switch "Als hulp (ziet alleen wat iemand deelt)";
  - a hulp's menu shows only what S 4.7 opens;
  - the banner "Je helpt Mama tot 12 januari.";
  - the admin dialog shows "Zorgpost van Mama is privé; die ziet Anne niet. Deel een zorgbrief los als dat nodig is.";
  - "Wat Anne al gezien heeft, weet ze." on stopping.
- [ ] **Step 2–4:** `web`; `pnpm extract`.
- [ ] **Step 5: Commit:** `feat(web): helpers in people, invitations and their own screens`.

---

## Slice P: private post in a grant (H4)

### Task 27: `includes_private`, reader rows with an end, password again

**Files:**
- Modify: `backend/apps/documents/models.py` (`DocumentReader.Reason.GRANT_SEE`, `GRANT_HANDLE`; migration), `visibility.py` (`desired_readers`), `backend/apps/people/post_grants.py`, `grant-dialog.tsx`
- Test: `backend/tests/test_post_grants_private.py`, `test_visibility_private.py`

**Interfaces:**
- `give` and `change` with `includes_private=True`:
  - only by the person (409 `grant_private_needs_person` otherwise);
  - only with `recently_authenticated(request)` (403 `reauthentication_required`).
- The `grant_level_unavailable` refusal of `includes_private` (Task 5, P10) is removed.
- `desired_readers` adds `(grantee, grant_see|grant_handle, expires_at=ends_at)` for the person's private letters. Ticking off, ending and lowering the level narrow, so each calls `release_unseeing_assignees`.

- [ ] **Step 1: Write the failing tests:**
  - `test_private_needs_person_and_recent_password`;
  - `test_private_reader_rows_carry_end`;
  - `test_private_rows_closed_past_end_without_job` **[CI proof]**;
  - `test_see_grant_private_letter_read_only` (`grant_see` excluded in `can_edit`);
  - `test_untick_private_releases_assignees`;
  - dialog: the tick "Ook mijn privépost" asks for the password.
- [ ] **Step 2–4:** `backend-tests`, `web`.
- [ ] **Step 5: Commit:** `feat: a person may include private post in a grant`.

---

## Task 28: The rules and the docs, last

**Files:**
- Modify:
  - `CLAUDE.md`, rules in short:
    - the grant arm and its end as a predicate;
    - `apps.people.post_grants` is the only writer of `PostGrant`;
    - a hulp is never in arms 1 and 4;
    - the endpoint gate is default deny, with the fixture list;
    - `only_through_grant` guards every never-action;
    - nothing through a grant goes to the calendar or widget (iOS).
  - `docs/SPEC.md` S 4 and S 18, `docs/PRIVACY.md` (who sees what through a grant; "laatst geopend"), `CHANGELOG.md`.
- Test: the existing docs and term checks

- [ ] **Step 1:** Write the docs.
- [ ] **Step 2: Run** `backend-tests`. Expected: PASS.
- [ ] **Step 3: Commit:** `docs: toegang tot je post in CLAUDE.md, SPEC and PRIVACY`.

## Order and coordination

1. Task 1, then Tasks 2 and 3 (sequential: 3 depends on 2's migration), then Tasks 4–9. **Slice G does not ship without Task 4 (P1) and Task 6.**
2. Slice W (Tasks 10–11) after Task 9. G plus W is the first releasable unit.
3. iOS I-1 and I-2 may start after Task 9 in `Brievie_ios`.
4. Slice V (Tasks 12–14) after G and W.
5. Slice A (Tasks 15–16) after V.
6. Slice R (Tasks 17–18) after Task 15, which adds `post_grant_suspended`. It should be released with or soon after the first grants.
7. Slice WS (Tasks 19–20) is independent: it may run in parallel with any slice after Task 1.
8. Slice H (Tasks 21–26) only after V1 (validation) and with I-3 ready to release. Task 22 (the gate) lands before any hulp can be invited (Task 23).
9. Slice P (Task 27) after Task 24 (P7).
10. Task 28 last. Then one full CI run, `visibility-perf` included.
11. The mailroom: V2 only. No code task follows from this plan.

Size: 28 host tasks (G 9, W 2, V 3, A 2, R 2, WS 2, H 6, P 1, docs 1), plus 5 iOS requirements and 2 validation lists.
