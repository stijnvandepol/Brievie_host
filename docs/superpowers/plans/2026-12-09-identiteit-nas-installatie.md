# Host "Identity, NAS and installation": plan for the ungated slices

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The three slices of the design that wait on no owner decision: the SSO proof (slice 3), the Docker Hub copy in the release (slice 1, switched on only by the owner's repository variable), and the setup checklist (slice 6). SSO sign-in (slice 4), groups (slice 5) and archive copies (slice 7) get their own plan after the owner answers B1, B3, B4 and B6.

**Spec:** `docs/superpowers/specs/2026-12-09-identiteit-nas-installatie-design.md`, cited "S 4.3" and so on. Read its "Besluiten voor Stijn" first; an answer there wins over this plan.

**Tech Stack:** Python 3.13, Django 6.1, Django Ninja, React 19 + Lingui, GitHub Actions. Task 1 tries Authlib in a throw-away branch only; no dependency enters `backend/pyproject.toml` in this plan.

## Global Constraints

- Everything in `CLAUDE.md`. Exact: "No new dependency without a line in `docs/DECISIONS.md`"; "Every endpoint: typed schemas and an explicit camelCase `operation_id`"; "A field added to an existing API schema has a default"; "Nullable fields in API schemas are primitives only"; user-facing text in Dutch (B1) and English through `gettext` / Lingui.
- **Never run `docker`, `make test` or `pytest` on the owner's Mac.** Backend and Docker tests run in CI; locally only `uv run ruff check`, `uv run ruff format --check`, `uv run mypy --strict`, and in `web/` `pnpm lint`, `pnpm typecheck`, `pnpm test`.
- Work only in a clone under the scratchpad, never in `/Users/stijnvandepol/Documents/GitHub/Brievie_host`.
- `release.yml`: a run by hand (`workflow_dispatch`) logs in to no registry and publishes nothing; every publishing job keeps an explicit `if` on the event.
- Every SELFHOST line about Synology, Portainer, Unraid or Container Manager says "Niet getest" (`tests/test_one_docs.py`).
- Conventional commits ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Tasks

### Task 1: SSO proof spike (slice 3; nothing merges but a report and a CI job skeleton)

- [ ] **Synology, by the owner** (checklist for the owner, S 9.1): install SSO Server; give it the NAS's domain name with a valid certificate; register an OIDC application with `https://<brievie-name>:8443/inloggen/organisatie` and the public address if there is one; two local groups, two users. Record: whether `.local` and port 8443 are accepted as redirect addresses; the discovery document (issuer, `jwks_uri`, `code_challenge_methods_supported`, `scopes_supported`, `claims_supported`); the **names** of the claims in an ID token for a local user and, if the NAS is joined to a domain, a domain user; the form of a groups claim if any; `email_verified`; `amr`; the token's lifetime. Never paste claim values of real people into the report.
- [ ] **Authlib on Django 6.1** in a throw-away branch: the authorization-code flow with PKCE `S256` through `httpx`, `nonce` checked on the ID token, a custom CA bundle (a PEM string, not a file), discovery, JWKS rotation on an unknown `kid`. Record versions and anything that needs code of our own.
- [ ] **Name resolution**: from inside the running container on the owner's NAS, does the SSO Server's name resolve and connect; if not, does `extra_hosts` fix it (S 9.2).
- [ ] **CI job skeleton `sso-keycloak`**: Keycloak at a pinned digest, `start-dev --import-realm` with `backend/tests/sso/brievie-realm.json`, wait for `/health/ready`, fetch discovery. Measure the start time (ZW 6.8). Keycloak gets its DECISIONS line as a CI service.
- [ ] Write the findings into `docs/DECISIONS.md` ("2026-12: SSO proof") and correct S 3 and S 18 where the proof contradicts them. Commit: `docs: sso proof findings`.

### Task 2: Docker Hub copy in `release.yml` (slice 1)

**Files:** `.github/workflows/release.yml`, `backend/tests/test_release_workflow.py`, `backend/tests/test_one_release.py`, `docs/SELFHOST.md` (supply-chain section), `docs/DECISIONS.md`.

- [ ] Tests first (text tests, as the existing ones): a job `publish-dockerhub` exists; its `if` is exactly `github.event_name == 'push' && vars.DOCKERHUB_REPOSITORY != ''`; `needs` contains `publish` and `publish-tags`; `environment: dockerhub`; `permissions` is `contents: read` only; it names `secrets.DOCKERHUB_USERNAME` and `secrets.DOCKERHUB_TOKEN` and no other secret; it contains `imagetools create`, a read-back compared with `test "$copied" = "$DIGEST"`, and `gh attestation verify "oci://docker.io/` twice (provenance, SBOM predicate); no line in the file tags `latest`; the `release` job does not need `publish-dockerhub`; `BRIEVIE_IMAGE` is unchanged.
- [ ] The job (S 12.1): a first step that fails with `::error::` when either secret is empty; `docker/login-action` at the pinned version already used, `registry: docker.io`; `docker/setup-buildx-action` at the pinned version; copy the digest; read back; verify both attestations with `GH_TOKEN: ${{ github.token }}` and `OWNER: ${{ github.repository_owner }}`. Checkout with `persist-credentials: false` if the job checks out at all (it needs no checkout).
- [ ] Header comment of `release.yml`: one paragraph on the copy, the variable that switches it on, and why there is no `latest`.
- [ ] SELFHOST: the second name and `gh attestation verify` for it; DECISIONS: "Docker Hub: a copy of the attested digest" with the rejected alternatives (rebuild, a second push from `publish`, `latest`).
- [ ] Run: push, `gh pr checks <n> --watch` for `backend-tests` and `lint`. The real proof is the first release after the owner set the variable and secrets; the PR says so.
- [ ] Commit: `ci(release): copy the released digest to Docker Hub`.

### Task 3: Setup checklist (slice 6, server and API)

**Files:** a new model in `backend/apps/accounts/models.py` (`ServerMarks`, one row, the `SetupToken` singleton pattern) and its migration; `backend/apps/accounts/setup_checklist.py` (new, pure where possible); `backend/apps/accounts/api.py`; `createRecoverySheet` in `backend/apps/backup/api.py` and its service (writes `recovery_sheet_downloaded_at` once); tests; `docs/api/openapi.json`.

- [ ] Tests first: `getSetupChecklist` (`GET /api/v1/server/setup-checklist`, `auth=session_auth`, server admin, 403 `forbidden` otherwise, a device token 401) answers booleans and counts only: `recovery_sheet`, `backup` (from the keeper's status), `device_paired` (the caller's devices), `people` (persons or invitations besides the caller, in the caller's first workspace), `first_letter`, `scan_folder_mounted`, `scan_folder_on`, `ai_mode`, `sso_enabled` (false until slice 4). No names, no addresses, no paths. Each field has a default (iOS generator).
- [ ] The marker is written by `createRecoverySheet`, once, in its existing transaction; no audit row (it is not an action on anybody).
- [ ] The derivations live in one function per line in `setup_checklist.py`; the endpoint calls one service function and returns.
- [ ] `make openapi`; the contract test passes (additive only).
- [ ] Commit: `feat(accounts): setup checklist from the server's state`.

### Task 4: Setup checklist (slice 6, web)

**Files:** `web/src/routes/setup-summary.tsx`, its test, `web/src/api/schema.d.ts` (`pnpm gen:api`), the catalogues (`pnpm extract`).

- [ ] Tests first (Vitest, queries by role): each line shows done or not done with a link to the existing page; optional lines (Scanmap only when `/scan` is mounted, AI, Inloggen via organisatie for an Organisatie) never show as "not done"; the page stays reachable from Instellingen while a required line is open.
- [ ] Dutch texts (B1) and English: "Herstelblad bewaard", "Back-up gemaakt", "App gekoppeld", "Mensen toegevoegd", "Eerste brief binnen"; "Alleen ik" ticks the people line.
- [ ] Commit: `feat(web): setup checklist on the summary page`.

### Task 5: The measurement (slice 6, by the owner)

- [ ] A one-page protocol in `docs/superpowers/plans/` is not needed: the steps are S 11. The owner finds five people (two on a Synology, three on Linux or a Mac), times "file pasted" to "first letter visible in the app" with the image download apart, and writes down every question. Results go into DECISIONS; the site's "in een kwartier" waits on four of five.

## Order and coordination

Tasks 1, 2 and 3-4 are independent and can run in parallel. Task 2 changes nothing for a release until the owner sets `DOCKERHUB_REPOSITORY`. Task 1's findings may change S 3, S 4.3 and S 9 before slice 4 is planned.
