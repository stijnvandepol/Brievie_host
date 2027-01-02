# Decisions

Short records: date, choice, reason, what was dropped. Every dependency has a line.

## 2026-11-13: Dependencies (host, phase 1a)

Runtime:

- **Django 6.1** (`~=6.1.0`, 6.1.3): web framework, accounts, migrations (spec section 18). Dropped: FastAPI, Litestar. Move to 6.2 LTS in April 2027.
- **django-ninja** (1.8.0): typed API with Pydantic schemas and an OpenAPI schema that is the contract with the iOS app. Dropped: Django REST Framework.
- **psycopg[binary]** (3.3.9): PostgreSQL driver (psycopg 3). Dropped: psycopg2 (maintenance only).
- **django-environ** (0.14.0): reads settings and database URLs from the environment. Dropped: hand-written `os.environ` parsing. Note: its classifiers stop at Django 6.0; it has no upper bound and works on 6.1 (test suite).
- **whitenoise** (6.12.0): serves static files (later the built web app) from the API container without an extra web server. Dropped: serving static files from Caddy (needs a shared volume). Classifiers stop at Django 6.0; no upper bound.
- **gunicorn** (27.0.1): WSGI server in the container. Dropped: uvicorn/ASGI (no async needed yet).
- **django-axes** (9.0.0, Task 4): login lockout per email + client address, stored in the database (shared by all gunicorn workers). Classifiers include Django 6.1. Dropped: a hand-written attempt counter; Ninja's cache-based throttle (the default cache is per process).

Development:

- **ruff** (0.17.5): lint and format in one tool. Dropped: flake8 + black + isort.
- **mypy** (2.4.1, `--strict`) + **django-stubs** (6.1.2): type checking as a hard gate. Dropped: pyright (django-stubs targets mypy).
- **pytest** (9.2.0) + **pytest-django** (4.14.0): tests with fixtures. Dropped: Django's unittest runner. pytest-django classifiers stop at Django 6.0; works on 6.1.
- **factory-boy** (3.3.3): test data factories. Dropped: hand-written helpers per test.
- **pip-audit** (CI only, run with `uvx`): checks dependencies for known vulnerabilities. Dropped: Dependabot alerts alone (no gate in CI).
- **gitleaks** (CI only, GitHub Action): blocks committed secrets.

## 2026-11-13: Two database roles

`brievie_owner` owns the schema, runs migrations and the test suite; it has `CREATEDB`
but is not a superuser and has no `BYPASSRLS`, so forced row-level security applies to
it. `brievie_app` serves requests with DML rights only (`ALTER DEFAULT PRIVILEGES`).
Settings read `DATABASE_URL` (app) and the optional `DATABASE_OWNER_URL`, which is
required only with `BRIEVIE_DB_ROLE=owner` (migrate) and for the test run
(`tests/conftest.py`). In Compose a one-shot `migrate` service holds the owner URL;
the `api` service starts after it completes and never receives owner credentials. Dropped: one role for everything (the app could alter the
schema and switch RLS off on its own tables).

## 2026-11-13: Error body and translations

Every non-2xx API response is `{"code": "<snake_case>", "message": "<Dutch sentence>"}`:
validation errors (422 `validation_error`), unknown endpoints and `Http404`
(404 `not_found`), Ninja's `HttpError` family (401 `not_authenticated`, 403 `forbidden`,
429 `too_many_attempts` with `Retry-After`, other statuses `error`), a wrong method
(405 `method_not_allowed`, via middleware because Ninja returns a bare response) and
unhandled exceptions (500 `internal_error`). The 500 handler marks the request
transaction for rollback, because the view returns normally and `ATOMIC_REQUESTS`
would otherwise commit half-done work; it logs method, path and traceback, never the
body. `ApiError` does not roll back, so writes that must survive an error (such as a
failed-login record) stay; services raise it before writing otherwise. Field-level validation detail is not exposed in phase 1a.
User-facing messages are written in Dutch inside `gettext(...)`: Dutch is the source
language, so no `.po` files are needed until a second language arrives. Dropped:
English msgids plus a Dutch catalogue (extra build step for one language).

## 2026-11-13: Local ports

Caddy is the only service that publishes ports to the network: 443, and 80 for the
redirect to https (Task 6). The API port is not published. PostgreSQL still publishes
5432 on 127.0.0.1 only, because `make test` and `make migrate` run on the host;
a deliberate development convenience, loopback only. The production Compose
template (phase 1d) must not publish it.

## 2026-11-13: User model

`accounts.User` logs in with its email address. The address is stored in lower case:
`create_user` and `clean()` normalise it, and a check constraint
(`email = lower(email)`) rejects anything else, so the plain unique index is
case-insensitive. Dropped: a functional `UNIQUE (lower(email))` index (Django requires
`USERNAME_FIELD` to be `unique=True`, so it would be a second index).
Django's own tables (permissions, groups, sessions, the user's group and
permission join tables) keep Django's integer keys; the UUID rule covers our tables.
The same exception holds for third-party tables (django-axes' `axes_*`) and the
database cache table `brievie_cache` (created by `createcachetable`): they do not
follow the `id`/`created_at`/`updated_at` rule.

## 2026-11-13: No Django admin

Removed (review ruling): a second login surface on an internet-reachable server, with
no product need; the server owner manages users through the API and web interface.

## 2026-11-13: Row-level security per workspace

Workspace content tables subclass `WorkspaceModel` and their first migration ends with
`enable_rls(<table>)`: RLS enabled **and forced**, policy `workspace_isolation` on
`workspace_id = NULLIF(current_setting('brievie.workspace_id', true), '')::uuid` for
both `USING` and `WITH CHECK`. Without a context the comparison is NULL, so code that
forgets the context sees zero rows and cannot write. `tests/test_rls_coverage.py`
fails for any `WorkspaceModel` table without this.

`workspace_context(workspace_id)` sets the value with `set_config(..., true)` inside
`transaction.atomic()` and restores the previous value on a normal exit, because a
transaction-local setting survives a savepoint release. When the block fails, the
savepoint rollback restores it.

`Workspace` and `Membership` are **not** under RLS in phase 1a: they are read before a
workspace is known (to decide which workspace a request may enter). They are guarded
by the API dependency in Task 4 and its tests. Dropped: a second, user-keyed policy on
these tables (needs a user setting as well; reconsider when the app role reads them).

Deleting a workspace must run inside its own `workspace_context`: Django's cascade
first selects the content rows, under RLS, so without the context it finds none and
the delete then fails on the foreign key.

Foreign-key checks bypass RLS, so a row could point at a row of another workspace when
it knows its id. `Folder.save()` rejects a parent from another workspace; later
cross-row references need the same guard.

## 2026-11-13: Security settings

Secure by default, overridable through the environment for local http development:
`SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE` (true), `SESSION_COOKIE_SAMESITE =
"Lax"`, `SECURE_PROXY_SSL_HEADER` for Caddy's `X-Forwarded-Proto`,
`SECURE_HSTS_SECONDS` from `BRIEVIE_HSTS_SECONDS` (one year when unset; see the HSTS
entry below), `CSRF_TRUSTED_ORIGINS` from the environment.
`LANGUAGES` offers Dutch only until a second language ships.

## 2026-11-13: Folder names

A folder name is trimmed and may not be blank or contain `/` (the path is built from
names). `Folder.save()` raises `ValidationError`; a check constraint
(`name ~ '\S' AND name NOT LIKE '%/%'`) guards writes that bypass the model.

## 2026-11-13: Login, setup and the API surface (Task 4)

- **Lockout.** django-axes with `AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]`,
  limit 5, cool-off 15 minutes, reset on a successful login, no success log. The
  username is the normalised email (`AXES_USERNAME_CALLABLE`), so case variants share
  one counter. `accounts.services.login` asks axes whether the pair is locked before
  checking the password and raises `ApiError(429, "too_many_attempts")` with
  `Retry-After`; failures 1-5 answer 401 `invalid_credentials`, the sixth attempt 429.
  `AxesMiddleware` is not installed (check `axes.W002` silenced): it would turn the
  fifth failure itself into axes' own lockout response. The password check runs
  outside `transaction.atomic`, so the attempt axes records survives the 401.
- **Client address.** `apps.common.net.client_ip` reads `REMOTE_ADDR`, or behind
  `BRIEVIE_PROXY_COUNT` proxies the matching `X-Forwarded-For` entry from the right.
  Compose sets 1 (Caddy) from Task 6 on. Used by axes.
- **Passwords.** Django's four standard validators, minimum length 12.
- **Setup race.** `POST /setup` takes `pg_advisory_xact_lock` before checking that no
  user exists; the lock lasts until the request transaction commits.
- **Workspace in the URL.** `workspaces.deps.workspace_member` answers 404
  `workspace_not_found` for both unknown and foreign ids, 403 `forbidden` for a role
  below the minimum, and otherwise sets the RLS setting for the rest of the request
  transaction (`enter_workspace_for_transaction`).
- **No public docs.** The Ninja docs page and the live `openapi.json` exist only with
  `DEBUG`; the contract is the committed `docs/api/openapi.json`.

## 2026-11-13: Device pairing (Task 5)

- **Secrets stored as hashes.** A pairing code (8 characters from
  `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, shown `XXXX-XXXX`, 10 minutes, single use) and a
  device token (`secrets.token_urlsafe(32)`) are stored only as SHA-256 hex. Lookup is
  by hash, so the database compares hashes, never the secret; the final comparison
  uses `hmac.compare_digest`. A new code deletes the user's older unused codes.
  Unsalted SHA-256 is enough for the token (256 bits); the code has 40 bits but lives
  10 minutes, is single use and pairing is rate limited.
- **Auth order.** `[DeviceTokenAuth(), django_auth]`: a bearer token (no CSRF needed,
  browsers never add it on their own) or the session (CSRF enforced). Creating a pairing
  code and logging out accept only the session. `last_seen_at` is written at most once
  a minute.
- **Pairing rate limit.** Ninja's `SimpleRateThrottle` at 10 per client address per
  10 minutes (`PairingThrottle`), stored in Django's **database cache** so all gunicorn
  workers share the count. `createcachetable` runs after `migrate` (Compose `migrate`
  service, `make migrate`); the test run creates the table itself. Dropped: the
  per-process local-memory cache (each worker would allow 10); a dedicated attempts
  table (more code for the same result).
- **Public URLs.** `BRIEVIE_PUBLIC_URLS` (comma-separated, each `https://`, local address
  first) feeds the QR payload; settings refuse a non-https entry.

## 2026-11-13: HTTPS with Caddy and the certificate pin (Task 6)

- **Caddy 2** (`caddy:2` image) terminates TLS for `{$BRIEVIE_HOSTNAME}` with
  `tls internal` (its own CA), TLS 1.2 minimum, HSTS (opt-in, see fix round 1), `nosniff`,
  `Referrer-Policy: same-origin`, `frame-ancestors 'none'`, and proxies to `api:8000`.
  `skip_install_trust`: the root reaches clients by pinning, not via a trust store.
- **Only the public root reaches the api.** Caddy keeps its CA in its data volume with
  mode 0700, next to `root.key`. Sharing that volume with `api` (as first planned)
  fails on permissions, and loosening them would hand the CA's private key to the API
  process, which would defeat the pin. `deploy/caddy-publish-root.sh` runs Caddy and
  copies `root.crt` (0644) into a separate `caddy-ca` volume as soon as Caddy has
  created its CA; `api` mounts only that volume, read-only, at the default
  `BRIEVIE_CA_CERT_PATH` (`/caddy-data/caddy/pki/authorities/local/root.crt`).
- **Pin.** `ca_sha256` = SHA-256 of the root's DER bytes (stdlib `ssl`, no new
  dependency). No file (Caddy not started yet, or a public certificate): the payload
  carries `null` and `GET /server/ca-certificate` answers 404 `no_private_ca`.

## 2026-11-13: OpenAPI contract (Task 7)

`python manage.py export_openapi` writes `docs/api/openapi.json` (sorted keys, 2-space
indent); `make openapi` runs it, CI runs it with `--check` and a test compares the
committed file with the generated schema. Every operation has a camelCase
`operationId` and documents at least one error response with `ErrorOut`, except
`getHealth` and `getSetupStatus` (no failure mode besides a server error). `apps.common` is now an installed app (it holds the
command). Dropped: Ninja's `export_openapi_schema` (no `--check`).

## 2026-11-13: Fix round 1 for tasks 4-7

- **JSON bodies only (415).** Ninja parses a body as JSON whatever its Content-Type
  and its views are CSRF-exempt, so a cross-site `<form enctype="text/plain">` could
  reach `/setup` and `/auth/login`. `ApiJsonBodyMiddleware` answers 415
  `unsupported_media_type` to any `/api/` request with a body whose Content-Type is not
  `application/json`, before any view runs. A JSON Content-Type needs a CORS preflight,
  and the API allows no cross-origin requests. Session callers of state-changing
  endpoints still need a CSRF token (tested).
- **Installation code for the first setup.** The server is assumed reachable from the
  internet, so `POST /setup` needs `setup_token`: `BRIEVIE_SETUP_TOKEN` from the
  environment, or a code that `manage.py prepare_setup_token` generates when the api
  container starts (no user, no env value, no code yet): `secrets.token_urlsafe(16)`,
  stored only as SHA-256 in the one-row table `accounts_setuptoken`, printed once to
  stdout as `Setup code: …` (`Installatiecode: …` before 0.9.7). **That line is the one allowed exception to "no
  secrets in logs"**: the owner needs it once, it is useless after setup. Generation
  takes the same advisory lock as setup, so concurrent starts create one code and
  print it once; a later start prints nothing (`--new` replaces a lost code).
  Comparison is constant-time; wrong or missing gives 403 `setup_token_invalid`;
  attempts are limited to 10 per address per 10 minutes (429). Setup deletes the code.
  `GET /setup` still returns only `needs_setup`.
- **Throttles.** `apps.common.throttling.ClientAddressThrottle(scope, rate)` serves both
  pairing and setup.
- **413.** `RequestDataTooBig` gives 413 `payload_too_large`; other
  `SuspiciousOperation`s stay 400.
- **Contract.** `getSetupStatus` is exempt from the error-response rule like
  `getHealth` (no fake 500). Every operation with a body documents 400, 413, 415 and
  422 (`apps.common.schemas.BODY_ERRORS`).
- **Broken CA file.** An unreadable, non-ASCII or malformed root certificate is logged
  as a warning (path and error type, no content) and treated as no private CA.
- **HSTS opt-in with the private CA.** HSTS would make a browser's certificate warning
  impossible to click through. `BRIEVIE_HSTS_SECONDS` drives both Caddy's header and
  Django's `SECURE_HSTS_SECONDS`; Compose defaults to 0, set 31536000 with a public
  certificate. Django's own default without the variable stays one year.
- **Caddy pinned** to `caddy:2.11` (2.11.9 at the time). Caddy replaces a
  client-sent `X-Forwarded-For` (no trusted proxies configured), so the last entry
  is the real client address (verified manually, see the task report).

## 2026-11-13: Fix round 2 for tasks 4-7

- **Body limit at the proxy.** Without it, a body over Django's limit made gunicorn
  close the connection and Caddy answered 502. One variable, `BRIEVIE_MAX_BODY_BYTES`
  (default 2621440, 2.5 MiB), drives Caddy's `request_body max_size` and Django's
  `DATA_UPLOAD_MAX_MEMORY_SIZE`; Caddy answers 413 itself. The document-upload endpoint
  in phase 1b needs its own, larger limit (a separate Caddy route and a streamed
  upload in Django).
- **Proxy errors in the API shape.** `handle_errors` in the Caddyfile answers 413 with
  `payload_too_large` and 502/503/504 with `server_unavailable`, as
  `{"code", "message"}` in Dutch.
- **Setup token.** `setup_token` is a required field (`minLength` 1) in the contract; a
  missing or empty value is 422, a wrong one 403. `BRIEVIE_SETUP_TOKEN` shorter than 16
  characters stops the server at startup (`ImproperlyConfigured`).

## 2026-11-13: Web interface (Task 8)

A static React app in `web/`, built in a Node stage of `deploy/Dockerfile` (`node:26.13-slim`,
the current LTS, pinned by minor) and copied to `/app/webdist`. Node is a build stage only:
the running image has no Node. Runtime and build dependencies, each with the reason:

- **React 19** (19.3.1) + **react-dom**: the UI library named in the plan.
- **Vite** (8.3.8) + **@vitejs/plugin-react** (6.3.0): dev server and build; hashed asset names, no inline script.
- **TypeScript** (5.9.3, strict): pinned to 5.x because `openapi-typescript` declares `typescript ^5`; 6 and 7 exist and can follow when it does.
- **Biome** (2.6.7): lint, format and import order in one tool. Dropped: ESLint + Prettier.
- **Vitest** (5.1.0) + **jsdom** (31.0.1) + **@testing-library/react** (16.3.3), **user-event** (14.6.10), **jest-dom** (7.0.1): tests run in the Vite config; queries by role prove accessible names.
- **MSW** (3.0.5): mocks the API at the network edge, so the real `openapi-fetch` client runs in tests. Dropped: mocking `fetch` by hand.
- **TanStack Query** (5.107.1): server state, mutations and their error state. **TanStack Router** (1.170.46): typed routes and guards (`beforeLoad` redirects). Dropped: React Router (untyped paths).
- **React Aria Components** (1.22.1): accessible form controls, radio cards and buttons with keyboard and focus handling built in. Dropped: hand-built widgets.
- **Lingui** (`@lingui/core`, `react`, `cli`, `vite-plugin`, `conf`, `format-po`, `babel-plugin-lingui-macro`, all 6.12.0): visible text through `t` macros, Dutch source strings in `src/locales/nl/messages.po`; English can be added as a second catalogue. `@rolldown/plugin-babel` (0.3.1) and `@babel/core` (8.1.2) run the macro plugin, because plugin-react 6 no longer includes Babel. CI re-extracts the catalogue and fails on a diff.
- **openapi-typescript** (7.13.0) + **openapi-fetch** (0.17.0): `src/api/schema.d.ts` is generated from `docs/api/openapi.json` (`pnpm gen:api`); no API type is written by hand; CI fails when it is stale.
- **qrcode.react** (4.2.0): renders `qr_payload` as an SVG QR code. Dropped: drawing to a canvas (not testable in jsdom).
- **jsqr** (1.4.0) is not a project dependency; the manual browser check installs it outside the repo to decode the QR.

Choices:

- **One bundle, no code splitting.** About 130 kB gzip for four screens; one request.
- **CSRF cookie from the app shell.** Django sets `csrftoken` only when a view uses it. `apps.common.web.web_app` (the SPA fallback) uses `ensure_csrf_cookie`, so the cookie exists before the first write, also after a browser cleared it while the session lived. The client sends it as `X-CSRFToken` on every non-safe call. No API endpoint changed.
- **SPA fallback.** WhiteNoise serves the built files from the site root (`WHITENOISE_ROOT`, `/assets/` immutable for a year); every other non-`/api` path gets `index.html` (`no-cache`). A path with a file extension that reaches the view is a 404, never the index; `/api` and `/api/...` keep the JSON 404.
- **Strict CSP from Caddy** (`default-src 'self'`, `script-src 'self'`, `style-src 'self'`, `img-src 'self' data:`, `frame-ancestors 'none'`, plus `object-src 'none'`, `base-uri`, `form-action`). React Aria wants to inject an inline `<style>` for `touch-action`; it skips that when an element with id `react-aria-pressable-style` exists, so `index.html` holds an empty `<template>` with that id and `styles.css` holds the rule. Verified in a browser: no violations.
- **Compose ports.** Caddy's host ports come from `BRIEVIE_HTTP_PORT` and `BRIEVIE_HTTPS_PORT` (defaults 80 and 443), so a second stack can run next to the first.
- **Countdown uses the browser clock** against the server's `expires_at`. A clock that is minutes off shows a wrong countdown; the server decides whether a code is valid.

## 2026-11-13: Fixes after the whole-branch review

- **Pairing needs a reachable address.** Compose derives `ALLOWED_HOSTS` and `BRIEVIE_PUBLIC_URLS` from `BRIEVIE_HOSTNAME` (`https://<host>:<BRIEVIE_HTTPS_PORT>`, the port always explicit because Compose cannot add it only when it is not 443); both stay overridable. System check `brievie.E001` (error) fails every management command, so the api container stops at start, when a public URL's host is not in `ALLOWED_HOSTS`. The pair-app page warns when every URL in the QR is `localhost`/127.0.0.1.
- **The app pairs from the QR payload, not from the short code.** The code alone lacks the server URLs and the CA fingerprint, so the page offers "Kopieer koppelgegevens" (the whole `qr_payload`) as the fallback.
- **Placeholder secrets.** With `DEBUG` off, `SECRET_KEY` containing `change-me` or shorter than 50 characters stops the server (`ImproperlyConfigured`). The two database passwords equal to the `.env.example` placeholders give warning `brievie.W001` instead of a refusal: a database volume keeps the password it was created with, and rotating it is a manual PostgreSQL step.
- **401 before 403.** A bearer token that is unknown or revoked is 401 at once (`DeviceTokenAuth` raises), and a request with no session is 401 as well: `apps.accounts.auth.SessionAuth` checks CSRF only for a caller who has a session (403 stays for a session without a valid token). Session-only endpoints (`createPairingCode`, `logout`) answer 401 to any bearer token.
- **Runtime image.** Multi-stage: the virtualenv is built where `uv` lives and copied over; `backend/tests` is excluded by `.dockerignore`.

## 2026-11-14: Phase 1b scope (owner decisions)

- **No heavy work on the server.** OCR happens on the iPhone (Apple Vision); in 1b the
  app is the only intake, so the server runs no OCR. OCRmyPDF/Tesseract arrive with web
  upload and the watch folder (1d). This deviates from the 1b row in spec section 16.
- **AI through an API by default.** Modes `off`, `external`, `local`; `external` and
  `local` are the same OpenAI-compatible provider with a different URL. Default for
  `external`: Mistral. `local` (Ollama) stays possible but is not tested on real
  hardware in 1b. New workspaces start with `off`.
- **No web screens in 1b.** The result is reviewed in the app.

## 2026-11-14: Contract fixes (phase 1b, Task 1)

- **Nullable fields are type arrays.** Pydantic writes `X | None` as
  `anyOf: [X, {"type": "null"}]`, which swift-openapi-generator (1.12.2) skips, so the
  field never reached the app. `apps.common.openapi.normalize_nullable` rewrites it to
  `type: [X, "null"]` in the exported file (verified: the generator emits
  `parentId: String?`). Only primitives can be nullable; a nullable object or `$ref`
  fails the export, and a test forbids `anyOf` in the contract. Nullable request
  fields get a default, because the generated client omits a nil field.
- **411 for a body without Content-Length.** gunicorn hands Django a chunked body
  without a length and Django reads it as empty, so the caller got a misleading 415 or
  422. `ApiContentLengthMiddleware` answers 411 `length_required` to any `/api/` request
  with `Transfer-Encoding` and no `Content-Length`. The app's uploads always carry a
  length (upload from a file).

## 2026-11-14: Encryption per workspace (phase 1b, Task 3)

- **cryptography** (50.0.2): AES-256-GCM (`AESGCM`). Dropped: PyNaCl (another cipher
  family, less common next to Django), the standard library (has no AEAD).
- **Envelope encryption.** `BRIEVIE_MASTER_KEY` (32 bytes as hex, from the environment)
  wraps one data key per workspace (`workspaces_workspacekey`, under forced RLS, bound to
  the workspace id as associated data). The data key seals document files and stored
  secrets (`apps.common.crypto.seal`: `BRV1` + nonce + ciphertext and tag; the
  associated data names the place, so a file moved to another page or workspace does
  not open). **Losing the master key loses every document**; back-ups (1d) must include
  it, separately from the data.
- **Read lazily, checked at start.** `crypto.master_key()` reads the setting on first
  use, so `migrate`, `export_openapi` and CI run without it. The api and worker
  containers run `manage.py check_master_key` first and stop when it is missing or
  malformed. Dropped: a system check (it would also fail `migrate`, which does not get
  the key).
- **init-env.sh** generates the key for a new `.env` and appends it to an existing
  `.env` that lacks it: the one change the script makes to an existing file.
- **Storage behind an interface.** `apps.documents.storage.DocumentStorage`
  (`FileSystemStorage` under `BRIEVIE_STORAGE_ROOT`, the `documents` volume); an
  S3-compatible implementation can follow without touching callers.

## 2026-11-14: Job queue (phase 1b, Task 5)

- **Procrastinate** (3.11.0): the job queue lives in PostgreSQL (spec section 18).
  Dropped: Celery + Redis (an extra container to run and back up), Django's own task
  framework (no production worker yet). Jobs are in each app's `jobs.py`
  (`PROCRASTINATE_AUTODISCOVER_MODULE_NAME`), because `tasks` is a domain app.
- **Worker container.** Same image, `procrastinate worker --queues pipeline`, the
  **app** database role (Procrastinate's tables get the default DML privileges), no
  published port, no documents volume: the pipeline works on text in the database.
- **Job arguments are ids only** (`workspace_id`, `document_id`), never text. Every job
  enters `workspace_context` itself, in short transactions: none stays open during a
  slow step such as an AI call.
- **A document never stays in `processing`.** Only `RetryableError` is retried (3
  attempts: after 10 s and 100 s); the last attempt, a `PermanentError` or any
  unexpected exception sets `failed` with a code. `retry_stalled_jobs` (every 5
  minutes) gives jobs of a worker that stopped sending heartbeats back to the queue.
  Every step first checks that the document is still `processing`, so a duplicate or
  late job changes nothing.

## 2026-11-14: Document upload (phase 1b, Task 6)

- **One multipart request per document** (`createDocument`): the JSON field `metadata`
  (`UploadMetadataIn`: `client_id`, and per page its SHA-256 and recognised text)
  followed by one `page` file (JPEG) per page. Atomic: all pages or nothing.
  `UploadMetadataIn` is in the contract's components although no operation names it,
  so clients generate it (`brievie.api.CONTRACT_ONLY_SCHEMAS`).
- **Idempotent on `client_id`.** The same upload again answers 200 with the existing
  document; other pages under the same id answer 409 `document_conflict`. The document
  row is inserted first, inside a savepoint, so a concurrent retry loses on the unique
  constraint before any file is written.
- **Limits.** `BRIEVIE_MAX_UPLOAD_BYTES` (32 MiB) for this route, in Caddy (its own
  `handle` block: two `request_body` directives on one request both apply and the
  smaller wins) and in `ApiContentLengthMiddleware` (413 before authentication reads
  anything). `BRIEVIE_MAX_PAGES` (30), `BRIEVIE_MAX_PAGE_TEXT_CHARS` (20000).
- **Uploads never touch the disk unencrypted.** `FILE_UPLOAD_HANDLERS` is the memory
  handler only, with `FILE_UPLOAD_MAX_MEMORY_SIZE` equal to the upload limit; set
  globally because the session's CSRF check parses the form before the view runs.
  Pages are sealed with the workspace key before they are written; the associated data
  is `<workspace>/<document>/<index>`.
- **Known gap: orphan files.** When a request fails after its pages were written but
  outside the intake function (rare), the rows roll back and the encrypted files stay.
  A storage sweep comes with back-ups (1d). (Narrowed on 2026-11-15, see below.)
- **Multipart only here.** `ApiJsonBodyMiddleware` accepts `multipart/form-data` on this
  one path; the endpoint needs a device token or a session with a CSRF token.
- **`needs_attention`** (confidence below 0.85 on a deadline or amount) is computed on
  `Extraction`, not stored.

## 2026-11-14: AI provider (phase 1b, Task 8)

- **httpx** (0.28.1): the call to the AI service, with a timeout and a mock transport
  for tests. Dropped: the `openai` SDK (a large dependency for one call), `urllib`
  (no mock transport, clumsy timeouts).
- **One provider for every mode.** `OpenAICompatibleProvider` posts to
  `<base_url>/chat/completions` at temperature 0 with a strict JSON schema
  (`response_format`). `external` defaults to Mistral (`https://api.mistral.ai/v1`,
  `mistral-small-latest`): a European company, cheap small models, structured output.
  `local` (Ollama and the like) is the same code with another URL; not tested on real
  hardware in 1b.
- **`local` cannot leave the network.** Its URL must name a Compose service (no dot),
  `localhost`, a `.local` name, or a literal loopback or private address; checked when
  configured and again before every use. A `.local` name is trusted to resolve inside
  the network.
- **The API key** is sealed with the workspace key, set with
  `manage.py configure_ai` from `BRIEVIE_AI_API_KEY` or a prompt, never from the
  command line, and never part of an exception or a log line (provider errors carry a
  code only and are raised without their cause).
- **Text cap.** At most 30000 characters go to the model, cut at a page boundary.
- **Failures.** Timeout, connection error, 429 and 5xx retry (`ai_unavailable`);
  401/403 `ai_key_rejected`, other 4xx `ai_request_rejected`, an answer without content
  `ai_invalid_output`: no retry.

## 2026-11-14: Fixes after the whole-branch review (phase 1b)

- **BSN masking is wider.** Groups may be separated by dots, spaces, no-break spaces or
  hyphens (also `1234.56.782`), and only a digit directly next to the number rules it
  out: letters or other numbers around it do not (OCR glues columns together; an old
  VAT id `NL…B01` holds the BSN). A number is masked too often rather than too rarely.
- **Abandoned documents.** `requeue_abandoned_documents` (every 5 minutes) queues a
  document again that has been `processing` for 15 minutes without a waiting or running
  job: recording a failure can itself fail when the database goes away, and nothing
  else would move that document.
- **gunicorn runs threaded** (`gthread`, 4 threads, timeout 120 s): Caddy streams an
  upload, so a slow connection held a sync worker past its 30 s timeout (502), and two
  slow uploads blocked the API.
- **Amounts must look like money.** A number counts as an amount only with `€`/`EUR`
  before it or cents after it, so "Postbus 2500" cannot confirm an invented amount; a
  due date found outside the invoice quote may not be the letter's own date.

## 2026-11-15: Deferred review findings (phase 1b)

- **Amounts.** `45,5` is read as 45.50 (one decimal digit counts tens of cents). The
  English form `1,234.56` is read as 1234.56 only with comma groups of three and two
  cents, a form a Dutch amount never takes; `1,234` alone is not read at all (it could
  be Dutch decimals). An ambiguous number gives no amount, never a smaller wrong one.
- **AI provider address.** `configure_ai` refuses a URL longer than its column and a
  host that is not a valid DNS name; `Extraction.provider` is 255 characters (DNS
  allows 253). `local` refuses a host made of digits or a `0x` number
  (`http://134744072` is 8.8.8.8 to the resolver), so it cannot pass as a Compose
  service name.
- **Confirm is idempotent by comparing the body.** A confirm on a `done` document
  answers 200 with the same document when the review equals what was stored (trimmed,
  BSNs masked, tasks in any order); any other review stays 409
  `document_not_reviewable`. Chosen over a client idempotency key: the stored
  document and tasks hold everything to compare, so the contract does not change.
- **An `in_document` deadline must be in its quote.** The quote must be in the letter
  (else 422) and must say the date (`dates_in`: ISO, `d-m-yyyy`, `d maand yyyy`). When
  the date is not in the quote, confirm keeps the task with the user's date as
  `manual`, without the quote: the same "not verified" outcome a proposal gets with
  confidence 0, not an error.
- **No NUL characters in request text.** Every request schema derives from
  `apps.common.schemas.InputSchema`, whose validator refuses `\x00` in any string
  field (422 `validation_error`); PostgreSQL text cannot store it.
- **Upload files are removed on any failure inside the intake service**, also after
  all pages were written (queueing the job). Left: a failure after the service
  returned, such as a lost connection at the request's commit.

## Open items

- Pin GitHub Actions and container images by digest: later hardening task.
- Two-factor authentication is not built in phase 1a; login is email + password only (with lockout).
- Device tokens never expire; a device stops working only when somebody revokes it. A lifetime (and refresh) is still to be decided.
- Server-side OCR (OCRmyPDF + Tesseract) for uploads without text: with web upload and the watch folder (1d).
- The extraction schema leaves out relations, VAT lines and identifiers (licence plate, assessment number); they arrive with business mode (phase 2), with IBAN mod-97 and the VAT sum check. Addressees and labels arrived in 1c.
- `listDocuments` returns the newest 200; the inbox counts are exact, the lists show the newest 200. Paging is an additive change for later (1d or after).
- Confirmed tasks have no reminders yet (local notifications, follow-up step), and calculated deadlines (NL rules) are not built: a client may only send `in_document` or `manual`.
- A document cannot be deleted or edited after confirmation yet.
- Encrypted page files can still stay behind when the request transaction fails after the intake service returned (a lost connection at commit); a storage sweep comes with back-ups (1d), which must also cover `BRIEVIE_MASTER_KEY`.
- AI settings are set with `manage.py configure_ai`; the web settings screen comes with the wizard (1d). The `external` mode was not run against a real service by the builder (no key): the owner checks it with their own Mistral key.
- The API key for an AI service lives in the database sealed with the workspace key; the worker therefore holds `BRIEVIE_MASTER_KEY` too.
- From phase 1c, for 1d and later:
  - Removing a member must unlink their person, and deleting a user must clear `Person.user` inside each workspace's context (row-level security).
  - `listDocuments` now documents 422, so the iOS app's generated switch gains a case at the next contract sync.
  - `updateLabel`'s body schema is now named `LabelUpdateIn`: the generated iOS type name changes at the next contract sync, the wire shape does not.
  - Events written in the same call can tie on `created_at` (the ordering falls back to the id).
  - There is no undo of a whole manual run.
  - Visibility per document and "Zorg private" wait for members (inviting members, 1d).
  - Folders, NL rules (calculated deadlines), full-text search, learned rule suggestions and paging of `listDocuments` are not built.
- From writing the install docs (2026-11-19), for a NAS:
  - PostgreSQL is published on `127.0.0.1:${POSTGRES_PORT:-5432}` of the host, which collides with a database a NAS often already runs on 5432. Only the host-side tools (`make test`, `make migrate`) use that port; the stack itself does not need it published.
  - `.env.example` says to change `BRIEVIE_HTTP_PORT`/`BRIEVIE_HTTPS_PORT` "only to run a second stack", while nearly every NAS already serves its own pages on 80/443; and the HTTPS port is part of the address in the pairing QR code, so changing it later means pairing every phone again.
  - The documents (and the database and Caddy's authority) live in Docker volumes, not in the Brievie folder: a NAS's own back-up of that folder does not hold them. Only `./brievie backup` does.

## 2026-11-16: more than one AI supplier

- **`AISettings.api`** (`openai` or `anthropic`, default `openai`) says what kind of API
  sits at `base_url`. `settings_service` has presets per supplier: `mistral` (openai API,
  `https://api.mistral.ai/v1`, `mistral-small-latest`), `openai` (`https://api.openai.com/v1`,
  no default model) and `claude` (anthropic API, `https://api.anthropic.com`,
  `claude-opus-5-5`). `configure_ai --supplier` picks one; `--base-url` and `--model`
  override the preset (a custom URL with mistral/openai stays the OpenAI-compatible API;
  `claude` is always the Messages API). `local` and `off` are always `openai`.
- **OpenAI has no default model on purpose**: model ids change often and we do not invent
  one. `--supplier openai` without `--model` is refused.
- **New dependency `anthropic` (2.8.0)**, built on `httpx2`. We chose httpx over the
  `openai` SDK before because the OpenAI-compatible call is one plain POST. Claude's
  Messages API is not OpenAI-compatible (other request and response shape, own error
  types), so here the official SDK is the smaller risk: it tracks the request shape
  (`output_config` with a JSON schema) and gives typed errors. The SDK retries nothing
  (`max_retries=0`): the job queue does. Its DEBUG logging includes request bodies, so
  the `anthropic` logger is held at WARNING.
- **Claude's default model is `claude-opus-5-5`**, overridable with `--model` (for
  example `claude-haiku-5-5` for a lower cost). No server-side refusal fallback is
  requested, so a letter only ever goes to the configured model. A refusal or a cut-off
  answer (`stop_reason` other than `end_turn`) is `ai_invalid_output`.
- Errors map as for the OpenAI provider: 401/403 `ai_key_rejected`; 429, 5xx (also 529),
  408, 409 and connection errors `ai_unavailable` (retry); other 4xx `ai_request_rejected`.
  Timeout is 120 s because the model may reason before it answers.
- Not run against the real Claude API by the builder (tests use a mock transport): the
  owner checks it with their own key.

## 2026-11-16: licence

- The host is licensed `AGPL-3.0-or-later` (`LICENSE`, `license` in `backend/pyproject.toml`
  and `web/package.json`). The spec (sections 11 and 14) says AGPL so nobody can build a
  closed cloud version; it does not say which variant. Chosen: "or later", the FSF default,
  so a future AGPL version can be adopted without asking every contributor. Dropped:
  `AGPL-3.0-only` (no gain while the owner holds all copyright).
- No licence header per source file: the `LICENSE` file and the README section cover the
  repository. The CLA from spec section 14 is still open and is needed before the first
  outside contribution.

## 2026-11-16: Phase 1c scope (owner decisions)

- **A person can be linked to a member.** Post is always on the name of a `Person`.
  Every member gets a person automatically; a person without an account can be linked
  later and keeps all their post.
- **Everyone in the workspace sees every document.** There is one account per workspace
  until members can be invited, so restricting does nothing yet. "Privé" and "Zorg is
  private by default" (spec 14) arrive with inviting members. `docs/PRIVACY.md` says it.
- **Proposal first, automatic per rule.** A label or addressee from the AI is always a
  proposal the user confirms. A rule starts in mode `propose`; the user can switch it to
  `auto`. Every change is in the document's history and can be undone.
- **Calendar through EventKit in the iPhone app.** Google and Outlook cannot fetch an ICS
  feed from a home server on a private address. Dropped: an ICS feed per member (it can
  follow once outside access exists).
- **Label presets**: ten labels for Thuis, nine for Zakelijk, created with the workspace
  and offered again for an existing one. Departments are not in a preset: the user adds
  several labels at once.
- **Scope**: persons, inbox, post in the web, labels, automatic labelling, rules,
  calendar, ticking off a task. Folders, NL rules, search, the Today screen and local
  notifications move to a follow-up step.

## 2026-11-16: Ordering post (phase 1c)

- **One mechanism for automatic labelling.** A preset label comes with a preset rule
  (for example the word "Belastingdienst" gives the label Belasting); applying a preset
  creates the rules. There is no second, hard-coded matching path. Dropped: keyword
  lists in code next to the rules (two places to explain and to switch off).
- **Only `apps.documents.organise` adds or removes a document's labels and addressees.**
  It writes the history event (`DocumentEvent`) in the same transaction, whoever made the
  change (user, rule, accepted suggestion, undo). Deleting a whole label writes a
  `label_removed` event on each of its documents first (since 2026-11-20, see "Fixes from
  the exploratory API test"); a person on a document cannot be deleted.
- **Suggestions have their own table.** A label or addressee proposal is a
  `DocumentSuggestion` (open, accepted, dismissed), not a field of the extraction.
  Dismissed is remembered: nothing automatic (AI, name matching, rules) proposes or
  applies a change the user dismissed on that document. An `Origin` of empty string is a
  dismissed marker for a change nothing proposed (the user removed it by hand).
  Dropped: storing proposals in the extraction JSON (no per-item state, no memory).
- **A rule takes over an open suggestion.** Strongest origin wins: rule, then name
  match, then AI. A proposal counts in a rule's counters (`proposed`) only when it is
  new or taken over, so a second run does not inflate them.
- **Rules run at three moments:** when processing ends, when a document is confirmed, and
  on "Toepassen op bestaande post". Never on a hand edit of labels or addressees: no
  loops and no surprises when someone removes a label.
- **Name matching is deterministic and runs on the server**, also with AI off. A match
  directly after an address word ("t.a.v.", "aan", "mevrouw", "familie", ...) scores
  0.95, one in the first 600 characters of the first page 0.85 (preselected from 0.85),
  any other 0.60. An address word counts only directly before the name on the same line,
  with nothing but whitespace or `.,:;` between. Why: a name far behind a word like "aan" or "beste", or on another line, says nothing about who the letter is addressed to, and a loose window made too many names look addressed.
- **"aanslag" is not a recognition word for Belastingdienst.** A municipal tax bill says
  it too (gemeentelijke belastingen), so it would label town hall post as Belastingdienst.
- **Closed lists as per-request aliases.** The AI is shown the workspace's labels and
  persons under short aliases for this request only; its answer is translated back and
  every id is checked against the workspace's own lists. Free text from the model is
  never stored as a label or addressee. What leaves the network: see
  `docs/PRIVACY.md` (names of labels, display names and name variants of persons; never
  ids, rules or page images). At most 50 persons and 100 labels (by name) are offered
  to the AI per letter.
- **A fixed colour palette for labels** (eight names). The CSP forbids inline styles, so
  the web has one CSS class per colour and the app maps each to its own; a free hex value
  would need inline styles.
- **Rule conditions are flat objects** (one condition type per object, no `anyOf`),
  because the contract test forbids `anyOf` (the iOS generator cannot read it). Limits
  on counts and lengths are checked in `rules.definition`.
- **The rules engine stays pure** (`apps.rules.engine`, no Django import): facts in,
  planned changes out. The executor does the database work.
- **No `remove_label` action.** Rules add labels and addressees only. Removal by a rule
  has no undo story that is simple to explain. Dropped until somebody needs it.
- **Undo is offered only while the rule's event is the latest event** for that label or
  person on the document. After a later change by hand the undo would reverse the wrong
  state; the user reverses it by hand (the same click). Undo also dismisses the matching
  suggestion, so the rule does not do it again.
- **No undo of a whole manual run.** The builder shows the match count before the run;
  undo is per document.
- **A manual run locks each document** (blocking `select_for_update`, not skip-locked,
  which could silently miss a document) and **one run per rule can be queued at a time**
  (queueing lock), so a double click does not run it twice.
- **The engine never sees a dismissed or missing target.** The document's dismissed
  labels and addressees are part of its facts and are never planned, so no later rule
  builds on them ("label X → label Y" does not fire after the user removed X). Actions on
  a deleted label or an archived person are dropped before evaluation for the same reason.
- **A failure while organising a processed letter keeps the AI's result.** Name
  matching, AI picks and rules run in a savepoint: when they fail, only their writes are
  rolled back, the proposals are stored and the letter goes to `needs_review`.
- **Rules respect the limits of 30 labels and 10 addressees per document.** The executor
  skips an applied or proposed change that would take the document over the limit;
  otherwise every later hand edit would be refused.
- **A manual run gives way to processing.** `apply_rule_to_existing` runs at priority -1
  (below `process_document`) and does one batch of 50 per job run, queueing the next
  batch with the last document id as cursor under the same queueing lock. When a fresh
  run of the rule is already waiting, the continuation is dropped: that run starts from
  the beginning.

## 2026-11-16: a new app must read an old server

People update the iPhone app before the server, and the iOS client is generated from
`docs/api/openapi.json`: a property under `required` makes the generated decoder refuse a
body without it. So a field added to an existing API schema always has a default in its
Pydantic schema and is never required (the server still always sends it). Request schemas
follow the same rule. `test_released_schemas_gain_no_required_properties` compares the
contract with `backend/tests/fixtures/openapi_1b.json`, the released 1b contract, and fails
when a schema that exists in both gains a required property. Schemas new in a phase are not
restricted. When a release ships, the fixture is replaced by that release's contract.
openapi-typescript makes list fields with a default factory optional but keeps scalar
fields with a literal default required; the web client is served by the same server, so it
only reads the optional lists with `?? []`.

## 2026-11-17: follow-ups to phase 1c

1. Migration `rules.0003` gives an unedited old Contracten or Belastingdienst preset rule the current definition; a rule the user changed is left alone.
2. A rule writes at most one `proposed` `RuleRun` per document, so processing a letter again does not count it twice.
3. A PostgreSQL deadlock or serialization failure is answered with 409 `try_again`, and the request transaction is rolled back.
4. A failure in the rules during `confirm_document` is caught in a savepoint (logged as type and document id); the user's review is stored. A deadlock or serialization failure is not caught: the whole confirm rolls back with 409 `try_again`, so the letter's rules still run on the retry.
5. `DocumentEventOut.actor_id` (additive); the web says "Jij" by id and compares names only when an old server sends no id.
6. `updateLabel` takes `LabelUpdateIn`; an empty or missing colour keeps the label's colour. The body schema's name changes (the generated iOS type at the next contract sync); the wire shape does not.
7. `testRule` reads the facts of all checked documents in bulk (`facts.facts_for_many`): a fixed number of queries (11).
8. `create_extra_labels` saves each label in a savepoint and skips a name PostgreSQL's `lower()` sees as taken.
9. The contract test also checks that released schemas and operations (with their `operationId`) still exist, that no released schema lost a property or changed a property's definition (all but `title`, `description` and `default`), that no released operation gained a required parameter, and that no released request body became required or changed its schema (one recorded rename: `updateLabel`).

## 2026-11-17: security review of phase 1c

1. `listRules` needs role `member`, as design 9.5 says (it was open to a viewer). Every other rules endpoint already needed `admin`. The web leaves Automatisering out of a viewer's navigation, and the rules pages do not ask a viewer's rules (a sentence instead of a 403 alert).
2. `testRule` runs inside the request, so it has a hard budget: at most the first 100,000 characters of each document (`TEST_TEXT_CHARS`) and 2,000,000 characters in all (`TEST_TEXT_BUDGET`, about 0.7 s of normalising). It stops before the document that would go over; `checked_count` is the number of documents it checked, and the web already says "N van de nieuwste M" when that is below the total. Only the first characters are loaded from the database. No contract change apart from the operation's description. Processing a letter still evaluates its whole text (at most 30 pages of 20,000 characters, in a background job), so for a document longer than 100,000 characters the test can miss a match, or report a "does not contain" match, that the real run would see differently.
3. Accepted, stays as is for now: before a document is confirmed, the sender and document type the AI proposed count as settled facts for rules, so a crafted letter can make an automatic rule on sender or type fire. The result is only a label or addressee from the workspace's own lists, and it can be undone. Label choices of the AI never trigger automatic rules.

## 2026-11-17: web interface moves to the Fluent 2 design language

The owner asked for a more enterprise look, "meer richting Microsoft". The web now follows
Fluent 2 (the calm, dense look of Microsoft 365 admin, Azure portal and Outlook on the
web) and keeps Brievie's own name, envelope-with-tick mark and navy. No Microsoft logo,
product name or icon is used. Behaviour, routes, API calls and roles are unchanged.

- **Tokens in one place.** Every colour, type size, radius, shadow and spacing step is a
  custom property on `:root` at the top of `web/src/styles.css`; components use only
  tokens. Type: the system stack led by `"Segoe UI Variable", "Segoe UI"`, no web font;
  Fluent ramp (caption 12/16, body 14/20, subtitle 16/22, title 20/28, large title 28/36),
  weights 400 and 600 only. 4 px spacing grid; radius 4 px (8 px on dialogs); Fluent
  shadows (`shadow2`/`shadow4` on surfaces, `shadow16` on menus, `shadow64` on dialogs);
  no gradients. Controls are 32 px high, 40 px on a touch screen (`pointer: coarse`).
- **Brand colour.** Interactive elements (primary buttons, links, selection, focus) use
  Fluent's brand blue ramp (`#0F6CBD`, hover `#115EA3`, pressed `#0C3B5E`, tint
  `#EBF3FC`). Its hue (208°) is that of Brievie's navy (212°), so it reads as Brievie, and
  white on it is 5.4:1. The navy `#16293F` stays for the app bar and the brand panel of the
  login and setup screens. Dropped: the navy as the button colour (on navy chrome a navy
  button disappears, and a second, lighter blue was needed for links and focus anyway).
  Every text/background pair is checked for WCAG AA (lowest: white on `#0F6CBD`, 5.4:1;
  secondary text `#616161` on `#F5F5F5`, 5.7:1; status, label and persona tints 5.9:1 or
  more). Disabled text (`#BDBDBD`) is exempt, as WCAG allows.
- **Status** in the Fluent way: success, warning, error and info as a tint, a border, a
  darker text colour and an icon, never colour alone. Message bars replace the ad hoc
  `alert` and `notice` blocks; badges replace `tag`.
- **Layout.** A 48 px app bar (menu button, mark and name, account menu with the name,
  e-mail address and "Uitloggen"), a navigation pane with icon and name and a brand bar on
  the selected page, then the page: title, optional breadcrumb (document and rule editor),
  a short description and a command bar (a plain row: main action first, the rest as
  subtle buttons).
  The pane folds to a 48 px icon rail with the menu button (remembered in `localStorage`,
  wrapped in try/catch); below 1200 px it is a rail by default and opens over the page;
  below 640 px it is hidden and opens as a drawer (Escape or a click on the backdrop
  closes it; it is not a focus trap). Tables are a details list: 36 px header, 40 px rows,
  row hover, no sort arrows (nothing sorts). On a phone (below 640 px) the post list is a
  card per letter (sender, status, kind, date, persons, labels) instead of a table that
  scrolls sideways.
- **Icons.** Our own line icons (`web/src/components/icons.tsx`): 20 px, 1.5 px stroke,
  inline SVG, always `aria-hidden` next to a text. Dropped: `@fluentui/react-icons`
  (a dependency for some twenty icons, and its look is Microsoft's own).
- **No component library.** React Aria Components stay for the accessible behaviour;
  Fluent UI React (`@fluentui/react-components`) is not adopted. It would bring a good
  data grid, combobox and dialog, but it styles through Griffel (CSS-in-JS that injects
  `<style>` elements at runtime), which the strict CSP (`style-src 'self'`) blocks unless
  styles are extracted at build time with an extra build plugin; it adds roughly 150 to
  250 kB gzip, and every screen and its tests would be rewritten. Revisit when the data
  grid needs sorting, column resizing or row selection.
- **CSP.** No inline style or script was added: the select chevron and checkbox tick are
  `data:` SVGs in the stylesheet (allowed by `img-src 'self' data:`). Checked in a browser
  against a build served with the production CSP: no violations.
- **Accessible names.** None changed. The account menu moves "Uitloggen" and the e-mail
  address one click deeper (behind the button "Account"); two tests open the menu first.
  New names: the button "Menu" (with `aria-expanded`), the dialog "Account" and the
  breadcrumb navigation "Kruimelpad".
- **Dark mode** is not built. The tokens are structured for it: a dark theme is one block
  that redefines them under `prefers-color-scheme: dark` and `[data-theme="dark"]`.
- **Dropped:** upper-case table headers and section labels (sentence case, as Fluent),
  44 px controls on desktop (32 px, enterprise density; 40 px on touch), the full-height
  navy sidebar, and an overflow menu in the command bar (the few commands wrap instead).
- Screenshots of the post list, a document, the inbox and the rule builder at 1440, 1024
  and 390 px are in `docs/ui/fluent/` (made-up letters and names).

## 2026-11-17: recorded consent for AI

Design: `docs/superpowers/specs/2026-11-17-ai-consent-design.md`. Choices 1 to 4 were
put to the owner and taken as proposed.

- **An append-only table, not columns on `AISettings`.** `AIConsentEvent`
  (`pipeline_aiconsentevent`, RLS enabled and forced): `event` (`granted`, `changed`,
  `switched_off`), `mode`, `supplier`, `host`, `model`, `actor` (user, null for the
  command line), `actor_label`; `created_at` is the moment. It is the history. The state in
  force is `AISettings.consented_base_url`, written in the same transaction under a row
  lock, so it depends neither on the order of rows nor on the server's clock (a Pi
  without a clock battery can start in the past). Only `settings_service.configure` writes it, in the transaction that writes
  the settings. A generic audit log was not built: its shape is not known yet.
- **Consent covers one address** (host, port and path; behind a gateway the path picks
  the service). `granted` is written when somebody agreed to an external service;
  another model or key at the same address is `changed` without a question; any other
  address needs a new consent. The event keeps only the host. Switching off or moving to `local` ends it.
- **`local` is recorded, not asked** (owner): nothing leaves the network.
- **The pipeline enforces it** (owner). `provider_for` raises `ai_not_configured` for
  `external` unless `consented_base_url` equals `base_url`. This also covers an
  address changed by hand. Consequence: a workspace already on `external` reads no
  letters with AI after this upgrade until `configure_ai` is run once; letters scanned
  in between fail (as with a wrong `local` address) and are retried by hand. The
  Claude SDK client no longer follows redirects, like the OpenAI-compatible one.
- **The supplier is `custom` when the address is not the preset's host**, so the name
  and country of Mistral are never shown for somebody else's server. For `custom` the
  country is "unknown": we do not guess it from a host name.
- **`configure_ai`**: types `akkoord` at a terminal, or `--accept-external-ai` in a
  script; the notice is printed in both cases and the settings are checked before the
  question. Without a terminal and without the flag it refuses. The API key is asked
  after the consent.
- **`AiStatusOut` gains `supplier`, `host`, `since`** (nullable, default null). This
  replaces "nothing about the service itself" from phase 1c: a member may know where
  the text of their post goes. Still no model, full address or key, and no host for
  `local`. `since` empty with mode `external` means: no consent, no letter is read.
- **One line for every member** (owner) on the Inbox and Post pages; no per-member
  "read" click until members can be invited (1d). The countries per supplier are
  repeated in `web/` (and will be in the iOS app): the API gives the supplier key, the
  client the sentence.
- Not done: consent in the web interface (comes with the AI settings screen, 1d; the
  service already takes an `Actor` with a user), a database rule that forbids UPDATE and
  DELETE on the table, a screen that lists the history.

## 2026-11-17: AI settings in the web interface

Design: `docs/superpowers/specs/2026-11-17-ai-settings-web-design.md`. The owner
delegated the choices.

- **One place for the rules.** `updateAiSettings` (`PUT /workspaces/{id}/ai`, role
  admin) calls `settings_service.configure`, as `configure_ai` does. `external_notice`
  moved from the command to the service; the command and `previewAiSettings` give the
  same text (its last line no longer names `--mode off`).
- **The client echoes what it agreed to.** `previewAiSettings` returns the notice and
  the `address` it is about; `updateAiSettings` takes `consent_address` and `configure`
  counts it as consent only when it equals the address it resolves itself, under the
  row lock. Otherwise 409 `ai_consent_required`. Rejected: a bare `consent: true` (says
  nothing about what was read) and a signed token (more machinery than the address
  comparison, which is exactly what a consent covers).
- **A tick box, not a typed word**, in the browser: the dialog, the tick and the
  server's comparison are the explicit act. The command keeps `akkoord`.
- **The key is write-only.** `AiStatusOut.has_api_key` (default false) is all that is
  read back. Without `api_key` the stored key stays when mode and address are the same;
  otherwise 422. A key that moved to a new address would be sent to another company.
- **Errors.** Settings that do not pass are `AiSettingsError` with a reason; the API
  answers 422 `ai_settings_invalid` with a Dutch sentence per reason. The command still
  prints the English message.
- **Throttled**: 10 per 10 minutes per caller and workspace
  (`CallerThrottle("ai_settings")`), not per client address as setup and pairing are:
  Ninja throttles before the role check, so with a shared address a viewer could use
  up the administrator's attempts and keep them from switching AI off.
  Raised to 30 per 10 minutes on 2027-01-02: see there.
  `previewAiSettings` writes nothing and is not throttled.
- **`listAiSuppliers`** gives name, country, host and default model per preset, so the
  form does not repeat them. (`AiStatusLine` still has its own sentence per supplier.)
- **No "Test de verbinding" button.** Possible without letter text (a fixed one-word
  prompt), but it needs a new provider method for both APIs and an outbound call from
  inside a web request, where the request transaction is open. A wrong key shows at the
  first letter as `ai_key_rejected`. Belongs with the wizard (1d).
- **The model is read back to an administrator only** (`AiStatusOut.model`), so that
  replacing the key does not silently put the model back to the preset's default. The
  full address is still never read back: a workspace on an own address is told to type
  it again, and with the same address is asked nothing and keeps its key.
- **An own address through the web interface is always OpenAI-compatible** (the form
  sends supplier `openai`, so a model is required). An own address that speaks Claude's
  API stays a job for `configure_ai`.
- **The notice names a preset only for the preset's exact address.** Another port or
  path at the same host is shown as the whole address with country unknown, because
  that address is what the consent is for.
- **`local` got stricter** now that it can be set from a browser: link-local addresses
  (where a cloud keeps its metadata service) and IPv6 forms that carry a public IPv4
  address (6to4, Teredo, IPv4-mapped) are refused. Accepted: an administrator of a
  workspace can make the server post letter text to a service on the server's own
  network; that is what `local` is. On a server shared by workspaces that do not trust
  each other's administrators this needs a server-wide switch; noted for the
  enterprise layer.
- **The actor label is `api`** for the web interface and the app alike (an
  administrator's paired device may call the endpoint too); the user is recorded.
- **The page "AI" is for every member**; only an administrator gets the form.
- Checked in a browser against a local server with a throwaway database and a made-up
  key: switching on with the dialog, the status line after it, the phone width. Not
  checked: a real AI service.

## 2026-11-17: Back-up and restore (B1)

1. The database role `brievie_backup` exists: `LOGIN`, `BYPASSRLS`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `CONNECT` on `brievie`, member of `pg_read_all_data` (read-only). Only the back-up keeper and the storage sweep use it, for `pg_dump` without `--enable-row-security`. This changes the premise of the 1d design (`2026-11-17-fase-1d-leden-rollen-sso-design.md`, line 119, "deliberately do not have"): the **application's** roles (`brievie_owner`, `brievie_app`) still cannot bypass RLS. A new server gets the role from `deploy/postgres-init/01-roles.sh`; an existing one from `deploy/ensure-backup-role.sh` (`make dev`; idempotent), both through `backup-role.psql`. Its password is `BRIEVIE_BACKUP_DB_PASSWORD` in `deploy/.env`.
2. The default back-up password `BRIEVIE_BACKUP_PASSWORD` is derived from the master key: `HKDF-Expand(SHA-256, length 32, info "brievie/backup-password/v1")`, hex (`apps.common.crypto.derive_backup_password`). HKDF-Expand only, since the master key is already 32 uniformly random bytes (RFC 5869 section 3.3); it equals `HMAC-SHA256(master key, info || 0x01)`. So the master key alone opens the back-ups. It is derived only inside the container, by `manage.py derive_backup_password` (`./brievie` appends its output to `deploy/.env`), never on the host: there the only tools are openssl, which takes an HMAC key only as a command-line argument that any local user can read from the process list, and python3, which a NAS may not have. A secret is never an argument of a started process: `init-env.sh` substitutes passwords with shell built-ins, and `01-roles.sh` and `ensure-backup-role.sh` give psql the passwords on stdin (`\set`). The label and the construction never change: existing back-ups depend on them.
3. **restic 0.18.1** (BSD-2-Clause) makes and checks the back-ups: encrypted, deduplicated, incremental, with folder, S3, SFTP and REST destinations in one tool. The image copies its static binary from the official image `restic/restic:0.18.1`, pinned by version and index digest (amd64 and arm64 both published, so a NAS on ARM works). At least 0.17 is needed (`--stdin-from-command`, exit code 12 for a wrong password, `RESTIC_REST_*`). Rejected (spec D 4.1): age or tar plus age (every back-up a full copy; deduplication, retention and verification would be ours), borg (comparable, but no S3 backend confirmed) and volume tarballs (stack stopped, unencrypted, tied to the PostgreSQL major).
4. **postgresql-client-18** from the PostgreSQL apt repository (PGDG; the signing key is pinned by checksum in the Dockerfile) gives `pg_dump` and `pg_restore` in the image. Debian's own client lags the server; `pg_dump` refuses a server newer than itself. The client major equals the server image's major (`postgres:18`); `test_pg_client_major_matches_the_server` compares compose, CI and the Dockerfile, so client and server move together in one change.
5. Two containers run the back-up code, from the same image (`BRIEVIE_IMAGE`). The **keeper** is always on and serves only the Procrastinate queue `backup`, as uid 10001. It holds the app role (queue, `BackupRun`), the read-only back-up role, the back-up password and the destination credentials, and mounts the documents and the CA copy read-only. It holds no master key, no superuser or owner password: a compromised keeper reads what it backs up but can neither decrypt documents nor change the schema. The **admin** container (compose profile `admin`, `run --rm --no-deps`, root) is one-off: set-up, restore and deriving the back-up password. It alone holds both the master key and the superuser password, and mounts every volume writable. Caddy copies its CA (keys included) to the `caddy-authority` volume for the back-up (`caddy-publish-root.sh`, files 0600 owned by 10001); the api and worker never mount it. The image creates `/data/authority`, `/data/backup-config` and `/backup` owned by 10001, so a back-up before Caddy's first certificate still finds its source paths.
6. **The storage sweep** (`sweep_storage [--delete]`, run as uid 10001 through `./brievie sweep`; run by hand in the admin container it runs as root) closes the "orphan files" gap; the earlier notes about it (phase 1b, "Known gap: orphan files" and the open item about a lost connection at commit) are hereby closed. It lists, and only with `--delete` removes, `<uuid>/<uuid>/<n>.page` and `.tmp-*` files that no `documents_documentpage.storage_path` names. The known paths are read as the back-up role with `row_security = off`, so a role that cannot bypass RLS fails instead of listing live pages. The files on disk are listed before the database is read, files younger than 24 hours are skipped (and checked again just before the unlink), deleting goes through directory descriptors with no symlink followed, directories are never removed, and when any stored path is not in the page layout `<uuid>/<uuid>/<n>.page` (or none matches a page file on disk) it refuses (`internal_error`) instead of calling everything an orphan. Output is counts and total size, never paths. It holds the back-up lock, so it never runs beside a back-up or restore. When the database knows no pages at all while page files exist on disk (an empty or wrong database, for instance a back-up URL that points at another server), the sweep refuses and lists nothing; there is no override flag. Old `.tmp-*` files alone are still listed then.
7. **Destructive functions carry their own path guard** (`apps/backup/safepaths.py`), after a test once ran an unguarded "empty this directory" against `/` on a developer's Mac. Every function that deletes, empties, overwrites or chowns judges its own path first, whoever calls it, and refuses with `unsafe_path` ("Brievie weigert deze map te wissen of te overschrijven, omdat dat niet veilig is."). `_empty` (restore `--replace`) and `delete_orphans` (the sweep) accept only the configured directories (storage root, authority copy, config folder; the sweep only the storage root), and refuse a relative path, a path with `..`, `/` or one directory below it, the home directory and its ancestors, a real folder inside a home directory, and any path that is a link or is reached through one (except a system link directly below `/`, such as macOS's `/var`). So the sweep still lists through a linked storage root but no longer deletes through one. `_place_authority` accepts only an absolute `…/caddy/pki/authorities/local` without links, and removes only the leaf directory `…/caddy/certificates/local` derived from it. The restore output, the back-up marker and the chowned repository tree must resolve strictly inside their folder or mount (chown never follows a link), and `write_private` writes only a plain file name. Testing rule: a guard is built and tested as a pure function first; a refusal test of a destructive function replaces its primitives (`os.scandir`, `os.unlink`, `shutil.rmtree`, `os.replace`, `os.chown`, `Path.unlink`, …) by recorders that fail when called; destructive code never runs against a real path outside the test's `tmp_path` or a container.
8. **A fixed allow-list, a clean-up after every restore, and deletion through descriptors** (second safety round; supersedes the "configured directories" rule of item 7). What may be emptied, restored into or swept no longer comes from the settings that name it: only `/data/documents`, `/data/authority` and `/data/backup-config` (the sweep only `/data/documents`; Caddy's authority only `/caddy-data/caddy/pki/authorities/local` and its leaf `/caddy-data/caddy/certificates/local`; `/backup` never), or, for tests only, a path strictly inside a temporary folder that is itself proven safe (not `/`, not a home directory or near one, not above a production path, at least three components unless `/tmp`). A directory must also be the configured one, contain no glob character, and not equal, contain or lie inside the back-up mount or another of the three. Home directories are found by inode from `$HOME` and the password database, and `/Users`, `/home` and root's home are refused in any spelling. Settings paths are absolute or refused, so an empty `BRIEVIE_BACKUP_MOUNT` is never the current directory. Every restore (with or without `--replace`) judges the three directories before restic starts; restic gets exactly those as includes, with `--` before the snapshot id (8-64 hex characters). Afterwards the three trees are walked through descriptors: links, devices, fifos and sockets are removed (`restore_files` reports the count in one line), setuid, setgid and sticky bits cleared, and as root everything goes to uid 10001; a file with more than one hard link keeps its owner. All deleting, writing and chowning (`_empty`, the authority and its leaf, the repository hand-over, the marker, `write_private`, the restore output) opens the directory component by component with `O_NOFOLLOW`, checks it is the directory that was judged, and works relative to directory descriptors (`safepaths.open_dir_nofollow`, `empty_dir`, `clean_tree`, `chown_tree`); nothing crosses into another file system. The authority is read from the restored copy without following a link, regular files of at most 64 KiB only. Behaviour changes: a custom `BRIEVIE_STORAGE_ROOT` (or authority or config folder) outside the fixed list is refused for `restore_files` and for `sweep --delete` (`directory_not_allowed`, with a Dutch sentence that names the fixed folders; a bind mount still appears as `/data/documents` in the container, so normal installations are unaffected); `restore_fetch --out` must be a new or empty folder that is no data or back-up volume; the restored `.env` keeps none of the back-up's host lines (`BRIEVIE_BACKUP_DIR`, the repository and its credentials, `BRIEVIE_IMAGE`, `COMPOSE_PROJECT_NAME`, the ports): `./brievie` sets them from the installation that restores, and `restore_fetch` names what it left out in one line on stderr; `init-env.sh` links a fresh `.env` into place (never over one made meanwhile) and refuses a `.env` that is a link. In tests every directory setting and the restic binary point into the test's `tmp_path` by default, and one shared `Recorder` makes any destructive primitive or process start fail a refusal test.
9. **Third safety round (image side).** The test exception of the path guards no longer trusts `TMPDIR`: production accepts only the fixed list, and the test suite installs its own `tmp_path` as the one test root (`safepaths.allow_test_root`, from the autouse fixture; refused for `/`, a home directory or anything at, in or above one, a root shallower than three components, or one overlapping a production volume). Restore-side restic reads (`snapshots`, `dump`, `restore`, and `cat config` when used for reading) take `--no-lock`, so a restore source may be mounted read-only; the admin container's `/backup` mount takes its mode from `BRIEVIE_BACKUP_MOUNT_MODE` (default `rw`, `./brievie` sets `ro` for the restore steps; the keeper's mount is unchanged). Before restic writes, the three target directories are walked through descriptors and a restore is refused (`restore_target_unsafe`, with or without `--replace`) when they hold a link, a special file or a file with more than one hard link; after the restore such a hard-linked file is removed and counted rather than kept with a foreign owner. Placing Caddy's authority happens on a fresh machine before Caddy first starts (a Caddy that started would make an authority of its own and every paired phone would have to pair again), so it makes exactly the chain `caddy/pki/authorities/local` below the existing volume `/caddy-data` and nothing else: each component through its parent's descriptor (0700, no link followed, an existing link or non-directory refused with `unsafe_path`); only a missing `/caddy-data` (the volume is not mounted) is refused with `caddy_not_ready`. The leaf directory `…/caddy/certificates/local` is removed only when it exists and is never made. The restored `.env` also drops every `COMPOSE_*` and `DOCKER_*` key, and `make` reads `export COMPOSE_PROJECT_NAME=…` like the plain form.
10. **The CI job `restore` proves a back-up restores onto an empty machine, on every change.** On a GitHub runner it makes a server (`./brievie start`), seeds one user, two workspaces with a one-page letter and a recorded AI decision each, and a paired device (`.github/scripts/restore-seed.py`, through the app's own services; AI stays off), backs up to a folder under `$RUNNER_TEMP` (a named volume would go with `down --volumes`), then destroys everything: containers, every volume of the project, `deploy/.env`. It restores from the folder and the master key alone (key on stdin), and again over the running server with `--replace`. After each restore one request per seeded page (`.github/scripts/restore-check.sh`) must return the seeded bytes over a connection that trusts only the **old** authority (`--cacert`, never `--insecure`): that single hash proves the sealed page opens, the workspace is complete, the device token still signs in and the certificate chains to the old authority; the fresh authority is also byte-identical to the saved one, and `./brievie backup` and `./brievie status` work again without handwork. The job prints no logs (they hold the installation code) and keeps the token out of every process argument. It cannot prove: a real or slow disk, an external disk or a Synology (the runner's folder is a plain ext4 directory owned by uid 10001), a Linux host other than the runner's Ubuntu, a REST or S3 destination, a restore on another host name (pairing again), or an authority older than a week (D 4.7: a clock moved forward in the Caddy container or a pre-made authority fixture; belongs with the B2 restore test). Those stay with the manual proofs in `SELFHOST.md` and with B2.
11. **Retention, and the fourth safety round.** Retention is `forget --prune --group-by host,paths --keep-within 2d --keep-within-daily 7d --keep-within-weekly 1m --keep-within-monthly 1y`: every snapshot of the last two days (counted from the newest) stays, older ones thin out to one a day for a week, one a week for a month and one a month for a year. Why: the daily rule alone keeps one snapshot per day, so a second back-up on the same day removed the first; the CI restore job found the safety back-up made right before `restore --replace` pruning the run the user had chosen, after the database had already been dropped. The safety back-up of a restore (`backup --no-prune`, stored as `requested_by=restore`) applies no retention at all. Before its destructive step `./brievie` can check cheaply that the chosen run still has both snapshots (`restore_check --run <id>`, read with `--no-lock`, exit 0/1), and `backup_status --list` lists the runs on the destination (id, date, complete; no paths), which the `run_not_found` sentence points to. `restore_database` and `restore_files` find the run before they change anything. Also in this round: every path guard first judges the path's text (absolute, depth, home trees, the fixed list, the test root) and only then looks at its components, and nothing is listed, opened or created before a path is accepted, so the outcome is the same on Linux (where `/etc` is a directory) and macOS (where it is a link); the restore output folder is exactly `/out` (the staging bind mount) or a folder in the test root, the back-up mount exactly `/backup`, and the sweep judges its root before it lists it (a linked storage root is no longer listed either).
12. **Fifth safety round: what a back-up is, what retention may remove, and the restored queue.** Retention now runs, per installation, in this order: list the installation's own snapshots (`snapshots --host <host>`); stop, without removing anything, when one lies more than 24 hours ahead of now (the run is recorded as succeeded with the warning `clock_skew`, which `backup_status` shows: retention is relative to the newest snapshot, so one wrong clock would otherwise remove almost everything); remove runs that have only one of their two snapshots and are older than 48 hours, by their run tag; remove safety back-ups older than 30 days, counted from now, by their run tag (not with `forget --tag kind:safety --keep-within 30d`: restic counts `--keep-within` from the newest snapshot of the group, so a lone safety snapshot would never expire; checked against restic 0.18.1); then `forget --prune --host <host> --group-by host,paths --keep-tag kind:safety --keep-within 2d --keep-within-daily 7d --keep-within-weekly 1m --keep-within-monthly 1y`. Nothing of this on append-only. Both snapshots of a run carry the run's start as their time (`--time`, UTC; restic gets `TZ=UTC`), so retention can never keep one half of a run and drop the other (found by review: the halves lie in different groups). The safety back-up of a restore (`backup --safety`, older name `--no-prune`) is tagged `kind:safety` on both halves, applies no retention, is kept by ordinary retention and goes after 30 days; with `BRIEVIE_WRAPPER=1` the command prints `safety_run_id=<id>`, and an ordinary back-up that was already open is waited for first. The restic host is `brievie-<first 12 hex of the installation id>` when `/data/backup-config/installation-id` is a regular file holding 32 lowercase hex, else `brievie`; so two installations on one repository never prune each other. Snapshots made before this change stay under the host `brievie` and are no longer pruned automatically; `backup_status --list` (which, like `find_run` and `restore_check`, never filters by host) still shows and restores them. The installation id is never part of a back-up (excluded from the files snapshot), is never restored (restic restores of the config folder only `manifest.json` and `env`), and `--replace` keeps it when it empties the config folder. A back-up without the `.env` copy fails (`env_copy_missing`) before anything is made, because `fetch` needs that copy. The clean-up after a restore also runs when restic fails (a failing clean-up never hides restic's error), and a restore never restores extended attributes or ACLs (`--exclude-xattr '*'`). Every dump holds the job of the back-up that made it, fetched and holding the task lock `backup`: right after `pg_restore`, in the transaction that closes the restored runs, the restored queue is settled with Procrastinate's own SQL (back-up jobs that wait or run become `failed`, running jobs of other queues go back to `todo`, the old server's workers are unregistered), so a new back-up job is fetched at once instead of after the stalled-job retry (confirmed in a container of brievie-b1: before the fix the fetch returned nothing, after it the new job). The destructive commands (`restore_database`, `restore_files`, `sweep_storage --delete`, `backup_init`) refuse to run without `BRIEVIE_IN_CONTAINER=1`, which the image sets (`not_in_container`); the test suite is let through by the test root it installs. `backup_init` repairs an invalid marker when the repository opens with the configured password (else `wrong_password`). `init-env.sh` recognises its keys in every spelling (`export`, quotes, spaces), and `ensure-backup-role.sh` reads the project with the Makefile's own expression. CI's backend job runs the real-restic tests with the image's pinned restic (they fail there without it); the `restore` job only runs on a GitHub-hosted runner. Also: a restore reads a folder source with `--no-lock` (it is mounted read-only) but a remote one (`rest:`, `s3:`) with restic's shared lock, so another server pruning it cannot pull packs from under the restore; an abandoned run is removed only when it lacks one of its two snapshots (one that died after its files snapshot is a whole back-up); and `_empty` and the pre-restore check refuse a tree that holds the back-up mount itself (`BRIEVIE_BACKUP_DIR` inside a data volume's host path).

## 2026-11-18 — Phase 1d part A: members, roles, devices

Built from `docs/superpowers/specs/2026-11-17-fase-1d-leden-rollen-sso-design.md` (the
design) and `docs/superpowers/plans/2026-11-17-host-1d-a-leden-apparaten.md`. Private post
(part B), second factor and SSO (part C) and the external address (part D) are not built.
No new dependency was added in this part. This section supersedes two lines of "Open
items": "Device tokens never expire…" (they do now, item 8) and "Removing a member must
unlink their person…" (it does, item 11). The "database rule that forbids UPDATE and
DELETE" that "AI settings in the web interface" left open is done for the consent history
(item 1).

1. **The audit log.** Two tables, `audit_workspaceauditevent` (workspace rows, forced RLS)
   and `audit_serverauditevent` (sign-ins, devices, server admin; read by server admins).
   `apps.audit.services.record()` is the only writer. It accepts only a code of a closed
   list and, per code, only listed value keys with short text, numbers or flags. A name is
   stored only for people, devices, invitations and workspaces; labels, rules, documents,
   exports and sessions are an id only, because a label or rule name can hold what
   the log must never hold. The rows have no foreign keys (the workspace field is
   `db_constraint=False, on_delete=DO_NOTHING`), so deleting a user or workspace never
   needs a right the app role lacks. The migration REVOKEs UPDATE, DELETE and TRUNCATE for
   `brievie_app` on both audit tables **and on `pipeline_aiconsentevent`** (the AI consent
   history), and GRANTs SELECT and INSERT; the test checks the privileges of
   `brievie_app` itself, because the suite runs as the owner and would not notice a
   forgotten REVOKE. A restore keeps the privileges (`pg_restore` runs without
   `--no-privileges`). Old rows leave only through two `SECURITY DEFINER` functions owned
   by the schema owner (`brievie_purge_workspace_audit`, `brievie_purge_server_audit`)
   that refuse a cut-off younger than 90 days; the nightly job `purge_audit_events` calls
   them with `BRIEVIE_AUDIT_RETENTION_DAYS` (default 365, minimum 90, refused at start-up
   below that). Note on cascades: `AIConsentEvent.workspace` is `CASCADE` and its `actor`
   `SET_NULL`, so a workspace or user deletion as the app role now fails on that table.
   No code deletes either today; a later one must run as the owner, or keep the history
   some other way. The purge walks the workspaces that exist, so the rows of a workspace
   that was deleted later would stay until that deletion handles them on purpose.
2. **Server admin.** `User.is_server_admin`; a server admin reads the server log and may
   act on accounts that live in more than one workspace. There is always at least one
   active server admin: every path that takes the power away (`set_server_admin
   --remove`, deactivating the account) takes the row lock `lock_active_server_admins`
   and answers `last_admin` when it would be the last one. A second one is appointed on
   the server with `manage.py set_server_admin`; a web page for that belongs with part C.
   Workspace creation stays at `/setup`.
3. **`start_session` is the only sign-in.** `apps.accounts.sessions.start_session` is the
   only caller of Django's `login` (a test scans `apps` and `brievie`) and writes the
   `UserSession` row; a session without a row is signed out (the middleware fails
   closed). Part C hangs the second factor on this one place. The `user_logged_in`
   receiver that records sessions exists only in the test run (`conftest`), so a stray
   `login()` in production gives a session that does not work.
4. **Web sessions** end after 14 days idle or 90 days in all, whichever comes first
   (`BRIEVIE_SESSION_IDLE_DAYS`, `BRIEVIE_SESSION_MAX_DAYS`; the idle limit may not exceed
   the other). Enforced twice: by Django's own expiry and by an explicit check of both
   limits in `UserSessionMiddleware`; an hourly job removes sessions past a limit. The
   limits are environment settings until part C's server settings page; both the api and
   the worker read them, so compose passes them to both.
5. **People administration is web-session only.** Every endpoint that administers
   members, accounts, invitations, roles, devices or sessions of others, workspace
   settings, the log and the export uses `auth=session_auth`, never the default that also
   takes a device token (a test per endpoint: a device token gets 401). A stolen phone
   must not be able to manage people. `listMembers` is the one read the app may use. Every
   response that carries a secret once (reset link, invitation link, pairing code or
   link) sets `Cache-Control: no-store`.
6. **Reset links.** An admin makes one for a member ("Herstellink"); nobody makes one for
   their own account (403 `own_account`: a stolen admin session must not set a password
   without the current one). Only the SHA-256 of the token is stored. The link is
   `/wachtwoord-herstellen#<token>`: the token sits in the fragment, never in a query string, and goes
   to the server in a POST body. It works once and for 24 hours, and only while its maker
   still may act on the account: the authority rule is checked when the link is made and
   again when it is used. Every dead link (unknown, used, expired, revoked, maker no
   longer allowed) gets the same sentence. Completing a reset ends every session of the
   account, **revokes every paired device** (a reset is what one does after a suspected
   break-in; the member pairs the phone again) and every other open link, and leaves a
   notice. The same holds for `manage.py reset_password`. **Binding for private post
   (1d-B), decided by the owner on 2026-11-19:** once a member can have private letters,
   only the server admin makes a reset link for that member; a workspace admin gets 403.
   A reset link is a way into the account, so whoever makes one could read that member's
   private post. What the log cannot prove: the
   completion row has no asserted actor (nobody proved it was the member) and carries the
   maker's id as `reset_by`. Said plainly: after an admin's reset the admin can sign in
   with the new password and dismiss the notice from that later session. Only the session
   the reset itself started cannot dismiss it (`can_dismiss` is false there). So the
   notice does not stop an admin who misuses a reset; the audit log keeps the trace (the
   link's creation, its maker's id on the completion, the revoked devices), in rows
   the application cannot change or delete.
7. **Notices** ("meldingen") are composed in Dutch on the server (`AccountNotice`), so
   the web and a later iOS screen show the same sentence.
8. **Device tokens expire 180 days after their last use** (`TOKEN_IDLE_LIMIT`). The
   install moment of the update is one row (`TokenExpiryStart`), so no phone stops on the
   day of the update. An expired token is revoked when it is noticed (a conditional
   update, so the expiry is logged once) and the request gets the same `401
   not_authenticated` as a revoked token. The app sends `X-Brievie-App-Version`; the
   server stores it at most once a day (`app_version_at`). `Device.paired_via` records
   how a device was paired (part C reads it for SSO).
9. **Pairing by proof.** The link is `brievie://server#v=1&url=…&ca_sha256=…&pairing=…`
   (fragment, URL-encoded, no code in it). From a link the phone never sends the typed
   code: it asks `createPairingChallenge` for a one-time nonce (valid five minutes) and
   sends `proof = HMAC-SHA256(key, "brievie-pair-v1" || nonce || trust binding)`, with
   `key = PBKDF2-HMAC-SHA256(code, "brievie-pair-v1" || pairing id, 600,000 rounds)`.
   The code has only 40 bits, so a relay that saw one HMAC keyed with the bare code could
   try every code offline within its ten minutes; 600,000 rounds make that cost years of
   GPU time, while phone and server pay about half a second once per code. Salting with
   the pairing id lets the server keep the derived key (sealed with the master key) and
   not the code. The trust binding is the SHA-256 of the CA the phone pinned, or, for a
   publicly certified host, the lower-case host name it connected to; a relay with
   another CA or host cannot make a proof the server accepts. **Hosts no public authority
   certifies** (`.local`, `.lan`, `.home.arpa`, `.internal`, single-label names, private,
   loopback and link-local addresses) **get no host binding**: only the CA pin binds
   them. **The phone enforces the 43-character nonce**: the proof's fields are not
   length-prefixed, so a nonce of another length could shift bytes between nonce and
   binding. **A version 2 of the proof must length-prefix its fields**; version 1 stays
   as it is, because the shared test vector (`tests/fixtures/pairing_proof_v1.json`, the
   same bytes in the iOS app) pins it. Five wrong proofs burn the code; whoever learns
   the pairing id can burn it (the user makes a new code; accepted). The QR code and
   `pairDevice` stay exactly as in 1c. `createPairingCode` is limited to 10 per 10
   minutes per caller. An address that is not in `BRIEVIE_PUBLIC_URLS` makes proofs fail
   and burns codes. The app contacts nothing when a link is opened until the user taps
   "Server zoeken"; it then shows the address it found; without a certificate pin it
   keeps only that one proven address.
10. **Invitations** are server rows (`Invitation`), not workspace rows. Only the token's
    hash is stored; the link is `/uitnodiging#<token>` (fragment, POST body for the
    lookup and the accept, `history.replaceState` removes it from the address bar). Valid
    1, 7 or 30 days, default 7; works once. **The maker must still be an active admin of
    the workspace**: an admin who lost the role cannot hand out the role any more, and
    their open links end (demotion, removal or leaving of an admin revokes them, audited). The lookup
    and the accept answer one sentence for every dead link, and cost one query whatever
    the reason. Role, person and e-mail address are fixed by the maker; the invitee
    chooses none of them. **An e-mail address on an invitation proves only that the
    address the account stores equals it.** No mail is sent and nobody proves control of
    the mailbox, so it is not proof that the invitee owns that mailbox: part B must not
    rest private post on it (a person with private post accepts only with an existing
    account or with proof given outside the system). An existing account is found only by
    its address with its own password (the sign-in lockout applies); a new account whose
    address is taken answers 409 `account_exists`. The lookup shows the workspace's AI
    line, including the flag `has_api_key`, to anybody who holds the link (accepted: a
    flag, never the key; it closes the per-member "read" step 1c deferred). Reactivating a
    switched-off account happens only here, with the account's own password.
11. **Roles and members** change only in `apps.workspaces.members` (role change, removal,
    leaving), always under one lock on the workspace's memberships in id order. A
    workspace always keeps an admin (409 `last_admin`). Removal unlinks the person with a
    queryset `update()` before the membership goes (`Person.save` refuses a user who is no
    longer a member), revokes what an admin made when they lose the role (open invitations
    of this workspace, their reset links) and records the invitations. **Reset-link
    revocation on demotion is server-wide and not audited** (accepted): a reset link
    belongs to an account, not to a workspace, so it stops every open link the person
    made, also one made as admin of another workspace; no log row says so.
12. **Deactivation.** When the last membership goes (removal, leaving) the account is
    switched off in `accounts.account_state.deactivate_account`: web sessions end, devices
    are revoked, unused pairing codes are deleted, reset links for it and made by it stop.
    **It also takes the server-admin flag away** (and records `server_admin_revoked`), so
    an invitation that brings the account back can never bring server authority back; a
    returning server admin is appointed again with `set_server_admin`. A workspace admin
    never deactivates a server admin (403 `server_admin_only`), and nobody deactivates the
    last active one. The rule for acting on another account is one function,
    `account_authority`: 404 for strangers, 403 `server_admin_only` when the person also
    lives elsewhere, 403 `own_account` for oneself.
13. **Accepted races.** A member removed while their phone uploads or confirms: the
    request that passed the check a moment before the removal finishes as if it had
    finished a moment earlier (the letter belongs to the workspace and stays; a
    confirmation is a change an admin can see in the letter's history); every later
    request answers 401 or 404. A `FOR KEY SHARE` lock on every write would hold a row
    lock for the length of an upload. Task assignment, when it is built, must lock the
    assignee's membership (`select_for_share`); part B must lock the person link against
    the membership check, because `Person.save` does not.
14. **The member export** ("Mijn post exporteren"): the member's own post only (part A:
    documents with an addressee linked to the member; part B changes the one function
    `member_document_ids`), as a ZIP of page images (JPEG) and a JSON file with a
    `LEESMIJ.txt`, until part E adds PDFs. Asked for in the web interface, built by a job
    on the `pipeline` queue (so the worker needs the documents volume), sealed in 4 MiB
    AES-GCM chunks with index and last-chunk flag in the associated data (no plaintext on
    disk, bounded memory, truncation is detected), valid for 24 hours, one per member and
    workspace (a new one replaces the old). A workspace switches it off or on
    (`allow_member_export`): on in Thuis, off in Zakelijk. The files live in
    `<storage root>/exports/`, which is kept out of the back-up (a restore has no use for
    them) and swept when no row names a file and it is older than a day. Every removal
    goes through the guarded functions in `documents/export_files.py`, which accept only
    `<root>/<uuid>/<uuid>.sealed` under the export directory, and that directory must lie
    inside the safe-path list (`apps.backup.safepaths`: `/data/documents` in production).
    So an install whose storage root lies elsewhere cannot export. The download does its
    checks, key and audit row first and returns a plain iterator, because a generator
    would run after the request transaction is gone.
15. **The audit log is read** by a workspace's admins (their workspace) and by server
    admins (the server log), through web-session endpoints with filters and a CSV (at most
    10,000 rows, times in Amsterdam time, a cell that would start a formula gets an
    apostrophe).
16. **Login throttle:** 30 failed sign-ins per 10 minutes per client address (successful
    ones are not counted: an office shares one address); the lockout of `django-axes`
    (5 failures, 15 minutes per address and account) stays.
17. **Contract.** `openapi_1c.json` joins `openapi_1b.json` as a fixture: the contract
    test guards what an app built against 1c expects. Fields added in this part have
    defaults. `AcceptInvitationIn.account` is a validated `str`, so part C adds `"sso"`
    without changing a released enum.
18. **Invitations bound to an address end with that account's membership.** When a
    member is removed or leaves, the workspace's open invitations bound to their address
    are revoked (`reason: member_removed`); when somebody joins, the workspace's other
    open invitations bound to their address are revoked (`reason: superseded`). Without
    this, an admin link made for someone before they joined another way could bring them
    back after a removal. Unbound links cannot be attributed; the Leden page lists them.
    Removal revokes invitations before it locks the server admins and the user, so the
    lock order is the same everywhere (written at the top of `workspaces/members.py`).
19. **`mask_bsns` also masks a run of nine digits inside an id in a log line** (a uuid4
    holds one now and then, and the elfproef passes about one in eleven). Accepted: a log
    line then shows `[BSN]` inside the id; finding the row takes the other half of the id
    or the time. Tests compare with `mask_bsns(id)`. Skipping candidates inside a
    canonical UUID would change what the privacy filter lets through and is not done.
20. **A restore brings back sessions, devices and links as they were at the back-up.**
    A phone revoked after the back-up works again. Not changed in code in this part; the
    restore guide (SELFHOST section 8) says to check the devices and sessions afterwards.
21. **The export files stay on the documents volume for now.** The security reading asked
    for a read-only documents mount in the worker with a separate `exports` volume. A
    volume mounted inside a read-only mount needs its mount point to exist in the parent
    volume before the container starts; Docker can only create it through a writable
    mount (the api), so the worker's start would depend on the api having started first,
    on existing installs and after every restore. Kept read-write until that is solved
    and checked in a real stack (for example: the one-shot migrate step makes the
    directory, the image creates it for new volumes).

## 2026-11-19: CI hardening

Tools that only run in CI; none of them reaches the image or the running stack. Every
third-party action is pinned to a full commit SHA, the version in a trailing comment;
Dependabot (github-actions) proposes the updates.

- **CodeQL** (`github/codeql-action` v4.39.3, `.github/workflows/codeql.yml`): static analysis of Python, TypeScript and the workflows with the `security-extended` suite, on pushes and pull requests to `main` and weekly. Results go to the repository's code scanning alerts. Dropped: Semgrep (a second rule set to maintain), GitHub's default setup (configured in the repository settings, so not reviewable in a pull request).
- **pip-audit** pinned to 2.10.1 (it ran unpinned through `uvx` before) and fed the hashed `uv export` with `--disable-pip`: the lock is audited as it is, without a resolver run. Dropped for now: `uv audit` (present in the pinned uv 0.13.8, gives the same result on this lock, but uv marks it experimental and "may change without warning"); revisit when it is stable.
- **hadolint** (`hadolint/hadolint-action` v3.5.0, which runs hadolint 2.15.1 pinned by digest): lints `deploy/Dockerfile` in the CI job `image`; warnings fail. DL3008 (pin apt versions) is ignored with the reason in the workflow: PGDG keeps only the newest build per major. Dropped: Trivy's Dockerfile checks alone (fewer rules, no ShellCheck of `RUN` lines).
- **Trivy** (`aquasecurity/trivy-action` v0.36.0, Trivy v0.76.2 pinned in the step): scans the built backend image for known vulnerabilities in Debian packages, the virtualenv and the Go binaries; fails on HIGH or CRITICAL that have a fix (`ignore-unfixed`). Action and binary are both pinned, so neither a moved tag nor a new release changes what runs. No Trivy config scan of `deploy/`: Trivy has no scanner for Compose files, so it would only repeat the Dockerfile checks hadolint makes. Dropped: Grype (comparable; Trivy also covers misconfiguration should Kubernetes files come), Docker Scout (needs a Docker account).
- **OWASP ZAP** (`zaproxy/action-baseline` v0.15.0 and `zaproxy/action-api-scan` v0.10.0, running ZAP 2.17.0 from `ghcr.io/zaproxy/zaproxy`, pinned by digest in `docker_name`; Dependabot does not update that pin, so it is raised by hand with the actions): the CI job `dast` starts the stack as `stack` does and runs a passive baseline scan of the web interface and an active scan of every operation in `docs/api/openapi.json`, both unauthenticated. `.zap/rules.tsv` marks as FAIL the headers and cookie flags the stack already guarantees and the injection rules; other alerts are reported, not failing (`-I`); every ignored rule has its reason in the file. Reports are uploaded as the artifacts `zap-baseline` and `zap-api`; the actions never open issues. Known limits: the spider sees little of a single-page app (no AJAX spider: it needs a browser in the container), and nothing behind a login is scanned yet. Dropped: Nuclei (template checks for known products, not this application's own endpoints).
- **Workflow hygiene.** Every action is pinned to a commit SHA with the version as a comment (`test_every_action_in_the_workflows_is_pinned_to_a_commit` guards it); the restore job's `actions/checkout@v5` became the same v7.0.1 as the others. Every workflow has `permissions: contents: read` at the top and widens it only per job, with a comment; every checkout has `persist-credentials: false` (no job pushes); every job has `timeout-minutes`; superseded runs are cancelled on pull requests only, so every commit on `main` gets a complete run. The `postgres:18` service image stays a tag, like in `docker-compose.yml`: the major is what `test_pg_client_major_matches_the_server` compares, and Dependabot's docker updates cover `deploy/` only.
- **zizmor** (1.32.0, run with `uvx` in the CI job `workflows`): lints the workflows for template injection, unpinned or impostor actions, excessive permissions and credential persistence, with its online audits on the job's read-only token. Clean at the default persona; the pedantic persona's remaining notes (job names, the `postgres:18` tag) are not acted on. Dropped: the zizmor action (uploads SARIF, which needs `security-events: write`), actionlint in CI for now (run locally before this change; a syntax error in a workflow already shows as a failed run).
- **pytest-cov** (7.1.0, with coverage 7.17.3; dev only) and **@vitest/coverage-v8** (5.1.0, same version as Vitest; dev only): CI reports backend and web coverage in the job log and keeps `coverage.xml` and the Cobertura file as artifacts. Nothing is enforced yet: the minimum goes in one place per side (`[tool.coverage.report] fail_under` in `backend/pyproject.toml`, `test.coverage.thresholds` in `web/vite.config.ts`), set from the first CI run. `make test` and `pnpm test` do not measure. Dropped: an external coverage service (Codecov and the like: an upload token and a third party for a number the log already shows).
- **First CI run of the scans (image).** restic **0.19.1** (2026-07-05, the newest release) replaces 0.18.1, again from the official image pinned by index digest (amd64 and arm64 published), in the Dockerfile and in CI's backend job. Changes in 0.19 that touch our calls: `forget` now exits 3 when it could not remove a snapshot (it exited 0), which the retention now reports as the warning `retention_incomplete` instead of `files_incomplete`; `backup` exits 3 for a missing source path (ours always exist); SIGINT exits 130; flags, JSON output and repository format are unchanged for what we use. 0.19.1 still carries 25 HIGH Go findings that are fixed upstream but not in a restic release (Go 1.25.10, x/net, x/text, grpc, …): they are accepted in `.trivyignore.yaml`, only for `usr/local/bin/restic`, each with its reason and `expired_at: 2027-01-31`, after which the job fails again. The Python findings (msgpack, urllib3, setuptools) and Trivy's "third-party SBOM" warning came from the base image's pip, which vendors those packages and ships their CycloneDX file (`pip/_vendor/bom.cdx.json`); nothing runs pip in the image, so the runtime stage uninstalls it (our own lock has none of the three). The runtime stage also installs pending Debian security updates in its apt layer (`apt-get upgrade`), because the base image lags behind them (zlib1g).
- **ZAP needs a host name with a dot.** Java sends no SNI for `localhost`, so Caddy had no certificate to offer and every ZAP request failed the TLS handshake. The `dast` job serves its stack as `brievie.test` (in `deploy/.env` and the runner's `/etc/hosts`, which Docker copies into a `--network=host` container); real installations are unchanged. The scans run with `continue-on-error`, their reports are moved aside and uploaded as `zap-reports` in every case, and a last step fails the job when either scan did not succeed.
- **What the first ZAP findings changed.** No CORS grant on the web app's files (`WHITENOISE_ALLOW_ALL_ORIGINS = False`; WhiteNoise sent `Access-Control-Allow-Origin: *` on `/assets/*` and the favicon by default, and nothing needs it). Every `/api/` answer that sets no caching of its own is `Cache-Control: no-store` (`ApiCacheControlMiddleware`; endpoints with their own header keep it). Unknown `/api/` paths answer the JSON 404 for every method (`api_path_not_found` is CSRF-exempt; a POST got Django's HTML CSRF page). Caddy adds `Permissions-Policy` (camera, microphone, geolocation, sensors, payment and USB off; the clipboard stays, the app copies pairing details), `Cross-Origin-Resource-Policy: same-origin` and `Cross-Origin-Embedder-Policy: require-corp`; `Cross-Origin-Opener-Policy` stays Django's (one place per header). The iOS app is no browser and is not affected by any of these. Ignored with reasons in `.zap/rules.tsv`: the readable `csrftoken` cookie (10010, 10112), and caching and content-type rules outside `/api` (10015, 10049, 100001 out of scope for the web app's paths).

## 2026-11-19: Te doen and Alle post

The owner could not tell "Inbox" from "Post", nor "Nieuw" from "Te controleren". Wording
and presentation only; API, `inbox_state` values, database, route paths and the iOS app
are unchanged.

- **Renamed.** "Inbox" is **Te doen** (post that waits for you), "Post" is **Alle post**
  (every letter, also the finished ones), in the navigation, page and browser titles, aria
  labels, the breadcrumb of a letter and the empty states. The paths stay `/inbox` and
  `/post` so bookmarks keep working; the route files say so in a comment.
- **One list, a status per letter.** Te doen no longer has tabs per system state. Each row
  shows what it needs as a badge with words: `review` reads **Controleren**, `unassigned`
  **Naam kiezen**, `new` **Bezig…** with "Je hoeft niets te doen". Order: what needs the
  person (newest first), letters being read last. The list is three calls (one per
  `inbox_state`), merged in the browser, so nothing outside the newest 200 per state drops.
- **`new` is not "the same as review".** The request assumed it was; in the code `new` is
  a letter still being read (status `processing`): nothing to do yet. So it is the Bezig…
  row, not Controleren. The owner's point stands: for the person there is now one thing
  to check, not two tabs that looked alike. A letter that could not be read (`failed`)
  stays under Controleren with its own hint.
- **Counts kept** in a line under the title ("Controleren: 1 · Naam kiezen: 2 · Bezig: 3");
  the navigation count is still review plus unassigned ("Te doen, 3 brieven").
- **Dropped:** keeping the three groups (as tabs or as headed sections): they named the
  system's states, not the person's work, and two of them read as the same thing. The
  `?tab=` of an old bookmark is ignored. In Alle post the status column uses the same
  words (Controleren, Bezig…).
- **A sentence under every page title** says what the page is for; where pages are easily
  confused (Te doen and Alle post, Personen and Leden) it says how they differ. A person
  is someone letters are addressed to, also without an account (a child); a member is
  someone who logs in.

## 2026-11-19: Scheduled security audits

New CVEs, a new Debian update in the image or a new scanner rule do not need a code change, so a check that only runs on a change misses them. The checks that can find such a problem now also run **Monday, Wednesday and Friday** on `main` (ci.yml 03:23 UTC, codeql.yml 04:41 UTC; not on the hour, when many schedules start and GitHub delays or drops some), and on demand (`workflow_dispatch`).

- **One workflow, no copy.** `schedule` is on `ci.yml` itself. On a schedule or manual run the jobs that only judge the code (`backend`, `web`, `stack`, `restore`) are skipped by an `if`; `secrets` (gitleaks, over the whole history then), `workflows` (zizmor, online), `image` (Trivy on a fresh build) and `dast` (both ZAP scans) run unchanged. The two dependency audits are steps inside `backend` and `web`, which are required checks on pull requests; they also exist as the small jobs `audit-python` and `audit-node`, which only the schedule runs (a text test keeps the commands equal). Dropped: a separate `security-audit.yml` with `workflow_call`, because it needs ci.yml cut into reusable pieces or the same steps twice, and the required check names would have to survive the cut.
- **Concurrency** groups contain the event name, so a scheduled run neither cancels nor queues behind a push run (a queued run replaces an older queued one in the same group).
- **Issue on failure.** The job `audit-failed` (ci.yml and codeql.yml, both calling `.github/workflows/audit-failed.yml`) runs only when the event is `schedule` and a job failed. It opens an issue "Scheduled security audit failed" with the label `security-audit` (created if missing), or comments on the one that is still open. It has `issues: write` and nothing else, uses the `gh` CLI with the job token, and writes the run URL and the failed job ids only: no log lines, as a log can hold a finding that must be judged before it is public. It does not run on pull requests or pushes. The call uses `./`, with a zizmor ignore: zizmor 1.32 prefers `$/`, which actionlint 1.7.12 rejects.
- **The Trivy entries** in `.trivyignore.yaml` expire on 2027-01-31. From then on, unless restic has a release without those findings, `image` fails on the first scheduled run, which opens the issue: the intended reminder.
- **A failing audit does not block merging** by itself; the issue is the signal. Only the existing required checks gate a pull request.
- Limit: GitHub switches off scheduled workflows of a public repository after 60 days without repository activity. after a long pause, enable the workflow again in the Actions tab.
- **Dropped:** daily runs (three a week finds an advisory within days; a daily ZAP scan and image build costs runner time for little extra); an external monitoring or vulnerability service (an account and a third party that sees our dependency list, for what the OSV data in pip-audit, Trivy's database and GitHub's alerts already give); Dependabot security alerts are on GitHub's side and not changed here.

## 2026-11-19: `./brievie start` applies a changed Caddy configuration, and says when no phone can pair

- **Why Caddy stayed stale.** Caddy reads `deploy/Caddyfile` once, when `caddy-publish-root.sh` (also bind-mounted) runs `caddy run` without `--watch`. Compose recreates a service only when its definition (image, command, environment, labels, mount *paths*) changed, never because the content of a bind-mounted file changed; so after `git pull` the `up -d --build --wait` of `./brievie start` recreated api and worker (new image) and left caddy running with the old file. On Linux a single-file bind mount even keeps showing the old file after git replaced it (git writes a new file and renames it; the mount holds the old inode), so a `caddy reload` inside the container would not help either.
- **The fix.** `./brievie` exports `BRIEVIE_CADDY_CONFIG`, the POSIX `cksum` of `Caddyfile` plus `caddy-publish-root.sh`, for every command; the caddy service has it as the label `brievie.caddy-config`. A changed file changes caddy's definition, and compose's own comparison recreates caddy, and only caddy; an unchanged one changes nothing; a first start creates it with the label; an installation started by an older wrapper gets caddy recreated once. `restore` stops caddy and starts it with the current files anyway, and its `up` carries the label too. No other service reads a bind-mounted file at run time: `postgres-init` is a directory mount whose scripts run only on a new volume, and `backup-role.psql` is read fresh on each `\i`.
- **Dropped:** `caddy run --watch` (does not see a replaced single-file mount, and does not cover `caddy-publish-root.sh`); `docker compose exec caddy caddy reload` (same inode problem); always `--force-recreate caddy` or `restart caddy` (a restart and dropped connections on every start); a hash recorded in a file under `deploy/` with an explicit restart (one more state file, a special case for the first start and for installations without a record, and a stale record after a failed start; compose already keeps the comparison). A strong hash is not needed: `cksum` is in POSIX and only detects a change. A hand `docker compose up -d` (without the label value) recreates caddy once; the docs say `./brievie start` everywhere.
- **Loopback host name.** `./brievie start` still starts with `BRIEVIE_HOSTNAME` set to `localhost`, `*.localhost`, `127.*` or `::1` (a developer may want it), but the address line then says it works only in a browser on this computer, followed by one sentence with the fix. `deploy/init-env.sh` takes `BRIEVIE_HOSTNAME` from the environment for a new `deploy/.env` (letters, digits, dots and dashes only), so `BRIEVIE_HOSTNAME=mijnmac.local ./brievie start` on a hand install ends where `install.sh` ends; an existing file is never changed.

## 2026-11-19: Versions and updates (U1)

Design: `docs/superpowers/specs/2026-11-17-beheer-backup-export-updates-design.md` section 7; plan: `docs/superpowers/plans/2026-11-17-host-u1-versies-bijwerken.md` (adapted to what B1 built; the rulings are below).

1. **One version, in `backend/pyproject.toml`.** `apps.common.version.server_version()` reads it at run time (the image copies `backend/` to `/app`, so no build argument is needed); the health endpoint, the back-up manifest, `deploy/release.json` and `CHANGELOG.md` follow it, and tests hold them equal. `web/package.json` stays `0.0.0` and is not a version. The API's `api_version` (1.0.0) is the contract's version and moves separately. The first release is **0.2.0**, because every installation from before versions reports 0.1.0 (pyproject said so from the start).
2. **The health endpoint checks the database.** `getHealth` gains `server_version` (optional, default `""`) and answers 503 `database_unavailable` with a Dutch sentence when `SELECT 1` as the app role fails; nothing of the error (host, message) reaches the body or the log line, only the exception's type is logged. The route is taken out of `ATOMIC_REQUESTS` (`apps.common.health.mark_non_atomic`), because the request transaction opens the connection before the view runs and would otherwise turn an unreachable database into Django's 500. The compose healthcheck already calls the endpoint, so it now fails with the database, and `up --wait` in `./brievie start` and `update` waits for a server that works.
3. **The release rules are pure Python and run in the installed image.** `apps.updates.release` reads one `deploy/release.json` per tag (`{"format": 1, "version", "min_upgrade_from", "postgres_major"}`) and decides: an installation from before versions (0.1.0) moves once by hand; the same version is "already"; a downgrade is refused (the way back is a restore); a missing or unreadable release, a `format` it does not know (how a later release says "this updater cannot do it") and another PostgreSQL major are refused; a jump past `min_upgrade_from` names the furthest version to go to first (`./brievie update X`). `manage.py update_plan` runs it in the installed image under `docker run --network none`, with the releases on stdin, so the shell decides nothing itself. `min_upgrade_from` of 0.2.0 is 0.2.0: nothing older has the updater.
4. **The emergency back-up is a safety back-up, named after the update.** With a destination it is B1's `backup --safety`, through the running keeper, with `--label pre-update-X.Y.Z` (`requested_by="update"`): tagged `kind:safety` and `label:pre-update-X.Y.Z` on both snapshots, no retention in its own run, kept 30 days, its run id printed. Without a destination it goes to a **fallback**: the Docker volume `<project>_update-backup`, which `./brievie` mounts at `/backup` of the one-off admin container for that one call (the same mechanism as a restore's source), prepared by B1's own `backup_init --update-fallback` (its marker carries `"purpose": "update-fallback"`) and written by `manage.py update_backup --label …` in that container (the keeper is never involved). The two never cross: an ordinary run refuses a fallback folder, and the fallback run refuses anything else, because it keeps only its newest run (`forget --keep-last 1` grouped by host and paths); the keeper never mounts the volume, so no retention but the update's own reaches it. A fallback run is recorded with `destination_kind="update"` and never counts in `status` (no last back-up, failure or interruption). No new mount point and no new destructive file code: the fixed list of design 4.10 is unchanged. `find_run` (and so `./brievie restore`) accepts the label: the newest complete run whose database snapshot carries it. Deviation from design 7.3 ("in the installation folder"): a named volume instead of a host folder, so there is no uid 10001 ownership problem on the host and nothing for the user to remove as root; like the folder, it lies on the same machine as the data, which the texts say.
5. **Recorded twice, for two readers.** A finished update is a row of the server-level table `ServerUpdate` (from, to, the back-up's run id, when; in every back-up, for `./brievie status` and later the web), and what runs is pinned by `BRIEVIE_VERSION` in `deploy/.env`, which chooses the image before the database is up. `update_preflight` (free space on the documents' disk against a 4 GiB build reserve, plus the data's size when the fallback is used), `check_health` (inside the api container, up to a minute, 200 with the target's `server_version`) and `update_status` are management commands, so the shell decides nothing itself.
6. **Compose for updates, and PostgreSQL unpublished.** Every service of the backend image takes `${BRIEVIE_IMAGE:-brievie/backend:${BRIEVIE_VERSION:-local}}`; `./brievie` always sets `BRIEVIE_IMAGE` itself (below). The worker gets the keeper's minute to stop (`stop_grace_period: 1m`; a job cut off by an update is picked up by the stalled-job retry). The volume `update-backup` is declared but mounted by no service. **PostgreSQL is no longer published** on the host by `deploy/docker-compose.yml`: the stack reaches it on its own network, and on a NAS port 5432 is usually taken by the NAS's own database (the open point of the install docs). `deploy/docker-compose.dev.yml` publishes `127.0.0.1:${POSTGRES_PORT:-5432}`; `make` always adds it (make test and make migrate need it), `./brievie` only when `deploy/.env` sets `BRIEVIE_PUBLISH_POSTGRES=true` (a developer whose test server runs through `./brievie` and who runs `make test` against it). That key is a machine setting: a restore never takes it from a back-up. Cost: such a developer adds one line once.
7. **`./brievie update` follows design 7.3 with B1's rules.** It runs from a copy of itself (`deploy/.update/brievie-running`; `BRIEVIE_ROOT` is honoured only for a copy that lies in that folder), checks the typed version before any git or docker call, refuses a dirty tree, own commits, a custom `BRIEVIE_IMAGE`, a stopped server, a failed `git fetch --tags` (no `--force`: a moved tag fails it) and anything `update_plan` refuses, builds the target from `git archive vX.Y.Z` while the server runs, and asks for the typed word `BIJWERKEN` (or `BRIEVIE_UPDATE_CONFIRM`; piped input never) before it stops api, worker and caddy. The keeper makes the safety back-up and stops after it. Every exit before the switch starts the old version again (the exit trap). After `git checkout` the **new** checkout's wrapper finishes (`_update-finish`, the lock handed over with `BRIEVIE_LOCK_HANDOVER`), reading only the marker `deploy/.update/in-progress` (keys `from`, `to`, `previous_ref`, `run_id`, `kind`, `step`, `time`, which later wrappers keep reading). A failure there, or an interruption, prints the way back and leaves Brievie stopped (exit 3). Whether the switch happened is decided by HEAD against `previous_ref` and by the step together (item 15), so a kill between the switch and the marker write is still seen.
8. **The image name carries the version and the installation.** `brievie/backend:<version>` for the project `brievie`, `brievie/backend:<version>-<project>` for any other (two checkouts never build over each other's image). `start` and `restore` run the checkout's version and pin it in `deploy/.env`; the other commands take the pin. A restore never takes `BRIEVIE_VERSION` from a back-up: the code that runs is the checkout's, and the way back is checkout plus restore.
9. **The way back is a restore by name.** `./brievie restore pre-update-X.Y.Z` takes the back-up of an update; without a destination it opens the volume `update-backup` by itself (B1's `volume:` source). While an update is unfinished a restore runs only for that update's own back-up and only once HEAD is back at `previous_ref`, and it removes the marker when it succeeds (design 7.3: no restore during an update, except the way back out of it). `./brievie status` adds `update_status` after `backup_status`.
10. **A release workflow already (`.github/workflows/release.yml`), though publishing images is U2's.** On a tag `vX.Y.Z` it checks that tag, pyproject, `release.json` and the newest `CHANGELOG.md` entry agree (`.github/scripts/release-check.py`), builds amd64 and arm64, scans (Trivy, as the `image` job), pushes `ghcr.io/<owner>/brievie-backend:X.Y.Z` with a provenance attestation, and makes the GitHub release from the CHANGELOG section. A run by hand checks, builds and scans and publishes nothing. No pull_request trigger; no rights by default, each job its own (`packages: write` and `id-token: write` only in `publish`, `contents: write` only in `release`); no persisted credentials; actions pinned by commit. Installations keep building locally until compose moves to these images. The package is private until the owner makes it public (the owner's step, as is the first tag). Cost: images nobody pulls until U2.
11. **The update's real proof runs in CI (job `update`), not on the development machine**, which runs the owner's test server: it makes throwaway tags in a clone on the runner (`.github/scripts/update-releases.py`: the commit under test, a next patch, and one with a failing migration), installs the first, seeds it, updates, fails an update and types the printed way back; pages, the paired device and the certificate authority must survive. Nothing is pushed.
12. **Left open (NAS):** the installer asking for the HTTP/HTTPS ports (they are part of the pairing QR code and needed on almost every NAS; an update keeps them), and documents outside Docker volumes. Both belong to the installer and storage designs, not to updating.
13. **Local builds carry no default provenance attestation.** BuildKit adds a `mode=min` provenance attestation by default, and min mode records the build's start and finish time and an invocation id (docs.docker.com/build/metadata/attestations/slsa-provenance). With Docker's containerd image store that attestation is part of the image index, so every build of unchanged code got a new image id and every `./brievie start` recreated migrate, api, worker and keeper (found on the owner's Mac). The wrapper exports `BUILDX_NO_DEFAULT_ATTESTATIONS=1` (Buildx 0.10.4 and later; an older one ignores it) unless the caller set it: an environment variable rather than `build.provenance: false` in compose, because an older Compose on a NAS refuses a key it does not know. The release workflow keeps its attestation (`actions/attest-build-provenance`). With published images (U2) a normal installation no longer builds at all and the problem is gone for it. Not proven here: that the image id is then stable on the owner's Docker Desktop (two `./brievie start` in a row, `docker image inspect` before and after) and that every Compose version passes the variable to its builder.
14. **A Docker step that hangs gets one honest line, and is never killed.** A build or start that still runs after `BRIEVIE_SLOW_SECONDS` (600) prints once that Docker is slow, that this is usually Docker itself (a credential helper or registry), and what Ctrl-C means at that moment; the wrapper never stops Docker by itself, because killing a build half-way helps nobody and a timeout would have to guess. In `./brievie update` the build is before the stop (design 7.3), so a hang there leaves the old version running. The watchdog's `sleep` holds none of the wrapper's output, so a caller reading it is not kept waiting. Each wait is a loop of one-second sleeps, so stopping the watchdog leaves at most one second of sleep behind (a single long `sleep` outlived the wrapper; review of U1).
15. **After the review of U1: an update that may have touched the data is never "nothing changed".** Withdrawn: the earlier rule that read an unfinished update as untouched whenever HEAD was back at `previous_ref` (a user who typed only `git checkout` after a failed migration then started the old code on the new schema, and the way back was gone). Now an unfinished update counts as untouched only with `step` `stopped` or `backed-up`, HEAD at `previous_ref` AND no tracked file changed; the finish writes `step=migrating` before `migrate`. In every other state `start`, `status`, `backup`, `sweep --delete` and `recovery-sheet` print the way back (or, when untouched, "typ ./brievie start") and refuse, until the update is finished (`./brievie update`, only with HEAD exactly at the target and a clean tree) or the way back is taken. The exit trap restarts the old version only under the same rule, so Ctrl-C right after the checkout keeps the update resumable; that path, like every failure or interruption after the switch, exits 3. A restore of the update's own back-up insists on `--replace --skip-safety-backup` (a new safety back-up cannot be made while the update is unfinished) and says so first. Half-switched files make the way back say `git checkout --force` (the update refuses a tree with changes at step 1, so nothing of the user's is in them). Cost if wrong: a user whose update stopped in a harmless spot after the switch must finish it or take the way back.
16. **A second guard: `./brievie start` refuses code older than its database.** It starts PostgreSQL when it does not run (a first start then gets its empty database, with nothing to compare), reads `django_migrations` over the socket (read-only; a missing table is a new database), refuses with a sentence when the database cannot be read, and refuses when the database has applied a migration of one of Brievie's own apps (`backend/apps/<app>/migrations`) that the checkout does not have. Cheap, and it stops exactly C1's outcome whatever the marker says. Not in the image's own start (`migrate` would need to compare too); the wrapper is how installations start. Cost: a developer who switches back to a branch without a migration they applied sees the refusal, which is right.
17. **A stale lock is recognised, conservatively.** The lock folder holds the process id (the update's `exec` hand-overs keep it) and, on Linux only, the boot id of `/proc/sys/kernel/random/boot_id` (fixed for one boot). macOS's `kern.boottime` is NOT used: XNU recomputes it when the clock is stepped (after sleep), which would hand a running update's lock to a second `./brievie` (re-review of U1). It is taken over only when the Linux boot differs, or the process surely does not exist: `/proc/<pid>` absent where `/proc` exists (Linux, busybox), else `ps -p` (macOS) only when `ps -p` works for the wrapper itself. Unsure counts as alive. A lock without a process id (older wrappers) keeps the twelve-hour rule and the typed `JA`. A takeover is atomic: the lock is renamed to a name of this process and judged again there; holding another process id by then (another `./brievie` took it over first), it is put back. Cost if wrong: a reused process id of another program (on a Mac after a restart) keeps the lock for twelve hours or until `JA`.
18. **A dropped terminal does not abandon an update.** On SIGHUP while an update or its finish runs, the wrapper moves its output to `deploy/.brievie-last.log` and goes on; the step that the hang-up cut off fails and the normal path follows (old version restarted, or the way back), into the log. The exit trap runs with `set +e` and writes that cannot fail. Other commands still stop on SIGHUP.
19. **The finish opens Caddy last.** `up -d --wait api worker keeper`, then `check_health`, then `up -d --wait caddy`: nobody writes to the new version before it answers well, so the way back (`--skip-safety-backup`) loses nothing.
20. **`./brievie update` without a version lets the installed image choose.** `update_plan` without `--target` takes the newest release whose `release.json` it can read and says on stderr which newer one it skipped; it prints `target=X.Y.Z` before `allowed`/`already`.
21. **The release workflow publishes what it scanned.** `publish` pushes both architectures by digest only, scans the amd64 and the arm64 image of that digest from the registry (Trivy, `TRIVY_PLATFORM`), and only then tags the digest `X.Y.Z` and attests it. Not proven before the first tag: that Trivy reads the private package with the login of `docker/login-action`. `.github/scripts/release-check.py` applies the rules of `apps.updates.release.parse_release` (a test holds them equal; it refuses the `v` prefix, which is stricter).

## 2026-11-19: Example rules on Automatisering ("Begin met een voorbeeld")

- **What.** Seven example rules (`apps/rules/templates.py`), listed by `GET /workspaces/{id}/rules/templates` (`listRuleTemplates`, member and up, as `listRules`). The page shows them under the rules and instead of an empty list, with "Zo werkt een regel" (wanneer, als, dan). "Gebruik dit voorbeeld" opens the existing editor at `automatisering/nieuw?voorbeeld=<key>`, filled in; nothing is stored until Opslaan. The existing "Test op bestaande post" already takes an unsaved rule, so trying an example before saving needs no new endpoint; its result now says "Er is nog niets opgeslagen."
- **Only what the engine does today.** No new condition, action or trigger. Every example proposes (mode `propose`, as a new rule) and its sentence starts with "Stelt … voor".
- **Blanks, never a silent choice.** The words or name to type are empty with an `example` placeholder and a hint, marked "Vul in"; the label or person is always picked by the user (marked "Kies"; the selects now start with "Kies een label/persoon" instead of looking as if the first entry was chosen). An example may suggest a start-set label (`label_key`, matched on `system_key`, then on name); when the workspace lacks it, the editor offers a button "Label … maken" (the existing `createLabel`), never creates it unasked.
- **Server list, not frontend data.** The iOS app can show the same gallery without a copy, the texts go through `gettext` like every other server sentence, and `tests/test_rules_templates.py` fills every blank and checks the result against `RuleIn`, `definition.validate`, `to_spec` and the engine (a letter it must match, one it must not), without a database. Dropped: the list as TypeScript data in `web/` (no check against the real definition, and a second copy for iOS).
- **Honest texts.** Word examples say the word may appear anywhere in the letter (a letter that only mentions it gets the proposal) and point to the sender example; sender and type examples say these are known once the AI read the letter or the user confirmed it (without AI, a sender rule acts on confirming).

## 2026-11-19: AI autopilot

Design: `docs/superpowers/specs/2026-11-19-ai-autopilot-design.md`. Opt-in per workspace; the product principle ("AI proposes, the user confirms") stays the default.

1. **The autopilot rulings.**
   - The server-wide prohibition is an environment variable (`BRIEVIE_AI_AUTOPILOT_ALLOWED`, default true), not a table: there is no server settings model, and a switch that forbids must not be changeable by the people it restrains. A per-workspace prohibition waits for the enterprise layer.
   - Name matches are applied too, and recorded as `name_match`, not `ai`: it is not the AI that found them. The badge still reads "Automatisch door AI".
   - A rule's proposal is never applied automatically, also not when the AI proposed the same change. A rule in mode `auto` is unchanged.
   - A task without a deadline is confirmed only when the letter names no term (`mentions_term`, which blocks rather than guesses). Working out a relative term ("binnen 14 dagen na dagtekening") is a follow-up. A needless task cannot be told apart: a stated limit.
   - When processing fails, or the organise step (`organise_processed`) fails, nothing is applied and nothing is confirmed, whatever the switches. When applying fails, nothing is confirmed.
   - No `AIConsentEvent` row: that table records where text goes. The switches are settings and go to the audit log (`workspace_setting_changed`, `ai_auto_organise` / `ai_auto_confirm`).
   - The web has no review screen: "Zelf controleren" reopens the document and says the check is done in the app.
   - The summary is stored with `summary_by_ai`, as a person's confirm of the AI's text does.
   - Trial with a real key (12 made-up letters, three Claude models): the weak spot was the keyword rule, not the AI (a letter with an embedded instruction got a rule's label at 1.000), hence the rule above. Generated fields always carry 0.500 and are no signal. `AUTO_APPLY_FROM` went from 0.700 to 0.800.
   - Only an addressee proposal that is still open stops the automatic confirm (with `auto_organise` on), not a label proposal. The trial through real containers showed why: a preset rule in mode "propose" matches a word in most letters, so a rule's label proposal would have kept nearly every letter from being confirmed. A label that is still a question says nothing about the sender, the date or the tasks; it stays a proposal on the confirmed letter.
   - Guard rails the build added to the spec: a letter date after today, and no confirmation when the organise step failed. A reopened document does not get its tasks twice.
   - Guard rails after the final reviews: a letter that names a term is confirmed only with actions that all have a deadline (zero actions included); an invoice due date needs a pay action, and every pay action a deadline; `mentions_term` also reads bracketed counts ("veertien (14) dagen"), terms in weeks "na" a date, "vervaldag", short dates, "tot <datum>" and a few English forms, still linear-time; an AI pick of a person is applied only when its quote names that person. A confirm refused by its own validation is logged at INFO, not ERROR.
   - A person's confirm with `sets_organisation` clears `automatic` on the links that stay, and the autopilot's change is then no longer undoable (`can_undo` and `undo_event` both check the link's flag). A hand edit leaves the flag. A person's review of an AI-confirmed letter is never a repeat (409 `document_not_reviewable`).
   - The switches reset when AI goes off, the mode changes (external <-> local), or consent is granted for another address. Another model in the same mode at the same address keeps them.
   - `TaskItemOut.created_by_ai` (additive, default false), so a task list can show the mark.
   - Follow-ups: work out relative terms with `needs_attention`; a per-workspace prohibition for the enterprise layer; ~~`updateAiSettings` still accepts a device token~~ (closed 2026-11-20, security review: session only). Before private post (phase 1d part B) an automatic addressee link must not by itself grant reading rights. iOS must show the mark "Automatisch door AI" (documents and tasks) before the autopilot is used in households that only use the app.

## 2026-11-20: Who sees which letter: measured before it is built (merge point M0)

Plan: `docs/superpowers/plans/2026-11-20-host-wie-ziet-wat.md`, Tasks 1–2; spec S 4.9.5.

- **P1, the threshold.** Pass = every list's median <= 250 ms, per state (E on; E off with D on; E off with D off), actor (plain member, department member, flagged sorter, admin) and list (`list_documents` plain, unassigned and on the actor's own person, `inbox_counts`, `list_persons`, `list_labels`, `list_tasks(status="all")`), on a GitHub-hosted `ubuntu-latest` runner with the `postgres:18` service at default settings, 5 timed runs after one first run; the preview's letter count <= 2 s. A list that fails with the plain policy but passes with the member filter passes (the filter ships in Task 11). A fail stops the plan before Task 3, with the options of Task 2 for the owner.
- **P2, a scratch schema.** The measurement adds the columns, tables, functions and policies of S 4.9 to the migrated test database itself (`tests/perf/scratch_schema.py`), from the SQL that ships (`apps.workspaces.visibility_sql`, the real `enable_rls`), so a failed measurement costs no product migration. Task 11 measures again on the real schema and removes it.
- **Its own workflow, not a job of ci.yml** (`.github/workflows/visibility-perf.yml`, job `visibility-perf`). It runs when what it measures changes (the visibility SQL, `rls.py`, `context.py`, the list services, any migration, `tests/perf`, `uv.lock`, the workflow), on demand, and on Sunday 05:37 UTC (a new `postgres:18` image can change a plan). Not a required check: a path-filtered required check would block every pull request that skips it. Dropped: the plan's "every pull request" (minutes of runner time for changes that cannot move the numbers) and a per-job path filter inside ci.yml (needs a third-party action). A scheduled failure opens no issue (`audit-failed` is about security audits); GitHub mails the failure.
- **How it measures.** One committed world per run (`tests/perf/data.py`: a fixed seed, every `NOT NULL` column explicit, about 1,500 characters of OCR text a letter, `VACUUM (ANALYZE)` afterwards); each measurement inside the test's transaction as the non-superuser owner role with `brievie.workspace_id` and `brievie.actor` set transaction-local, as a request has them; the real service functions, timed in Python (ORM included). "First" is the first run of that query in the measurement: a new plan, but caches are not emptied, so it is no cold-cache number. p95 is by nearest rank over the five runs (the slowest). Every query of one extra run is explained with `ANALYZE, BUFFERS` (artifact), and the report names the node with the most time of its own (JIT counts as a node).
- **The member filter as measured** is not the plan's "addressee arm only", which would hide the scanner's and the reader rows' letters, but `addressee_ids && my_post_ids OR scanned_by_id = actor OR id = ANY(the actor's reader rows)`: a superset of what the policy shows such a member (checked: the result must equal the plain run), with every arm on an index so PostgreSQL can combine them in a BitmapOr. Task 11's `Q(visibility="restricted")` arm has no index and would turn the filter into a scan again.
- **The reader-row arm last.** `document_condition` writes S 4.9.3's arms with the reader-row `EXISTS` at the end: PostgreSQL evaluates an OR's arms in the order written, and that arm is the only one that probes a table per row. Same truth table (Task 7's tests check it); the probe then runs only for letters the cheap arms leave out. Matters most for `inbox_counts` and the preview, which read every letter.
- **Measured, first run** (run 44655424309, PR #26, `ubuntu-latest` 4 CPUs, PostgreSQL 18.7 at defaults, so `jit = on`): FAIL, 56 of 84 lists over 250 ms, preview 97.6 s. Planning took <= 2.7 ms everywhere; the time is JIT compilation and execution:

  | list | median | JIT | execution without JIT | what dominates |
  |---|---:|---:|---:|---|
  | `inbox_counts` | 1,415–1,959 ms | 1,290–1,365 ms | 110 ms (own post) to 620 ms (E, sorter) | three correlated subqueries per letter; "has an addressee" checks the letter's policy once more per link |
  | `list_persons` | 828–879 ms | 300–310 ms | ~550 ms | 105,000 addressee links, each checked against its letter's policy (`document_count`) |
  | `list_labels` | 509–638 ms | 350–375 ms | ~180 ms | a hashed subplan over every visible letter |
  | `list_tasks(all)` | 462–498 ms | 380–400 ms | ~70–100 ms | the per-task letter check |
  | `list_documents` | 216–258 ms | none (cost under the threshold) | same | `has_addressee` annotated on every list: a hashed subplan over all addressee links and all visible letters (~190 ms) for 200 rows |
  | `list_documents` unassigned, E off, not sorting | 286–331 ms | none | same | walking all letters newest first, each through the policy and an anti-join, to find 22–24 |
  | `list_documents` on own person | 37–39 ms | none | same | |

  The member filter did not use the GIN index and made the unassigned list slower (419–469 ms). The data build rewrote every letter once (`UPDATE … addressee_ids`), which left `documents_document` twice its size (49,000 pages); a server that grows letter by letter does not look like that. Fixed: `addressee_ids` is written with the letter.
- **JIT off, for the app's connections** (`brievie/settings.py`: libpq `options = -c jit=off` on the default connection, so requests, the worker, `migrate` and the tests). PostgreSQL compiles a query once its estimated cost passes `jit_above_cost` (100,000); the policies are inlined into every list query and their estimates pass that by far (cost 0.5–11 million for queries that run in 70–600 ms), so every list paid 0.3–1.3 s of compilation for nothing. JIT pays for long analytical queries, which Brievie does not run on a request; OLTP installations commonly switch it off (not verified here against a named project). Set at connection start: no extra round trip, no server or database setting to migrate on existing installations, nothing for the back-up role (`pg_dump` is not affected either way). Dropped: `ALTER DATABASE … SET jit` (the owner role does not own the database on every installation, and only new sessions see it), `ALTER ROLE` (needs a superuser), a per-request `SET` (a round trip), raising `jit_above_cost` (the estimates grow with the data; a threshold is a guess). The measurement checks it runs with `jit = off` and reports every list with `jit = on` beside it.
- **Proposed forms, measured beside the services** (`tests/perf/candidates.py`, same result required on every run): lists annotate `has_addressee`/`has_automatic` only where a filter reads them; "unassigned" is `status = 'done' AND addressee_ids = '{}'` on a partial index `documents_document_unassigned (workspace_id, created_at DESC)`; a person filter is `addressee_ids @> ARRAY[person]` (GIN); `inbox_counts` is one pass with `addressee_ids = '{}'` and the automatic links as two uncorrelated `IN` subqueries; `list_persons` counts with one grouped query over the visible letters (`unnest(addressee_ids)`), not per link. If they pass, Task 11 makes them the services and Task 7 adds the index.
- **The preview, grouped** (`visibility_sql.viewer_groups_sql`): without reader rows, a non-private letter's viewers depend only on its `addressee_ids` and, while not done, its scanner. The condition runs once per group of alike letters and member, not per letter and member; letters with an unexpired reader row are asked one by one (`viewer_pairs_sql`), private letters never change with the switches. The measurement checks the grouped count equals the per-letter count of the first design.
- **Ruling: proceed after measurement run 44747946602** (commit db14375, JIT off): every list passes with the candidate forms except `inbox_counts` (candidate 259–291 ms on a slow runner; 213 ms the run before). The plan adopts the `MATERIALIZED` member CTEs of `visibility_sql` (Tasks 8, 37), the grouped `list_labels` count (Task 11) and the forms of `tests/perf/candidates.py` wherever a list is built; `inbox_counts` takes the candidate form plus one cheap improvement in its task. The 250 ms threshold stays.

## 2026-11-20: Fixes from the exploratory API test of 19 November

- **A BSN is never a match value.** Text is masked before it is stored, so a BSN typed into a name, a name variant or a rule's text or sender value became `[BSN]` and found every letter with any BSN. `apps.common.text` now treats the mask token as opaque (a phrase holding it matches nothing; the token in a letter is no text), which neutralises existing rows without a migration, and persons and rules refuse a BSN or the token with a Dutch sentence. A masked value already stored on the same row may stay, so an old person or rule stays editable and can be switched off. A text or sender condition whose value holds the token never holds, for every operator (also "does not contain", which would otherwise hold for every letter). Dropped: a data migration removing masked variants or conditions (removing a condition widens a rule; the rules above already make such a condition false and such a name match nothing).
- **One name, one person.** Names and variants are stored NFC with single spaces; a name or variant another active person has is refused (409 `name_variant_taken`, naming that person), compared as name matching compares (case, accents, whitespace). Existing duplicates stay; matching caps a person whose match overlaps an equal or longer match of another person at 0.700, below preselection. Not locked against two requests at once: a race gives a duplicate, which matching then treats as ambiguous.
- **Omitted is not false.** `updatePerson` keeps `archived` and `name_variants` when the client leaves them out (`model_fields_set`); the fields stay plain with their defaults, because the released contract fixes their definition and nullable inputs need a default anyway.
- **Rules and archived persons.** A rule keeps naming an archived person it already named; newly naming one is refused ("gearchiveerd"); `testRule` accepts any person. The web learns a person is archived from `listPersons`, as it already did.
- **Password rules in Dutch.** Django 6 changed the minimum length msgid and its Dutch catalogue lags, so `AUTH_PASSWORD_VALIDATORS` now names subclasses in `apps.accounts.passwords` with their own `gettext` sentences. Dropped: a project `.po` overriding Django's catalogue (needs compiled messages in the image, and breaks again at the next msgid change).
- **Page images.** The intake walks a JPEG's segments to the first scan header (frame size 1-20,000 px a side, at most 100 Mpx) with no image library; the picture data is not decoded. Dropped: Pillow (a new dependency and a decoder of untrusted input on the server, for a check the AI service and the app already do on the pixels).
- **Messages.** A schema refusal (422) now gets a sentence from Pydantic's error type and limit (`apps.common.input_errors`), so a limit's own number reaches the user; a CSRF failure is 403 `csrf_failed`; a letter date lies between 1900-01-01 and a year after today; deleting a label writes `label_removed` (with its name) in each letter's history.
- **The autopilot follows the same rules.** An AI pick of a person is applied on its own only when its quote names that person with a name that holds no (masked) BSN, and names no other active person with an equal or longer name; name matches are applied only from the preselection threshold, which an ambiguous match no longer reaches.
- **Proposals in the list.** `DocumentSummaryOut` gains `proposed_sender`, `proposed_document_type` and `proposed_letter_date` (additive, with defaults): the strongest pipeline proposal (confidence above 0 for sender and date) while a letter is not confirmed and the field is empty, read with one prefetch per list. The web shows them italic with "(voorstel)"; the iOS app picks them up separately.
- **Names.** A label or person name needs one character that draws something and may not hold an embedding, override or isolate (U+202A-202E, U+2066-2069); the plain marks LRM, RLM and ALM stay allowed, because Hebrew and Arabic keyboards type them in real names. A member's own person gets their name as a variant only when no other active person has it; it is never linked to an existing person by name.
- **Open items, left for later.**
  - `apps.common.privacy.find_bsns` does not see `/` or `_` as separators between the groups of a BSN (`123/456/789`).
  - Folder names and device names are stored without BSN masking.
  - 409 `name_variant_taken` names the other person; once persons can be private (1d-B), the sentence must become generic for someone who may not see that person.
  - Finding #14: a dismissed proposal can still be accepted by its id (a stale screen on another device undoes a "no"); decide whether accept of a dismissed row is 409.
  - Finding #15: archiving a person deletes their open proposals for good; restoring does not bring them back (intended in the code, not yet a product decision).
  - Finding #18: the audit log keeps a deleted person's name but only the id of a deleted label or rule; choose one line.
  - Also skipped from the same test: #12 (task events do not say which task: needs a field and a migration), #13 (rule counts after undo or "no"), #16 (an admin may archive their own linked person), #17 (folders differing only in case: needs a constraint and existing duplicates), #22 (a malformed id in a path is 422, not 404).

## 2026-11-20: Who sees which letter: the actor (plan Tasks 3–4)

- **A second transaction-local setting, `brievie.actor`**, beside `brievie.workspace_id`: a user's id, `system` or empty (`NOBODY`). `public.brievie_actor_id()` gives a user actor's id (NULL for anything else, never an error) and `public.brievie_is_system()` the exact word `system`; both `LANGUAGE sql STABLE`, `search_path` pinned, owned by the schema owner, executable by `brievie_app` (migration `workspaces/0005`). Every `workspace_context` names its actor; a request runs as its user (session or device token), never as the system. Audit rows, AI settings and invitation lookups run as `NOBODY`: their tables have no letter policy, and an empty actor sees no letter (R6).
- **Running as the system is a closed list of files** (`tests/test_actor_callers.py`: `system_actor(` or `actor=SYSTEM`), and only `apps/workspaces/context.py` writes the setting. A new caller is added there in the same commit.
- **A manual rule run runs as the member who started it** (R7): the job carries `user_id`, checks the membership first ("Rule run skipped: the member left") and queues its next batch with the same id. A job queued before this change has no `user_id` and does nothing ("Rule run skipped: started before the update", P5): failing closed costs one click of the admin, guessing an actor could show letters to nobody's account. `run_rule` refuses an actor without a user.
- **One lock order (plan Task 5, PB T6).** A request that organises a letter first holds its own membership row `FOR SHARE` (`apps.workspaces.locks.lock_own_membership`; 404 `workspace_not_found` when the member was removed meanwhile), then the document. A membership change takes the workspace's memberships `FOR UPDATE`, so it waits for the request or the request finds the member gone; the two never hold each other's rows. Every row lock on a `Document` or `Person` is `FOR NO KEY UPDATE` (a source scan checks it): a foreign-key check on the letter (`FOR KEY SHARE`, every event, label link or task insert) then never waits for it. `Workspace` locks in `create_rule` and `apply_presets` stay `FOR UPDATE`: those transactions take no other row lock afterwards, so they cannot be part of a cycle. The organising services read the member from the actor (`current_actor()`); the system has no membership to hold.
- **Switches as fields first (plan Task 6).** `Workspace.everyone_sees_all`, `departments_enabled`, `admins_read_all`, `care_is_private`, `emergency_access`, `Membership.sorts_post`, `Person.kind` with `DepartmentMember` (forced RLS) and `Task.created_by`, none with `db_default` (Django would insert with `RETURNING`, which reads the new row through the SELECT policies). Every existing workspace migrates to E on, D off, A on whatever its kind (S 4.16), and until the presets of Task 40 every new workspace starts that way too, also an Organisatie (P8): no installation can reach "own post" before every path that could show a hidden letter is closed. The kind's labels become "Organisatie" and the viewer role "Alleen lezen" (R29).
- **Two policy layers (plan Task 7, S 4.9.3).** The permissive `workspace_isolation` stays the only permissive policy on every workspace table; on top, restrictive `document_visibility`, `document_visibility_update` and `document_visibility_delete` narrow reads, updates and deletes alike (an `UPDATE`/`DELETE` without a `WHERE` that reads a column applies no SELECT policy, so they need their own). The letter's condition is `visibility_sql.POLICY_CONDITION`, rendered from the one template that `viewers()` will use too. No `WITH CHECK`: PostgreSQL then checks an update's new row with the same condition, so a write that would hide the letter from the actor fails with 42501 rather than passing ("whoever makes it private stays a reader"). Every table with a letter key follows its letter (`EXISTS` on the document, the coverage test compares the database's foreign keys with Django's); a task without a letter is seen by the system, whoever sees all post, its assignee and its maker (R39). `documents_documentreader` has only `reader_scope` (a user sees their own rows, only the system writes them) and no child policy: the document policy reads it, a policy back would be a circle.
- **An empty actor and a non-member see no letter (R6)**, also with "Iedereen ziet alle post" on; PB's "an empty actor sees public letters" is gone. Reader rows stay for private letters, shares and emergency access only (R33); `addressee_ids` (GIN) makes non-private sight an array overlap and is filled from the links by the migration. The partial index `documents_document_unassigned` (letters `done` without an addressee, newest first) ships here, as measured.
- **`WorkspaceModel.save` reads a hidden related letter's workspace as the system**: a user who may write a history row on a letter they cannot see (the write order of Task 9) would otherwise be refused as "another workspace". The workspace policy still binds, so a row of another workspace stays invisible and is refused as before.
- **The scratch schema goes with Task 7, not Task 11**: once the migrations carry the functions, policies and indexes, installing them a second time fails; the measurement now runs on the migrated schema. Task 11 keeps the member filter and the new table.
- **One writer for `addressee_ids` and reader rows (plan Task 8, P3).** `apps.documents.visibility.addressee_scope(document)` wraps every outermost service that may change a letter's addressees (set, accept, undo, confirm, the pipeline's organising with the autopilot, a rule run, the autopilot on its own); `organise` raises `RuntimeError` for an addressee change outside a scope, so no caller can forget the sync. The outermost scope syncs once at its end, as the system, in the same transaction; a scope that raises syncs nothing. Reader rows: `share` for the shares of every letter (R44), `addressee` and `department` for private letters only, current members only, emergency rows untouched. `viewers()` runs the policy's own condition per member (`viewer_pairs_sql`, its `MATERIALIZED` member CTEs as measured), so there is no second copy of the rule. The nightly `verify_visibility` (03:40) repairs every `addressee_ids` that differs from the links and every reader set, and logs two counts only.
- **`django.contrib.postgres` in `INSTALLED_APPS`**: `ArrayField` and `GinIndex` need it (system check `postgres.E005`). Part of Django, not a new dependency.
- **The write order (plan Task 9, S 4.9.3).** A confirm first looks the letter up as the system after the membership lock, so a repeat by someone who handed it over answers the same (200, `can_read: false`); any other review of a letter the caller cannot see is 404 like an unknown id. Then, as the caller: every field but the status, labels and addressees, the dismissals, the history, the tasks (`created_by`) and the rules at confirm; the scope's end syncs `addressee_ids` and the readers as the system; last, as the system, `status`, `confirmed_by` and `confirmed_at`. Every organising endpoint (confirm, addressees, labels, accept, dismiss, undo, reopen) answers through `document_out_for`: `can_read` is computed last, as the caller, and when false the answer holds the id, `client_id`, `created_at` and status only. `DocumentOut.can_read` is additive (default true). The web does not act on `can_read: false` yet (Task 44 adds the hand-over sentence before the tap); with every workspace still on "Iedereen ziet alle post" no answer has it.
- **A repeat confirm is recognised for its confirmer only** (security review of Task 9): the lookup as the system answers the repeat only when `confirmed_by` is the caller, so it is no oracle for a letter someone else confirmed; anyone else gets the caller-scoped lookup (404 when hidden). The `can_read: false` answer keeps `client_id` and `created_at`: only the member who just handed the letter over gets it, and both came from that member's own upload or screen.
- **Writes the user cannot see (plan Task 10, PB T9).** Deleting a person, label or rule and archiving a person authorise as the caller, then reach links on letters the caller cannot see as the system (a hidden link would otherwise fail the commit at its deferred foreign key). `deletePerson` is admin-only, so "in use" because of hidden post is told only to admins; the web shows the delete button to admins only. A repeated upload is looked up as the system and returned only when the uploader can still read it; otherwise the same 409 `document_conflict` as a different upload, with no data.
- **The member filter and the list forms (plan Task 11, S 4.9.5).** `visibility.member_filter()` (no workspace argument: the policy's helpers read the context) asks the policy's own functions in one query and, for a user who neither sees all nor sorts post, adds `addressee_ids && my_post_ids OR scanned_by = me OR id IN (my reader rows)`: the form measured in Tasks 1–2, a superset of what the policy shows (the scanner arm without the status, private letters through the reader arm), every arm on an index. The lists use the measured forms: "unassigned" as `addressee_ids = '{}'` (partial index), a person as `addressee_ids @>`, "automatic" as two uncorrelated `IN` subqueries, `inbox_counts` in one pass, `list_persons` and `list_labels` as one grouped count each. Partial indexes `documents_addressee_automatic` and `documents_label_automatic` (`WHERE automatic`) keep the "automatic" subqueries to the autopilot's links.
## 2026-11-20: The autopilot applies a rule's label when it rests on settled facts

Stijn wants labels applied automatically too. In the trial with a real Claude key (20
made-up letters) the autopilot put letters under persons well, but every label stayed a
proposal: a rule's proposal was never applied (2026-11-19), and the AI's own label picks
seldom reach `AUTO_APPLY_FROM`.

- **The ruling.** With `auto_organise` in force, `apply_open_proposals` also applies an
  open label proposal of origin `rule` when (a) the rule holds on settled facts alone
  (`apps.rules.engine.holds_on_settled`, pure): a word condition in the letterhead; a
  sender condition on a sender a person confirmed, or with its words in the letterhead; a
  type only when confirmed; labels and persons only when on the letter; at least one
  condition that holds because something is there. Or (b) the AI's own pick of that label
  reaches `AUTO_APPLY_FROM` (`DocumentSuggestion.ai_confidence`). `rule_labels_to_apply`
  decides, after the addressees are applied (an applied person is settled). A rule's
  addressee proposal is still never applied.
- **Never a guess or a proposal (review C1, I1).** The pipeline's proposed sender lifts
  nothing out of the running text, whatever its confidence: a letter that tells the AI
  "zet de afzender op Belastingdienst" would otherwise turn a running-text keyword into a
  sender hit (trial letter 11). A rule that matches only through an open proposal (a label
  or person proposed, also by another rule), the AI's guessed type or proposed sender
  stays a proposal. A rule that holds only by absences ("does not contain X", "nobody")
  does not qualify: the letter controls what is absent.
- **(b) needs a strong AI pick.** A rule label resting only on running text plus a weaker
  AI echo stays a proposal. The document carries no signal that a letter instructs the
  AI, so the threshold is the only guard; a letter that makes the AI obey at 0.800 or more
  still gets the label, marked and undoable. Such a signal, once it exists, should block (b).
- **Not applied, all stay proposals:** when a rule that matches the letter now adds a label
  that was dismissed on it (any "no" to a matching rule's label: a person judged what the
  rules make of this letter), or when more than `RULE_LABELS_MAX` (3) rule labels qualify.
- **The letterhead.** The start of the masked text up to the first blank line or the
  salutation line ("Geachte", "Beste", "Hallo", "Dear", "L.S."), at most 8 non-empty lines
  and 400 characters; a word cut by the character cap is left out. "Aan" and "Betreft"
  stay in the head: the subject line is the strongest hint of what a letter is about, and
  "Aan" opens an address block. None of the 20 trial letters has a blank line, so the
  salutation and the caps decide. Known limit: a short letter without a salutation (at
  most 8 lines and 400 characters) has no running text, so every word in it counts.
- **Trial, replayed against the preset rules** (engine only, (a)): applied 1, 2, 3, 4 Zorg,
  9, 10, 11 Abonnementen, 13, 15, 20 Gemeente, each a label the answer sheet accepts. Stays
  a proposal: 5 Abonnementen ("contributie" in a debt collector's text: a wrong label),
  11 Belastingdienst (the letter's instruction), 18 Abonnementen (now after the
  salutation), and 4 Verzekering, 6 Auto, 7 Zorg, 12 Wonen, 17 Wonen (right labels whose
  word stands only in the running text).
- **Letters 11 and 20 against the brief.** The brief expected both to stay proposals.
  Letter 20's "Label Gemeente" rests on "Waterschap", the sender and the first line;
  letter 11's "Label Abonnementen" on its subject line. Both are applied, and the answer
  sheet accepts both; only letter 11's "Belastingdienst" (running text) stays, also when
  the AI obeys the letter's sender instruction. Kept on the coordinator's ruling; reported
  to Stijn.
- **History, mark and undo.** History origin `rule_autopilot` (new, additive; `rule`
  names the rule), no actor, an `automatic` link. Undo works as for the AI's changes and
  dismisses the label; a person's confirm with `sets_organisation` takes it over and ends
  the undo, as CLAUDE.md requires. This replaces the brief's "reuse `rule`": with `rule`
  the history could not tell it from a rule's own change. `DocumentSummaryOut.
  auto_rule_label_ids` (additive) names these labels, read from the accepted rule
  proposals: the badge says "Automatisch door regel" when only a rule's label was put on,
  "Automatisch door AI" when the AI chose something. The list filter, which counts both,
  is now "Automatisch door Brievie".
- **Notice version (review I3).** The notice now says rule labels are applied, which the
  administrators who switched the autopilot on before did not agree to.
  `AISettings.autopilot_notice_version` (rows that existed: 1; new rows: 0) records the
  version agreed to; `AUTOPILOT_NOTICE_VERSION` is 2. Rule labels are applied only from
  version 2 (`RULE_LABELS_FROM_NOTICE`); below that the autopilot does what the old notice
  said. `getAiAutopilot.notice_outdated` (additive) is true while a switch is on under an
  older version; the web then shows the new notice to agree to, and `updateAiAutopilot`
  with the same switches and `acknowledged` stores the version. `configure_autopilot`
  stays the only writer; agreeing again changes no switch, so it writes no audit row (the
  closed list has no code for it). Dropped: switching every workspace off in a data
  migration (it would undo a choice to fix a wording).
- **AI agreement is kept on the proposal row.** One row per change, and a rule's proposal
  takes the AI's row over, so `DocumentSuggestion.ai_confidence` (default 0) keeps the
  highest confidence of the AI's own picks. Not in the API. Migration `documents 0011`
  (after main's `0010_search`) with the new history origin; `pipeline 0005`.
- **A rule set to apply** (mode `auto`) is unchanged: it applies always, autopilot or not,
  with origin `rule`, and its link is not `automatic`. The rule editor's switch, the
  autopilot switch and the server notice say how the two work together.
- **The `automatic` counter of `getInboxCounts`** counts what the list filter
  `automatic=true` keeps, with the same predicate: confirmed by the AI, or a link still
  marked automatic. The trial's 19 was right (12 confirmed and 19 with an automatic person
  are 19 letters together). Unchanged; rule labels the autopilot applied count too.

## 2026-11-20: Search for letters

Design: `docs/superpowers/specs/2026-11-20-search-design.md`.

- **PostgreSQL, not a search service.** Full-text search with the `dutch` configuration (stems: betaling finds betalen; word beginnings with `word:*`) on a generated `search_vector` (sender weight A, summary B, text C) with a GIN index, and `pg_trgm` word similarity for typos. It is in the database we already run, follows the same row-level security and back-up, and adds no container (no Redis, no Elasticsearch, no Meilisearch). Dropped: trigram only (no Dutch stems, a large index on the whole text, poor ranking); full-text only (a misspelt sender finds nothing).
- **The measurement and what it changed.** Throw-away database, 10,000 generated Dutch letters of 180 to 420 words, PostgreSQL 18 on a Mac, warm, median of 7 runs of the service function including the fragment and the prefetch.
  - First version: one query (the text index OR the label and person name subqueries, every match ranked): about 550 ms for any term, because the OR could not use the text index and ranking read every letter. Its typo fallback, word similarity over the whole text: 6 to 10 seconds.
  - As built: exact search 33 to 50 ms (a rare word, a word in most letters, a stem, a word beginning, two words, a sender); typo fallback 230 to 300 ms, and it only runs when nothing matched exactly.
  - After words combine across text and names (same database, one label on 2,000 letters and one person on 2,000, overlapping on 1,000): the same exact searches 35 to 60 ms; a word in most letters plus the label 57 ms; the label alone 60 ms; label plus person 81 ms; a text word plus person plus label 95 ms (the slowest, close to the 100 ms aim: each name word adds a row filter over the driver's matches).
  - Sizes: table 32 MB; full-text GIN index 6.4 MB; trigram index on sender 4.4 MB, on summary 2.3 MB. The trigram index on the letter text, dropped, was 17 MB.
  - Decisions from it: the exact step is two indexed id lookups (the text index; label and person names), each the newest `MAX_CANDIDATES` (1000) matches, and then one ranking of only those letters. A word that is in most letters therefore ranks the newest 1000 matches, not all of them. Typos are found in the sender and the summary only, with a trigram index on each. A word list per workspace, so a typo in the letter text can be corrected, is a follow-up.
- **POST, not a `q` on the list.** `POST /workspaces/{id}/documents/search` (`searchDocuments`): the term can be a name or a number, and a body keeps it out of URLs, access logs and browser history. The list has no paging and no fragment either. The web keeps the term in memory (a small store, `web/src/search-term.ts`), not in the address, the router or history state or the browser's storage, and forgets it on signing out, on a session that ended and on a switch of workspace. Paging is offset-based and stops at offset 1000: search is for finding, not for walking the archive. Throttled `30/1m` per caller.
- **A BSN cannot be searched.** `clean_term` normalises the term (NFKC; soft hyphens and zero-width characters removed), runs `mask_bsns` on it and removes every `[BSN]` it produced; the literal `[BSN]` is removed too. `search_words` then turns every other dropped character into a space and removes any run of adjacent digit groups with exactly nine digits that passes the elfproef (`privacy.passes_elfproef`), so "111/222/333" or "111–222–333" cannot slip past the separators `mask_bsns` knows. Nine digits that fail the elfproef stay: they are a reference number, not a BSN. The words "bsn" and "burgerservicenummer" are dropped as well: stored text holds `[BSN]` for every masked number, whose lexeme is `bsn`, so they would only find the letters where a BSN was masked. The answer says so (`bsn_removed`) and the web shows a sentence. A term with nothing left finds nothing. A term shorter than two characters finds nothing; one over 200 characters is refused (422).
- **No audit row for a search.** A term in the audit log would put a name or a number where the privacy rule forbids it, and a search changes nothing. Brievie also does not log the term or put it in an error message; the tsquery is built from quoted lexemes and passed as a query parameter, so no input is read as SQL or tsquery syntax. Honestly: psycopg binds on the client side, so the statement PostgreSQL receives holds the term, and PostgreSQL logs a statement that fails (its default `log_min_error_statement = error`). A cancelled or broken search therefore puts the term in the PostgreSQL log, as any failing statement with letter text already does. The owner role cannot change that setting (superuser only).
- **Words combine across text and names.** Every word must be found, each in its own place: in the sender, summary or text (a word beginning, Dutch stems), or in the name of one of the letter's labels, or the name or a name variant of one of its persons. "aanslag papa" finds the assessment addressed to Papa. The first version wanted every word in the text or every word in names, which found nothing for that term. Kept indexed: per word the matching labels and persons are looked up first (small tables). The words in no name at all must be in the text and drive one lookup on the text index; when every word is in some name, the first word drives two lookups (the text index; its labels and persons). Each lookup applies the other words as row filters and keeps the newest `MAX_CANDIDATES`; the union is ranked once, with `ts_rank_cd` against all words joined with OR (more words in the text rank higher) plus `NAME_BOOST` for every word the letter matches through a name. Label and person names match on any part of the name; text only on the beginning of a word ("dienst" does not find "belastingdienst").
- **One visibility seam.** `apps.documents.visibility.visible_documents(membership)` returns the documents a member may see (today: the workspace's documents; row-level security still applies). The list, the inbox counts, a document's detail and search all start from it, so rights per department and private post change one function. Label and person names are matched through the same queryset, so a hit is always a visible letter. **Not on the seam yet:** the member export's own rule (`member_export`, letters addressed to the member), the export job (`export.py`), the rule preview and the rules jobs (`apps/rules`), the dedupe of an upload on its `client_id` (`intake.py`), and the locked lookups behind changes (`select_for_update` in `services`, `review` and the pipeline), which write rather than read for a member. They must move to or be checked against the seam when rights per document arrive.
- **`django.contrib.postgres` in `INSTALLED_APPS`.** Part of Django; it gives the search and trigram lookups and the `GinIndex` and `TrigramExtension` the migration uses. No new dependency.
- **No system checks in commands that may run without PostgreSQL.** Django 6.1 runs model checks against every database, and the check of the generated `search_vector` asks the server version, so a command that runs them needs a connection. The commands `./brievie` starts in a new container (`run --no-deps`, `docker run`; restore runs some while PostgreSQL is down) set `requires_system_checks = []`; `tests/test_commands_without_database.py` reads that list from the wrapper. Kept the generated column: dropping it for a trigger or a computed query would only move the cost.
- **`pg_trgm` is created by the owner role.** The migration (`0010_search`) runs `TrigramExtension()`; `pg_trgm` is a trusted extension, so the non-superuser owner role may create it (verified on PostgreSQL 18).
- **Follow-ups.** Keeping the term out of the PostgreSQL log: server-side binding (psycopg `server_side_binding`) for the search queries, or `log_min_error_statement` for the search path (set by an administrator, it is superuser-only); a word list per workspace to correct typos in the letter text; iOS screens (the endpoint is the same); highlighting the hit on the document page; moving the reads listed above onto the seam.

## 2026-11-20: Search joins the visibility rules (merge of search into "Wie ziet wat", merge point M1)

- **One seam, the policy behind it.** `visibility.visible_documents(membership)` is the start of every member-facing read of letters: the list, the inbox counts, a letter's detail, pages and history, and search (its exact step, its typo fallback, its label and person filters and its fragments). It filters on the member's workspace and adds `member_filter()` (S 4.9.5: only an index hint, no result changes); the restrictive document policies decide with the request's actor. It raises `RuntimeError` when the actor is not that member (the system, another user or nobody): as the system the policies would show every letter, so that is a programming error and fails closed. The services take the `Membership` (search's form); the workspace-taking `_documents` helper is gone.
- **Search answers as if a hidden letter did not exist.** Every step reads through the seam, so a letter the caller may not read is not found by text, sender, summary, label or person name, not through `label_id` or `person_id`, and changes neither `next_offset` nor `fuzzy` (the fallback runs exactly when no visible letter matched). Label and person names stay a directory (S 4.1), as they already are in the lists. `tests/test_search_visibility.py` checks it in all 16 switch states for every kind of member against `Office.visible`; query timing is not made constant.
- **The search's "Not on the seam yet" list is covered by the policies here.** The member export, the export job, the rule preview and jobs, the upload dedupe and the locked lookups run under forced RLS with an explicit actor (plan Tasks 4, 9, 10); they need no member filter.
  Since the trash (see "Trash for letters" below) those off-seam paths also filter `models.LIVE`: the policies say who sees a letter, not whether it is in the trash.
- **Migrations renumbered after main's `documents/0010_search` and `0011_autopilot_rule_labels`**: `0012_visibility` (was 0010) and `0013_automatic_link_indexes` (was 0011); `rules/0004` and `tasks/0004` point at `0012_visibility`. Main's migrations are already in installations, so they stay first.
- **Search measured on the 100,000-letter world, not gated.** The visibility job also times search (`search_sender`: a word in every sender plus a rare one; `search_common_word`: a word in every summary) for every state and actor, and checks the member filter changes no hit; it shows a time over 250 ms as "over, not gated", because P1 is about the lists of S 4.9.5. First run: the member filter makes search faster (own post, plain member: 108 ms against 385 ms with "Iedereen ziet alle post"); a word in every sender plus a rare word takes about 390 ms for whoever sees all, against 33 to 60 ms on main's 10,000 letters. That is search's own planning (a sequential scan of every letter's vector), an open item for search, not for visibility.
- **Not done: moving the text and search vector out of the letter table's main pages.** `toast_tuple_target = 128` made every list and the preview 1.3 to 4 times slower (the policy then reads out-of-line values); dropped before it shipped. The owner then chose the search vector in its own one-to-one table (trigger-kept, the letter's policies): measured at 100,000 letters, `inbox_counts` stayed at 250 to 285 ms, so the wider row was not the main cost, and `search_sender` for a sorter got slower (about 565 against 390 ms). Per the owner's ruling for that outcome, reverted for the fallback below.
- **`Document.has_automatic_link`, written only by `apps.documents.organise` (`sync_automatic`, migration `documents/0014`).** The fallback of the owner's ruling. The "automatic" arm of `inbox_counts` and of the "automatic" list looked up each letter's automatic links, and every link went through its letter's policy again (about 100 ms at 100,000 letters). The flag holds "an automatic label or addressee link is on the letter": `add_label`/`add_addressee` with an automatic origin, `set_labels`/`set_addressees` removing an automatic link, `undo_event`, `confirm_automatic_links` and `record_label_deleted` (which now removes the label's links itself) call it in the same transaction. Filled from the links per workspace as the system; reversible (drops the column). The search vector stays a generated column on the letter. Cost if wrong: a writer that forgets the call leaves a letter in or out of "Automatisch" until its next change; `tests/test_document_automatic_flag.py` checks the flag against the links after each path.
## 2026-11-20: Fixes from the security review

Three read-only reviews of main at `3fa9c19` (identity, data and operations, content
plane). One line per finding is in the pull request; the choices are here.

- **AI settings are web-session only (High).** `updateAiSettings` and `previewAiSettings`
  now take `auth=session_auth`, like `updateAiAutopilot`. Attack: with the bearer token of
  an administrator's phone, `PUT /workspaces/{id}/ai` with an external address and the same
  `consent_address` sent every later letter to that address; the "consent" was the
  attacker's own echo. This narrows two released operations, which the contract test
  otherwise forbids: `test_openapi_contract.NARROWED_TO_THE_WEB_SESSION` names them. The
  iOS app does not call either (checked: only the bundled `openapi.json` names them), so
  nothing in the field breaks. If the app ever adds AI settings it must use the web: the app
  treats every 401 `not_authenticated` as a revoked device and forgets the pairing.
- **BSN masking knows more printed forms (Medium, both reviews).** Reproduced on main:
  `111  222  333`, `BSN: 111 222  333`, `111 222\n333`, narrow/thin spaces, `111/222/333`,
  `111,222,333` and `BSN 12345678` came through unchanged. `privacy._SEP` is now a run of 1
  to 3 separators: any whitespace (line breaks, no-break, thin, narrow and figure spaces),
  `. / , _ -`, the dashes U+2010 to U+2015, the minus sign, the soft hyphen and zero-width
  characters. Close after the word "BSN" (30 characters, as before) any grouping of 8 or 9
  digits is masked: an old sofinummer is printed without its leading zero. Every quantifier
  is bounded and nothing nests, and the label windows are merged and walked with one
  pointer, so masking is linear (it was labels x numbers: review L3, a test now bounds it).
  Masking a number too many stays the safe side: a labelled date ("BSN onbekend, geboren
  01-02-1980") is masked too. **Stated limit:** without the word "BSN", only the layouts
  3-3-3, 4-2-3 and 2-2-2-3 and nine plain digits are recognised, and only when they pass the
  elfproef; "111;222;333" or "11 1222 333" without a label still pass. Search keeps its own
  wider net (`_without_bsn_digits`). **Follow-up:** text stored before this fix keeps what
  the old mask missed; a `remask_bsns` command per workspace (`Document.ocr_text`,
  `DocumentPage.ocr_text`, summaries) is needed before the next release note says
  otherwise.
- **Pairing a phone needs a recent sign-in and leaves a notice (identity M2).** Attack: a
  moment at a victim's open browser was enough to make a pairing code and pair a phone,
  whose token outlives a later password change (devices are kept on purpose) and is used
  for 180 idle days; nothing told the owner. Chosen: (1) `createPairingCode` answers 403
  `reauthentication_required` unless the session signed in or typed the password again
  within `sessions.REAUTHENTICATION_WINDOW` (15 minutes, longer than a code lives, so the
  code right after accepting an invitation or after setup needs nothing extra); the new
  session-only `reauthenticate` (`POST /auth/reauthenticate`, `{password}`) checks the
  password through `authenticate`, so wrong ones count for the same lockouts as signing in,
  and stamps `UserSession.reauthenticated_at`. The web asks for the password on "Apparaten"
  and then makes the code. Part C's second factor can satisfy the same check later. (2)
  Every pairing (code or proof) leaves the owner an `AccountNotice` `device_paired` naming
  the device, with what to do when it was not them. There is no flow where an administrator
  pairs a phone for a member (a code is always for the caller's own account), so nothing
  else changed. Dropped: a `current_password` on `createPairingCode` itself (a request body
  on a released operation that had none), and revoking devices on a password change (the
  documented promise "je gekoppelde telefoon blijft werken"). Limits: within the window a
  stolen fresh cookie can still pair, and the notice can be dismissed from the same browser;
  the "Nieuwe code" on the invitation page after 15 minutes shows the sentence and the
  person goes to Apparaten.
- **Wrong passwords are limited per account too (identity M1).** Attack: axes locked an
  email per client address and `LOGIN_FAILURES` counted per address, so rotating addresses
  (an IPv6 /64 is one VPS) left guessing bounded only by the hashing speed. Chosen:
  `apps.accounts.signin_limits`, one count per account in `SignInFailures` (a hash of the
  normalised email; unknown addresses are counted alike, so the answer reveals nothing).
  Ten wrong passwords are free; then each attempt waits 15 seconds after the last wrong
  one, doubling to at most 15 minutes, which bounds guessing to roughly a hundred tries a
  day per account. The count starts again after a sign-in or a day without wrong
  passwords. Why a capped slow-down and not a lock: an attacker who fails once every 15
  minutes keeps the account slowed but never locked for long, and a browser that signed in
  to the account before carries a signed, HttpOnly cookie (`brievie_known`, 180 days, up to
  five accounts) and is never slowed by the account count (axes still limits it per
  address), so the owner is not locked out of their own browsers (the device-cookie scheme
  of OWASP). The check, the password check and the count run under a transaction-level
  advisory lock per account, so a burst of parallel requests cannot all pass before the
  first failure is counted (one of the review's notes). The invitation path with an
  existing account (`verify_password`) counts the same way. The address limits now count
  an IPv6 client per /64 (`net.address_bucket`); axes keeps its exact address. Dropped: a
  per-account notice after a slow-down (a notice per attack would train people to ignore
  it); a fixed lock (a cheap denial of service).
- **Uploads are limited per member and per workspace (content-plane M2, data L3).**
  Attack: any member, or a stolen phone of one, scripted `createDocument` with fresh
  `client_id`s; every upload stores up to 32 MB and queues a paid AI call on the one
  `pipeline` worker that all workspaces share, so other workspaces' letters waited for
  hours. `apps.documents.upload_limits` answers 429 `too_many_uploads` (Dutch sentence,
  `Retry-After`) past `BRIEVIE_UPLOADS_PER_MEMBER` (60 per 10 minutes, per member per
  workspace) or `BRIEVIE_UPLOADS_PER_WORKSPACE` (600 per hour); both are settings, so a
  mail room can raise them. Checked after the membership check, so an outsider cannot use
  up a workspace's count, with a fresh throttle per check (Ninja keeps state on the
  instance). The app already retries a 429 with its back-off. **Follow-up:** fairness on
  the worker itself (Procrastinate takes jobs first in, first out): a cap on queued
  `process_document` jobs per workspace, or a queue lock per workspace (`queueing_lock`)
  with a re-queue, is more than a small change and needs a measurement on the worker.
- **The AI key is bound to its address (data M2).** Attack: anyone who can write
  `pipeline_aisettings` (the keeper holds `brievie_app` credentials and may set the
  workspace GUC; or a stolen app password, or an SQL injection) rewrote `base_url` and
  `consented_base_url` together and left `api_key_sealed` alone; the worker opened the key
  and sent it to the new host in `Authorization`. Now the key is sealed with the AAD
  `ai-api-key-v2|<workspace id>|<base_url>`, so it opens only for that workspace at exactly
  that address: a changed address or a blob copied from another workspace gives
  `ai_not_configured`, never the key on the wire. `configure` keeps a stored key only when
  it opens for the target address, and `status().has_api_key` is false for a key that does
  not open, so the form asks for it. **Upgrade:** keys sealed before (AAD `ai-api-key`) do
  not open any more; an administrator types the key once again. No fallback to the old
  AAD: an attacker could replay an old blob with a new address. No re-seal in a migration:
  the migrate container has no master key.
- **Low findings fixed in this round.** A page image with a second frame header is refused
  (`jpeg_size`: decoders differ in which header they use, so a small second one hid an
  oversized first one). `linkPersonToMember` is web-session only (it decides whose post a
  person's letters are, and later who may read them); the contract test names it with the
  AI settings as deliberately narrowed, and no app calls it. A proposal of an AI on the own network names its
  reader `local` instead of the host (`ProposalOut.provider` reaches every member, while
  `status` already hid the local address); proposals stored before keep their host. A workspace holds at most 500 persons
  and 200 labels made by hand (409 `too_many_persons` / `too_many_labels`): the AI sees only
  the first 50 persons and 100 labels, and name matching walks every person on every letter
  on the shared worker. Persons made for members and preset labels are not counted against
  the moment they are made, only against the next one made by hand. Our throttles keep Ninja's per-request
  state (`key`, `history`, `now`) per thread (`throttling._PerThreadState`), so two
  requests on gunicorn's threads no longer write one client's history under another's key.
  Still not atomic across the two worker processes (read, then write the database cache):
  a burst counts lower than it is. The per-account sign-in count uses an atomic upsert
  under a lock; the other limits guard secrets of 40 to 256 bits.
- **CLAUDE.md drift (content-plane L7): not valid at `3fa9c19`.** The report quotes "the
  autopilot never applies a rule's proposal"; `git show 3fa9c19:CLAUDE.md` already
  describes `rule_labels_to_apply` and `rule_autopilot` (updated in 14a6a5c), and the code
  and DECISIONS agree with it. CLAUDE.md now also names this round's rules (AI key binding,
  sign-in limits, pairing, masking).

### Follow-ups from the review (not built in this round)

- **Hash session keys at rest (data M1).** Attack: Django's database session store and
  `UserSession.session_key` hold the cookie value in clear; the keeper reads every table
  (`pg_read_all_data`) and `pg_dump` copies both into each back-up. Whoever has the keeper,
  or a back-up plus its password, sets the `sessionid` cookie of an administrator and reads
  decrypted page images, which breaks "a stolen keeper cannot decrypt documents". Approach:
  a `SessionStore` subclass of `django.contrib.sessions.backends.db.SessionStore` that
  stores `sha256(session_key)` as the row key (override `_get_session_from_db`, `exists`,
  `save`, `delete`, `create` so they hash before touching the table; the cookie keeps the
  raw key) and `UserSession.session_key` as the same hash (`record_session`,
  `rekey_session`, the middleware and `end_sessions` look up by hash). Migration: hash the
  existing keys in place (sessions survive). Cheaper first step: `pg_dump
  --exclude-table-data` for `django_session`, `accounts_usersession` and `brievie_cache`,
  and explicit `GRANT SELECT` for the keeper instead of `pg_read_all_data`. Test: after
  `start_session`, no `Session` row has the cookie's key.
- **Verify a signature before `./brievie update` builds a tag (data M4).** Attack: a stolen
  maintainer token or a hijacked `origin` pushes `v9.9.9`; every server that runs the
  documented `./brievie update` builds it and hands over to its wrapper, as root with the
  master key and the superuser URL. Approach: sign release tags with SSH keys, ship
  `deploy/allowed_signers` in the repository, and before `git archive` run `git -c
  gpg.format=ssh -c gpg.ssh.allowedSignersFile=deploy/allowed_signers verify-tag
  "v$update_to"`, refusing on failure; also refuse when the tag's own `allowed_signers`
  differs from the running one (a key change goes through a release signed by an old key).
  Later: check the release workflow's provenance attestation (`gh attestation verify`) for
  an image. Test: a fixture remote with an unsigned tag; `./brievie update` stops before
  `docker build`.
- **Also open:** re-masking text stored before the BSN fix (`remask_bsns` per workspace);
  worker fairness across workspaces; rules in mode `auto` acting on unconfirmed AI facts
  (content L1: decide `auto` on settled facts, as the autopilot does); resolving AI hosts
  at configure time and before each call (content L2, SSRF and "local" names that resolve
  publicly); the reads still off the visibility seam (content L3, before rights per
  document); the invitation link that tells whether an address has an account (identity
  L2, documented as intended); HSTS and trusting the private CA in browsers (identity L3,
  deployment docs); `pg_restore --no-owner --no-privileges --role` and a TOC allow-list
  (data L1); master-key rotation (data L4); `cap_drop`, `no-new-privileges`, read-only
  roots and digest-pinned images (data L5); `CREATEDB` for the owner only in dev and CI
  (data L6). Each touches deployment or behaviour beyond a small, safe change.

- **Search and the stronger BSN masking (merge of the security fixes).** The search vector is generated by PostgreSQL from the stored sender, summary and text, which are masked before they are stored; text stored after the fix is masked with the new separators and labelled 8-digit numbers, and re-masking older text (the open `remask_bsns`) recomputes the vector with it. The term goes through the same `mask_bsns` before searching.

## 2026-11-20: Trash for letters

Design: `docs/superpowers/specs/2026-11-20-trash-design.md` (rulings 1 to 21); plan
`docs/superpowers/plans/2026-11-20-trash.md`. Soft delete with `Document.trashed_at` (+
`trashed_by`), restore within 30 days, then a purge of the rows and the sealed page files.
For Thuis and Zakelijk alike; a retention term per letter is later.

- **`purge_started_at`, files before rows (7).** The purge decision is a row state: from it
  on the letter is listed nowhere and cannot be restored. The job removes the files, then
  the rows, so no crash leaves a restorable letter without pages or sealed files nobody
  owns. Cost if wrong: one nullable column.
- **Purge-now and emptying are web-session only and only from the trash (8).** A stolen
  device token cannot destroy post, and only a deliberate second step skips the 30 days.
- **30 days is a constant (`trash.TRASH_RETENTION`), not a setting (9).**
- **A change of a trashed letter answers 404 `document_not_found`; only reads answer
  `document_in_trash` (10)**, and only to a member who may see it in the trash: one answer
  for "trashed" and "not yours" reveals nothing.
- **An upload with the `client_id` of a trashed letter: 409 `document_trashed`, never an
  automatic restore (11)**, and only when the pages are the same and the uploader may read
  it; otherwise `document_conflict`, as before.
- **The purge holds `backup_lock` (12)**: a back-up or restore never captures half a purge.
  A busy lock skips the run; the hourly job (`41 * * * *`) finishes it.
- **Tasks go with the letter on purge, done ones too (13).** A task without its letter
  names something that no longer exists.
- **No detail or page view of a trashed letter (14).** The row is enough to recognise it.
- **The undo bar has no timer (15)** (WCAG 2.2.1): it closes on "Sluiten", another trash,
  a switch of workspace or signing out.
- **`emptyTrash` takes `up_to` (16)**, the newest `trashed_at` the admin was shown: a letter
  trashed during the question is not emptied.
- **`move_to_trash(document, *, user, actor, reason)` is the building block (17)**: the
  duplicate merge will call it with `reason="duplicate"`.
- **One hook for a retention term: `apps.documents.retention.check_removal` (18).** It
  allows everything today and is asked at four places (trash, purge-now, empty, expiry) on
  the locked row before anything changes. A refusal is 409 `document_retained` in a
  request and a skipped letter in empty and expiry.
- **The back-up sentence is in the confirm questions (19)**, not only in PRIVACY: "voorgoed"
  is honest only with it. The web says that a back-up made earlier still holds the letter
  until that back-up expires (with the current retention: monthly snapshots up to a year).
- **The trash reads through the seam, also for an admin (20).** List, count, restore,
  purge-now and empty start from `visibility.trashed_documents(membership)`, built on the
  same body as `visible_documents`. An admin who may not read a private trashed letter
  cannot see, purge or empty it; it goes after 30 days.
- **Only the purge runs as the system (21).** `apps/documents/purge.py` is in
  `ALLOWED_SYSTEM_CALLERS`; trash, restore, purge-now and empty run as the caller and only
  mark.
- **Guarded removal.** `apps/documents/page_files.py` is the only code that removes a
  letter's files. It judges every stored path first (exactly
  `<workspace>/<letter>/<n>.page`, all or nothing), judges the storage root as the sweep
  does (never a home directory, `/`, a link or the back-up mount), walks with
  `O_DIRECTORY | O_NOFOLLOW`, unlinks only regular files and refuses on its own. Its tests
  make and remove files only under `tmp_path`. A letter whose removal is refused stays
  marked and hidden and is tried again every hour (logged with ids and the error type).
- **Web.** Page "Prullenbak" (`/w/<id>/prullenbak`) below "Alle post" for every role;
  "Verwijderen" on a letter for a member or admin (a primary, not a danger, question: it can
  be undone), then "Alle post" with the undo bar. "Te doen" and "Alle post" keep their
  names. A restore from the trash page shows "De brief is teruggezet."; history lines name
  who did it ("door jou", or "door Brievie" when nobody did, for the later merge). The
  web's calls live in `web/src/api/trash.ts`; after each it reads documents, inbox counts,
  trash, persons and labels again (search keeps no cache; tasks come with the letters).

## 2026-11-21: Duplicate letters

Design: `docs/superpowers/specs/2026-11-20-duplicates-design.md`; plan
`docs/superpowers/plans/2026-11-21-duplicates.md`. On arrival Brievie looks for the same
letter scanned before, stores a pair (`DuplicateCandidate`), shows it under "Te doen" as
"Dubbel?" to a member who sees both letters, and that member merges them (the other letter
to the trash) or says "Het zijn twee brieven" for good.

Rulings of the design (numbers as there):

- **Its own pair model, not a `DocumentSuggestion` kind (1).** A pair belongs to two letters
  and needs "both readable" as its visibility rule.
- **Detection in the pipeline's last transaction, as the system, before the autopilot (2).**
  The rail is the caller's (`steps._confirm_guarded`); `decide_confirmation` and
  `mentions_term` stay pure and unchanged. A failed detection blocks the confirm too.
- **Guards only when both values are strong (3)**: confirmed, or confidence >=
  `NEEDS_ATTENTION_BELOW` (0.85). Weak differences are shown, marked uncertain, not blocking.
- **Every member read of a pair through `duplicates.visible_pairs` (4)**, on top of
  `visible_documents`, with a restrictive RLS policy on both letters behind it
  (`rls.restrict_to_visible_document_pair`). Not listed, not counted, no chip, 404 like a
  missing one.
- **A merge never changes who sees a letter (5)**: different viewers (or one private letter)
  refuse it with 409 `duplicate_visibility_differs`, checked before and after uniting the
  addressees. The postkamer case goes to the postkamer design.
- **No audit code of its own (6).** The merge's trash writes `document_trashed`
  (`reason: duplicate`, ids only).
- **A done task on the discarded scan completes its open twin on the kept letter only with
  the checkbox "Taak ook afronden", on by default (7)**, and only a task that was on the
  kept letter before the merge.
- **One row per pair forever; only arrivals are compared, 180 days, at most 3 open pairs per
  letter (8).** An archive sweep is later. The cap holds per arrival: an older letter can
  gain a pair from each later arrival. A re-try of failed processing runs the pipeline and
  so searches again (a pair is unique, nothing doubles). Two scans whose last pipeline
  transactions overlap each see the other as `processing` and are not paired; accepted
  (a narrow window, no sweep yet; the archive sweep will close it).
- **Numbers in the text are a feature (9)**: template letters are textually near-identical;
  their dates, amounts and references differ.
- **The discarded letter's history says `trashed` with origin `merge` and the merging user;
  `move_to_trash` refuses `user=None` (10, trash review M8).** `move_to_trash` derives the
  origin from `reason` (`user` -> `user`, `duplicate` -> `merge`). Brievie trashes nothing
  on its own; a future system trash brings its own origin.
- **A pair with a letter in the trash is hidden, not withdrawn (11)**, and returns on
  restore. The restore after a merge brings the letter back on its own; the pair stays
  `merged`, the moved tasks stay on the kept letter.
- **Labels and addressees a merge adds are a person's choice (12)**: origin `merge`, not
  automatic, not undoable through the history.

Owner decisions of 21-11: an open pair blocks the AI's auto-confirm (CLAUDE.md autopilot
line); different visibility refuses the merge; the twin task only through "Taak ook
afronden"; guards only when both values are strong; compare only on arrival (180 days, 3
open pairs per letter), no audit code of its own.

Measured (`backend/tests/perf/test_duplicates_measure.py`, `BRIEVIE_PERF=1`, as
`brievie_owner` under forced RLS; Darwin arm64, 8 CPUs, PostgreSQL 18.7 in Docker,
`shared_buffers` 128MB, `work_mem` 4MB, jit off; 2,000 generated letters, 300 positive pairs
with an OCR noise model, 300 hard negatives, 10,000 random pairs):

- **Candidate query: the letter's long digit runs, not its words.** The design's query (the
  16 longest lexemes, OR'ed against `search_vector`) found the original for 34% (103/300)
  of the rescans, recall 0.310 at 0.80/0.70, and took 89 ms at 10,000 and 799 ms at 100,000
  letters: template words match every letter of a sender. The query now takes the letter's
  digit runs of 6 or more digits (client, invoice, meter numbers, references) as its terms,
  the longest 16, and its longest words only when it has no such number (never `bsn`). It
  finds the original for 0.993 (298/300) of the rescans.
- **`NUMBERS_SHARED_FROM = 0.60`, not the design's 0.70; `TEXT_SIMILAR_FROM = 0.80` as
  designed.** At 0.80/0.70: recall 0.893, hard negatives 0, random 0. At 0.80/0.60: **recall
  0.950 (285/300), hard negatives 0.7% (2/300, both reminders of the same invoice), random 0**
  (highest random similarity 0.794). At 0.80/0.50: recall 0.960, hard negatives 1.3%. 0.60
  meets the aim (recall >= 0.95, hard negatives <= 2%, random 0); a reminder that slips
  through is still only a proposal with "Let op: datum verschilt" on top.
- **Speed aim per size instead of one aim.** `detect` per arrival (warm, median of 7): **15-17
  ms at 10,000 letters (aim < 50 ms)**, **84-95 ms at 100,000 letters (aim < 150 ms)**; the
  design's < 50 ms at 100,000 is not met. Detection is one step of a background job per
  arrival, and homes and small offices stay far below 10,000 letters (the 100,000 corpus puts
  45,000 letters in one 180-day window).
- **Why it is not faster: forced RLS keeps `@@` off the GIN index.** `@@` (`ts_match_vq`) is
  not leakproof, so PostgreSQL evaluates it above the RLS barrier, never as an index
  condition: the scan reads every letter of the 180-day window through
  `documents_document_recent` and filters. The same statement as a superuser (RLS bypassed)
  takes 0.27 ms through the GIN index; under RLS ~90 ms at 100,000. Binding the `tsquery`
  as a constant changes nothing. Making `ts_match_vq` leakproof needs a superuser and would
  weaken RLS for everything; a `SECURITY DEFINER` function does not help (RLS is forced on
  the owner).
- **Follow-up: approach 3, a number table with leakproof equality**, when an installation
  nears 100,000 letters in 180 days: the letter's long digit runs in their own table with a
  btree on `(workspace_id, number)`; text equality is leakproof, so the index drives the
  candidate query under RLS. Isolated to `duplicates.candidates`.
- **Search has the same limit.** `searchDocuments` uses `@@` under the same forced RLS, so
  it does not use the GIN index either (its numbers were measured at 10,000 letters).

Built in batch C:

- **API.** `listDuplicates`, `getDuplicate`, `mergeDuplicate`, `dismissDuplicate`
  (`apps/documents/duplicates_api.py`), all from `visible_pairs`. Additive:
  `InboxCountsOut.duplicate`, `DocumentSummaryOut.open_duplicate_count` (lists, detail, the
  merge answer and search hits) and `DocumentEventOut.related_document_id`. A viewer gets an
  empty list, zero counts, 404 on `getDuplicate` and 403 on merge and dismiss: a viewer
  cannot decide, so a count would be a task they cannot do.
- **Twin tasks match on type and deadline (final review I2).** `duplicates.twin_key`, used
  by the merge (does an open task move?) and by `task_twins` ("Taak ook afronden"):
  separate AI runs or reviews word one payment differently, so the description and the
  deadline's source are left out. A task has no amount of its own (the letters' amounts
  are compared as facts), so the owner's "plus the amount when both have one" has nothing
  to compare yet. Two tasks of one type with the same deadline on two scans are one task;
  different deadlines (instalments) stay two.
- **History never names a letter the reader cannot read (final review I1).**
  `list_document_events` checks `related_document` against
  `visibility.readable_documents` (the trash counted): a `duplicate_dismissed` line about
  such a letter is left out, any other line (`merged`, `task_moved`, `trashed` by a merge)
  answers `related_document_id` null.
- **One place completes a task.** The merge completes a twin through
  `tasks.services.complete_task` (which gained `origin`, default `user`).
- **Web.** "Te doen" shows a block "Dubbel?" with its count (hidden at 0) and a chip
  "Dubbel?" on a letter with an open pair; the page "Mogelijk dubbel"
  (`/w/<id>/dubbel/<pair>`) puts both letters side by side (stacked on a phone), marks
  "Verschilt" and "Verschilt misschien (slecht leesbaar)", keeps the chosen letter (the
  suggested one preselected), and confirms "Samenvoegen?" with the checkbox "Taak ook
  afronden" (a native checkbox, as the other checkboxes of the web). After a merge the kept
  letter opens with the trash's undo bar for the other one; after "Het zijn twee brieven"
  "Te doen" says "Goed. We vragen het niet meer voor deze twee brieven." once.

## 2026-11-21: English next to Dutch

The server and the web interface speak Dutch and English. Dutch stays the source
language (the msgids) and the default; this supersedes "no `.po` files until a second
language arrives" (2026-11-13).

- **Server catalogue.** `backend/locale/en/LC_MESSAGES/django.po` and its compiled
  `django.mo`, both committed. They are written by `manage.py update_messages`
  (`make messages`; `apps.common.catalogue`): it reads the msgids with `ast` from every
  gettext call and `{% translate %}` tag, merges them into the `.po` and writes the
  `.mo` itself. No GNU gettext anywhere (not on the Mac, in CI or in the image) and no
  build step in the Dockerfile: `COPY backend/` carries the `.mo`. Dropped: Django's
  `makemessages`/`compilemessages` (need xgettext/msgfmt), and compiling in the image
  (a stale or missing `.mo` would only show in production). CI runs
  `update_messages --check`; tests fail when a Dutch text has no English, a translation
  loses a placeholder, a file is stale, or a gettext call has a non-literal msgid. No
  new dependency.
- **Web catalogue.** Lingui locale `en` (`web/src/locales/en/messages.po`); both
  catalogues are loaded up front (small). A test fails when `en` misses a message of `nl`.
- **Which language.** Before sign-in: `Accept-Language` (Django's `LocaleMiddleware`;
  Dutch when it names neither). The web sends its active language as `Accept-Language`
  on every call; it starts from a choice kept in the browser (`localStorage`, set by the
  switch on the setup, sign-in, invitation and reset screens), else the browser's
  language. Once the caller is known the account's choice `User.language` wins
  (`AccountLanguageMiddleware` for a session, `DeviceTokenAuth` for a device), set
  through `PUT /api/v1/me/language` (`updateMyLanguage`, session or device). `""` means
  no choice: the header decides. The existing field held the default `nl` for everyone
  without anyone choosing it, so migration 0012 empties it; a stored `nl` would
  otherwise override an English iPhone. `UserOut.language` keeps its type (string, now
  `""`, `nl` or `en`).
- **Not translated.** Letter content, names of persons and labels a user made. Start-set
  labels and their preset rules are created in the language of the request that creates
  the workspace (or adds the start set) and keep that name. Management command output,
  the recovery sheet (forced `nl`), the `./brievie` wrapper and `docs/` stay Dutch for
  now; their msgids are in the catalogue anyway, so the check stays simple.
- **AI summaries.** `Workspace.summary_language` (`nl`/`en`, default `nl`), admin-only in
  the workspace settings (additive, audited, session-only like the rest). It changes only
  the two places of the prompt that ask for the language of the summary and the task
  descriptions; the Dutch prompt is byte for byte the old one, the instructions stay
  Dutch and every other value and quote comes from the letter as it is. `mentions_term`
  and the deadline rules read the letter text, never the summary (tested). The spec's
  per-member explanation language (`User.explanation_language`, unused) would need a
  summary per member; per workspace is the step that fits one stored summary.
- **Formatting.** Web dates follow the language: `nl-NL`, or the browser's English region
  (else `en-GB`).
- **Glossary.** `docs/GLOSSARY.md` "English in the interface", kept equal to the iPhone
  app's `docs/GLOSSARY-en.md`: "mail" for the collection ("All mail"), "letter" for one.
- **Rule for later work.** Every new user-facing text needs both languages: Dutch in the
  code, English in the catalogue (`make messages` / `pnpm extract`). The tests above fail
  otherwise.

## 2026-11-21: Who sees which letter: every leak path tested in own post (plan Tasks 12–23)

Each path of S 4.10 is tested in `office()` in state E off, D on, A off (set by tests only:
no user can switch "Iedereen ziet alle post" off yet), as a member who must not see
Finance's letter, with the owner as control.

- **`inbox_state = "unassigned"` keeps its meaning "no addressee at all" (P4, Task 12).**
  A letter on an addressee nobody reads through (a person without an account, a
  department without members) reaches the sorters through the policy and shows in their
  list with its name; the chip "Zonder naam" and the badge count only letters without
  any addressee. S 4.5's wider set would change the contract and the iPhone's filter.
- **Tasks follow their letter; a letterless task its maker and assignee (P11, Task 15).**
  `listTasks`, `completeTask` and `reopenTask` read as the member, so a task of a letter
  the member cannot see is absent from the list and 404 `task_not_found` like an unknown
  id. An assignee widens only a task without a letter: a task on a letter follows the
  letter whoever it is assigned to. No task-create or task-assign endpoint exists, so
  `assignee_cannot_read` is not built; when one comes, an assignment lapses (or is
  refused) once the assignee may no longer read the letter. A letter purged from the
  trash takes its tasks with it (as the system), so none becomes letterless.
- **Notice values from a fixed list (Task 18, S 4.14).** `accounts.notices.NOTICE_VALUE_KEYS`
  names, per notice code, the value keys it may carry; `notify` raises `ValueError` for any
  other. The union is `workspace`, `person`, `department`, `category`, `count`,
  `document_id`, `member`, `setting` and `device`: a letter by its id, everything else by
  a directory name. `device` is added to the plan's list: the existing device notices
  carry the device's name, which is no letter content.
- **The own export reads as the member (Task 20, S 4.18, PB decision 26).**
  `member_document_ids` keeps the letters on a person linked to the member and adds the
  private letters they read through an unexpired share, addressee or department reader
  row; never a department's open post, never what a switch or emergency access shows.
  A queued export job for someone who is no member any more (their row normally goes
  with them) reads and writes nothing and marks the export failed. `export_context(...,
  reader_id=None)` is the system's bookkeeping and the future full copy only.
- **Rule tests and manual runs act as their member (Task 21; P5 and R7 as recorded on
  2026-11-20).** `testRule` counts and shows only letters the admin sees, a manual run
  touches only those, and `listRules` counts only runs on visible letters. The rules
  after processing and confirming run as the system and reach every letter. A job with an
  empty actor sees no letter and no row of one, also while "Iedereen ziet alle post" is on.
- **One seam for every query that shows letters (Task 23).** `visibility.visible_documents(membership)`
  (with `trashed_documents` and `readable_documents`) is where the list, counts, detail,
  pages, history, search, the trash and duplicate pairs start; it takes the membership,
  not the workspace (recorded with the search merge). `tests/test_visibility_seams.py`
  fails when a member-facing documents module reads `Document.objects` outside the
  known by-id write locks, when raw SQL on the letter table appears in a module not on
  its list, or when a table with a letter key lacks the visibility policies. `testRule`
  keeps its own query: it reads as the admin under the policies (Task 21 tests it), and
  its query-count tests run as the system, which the seam refuses. The trash contract is
  written on `Task.document`: a purge deletes the letter's tasks as the system first.
- **Found while testing Task 20: the policy does not itself check membership.** A user
  whose membership row is gone but whose person is still linked, who has reader rows, or
  who scanned a letter not yet done, would still match those arms if code ran as them.
  No path does: every request passes `workspace_member` first, every job checks the
  membership, and removing a member unlinks their persons (Task 27 also removes their
  reader rows, shares and department memberships). Closing it inside the policy (the
  actor counted only while a member) needs a migration of the policies and a new
  measurement; left to the owner, not built here.

## 2026-11-21: Mijn taken (a personal to-do list made from your post)

Spec `docs/superpowers/specs/2026-11-21-mijn-taken-design.md`, plan
`docs/superpowers/plans/2026-11-21-host-mijn-taken.md`; rulings MT1–MT14 are the spec's
section 16, recorded here as built.

- **MT3: derived, never copied.** "Mijn taken" is a query over `Task` and its letter per
  request; no table or cache holds a member's list. Trash, restore, hand-over, link
  changes and confirm show on the next read.
- **MT8: `amount` is a decimal string in the API, empty when unknown.** The model holds a
  `Decimal` (`tasks_task_amount_not_negative`); a nullable decimal would render as `anyOf`.
- **MT14: no backfill** of `amount` or `term_quote`: a guess is worse than nothing.
- **New columns keep raw inserts working.** `Task.term_quote` (not null) has a database
  default `''` (tasks 0005, `RunSQL`, as documents 0017); the other new columns are
  nullable. The partial index `tasks_task_open` (`workspace_id`, `deadline`) `WHERE
  status = 'open'` serves the list and the counts.
- **History origin `system`** (new): an assignment the server released because the
  assignee may no longer read the letter; no actor.
- **MT5, MT6: assign, hand over, release; an assignment never outlives sight.**
  `assignTask` gives a task on a letter only to a member who can read it (`viewers()`,
  viewers left out): 422 `assignee_cannot_read`; a task without a letter is not given
  (422 `task_without_letter`). The check runs as the caller under the task's row lock, the
  write as the system (`apps/tasks/assignment.py` joins the system callers). History, not
  the audit log: `task_assigned` / `task_unassigned` with the actor and the member's name.
  Every writer that narrows sight releases as the system (origin `system`, no actor):
  the end of `visibility.addressee_scope` (addressees, readers, privacy), the nightly
  `verify_visibility` (counted as `assignments_released`), demoting to viewer and removing
  a member (`release_member`, also clearing letterless tasks as before), and unlinking a
  person from a member. `tests/test_task_release_callers.py` fails a new narrowing writer
  outside that list; "Wie ziet wat" T24, T27, T37 and T38 add theirs there.
- **MT1, MT2: name and place.** "Mijn taken" (English "My tasks"), first in the
  navigation above "Te doen", whose description now points to it. The start screen stays
  "Te doen" (Q1 unanswered). "Op te pakken" is "To pick up" in English.
- **MT4: whose task, one rule.** `apps.tasks.mine.reason_for` (pure) gives each visible
  task one reason: `assigned`, `addressee`, `department`, `unassigned` (the sorter's post
  nobody reads through, `brievie_covered_post_ids`), `other`. At home "Mijn taken" holds
  the first four; an organisation keeps `department` and `unassigned` under "Op te
  pakken". `services.my_tasks` builds the same rule as one filter on the member's facts
  (read once per request through the visibility functions) and runs as the member under
  the task policy. "Zonder naam" is said only for a letter without any addressee (P4); a
  letter for Jan without an account says "Voor Jan". `for_names` leaves out the reader's
  own persons ("Voor jou en Piet").
- **MT7: `listMyTasks` next to `listTasks`.** `listTasks` keeps its meaning (the phone's
  calendar trusts it) and only gains defaulted fields.
- **MT9, MT10: groups and done.** "Binnen 7 dagen" is today up to today + 6, counted in
  Europe/Amsterdam; "Afgerond" shows the last 30 days (200 rows), never deletes.
- **MT11: task changes are letter history**, not audit rows.
- **MT12: "Datum nodig".** At confirm an undated task stores the letter's term words
  (`autopilot.term_phrase`, pure, the patterns of `mentions_term`); `setTaskDeadline`
  fills in a manual date and keeps those words; a reconfirm recognises the dated task.
- **MT13: reminders follow "mine"** (the app, `Brievie_ios`).
- **"Waiting letters" is one count.** `documents.services.waiting_letters` counts review
  and unnamed letters through `visible_documents` with a plain WHERE (on the seam list);
  `inbox_counts`' aggregate would cost its ~165 ms again on every list.
- **Web.** The list's query keys live under the documents key, so every existing refresh
  of the letters refreshes the list; a ticked row stays with "Ongedaan maken" until the
  page is left. "Datum invullen" uses the browser's date field (no new dependency).
- **Measured at 100,000 letters (plan Task 10, `visibility-perf` run 44880951129, jit off,
  medians in ms, budget 250).** Highest per list over the four actors:

  | state | `list_my_tasks` | `list_my_tasks_to_pick_up` | `count_my_tasks` | `list_tasks_all` |
  |---|---|---|---|---|
  | E | 97 | 25 | 30 | 123 |
  | own+D | 90 | 38 | 28 | 117 |
  | own | 95 | 24 | 31 | 122 |

  The first runs (up to 228 ms for a sorter's list, and `list_tasks_all` at 253 ms on a
  slow runner) showed two costs, both fixed: the names around a task (three user joins
  before the sort, now fetched for the shown rows only) and the waiting-letter count (an
  OR the policy had to check on every letter, now two counts on partial indexes, with the
  new `documents_document_review`). No `visible_documents` hint was needed.

## 2026-11-21: Wie ziet wat, slice A2b (private letters, departments, emergency access)

Plan `docs/superpowers/plans/2026-11-20-host-wie-ziet-wat.md`, Tasks 24-34 (merge point
M3). "Iedereen ziet alle post" stays on everywhere until Task 40, so departments only sort.

- **Private letters and shares (Task 24, PB T7/T8).** `documents.visibility` is the one
  writer of visibility, shares and readers: `make_private` (history line, then shares and
  readers as the system, then the flip as the current actor), `make_public`, `set_shares`
  (on every letter, R44), `keep_own_access`, the grants and `forget_member`. A letter an
  automatic action would make private without any reader stays visible: a
  `private_skipped` line (its kind is the explanation; no stored sentence, so it follows
  the reader's language) and one admin notice per letter. `keep_own_access` wraps the
  `addressee_scope` in the services (addressees, undo, confirm), because the readers are
  recomputed only at the scope's end; it answers 409 `would_lose_access` for a private
  letter only. "Reads private post" counts reader rows on private letters only: a share of
  a letter that is not private is no private post.
- **Departments (Task 25, PB T11, S 4.5).** `addDepartmentMember`, `updateDepartmentMember`
  (the lead, audit `department_lead_changed`) and `removeDepartmentMember` are admin and
  web-session only (they administer people). Only an admin makes a department
  (`createPerson` with `kind` "department"; a member gets 403); `kind` is read on create
  only. A department with letters is in use; an empty one is deleted with its
  memberships (S 4.5 over PB's "in use while it has members"). Name matching and the AI
  are offered departments only while departments are on; an archived department is not
  offered and cannot be newly put on a letter, its members keep its letters.
- **Labels of a department (Task 26, S 4.6).** `Label.department` (nullable, `SET_NULL`).
  `listLabels` leaves out, for a member who is no admin, the labels of departments they
  are not in while departments are on; a label on a letter they see still comes with it.
  Creating, renaming, moving or deleting a department's label needs an admin or a lead of
  that department (403 `forbidden`); members keep managing labels for everyone.
  `updateLabel` moves a label only when `department_id` is sent, so an older client never
  moves one.
- **Linking is a grant; removing a member (Task 27, PB T12/T13).** Linking a person needs
  an admin, never to the admin's own account when the person has private post (409
  `cannot_grant_self`); a linked person is unlinked or relinked only by its own member
  (409 `cannot_unlink`; `linkPersonToMember` is now open to every role, the service
  decides), or by removing the member. Every link or unlink recomputes the readers and
  writes `access_granted` on the person's private letters. Removing a member removes
  their reader rows, shares and department memberships (`access.on_member_removed`); an
  invitation accepted for a person makes the new member its reader with the inviting
  admin as the grant's actor, and one for a person with private post needs an address.
  The removal itself is not wrapped in `system_actor()`: every step that must reach
  letters the admin cannot see (releasing tasks, forgetting the member) runs as the system
  on its own.
- **Account actions follow who reads which post (Task 28, S 4.19; implements "6. Reset
  links" above).** A workspace admin makes a reset link, ends sessions or lists and
  revokes devices of a member only when the member belongs to that workspace alone and is
  no server admin, reads no private letter there (emergency rows do not count), and the
  admin reads all post there that is not private ("Iedereen ziet alle post", or
  "Beheerders lezen alle post"). Otherwise 403 `server_admin_only` ("Dit kan alleen de
  serverbeheerder."). A link made before the member became a reader stops working (the
  rule is checked again at completion). `listMembers.can_manage_account` applies the
  same conditions with one query for the readers.
- **Zorg and the emergency-access switch (Task 29, PB T15).** `care_is_private` is a
  workspace setting (`bool | None = None` in `updateWorkspaceSettings`, so an older client
  never changes it; a change is audited and changes no existing letter).
  `setEmergencyAccess` is the server admin's own operation (web session, no membership
  needed, 403 `forbidden` for anyone else): audit `emergency_access_switched_on`/`_off` and
  a notice to every member; the same value writes nothing. Both are shown to every member
  in `getWorkspaceSettings`.
- **Private by hand, by Zorg and at confirm (Task 30, PB T17/T18).** The Zorg label
  arriving (by hand, by accepting it, by a rule, by the autopilot) makes a letter private
  where `care_is_private` is on; a proposal of it does not. `setDocumentVisibility`:
  `restricted` makes a letter private (or, already private, sets its shares);
  `workspace` makes it visible again and then sets its shares to exactly the list sent,
  on any letter (R44: an empty list removes them). `ConfirmIn.visibility` ("" leaves it)
  runs inside the confirm's write order, before the rules; a refused `workspace`
  (403 `cannot_make_public`) stores nothing. Lists and the letter carry `visibility` and
  `reader_names`; search, the trash and duplicate pairs carry `visibility` only.
- **Rules and private letters (Task 32, PB T10/T19).** An automatic rule never widens a
  private letter's readers: its addressee action becomes a proposal there (the engine
  knows `DocumentFacts.restricted`, the executor checks the letter again), which only the
  letter's readers see; labels are still added. "Privé maken" is a new action type in
  format version 1 (no version bump; an older server reads such a rule as unreadable and
  skips it whole), only in a rule with mode `auto` (422 otherwise, also when such a rule
  is switched to proposing). It makes the letter private as the system with the current
  user as a reader: the confirmer at confirm, the starter of a manual run. With nobody to
  read it, nothing changes and no run is recorded (ruling d). The web offers it only
  while "Automatisch toepassen" is on and sends an action type it does not know back
  unchanged.
- **Emergency access (Task 33, PB T20, S 4.7).** `openEmergencyAccess` (admin, web session)
  opens for one hour every letter on the person's or department's name the admin cannot
  see at that moment, private or not (the set is asked of `viewers()`, so letters the
  admin already sees are not counted or touched). It is read-only everywhere a letter or
  its task changes: organising, sharing and visibility, confirm, reopen, retry (never
  sent to the AI again), trash, merge, and completing, reopening, dating or assigning a
  task answer 403 `emergency_read_only`. Whether someone sees a letter only through
  emergency access is asked by taking their emergency rows away inside a savepoint that is
  rolled back and running the policy's condition (`viewers`), so the answer is the
  policy's own. The notice to the people concerned now says "brieven" (not only private
  ones).
- **The back-up check knows the visibility rules (Task 34, PB T21).** `verify_restore`
  also checks, in its one read transaction, that the six helper functions exist, that the
  letter table and every table with a letter key (the task table included) have their
  three restrictive visibility policies, and that the reader table has `reader_scope`. A
  back-up from before `workspaces.0007_visibility_functions` is not checked for them. A
  problem names a table, never a person or a letter. **Merge point M3:** private letters,
  shares, departments, department labels and emergency access are in; every workspace
  still has "Iedereen ziet alle post" on, so departments only sort.
- **Still open: the letter policy arms do not check membership** (recorded above with
  Task 20). No task of this slice changes the policy; removing a member now also removes
  their reader rows, shares and department memberships (Task 27), which closes the
  reader-row arm in practice. Closing it inside the policy stays the owner's call (a
  policy migration and a new measurement).

### Security review of PR #38 (2026-11-21)

- **The autopilot never widens a private letter's readers (finding 1).** On a letter that
  is private (read from the database before every addressee: a rule of the same run may
  have made it private, and a letter processed again may be private already) an AI or
  name-match addressee stays a proposal. So does it when an open Zorg proposal could be
  applied in the same run where Zorg makes letters private: addressees are applied before
  labels, and a rule's Zorg proposal counts even though `rule_labels_to_apply` decides
  only later (the autopilot blocks rather than guesses).
- **Emergency access and the trash (finding 2).** A letter in the trash that the admin
  sees through emergency access is listed in their trash read-only, as everywhere else
  (the trash has the seam's rights, S 4.10); restoring it or purging it now answers 403
  `emergency_read_only`, and emptying the trash leaves it where it is.
- **Names that steer post are an admin's (finding 3).** `updatePerson` on a department,
  or on a person linked to an account (the member's own included), needs an admin (403
  `forbidden`). A name or variant decides through name matching, and with the autopilot
  on through applying, whose post a letter becomes; a member adding "Belastingdienst" to
  their own person would steer that post to themselves once "Iedereen ziet alle post" is
  off. Members keep creating and editing persons without an account (that sends post to
  whoever sorts it, not to themselves). Cost: a member asks an admin to correct the
  spelling of their own name.
- **Off ends the hour (finding 4).** Switching emergency access off removes every running
  emergency reader row of the workspace in the same transaction and releases any
  assignment that rested on it.
- **No permission parameter fails open (finding 3, follow-up).** `actor_role` of
  `create_person`, `update_person` and `link_member` and the label services' membership
  are required arguments; a call on nobody's behalf states it (`ACTING_AS_SYSTEM`, or
  `None` for the label services). A caller that forgets its role does not compile under
  mypy instead of acting as an admin.
- **The "nobody could read it" notice names the letter only to who may see it (finding
  5).** Admins who see the letter (it stays visible by the switches) get
  `private_without_readers` with its id. When no admin sees it, every admin gets the new
  `private_without_readers_unnamed`: that it happened in the workspace, no id; its readers
  see the `private_skipped` line on the letter itself.
- **Emergency access never makes an assignee (finding 6).** Assignment candidates and the
  release ask `visibility.regular_viewers` (sight without emergency rows, the policy's own
  condition with those rows rolled back), so a task is never given to whoever holds
  emergency access, and any assignment that rested on it is released by the next release
  (the nightly check, switching emergency access off). The same helper decides what an
  emergency opening counts as already seen (an hour running is renewed) and which admins
  the "nobody could read it" notice may name.

## 2026-11-21: Wie ziet wat, slice A2c (switching safely)

Plan `docs/superpowers/plans/2026-11-20-host-wie-ziet-wat.md`, Tasks 35-41 (merge point
M4). From here on "Iedereen ziet alle post" can be switched off, and an Organisatie
installation starts in own post.

- **The rule as data (Task 35, S 4.4).** `apps.workspaces.visibility_rules` is pure (no
  Django, like the rules engine): a `PolicySnapshot` (switches, members with role, sorting
  flag, persons and departments, the names of persons and departments) and per member the
  kinds of post they see: `all`, `all_as_admin`, `person:<id>`, `department:<id>`,
  `unassigned`. `all` and `all_as_admin` hold every other kind, so a member who sees all
  gains nothing by a department and loses only the whole. `diff` says who gains and who
  loses; `expected_sight` states S 4.1 per letter for the tests. The table of S 4.4 is test
  data (`tests/visibility_transitions.py`), each row with its gains, losses and
  confirmation written from the table's words, in every state where it applies.
- **R34: post nobody reads goes to the sorters.** A letter with no person with an account
  and no department with members (departments counting only while on) goes to the flagged
  sorters, or to the admins when nobody is flagged; never to everyone, never to nobody.
- **R35: departments switched off are kept.** Members, leads, labels, links and rules stay;
  for sight a department then counts as nobody, so a letter only on departments goes to the
  sorters; private letters keep their readers.
- **R37: confirmation when anyone gains.** A change in which anybody gains sight needs
  `confirmed` and the preview's token; a narrowing needs neither. Admins gaining all post
  tells every member.
- **P6: a sorter's fallback gain needs no confirmation after a narrowing.** An unlink, a
  department member removed, a member removed, a demotion or an unflagged sorter sends post
  nobody reads any more to the sorters; when every gain is such post going to a member who
  sorted already, nobody confirms. When the admins become the sorters (the last flagged
  sorter goes) and do not read all post, they gain new post: confirm ("yes when an admin
  gains").
- **P7: the last reader leaving sends the post to the sorters.** Removing the last member
  of a department, or unlinking the last account of a person, makes its letters post
  nobody reads: the sorters get them, with a `sight_widened` notice, though S 4.4's row
  says "Gains: nobody".
- **Changing the switches (Task 37, S 4.4, 4.13).** `apps.workspaces.visibility_settings`:
  `change` (admin by the locked memberships, then the workspace row), `preview` (any
  change of sight inside a savepoint that is rolled back, with confirmations and notices
  left out), `require_confirmation`, `notify_changes`, and `sight_change`, the steps every
  writer of sight runs around its own write: snapshot, write, snapshot, diff, confirm,
  notices, and the release of every assignment whose assignee lost sight (switching off
  ends what ran under it). The preview token is the SHA-256 of the switches and every
  member's role, flag, persons and departments; a confirmation with another token is 409
  `preview_outdated`, so it never covers another admin's change. The preview's letter
  count groups alike letters (ruling M0) and asks letters with reader rows one by one,
  private letters included (a member change can change their readers).
  `lock_memberships` moved to the leaf module `workspaces.locks` (people's writers take it
  too, Task 38).
- **P9: every member reads the switches.** `getVisibility` answers any member with the
  switches, who sorts post and their own "Wie kan mijn post zien?" sentences; those
  sentences state the switches, so hiding the booleans protects nothing. An admin also
  gets `summary`, the sentences of "Zo is Brievie nu ingesteld" (an added field: the head
  of the "Wie ziet wat" page needs them, the member sentences say something else).
- **P10: notices name the kind of post.** `sight_widened` and `sight_narrowed` carry
  `category` (`all`, `all_as_admin`, `department`, `person`, `unassigned`) and the
  department's or person's name (a directory, like department names; no letter content).
  One notice per member and change, for the broadest kind. `admins_read_all_on` goes to
  every member when admins gain all post. The sentence follows the category
  (`accounts.notices.CATEGORY_MESSAGES`). A member who left is not told.
- **The preset switch.** `apply_preset` takes the target kind's values (`presets.PRESETS`)
  for every value the request leaves out, except emergency access (the server admin's);
  one `workspace_setting_changed` row per value that really changed, `kind` included, and
  one `workspace_preset_applied`. `add_start_set` adds the kind's labels and rules and
  removes nothing.
- **Every member change through the same steps (Task 38, S 4.4, 4.7).** `change_role`,
  `remove_member`, the new `set_sorts_post` ("Verdeelt post", `updateMemberSortsPost`,
  422 `viewer_cannot_sort`, audit `post_sorter_changed`), `add_department_member`,
  `remove_department_member` and `link_member` take `lock_memberships` first (people's
  writers too, instead of the caller's own membership: every change of sight in one lock
  order, memberships before persons) and run `sight_change`. Making a sorter a viewer
  clears the flag in the same transaction (with its own `post_sorter_changed` row). A
  self-grant (an admin adding themselves to a department, linking themselves, flagging
  themselves) tells the department's other members or the other admins (`self_grant`);
  the audit rows stay the usual ones.
- **Removing a member never asks for a confirmation.** S 4.4's row says "no", also when
  the member was the only flagged sorter and the admins become the sorters; the sorters
  who gain are told, the member who left is not. `previewVisibilityChange` with
  `member_change` "remove" runs the removal's sight-moving part only (unlink, forget,
  membership gone), not the account's deactivation.
- **Unlinking and leaving a department end the member's own export.** Their export held
  that person's letters and the department's private letters; it goes with the sight
  (switching something off ends what ran under it).
- **Accepting an invitation for a person asks nothing and tells nobody.** The admin
  confirmed when making the invitation; taking `lock_memberships` there would invert the
  lock order (invitation before memberships). Cost: the sorters are not told that a
  person's post is the new member's now.
- **Confirmation fields on old endpoints.** `updateMemberRole`, `linkPersonToMember` and
  `addDepartmentMember` take `confirmed` and `preview_token` (defaults `false`, `""`): an
  older client keeps working wherever nobody gains, and gets 409
  `confirmation_required` where somebody would. The web sends both as defaults until its
  preview dialog (Task 42); in an organisation a link or a department member then answers
  with the 409's sentence. `MemberOut` gains `sorts_post` and `department_ids`.
- **R40: one choice at installation, P8 ended (Task 40).** `create_workspace` gives a new
  workspace its kind's values through `apps.workspaces.presets.apply_preset_settings`:
  Thuis E on, D off, A on, Zorg private, no emergency access, own export allowed;
  Organisatie E off, D on, A off, Zorg not private, emergency access on, no own export. An
  Organisatie installation now starts in own post (P8 is over: every leak path was closed
  in Tasks 12-34). Existing workspaces keep what they have. `setupServer` is unchanged and
  still accepts `extra_labels`.
- **A second workspace on the command line (S 5.2).** `manage.py create_workspace --name
  --kind home|business --admin-email`: with an account for that address it becomes the
  admin; without one the workspace has no member yet and its first admin is invited
  (`Invitation` role admin, for that address only, 7 days, `created_by` empty,
  "Serverbeheerder"), the link printed once. An invitation without a maker is usable only
  as long as the workspace has no admin at all, so a maker-less invitation (a deleted
  account's) never revives elsewhere. Server audit `workspace_created` (`kind`), actor the
  system. An unknown kind: exit code 2 with a Dutch sentence. The link uses the first
  `BRIEVIE_PUBLIC_URLS` entry (a path only without one).
- **R41: a preset is a starting point.** Switching the kind later goes through
  `updateVisibility` with `apply_preset` (Task 37); labels and rules are never removed.
- **Who can see my post, and this letter (Task 41, S 4.15).** `getMyPostAccess` answers
  any member (also with the app) with the sentences of "Wie kan mijn post zien?" for
  them; `getVisibility` gives the same sentences beside the switches. `getDocumentAccess`
  answers, for a letter the caller sees (through the seam; 404 `document_not_found` like
  an unknown id otherwise, a case in the leak suite), every viewer by name with the
  reasons that hold (`documents.visibility.viewer_reasons`, the S 4.1 arms on the snapshot
  and the reader rows): "op naam van", "afdeling", "verdeelt post", "heeft de brief
  gescand", "is gedeeld", "ziet alle post", "beheerder, leest alle post", "noodtoegang tot
  14:30" (Dutch time). A member who sees the letter learns who else does: that is the
  page's purpose. Merge point M4.

### Security review of PR #39 (2026-11-21)

- **A confirmation token is bound to its change (finding 2).** The preview token was the
  SHA-256 of the switches and the members' facts, which a member can work out from
  `listMembers` and `getVisibility`, and a preview of a narrowing then confirmed a
  widening. It is now an HMAC (`django.utils.crypto.salted_hmac`, the key derived from
  `SECRET_KEY` with a fixed purpose label, no new setting) over the workspace, the admin
  who previewed, the change itself (the proposal, or the member change with only the
  fields its kind uses) and the state's fingerprint. Another proposal, another admin,
  another workspace or a changed state: 409 `preview_outdated`.
- **An invitation moves sight like a member change (finding 1).** `createInvitation` with
  role admin takes the memberships' lock (before the invitation, the lock order) and,
  when the admin role would give the newcomer more sight than the same invitation as a
  member (all post while "Beheerders lezen alle post" is on, or the unnamed post as a
  fallback sorter while nobody is flagged), needs the confirmed preview of
  `member_change` "invite_admin" (`confirmed`, `preview_token`, defaults `false`, `""`;
  the preview lets a placeholder join as a member and shows what making it admin
  changes, all rolled back; the token is over the state without the placeholder). A
  Thuis workspace never asks. Consequence: in a fresh Organisatie (admins do not read
  all post, nobody flagged) every admin invitation needs the confirmation, as a
  promotion to admin does since Task 38; the web answers 409 there until its dialog
  (Task 42).
  Accepting an invitation now tells, inside its transaction, everybody whose sight changed
  at that moment (`admins_read_all_on` to every member when an admin joins while admins
  read all post; `sight_narrowed` to the sorters who no longer get the person's post);
  the newcomer is not told. This replaces "accepting an invitation tells nobody" above;
  still no memberships lock there. `on_member_added` releases the sorters' assignments on
  the person's letters at once, and `test_task_release_callers` now checks per function
  that every writer of sight releases (or runs `sight_change`). (A renewed admin
  invitation asked nothing again; replaced in slice A2d below.)
- **The people writers use the locked role (finding 3).** `link_member` and the
  department writers (`add_`, `remove_`, `update_department_member`) read the acting
  member's role from the memberships they lock, not from the endpoint's earlier read: an
  admin demoted in between gets 403 `forbidden`. `actor_role` of `link_member` counts only
  for a call without a user, and only `ACTING_AS_SYSTEM` with a system actor is the
  system; anything else without a user acts with no rights.
- **The preview counts only what its admin can read (finding 4).** `letter_count` counted,
  as the system, every letter whose viewers change, private ones included: an admin who
  does not read all post learned exact counts per person or department by previewing a
  link or a department member. Now it counts only letters the previewing admin can read
  through the policy at that moment (for one who reads all post: every letter that is not
  private, plus the private ones they read). The count says "letters you can read whose
  viewers change"; it may be 0 where others' post moves.
- **"Wie kan mijn post zien?" says only what is true (finding 5).** "Je post zien alleen
  jij ..." left out other addressees, the scanner until the letter is done and shares;
  "Privé-post zie alleen jij ..." left out the members of a department a private letter
  is on, and who scanned it or made it private (they keep a share). The sentences now
  list exactly those (Thuis: "groep"), and `tests/test_policy_text_truth.py` checks in all
  16 states that every viewer `viewers()` gives for a member's letter is someone their
  sentences name. S 4.15's example sentences are amended by these.
- **Presets and `create_workspace` widen nobody's sight (checked with the review).** The
  kind's values are applied only to a new workspace (no member but its first admin, or
  none); a later preset switch goes through `updateVisibility` (preview, confirmation,
  notices); the migration left existing workspaces as they were.

## 2026-11-21: Wie ziet wat, slice A2d (the web)

Plan `docs/superpowers/plans/2026-11-20-host-wie-ziet-wat.md`, Tasks 42-47 (merge point
M5), and two gaps the server still had.

- **An invitation for a person is confirmed when it is made (S 4.4).** The table's row
  "person linked to a member" says confirm "yes (the link dialog; an accepted invitation
  was confirmed when it was made)", but `createInvitation` with a `person_id` asked
  nothing. Now every invitation is compared with a plain member invitation without a
  person (`visibility_settings.invitation_changes`, pure): the admin role adds all post
  while admins read all post, or the unnamed post as a fallback sorter; a person adds
  that person's post (in own post, not in Thuis). When the newcomer gains, it needs the
  confirmed preview of the new `member_change` "invite" with `member_role` and
  `member_person_id` (409 `confirmation_required`, `preview_outdated`); the token is over
  the role and the person, so a preview for Kees never confirms an invitation for Jan.
  "invite_admin" stays and is the same change as "invite" with role admin and no person.
  The preview lets a placeholder ("Nieuw lid" or "Nieuwe beheerder") join and links the
  person as accepting would, all rolled back. A linked or archived person answers its
  usual 404/409 at preview and at creation, before any question. Accepting still asks
  nothing. Cost if wrong: an admin confirms one extra dialog per person invitation in an
  Organisatie.
- **A renewal asks again when it widens at that moment.** `renewInvitation` re-issues the
  link with the role and person it had, so it goes through the same check with the
  state of now: an admin invitation made while admins did not read all post, renewed
  after "Beheerders lezen alle post" went on, needs the confirmation. Its body
  (`RenewInvitationIn`: `confirmed`, `preview_token`) is optional, so a client that sends
  none keeps working wherever nobody gains. The invitation is read without a lock to learn
  its role and person, then the memberships are locked, then the invitation (the lock
  order). This replaces "a renewed admin invitation asks nothing again".

- **One way for every change of sight in the web (Task 42).** `useSightChange` serves the
  switches, the kind, roles, sorters, links, department members and invitations. The
  switches and the kind preview first (the admin also sees who sees less); member changes
  write at once and preview only when the server answers 409 `confirmation_required`, so
  nothing asks where nobody gains. The preview and the write send the same fields (the
  token binds them); in the preset dialog an unticked value is sent with its current value,
  because a value left out takes the preset's. A 409 `preview_outdated` makes the preview
  again and shows the server's sentence.
- **Leaving a department asks nothing (Task 43).** Its post falls to whoever sorts already
  (P6), so the web removes a department member without a preview.
- **The hand-over sentence sits on the letter's addressee picker (Task 44).** The web has no
  confirm step (that is the app's), so "Na opslaan kun je deze brief niet meer zien. Hij
  gaat naar Jan." (or "Na toewijzen ziet HR ...") is asked before an addressee change on the
  letter or in the Inbox that takes the letter out of your sight. It is the web's own
  estimate from the switches, your person, your departments and the sorters; it does not
  know the scanner or shares, so it can warn where you keep the letter. The server's
  `can_read` decides: false returns to the Inbox with "Je kunt deze brief niet meer openen."
  The Inbox chips (Voor mij, your departments, Zonder naam) show only while not everyone
  sees all post.
- **Words (Tasks 45-47).** The role `viewer` is "Alleen lezen" everywhere (R29); "Zakelijk"
  is "Organisatie" on every screen. PB's "Voor iedereen zichtbaar maken" is "Niet meer
  privé": in own post a letter that is no longer private is not seen by everyone. The
  notice codes of this part are shown with the server's own sentence (no text in the web).
- **Privé settings live on Instellingen (Task 46).** "Zorg-post is privé" for admins and
  emergency access (a switch for the server admin, a sentence for others) in the section
  "Privé", linked from "Wie ziet wat".
- **Installation (Task 47).** Setup asks no departments: they are made on Afdelingen
  afterwards. The typed client still sends `extra_labels: []` (the field is required in the
  generated types; empty means none). "Zo is Brievie nu ingesteld" lists the next steps;
  "Back-up instellen" is a server command (`./brievie backup --init`), not a link.
  **Merge point M5.**

### Security review of PR #40 (2026-11-21)

- **Making a letter private keeps only the shares sent (point 1).** `setDocumentVisibility`
  with `restricted` on a letter that is not private now sets its shares to exactly those
  sent, besides the scanner and the caller (who stay readers, as the dialog says); an
  earlier share not sent again ends with a `share_removed` line. The dialog starts from
  the current shares and names the scanner and the members of the letter's departments.
  Cost: an older client that makes a shared letter private with an empty list ends those
  shares, which is what it asked for.
- **Lock order of the invitation writers (point 2):** memberships, then the invitation,
  then the person (accepting: the invitation, the account, the person). The confirmation
  check of a person invitation reads the person without a lock; `_issue` locks it.
- **A department is never invited (point 3).** `invitable_person` and `_link_person` take
  `kind` person only (404 `person_not_found`); the dialog leaves departments out. Accepting
  such an invitation would have failed with a server error (a department has no account),
  not linked the department as the review assumed.
- **A change of sight refreshes the workspace's cache (point 4).** `useSightChange` and the
  Afdelingen dialogs invalidate everything under `["workspaces", id]`. Wie ziet wat already
  did through the workspaces list key, a prefix of every workspace query.
- **Texts (point 5).** A department's label is offered to its members and the admins; whoever
  sees a letter with it sees the label. Admins who do not read all post still get unnamed
  post while nobody sorts it, and other post through emergency access.

## 2026-11-21: Mensen (one list of people, each with an account state)

Spec `docs/superpowers/specs/2026-11-21-mensen-en-accounts-design.md`, plan
`docs/superpowers/plans/2026-11-21-host-mensen-en-accounts.md`.

### The owner's answers to "Besluiten voor Stijn"

- **B1: an inactive account is a person without a login** (the advised option, spec M1). No
  `User` and no `Membership` exist before activation, so nobody's sight of any letter
  changes. In the interface the user sees no difference: everyone is under Mensen with a
  status.
- **B2: "Beheerd door" is built now**, as the last part (slice C, plan Tasks 11–15).
- **B3: the AI may propose an unknown name as a new person now.** Only as a proposal (a
  `DocumentSuggestion` of its own kind), never created automatically, never repeated once
  dismissed, behind the same consent and BSN rules as every other AI output (see "Mensen,
  the AI proposes a new person" below).
- **B4: ordinary members see name, state (active or not) and departments**; address, last
  sign-in and invitations only admins (spec M5).
- **B5: every non-archived person gets a scan subfolder**, inactive ones too. This belongs
  to the intake plan (`docs/intake-and-2fa-design`); that branch is not touched here, and
  whoever builds it applies the ruling.
- Also decided by the owner: "Mensen" is its own item in the main menu, replacing Leden and
  Personen; on the row of anyone who never signed in "Uitnodigen"; for a pending invitation
  "Opnieuw versturen" and "Intrekken". A navigation redesign (`docs/navigation-design`)
  moves menu items later, so "Mensen" sits where Leden and Personen were.

### Slice A: the server (plan Tasks 1–5)

- **Rulings M1–M5, M7 of the spec hold.** The account slot is the Person row (M1);
  departments stay `kind = department` and are never in `listPeople` (M2); activation goes
  only through `createInvitation` → `acceptInvitation` (M3, a test lists every writer of
  `Person.user`); `Person.former_user` and `deactivated_at` are display only, read by no
  visibility, lock or permission code (M4, a test reads `visibility_sql` for them); account
  facts are for admins (M5); nothing automatic makes a person (M7).
- **New audit code `person_created`** (target person, no values), written by `createPerson`
  for a person and a department alike.
- **Switched off is a mark, not a state of sight.** Removing a member or leaving sets
  `deactivated_at` and `former_user` in the same statement that unlinks the person;
  accepting an invitation for the person (and the old `linkPersonToMember`) clears both. A
  member who unlinks themselves leaves a person "niet actief", not switched off. — Why:
  only a removal ends an account. — Cost if wrong: a self-unlinked person shows "Nooit
  ingelogd" instead of the former account's sign-in.
- **M8, every member keeps exactly one person, is maintained.** An unlink by
  `linkPersonToMember` gives the former member a fresh person at once, after the change of
  sight is settled (`sight_change` has already diffed and told): a fresh person is on no
  letter, so it gains nobody anything, and inside the block it would have counted as a gain
  and asked a confirmation for a self-unlink. — Cost if wrong: none for sight; the member
  has a second name ("Anne (2)") until an admin renames or archives one.
- **Relinking takes the member's unused own person away.** With M8 every member has their
  own person, so a link of a member to another person would always answer 409
  `member_already_linked` (a self-unlink could never be undone). Now the member's own
  person makes way when it looks exactly as Brievie made it (the member's name, or
  "name (2)", at most that name as variant) and nothing uses it (no letter, also in the
  trash, no proposal, no rule, no open invitation): it is deleted inside the change of
  sight (`person_deleted` in the log). Any other person stays and the link is refused as
  before. — Why: undoing an unlink must work; a person somebody named by hand is never
  deleted behind the admin's back. — Cost if wrong: an unused auto-made person is gone; it
  held nothing.
- **The post of a person made or deleted by a change counts for nobody** (`visibility_rules
  .diff`). A person that exists in only one of the two snapshots of a change of sight is on
  no letter (a person on a letter is never deleted, a new one is on none yet), so the
  fresh person of an unlink and the deleted one of a relink are no gain or loss: no
  confirmation, no notice, nothing in the preview. A person in both snapshots counts as
  before, also one without letters (its future post is a kind of post). — Cost if wrong:
  none for letters; only the wording of a change.
- **Archiving a person withdraws its open invitations** (`invitation_revoked`, reason
  `person_archived`). Lock order of `updatePerson` when it archives: the person's open
  invitations first, then the person (memberships, invitations, person: as renewing and
  accepting take them). — Cost if wrong: none; a deadlock would be the alternative.
- **An invitation without a person never reuses a switched-off person.** A former member
  invited without a person gets a fresh person, as before: linking their old one would give
  them its post (private letters included) without the confirmed preview of an invitation
  with that person. "Opnieuw uitnodigen" on Mensen always sends the person.
- **`listPeople`** (`GET /workspaces/{id}/people`, web session, every member) and
  **`getPersonHasPrivatePost`** (`GET /workspaces/{id}/persons/{person_id}/private-post`, web
  session, admins, a boolean only). The list never carries a private-post field (PR #39
  findings 4 and 5). For somebody who is no admin `state` is `active` or `inactive` and the
  filter accepts only those two (422 otherwise); role and "Verdeelt post" are left empty for
  them too (B4 names only name, state and departments).
- **Last sign-in** is `User.last_login` (set by `start_session` through Django's signal);
  **last app use** the newest `last_seen_at` of an unrevoked device. A switched-off person
  shows the former account's; both are the account's, the same in every workspace.
- **Measured, not assumed:** `listPeople` runs a constant number of queries whatever the
  number of people (test with 8 more people and invitations).

### Slice B: the web (plan Tasks 6–10)

- **Tasks 6, 7 and 8 are one commit.** The row actions and the person's page share
  `components/person-actions.tsx`; built apart the steps would not have type-checked.
- **One query, filtered in the browser.** Mensen asks `listPeople` once (no `state`) and
  filters on status and name locally, so the filter is instant and the counts agree; the
  server's `state` filter stays for other clients. — Cost if wrong: none below the 500
  persons a workspace may have.
- **"Verdeelt post" stays a switch on the row** for admins (as on Leden), and is on the
  person's page too; both go through the preview (`useSightChange`).
- **Invitations without a person stay in their own panel** ("Open uitnodigingen") under
  the list; an invitation with a person shows on that person's row.
- **"Uitschakelen" asks `getPersonHasPrivatePost` when its dialog opens**, never for the
  list (PR #39 findings 4 and 5). The invite dialog for a person asks it too, to say the
  address is required before the server answers `email_required`; that sentence is shown at
  the address field.
- **Linking a person to a member is not offered on Mensen** (M3: an account comes only by
  invitation); `linkPersonToMember` stays for old clients.
- **Departments while departments are off.** They are not people (M2), so Mensen never
  lists them; the old Personen page showed them as names while departments were off.
  Switching departments on shows them on Afdelingen again. — Cost if wrong: an admin who
  wants to rename such a name switches departments on for a moment.
- **"Nieuwe persoon" is a button beside the picker, not an option in its list.** The
  picker is a select without free text; the button opens a small dialog with a name field
  that offers a person who already has the name or writes it so first ("Bedoel je ...?
  (ook: ...)"). Names compare as the server's `normalise` (`web/src/names.ts`).
- **Words** in `docs/GLOSSARY.md`: Mensen/People and the account states; "persoon" stays
  "person". `docs/SPEC.md` names Mensen where Leden stood.

### Mensen, the AI proposes a new person (Besluit B3, plan Tasks B3a and B3b)

- **Its own table, `documents.NewPersonSuggestion`.** CLAUDE.md's "A label or addressee
  proposal is a `DocumentSuggestion`" stays true: this proposes to *make* a person, not to
  put an existing one on a letter. In `DocumentSuggestion` it would have needed a third
  action with neither label nor person, which `SuggestionOut` (read by the iPhone app),
  the autopilot, the review and `target_id_of` cannot read; in its own table none of them
  can ever apply or show it (M7 by construction). Same shape: one row per name per
  letter, `dismissed` is the letter's memory of "no", nothing automatic repeats it.
- **What the AI's name must be.** In the letter itself (the name, not only its quote),
  no BSN (raw or masked), 2–100 characters, at most three per letter, confidence capped at
  0.8 like every pick. Known is any person or department of the workspace, archived ones
  included (a name taken there would be refused on accept), not only the 50 the AI sees.
- **An open new-person proposal stops the autopilot's confirm**, like an open duplicate
  pair: the AI itself says the letter is for somebody nobody knows. — Cost if wrong: such
  a letter waits for a person instead of being confirmed.
- **Accepting is a human's act by the normal paths.** `create_person` (its rules, the BSN
  refusal, `person_created` with the member as actor) and `organise.add_addressee` (origin
  suggestion) in one transaction, after the letter is locked for organising
  (`require_editable`). A person who has the name by now is taken instead of a second one.
  Members only (403 for read-only), device tokens as for the other proposals.
- **Consent and privacy as for every AI output.** The name comes only from a run under the
  recorded consent (`provider_for`); the text sent is BSN-masked; the stored name and quote
  are masked again; the row is readable only with its letter (child policy).

### Mensen, slice C: "Beheerd door" (plan Tasks 11–15)

- **A manager reads the post of a person without an active account as their own**
  (`Person.managed_by`, only kind person, only while `user_id` is null, only a member; a
  check constraint and `save()`). `brievie_my_post_ids` gains those persons and
  `brievie_covered_post_ids` counts them as read through, so the sorters stop getting that
  post. A private letter on the person gets a reader row with reason `managed`.
- **Migrations replay their own text.** `workspaces/0007` now reads the helpers frozen as
  they were (`visibility_functions_sql_0007`); `0009` replaces the two helpers in place
  (`CREATE OR REPLACE`: the policies call them) and its reverse restores the 0007 text, never
  a drop. Without a manager no letter changes viewers (migration test, all four switch
  combinations, both kinds of workspace).
- **The snapshot is the same rule as the SQL.** `MemberFacts.person_ids` holds the managed
  persons (`managed_ids` only for the wording "beheert de post van"), so previews, tokens,
  notices, `expected_sight` and "Wie kan deze brief zien?" agree with the helpers.
- **Setting it is a widening with a confirmation** (`setPersonManager`, member_change
  `manage`); never the admin themself while private post is on the person
  (`cannot_grant_self`); not a department, not a person with an account. Lock order:
  memberships, then the person.
- **M6: what ends it.** Accepting an invitation for the person (an adult with an account
  decides who reads their post) — the manager is told by `notify_join`, their export goes,
  `person_manager_cleared` is logged; the old link endpoint likewise; the manager leaving
  or being removed (P7, the post goes back to the sorters, logged per person). Switching
  it off ends what ran under it: the former manager's assignments there and their own
  export.
- **Audit codes** `person_manager_set` and `person_manager_cleared` (value `member`: the
  manager's name; a member is a person, so a name is allowed).
- **The web:** "Beheerd door" on the page of a person without an active account (admins),
  with the preview on a gain; the "Uitschakelen" dialog of a person with private post
  offers "Laat de post beheren door" and sets it, with its own preview, right after.
- **Measured:** the perf world manages 2 % of its persons (one of fifty, by a member in a
  department); `visibility-perf` stays within the M0 budget with no threshold raised (the
  numbers are in the run's summary of the PR's last commit).

### Security review of PR #43 (2026-11-21)

- **Point 1 (high), fixed: one way in per person.** A new invitation for a person revokes
  the earlier open ones (reason `replaced`); accepting revokes every other open invitation
  for the person, whatever its address (`superseded`, skip-locked as for the address);
  switching off (`member_removed`) and unlinking (`person_unlinked`) revoke every open
  invitation naming the person. Accepting refuses (the one answer of a dead link) an
  invitation without an address once private post is on the person: the rule of making one
  holds at accepting too. Lock order stays memberships, invitations, person (unlink locks
  the invitations before the person). Mensen shows an open invitation on any row ("Open
  uitnodiging", Intrekken), also an active person's. — Ruling: replace, not refuse, a
  second invitation: the admin's newest intent wins and "Opnieuw uitnodigen" keeps
  working; the older link is logged as revoked.
- **Point 2 (medium), fixed: no activity from elsewhere.** Sign-ins and devices are per
  account, not per workspace, so the list shows them only for an account whose only
  workspace this is; for any other `activity_hidden` is true and the times are null ("Niet
  te zien"). A switched-off person shows the address and times frozen at switch-off
  (`former_email`, `former_last_sign_in_at`, `former_last_app_use_at`); the former account
  is never read live. — Cost: an admin no longer sees when a member of two workspaces was
  last active; showing that "it is not shown" tells them the account is elsewhere too,
  which listMembers' `can_manage_account` already implied.
- **Point 3, fixed:** the switch-off warning says what stays true: the person no longer
  reads them, shares still do, an admin can open them with emergency access when it is on.
- **Point 4 (decided): managing private post needs its own yes.** With private post on the
  person, `setPersonManager` answers 409 `private_post_acknowledgement_required` until
  `private_post_acknowledged` is sent; the web asks "Privébrieven laten lezen?" naming the
  manager, apart from the preview. Not refused: after a switch-off it is the one way (with
  re-inviting) for anybody to read those letters, and every step is logged and told. Two
  admins naming each other stays possible, each act audited and notified (S 4.7 rules out
  only naming oneself). — Cost if wrong: an admin who agrees twice can read a former
  colleague's private post through a colleague; the audit log shows both acts.
- **Point 5, fixed generally:** every change of sight now removes the own export of
  everybody who loses sight (`sight_change`), not only in the writers that did it by hand.
- **Point 6 (decided): narrowed.** `getPersonHasPrivatePost` answers only for a person with
  an active account (409 `person_has_no_account` otherwise): the switch-off dialog needs it
  before the act; inviting relies on `email_required` and managing on its own refusal. Not
  removed: a warning after the switch-off would come too late. It tells an admin no more
  than `email_required` does for one invitation.
- **Point 7, fixed, not as proposed:** a `FOR UPDATE` on a person breaks the rule "documents
  and persons are locked without their key" (`test_privacy_locks`: a running upload must
  not wait on a person lock). Instead the deletion of the unused own person runs in a
  savepoint and looks again after the DELETE, which waits for a transaction that put the
  person on a letter meanwhile: a link or proposal found then undoes the deletion with a
  clean 409 `member_already_linked`. No test: it needs two transactions racing.
- **Re-review, point 7 again:** a proposal naming the person is deleted with it
  (`DocumentSuggestion.person` cascades), so looking after the DELETE could miss it. The
  per-model counts of `person.delete()` decide now: anything deleted besides the person
  (or a `ProtectedError`) undoes the deletion with 409 `member_already_linked`.
- **Re-review: deleting a person stops its open invitations** (reason `person_deleted`,
  locked after the rules and before the person): with the person gone an old link would
  have worked as a plain invitation with its role.

## 2026-11-21: Navigation, Mijn post, Ongelezen and Blijft liggen

Design `superpowers/specs/2026-11-21-navigatie-en-persoonlijke-inbox-design.md`, plan
`superpowers/plans/2026-11-21-host-navigatie-en-persoonlijke-inbox.md` (server and web;
the iPhone part is built in `Brievie_ios`). No new dependency.

**The owner's decisions (B1-B7, the design's recommendations).** B1: the menu item is
"Mijn post" (EN "My post") and it is the start page. B2: Mijn post holds only post on the
member's own name; a filter "Ook mijn afdeling" (home: "Ook mijn groep") adds their
departments (`include_departments`). B3: "Blijft liggen" for organisations only, 2 days
in the Inbox and 5 days not opened (calendar days, Europe/Amsterdam), adjustable by an
admin (1-30 and 1-60 days), seen by sorters and admins. B4: a letter is read when its
member opens it (web letter page, app reader) or scanned it, not by checking it in the
Inbox. B5 is the app's. B6: AI, Apparaten and "Wie kan mijn post zien?" move under
Instellingen; their old addresses keep working. B7: a notice about a workspace shows
only in that workspace.

**Rulings of the design (N1-N10)** stand as written there: explicit read call (never a
`GET`); `Membership.unread_from` as the start (the migration's moment for existing
members, the moment of joining for new ones); the marks are their own table, never
history or audit; Inbox rows carry no unread mark; a switch lands on the other
workspace's Mijn post; the switcher shows no counts of other workspaces; only the
assignee or an admin hands on a taken task; lingering counts only letters the viewer
sees; the app opens on Mijn post; AI, devices and "Wie kan mijn post zien?" move into
Instellingen with their routes kept.

**Rulings made while building.**

- **Read marks (`DocumentReadMark`).** Forced RLS, the letter's three policies (a mark of
  a letter the member no longer sees is invisible to them too) and a restrictive own-row
  policy `read_mark_own` (`user_id` = the actor, or the system) for every command, with
  `WITH CHECK`: a member can neither read, write, move nor delete anybody else's mark.
  The back-up check refuses a restore without that policy. Written only by
  `apps.documents.reading`; `forget_member` removes a leaving member's marks; the purge
  takes them with the letter. No mark in history, audit, the member's export or a log.
- **Marking read is no letter write.** It needs no role above viewer and no
  `require_editable`: a viewer and an admin reading through emergency access mark their
  own state. An emergency-only opening never counts as an addressee's.
- **Mijn post** is the member's persons as "Mijn taken" sees them: their own person and
  the persons without an account they manage ("Beheerd door"); departments only with
  `include_departments`. A member without a person gets an empty list and
  `has_person: false` on `getMenuCounts`.
- **"Opened by an addressee" (`Document.addressee_opened_at`)** is set once, as the
  system, at the first mark of a member whose post the letter is; it is recomputed only
  when the letter's addressee list really changes (same addressees again keep it), from
  the marks of the members it is now addressed to. Existing confirmed letters with
  addressees count as opened from their last change (backfill), so day one shows no
  flood. No nightly repair: its one writer path is the addressee sync. Cost if wrong: a
  letter whose addressees were changed outside `addressee_scope` keeps its old state
  until its addressees change again.
- **"Nog niet geopend" counts from the confirmation** (`confirmed_at`; a done letter
  without one from its arrival). A letter lingers from the day it is that many calendar
  days old (`age_days >= days`). Admins always see the signal in an organisation with
  it on; flagged sorters too; viewers never, also when flagged.
- **Assignment.** `assignment.allowed` is the one rule; the admin role is read under the
  caller's own membership lock (`locks.lock_own_role`, lock order: own membership, then
  the task), so a demoted admin is refused. `can_take` only on a free task (an admin
  hands a colleague's task to themselves with "Geef aan…"); a task on a letter the caller
  holds emergency access to offers nothing (read-only).
- **Notices per workspace.** `notify` refuses a workspace code without its workspace
  and an account code with one, so a new caller cannot forget it; old notices stay
  account-wide.
- **Database defaults** for the new columns of `workspaces_workspace` and
  `workspaces_membership`, as `summary_language`: a raw insert (a seed, the measurement)
  keeps working; the models keep Python defaults (no `RETURNING`).
- **Measured at 100,000 letters (plan Task 10, `visibility-perf` of 21-11-2026).** The world
  gained about 166,000 read marks, `unread_from` 90 days back, 3 % of the confirmed
  letters with addressees not opened, and "Blijft liggen" on. Medians (ms) per list, the
  slowest of the four actors, threshold 250; every list PASS, and every result the same
  without the member filter:

  | list | E | own+D | own |
  |---|---:|---:|---:|
  | `menu_counts` | 166 | 167 | 172 |
  | `list_my_post` | 47 | 48 | 50 |
  | `list_my_post_unread` | 21 | 27 | 27 |
  | `list_all_unread` | 45 | 41 | 37 |
  | `lingering_letters` | 61 | 161 | 157 |

  `menu_counts` is the sum of its parts (two Inbox counts, the unread count of Mijn post,
  the task aggregate, three lingering counts); no fallback was needed.
- **The web (plan Tasks 12-19).** The workspace route keys its pages by the workspace id
  (a switch mounts them afresh) and the workspace list has its own query key
  (`workspace-list`), so refreshing it refetches nothing of any workspace; the two places
  that leaned on the old prefix refresh their own workspace. `/` is no page: it opens Mijn
  post of the workspace used last in this browser (`localStorage`, a convenience; while
  still a member), else the first, else `/werkruimtes` (the old overview, which never
  bounces, also with one workspace). The switcher is a plain block with one workspace and
  a React Aria menu with several; the brand link opens this workspace's Mijn post; the tab
  title names the workspace when there are several. The menu draws its numbers from one
  `getMenuCounts` per page (refetched on focus and every minute; under the documents key,
  so every change of a letter or task refreshes it). Instellingen is for everyone and
  holds Jouw account, Apparaten, Wie kan mijn post zien? and AI (the AI page was a menu
  item for every member before, so it stays reachable for them); an admin also gets the
  workspace's settings, "Blijft liggen" (an organisation only) and the log. Outside a
  workspace the menu shows Werkruimtes and Apparaten. The letter page marks the letter
  read once per opening after it rendered it (a ref per letter id; never a list, a
  prefetch or a refetch). A notice with a `workspace_id` shows only in that workspace and
  on `/werkruimtes`.
- **"My post" in English (B1).** The owner named the item "Mijn post" / "My post"; the
  glossary's rule "post is mail in English" keeps its other uses ("All mail") and gets this
  name as the exception (it pairs with "My tasks", and "Who can see my post?" already
  said "post"). The one catalogue entry "Mijn post" (also the heading of the own export on
  Mensen) now reads "My post".

### Security review of PR #44 (2026-11-21)

Every point was checked against the code before fixing; all four held.

- **Point 1 (medium), fixed: only an opening counts.** A scan wrote a read mark, and the
  recompute after an addressee change took the earliest mark of any addressee's member,
  so a mail-room member in the addressed department made scanned letters "opened". A
  mark now has `opened_at`, set only by `markDocumentRead` of the member themselves on a
  confirmed letter, not through emergency access only; the recompute takes the earliest
  `opened_at`. A scan, "Alles gelezen", an opening during review or through emergency
  access is a read mark without an opening. Marks from before (none outside this branch)
  are not openings.
- **Point 2 (medium), fixed: day-granular.** A letter left "Nog niet geopend" (and the
  menu's count) the moment its addressee opened it; with the menu polling every minute a
  sorter learned the minute. A letter opened today now stays in the list until the day
  ends (Europe/Amsterdam); a second partial index serves "opened today". PRIVACY (in
  English and Dutch) and the hint in Instellingen say exactly what is told: that no
  addressee opened it before today, so at most the day, never the hour, never which of
  several. Cost: a sorter may chase a letter that was opened this morning.
- **Point 3 (low), fixed.** Only an opening of a confirmed letter counts; confirming (a
  person's or the autopilot's) recomputes, so an opening during review does not count and
  one of an earlier confirmation still does.
- **Point 4 (low, from before this branch), fixed.** `listMyNotices` answers a notice
  about a workspace only while the user is still a member there.
- **Checked, unchanged:** Instellingen is open to every role in the web, but every write
  and admin read behind it (`updateWorkspaceSettings`, `updateVisibility`,
  `updateAiSettings`, `setEmergencyAccess`, `listWorkspaceAuditEvents`) still requires a
  web session and an admin (emergency access: a server admin) on the server.

## 2026-11-24: Letter status (Nieuw, Openstaand, Wacht op reactie, Afgehandeld, Te laat)

Spec `docs/superpowers/specs/2026-11-21-briefstatus-design.md`, plan
`docs/superpowers/plans/2026-11-21-host-briefstatus.md`.

Rulings of the spec (LS1 to LS8), kept as written:

- **LS1.** A letter's status is never stored. Three facts about its tasks that do not
  change with the date (`task_open_count`, `task_wait_until`, `task_overdue_from`) are
  cached on `Document`, written only by `apps.tasks.letter_sync.sync` in the transaction
  of every task change under the letter's row lock, and repaired nightly by
  `verify_visibility_job`. Status and marker are computed at read time from them and today
  (Europe/Amsterdam). Lock order: the letter first (`FOR NO KEY UPDATE`), then the task.
- **LS2.** If `handled` in the counts misses 250 ms it is dropped from the count only.
- **LS3.** "Te laat" is a marker; a waiting task is not late while it waits.
- **LS4.** Whoever may edit the letter (`require_editable`; emergency access is read-only)
  may set "wacht op reactie".
- **LS5.** Waiting tasks sit in a collapsed group in "Mijn taken", not hidden.
- **LS6.** "Brief afhandelen" sends the task ids and a payment confirmation; the server
  refuses a mismatch (409 `tasks_changed`, `payment_not_confirmed`).
- **LS7.** No job and no history line when a waiting date arrives.
- **LS8.** `letter_handled` / `letter_reopened` only for a change into or out of Afgehandeld.

Owner rulings (Stijn, 2026-11-24) on the three open questions:

- **B1.** A checked letter without tasks is Afgehandeld at once.
- **B2.** "Wacht op reactie" may run past the task's deadline; "uitgesteld" may not (422
  `snooze_after_deadline`).
- **B3.** No notice inside Brievie when waiting ends: the task returns in "Mijn taken" with
  "Wachten voorbij sinds ...".

Naming: the status "Nieuw" (the letter is not checked yet) is a different concept from the
per-person "ongelezen" of "Mijn post"; the API says `letter_status=new` and `unread`.

Applied lessons of the security reviews of PR #38 to #44: no permission parameter with a
privileged default (`sync` writes as the system only after its caller was authorised, and
takes no flag that widens anything); every admin check is re-read under the lock; every
task write goes through `require_editable`; nothing automatic widens readers (a status is a
fact about the letter's tasks, shown only to who reads the letter); a notice or error never
names a letter or person to someone who may not know it; status and counts start at
`visible_documents`.

### Security review of PR #50 (2026-11-24)

All five points were checked against the code first; all five held.

- **Point 1 (medium), fixed: a snooze of someone else blocked deleting its task.**
  `TaskSnooze.task` cascaded in Django only, as the caller; the own-rows policy let the
  caller delete just their own rows, so a colleague's (a viewer's, or a member who had left)
  kept pointing at the deleted task and the commit failed (500 on "re-check"). Now the
  foreign key is `ON DELETE CASCADE` in the database too (tasks/0007; the database's own
  cascade is not bound by row-level security), so no path can forget it; application code
  deletes tasks through `tasks.services.delete_tasks` (snoozes first, as the system, which
  `reopen_document` uses), and `forget_member` removes the leaver's snoozes.
- **Point 2 (medium), fixed: a letter with an open task could stay "Afgehandeld" after a
  merge.** `letter_sync.sync` read the old facts from the instance it was given; the completion
  of a twin had synced another instance of the same letter. It now reads the stored facts from
  the database under the caller's lock, and brings the instance in line either way. A merge
  that completes a twin and then moves an open task writes `letter_handled` once and then
  `letter_reopened`.
- **Point 3 (low), fixed: a snooze took row locks.** It reads the task as the member without
  locks (still refused under emergency access, still 404 for a hidden task).
- **Point 4 (low), fixed: code and text disagreed.** `countLetterStatuses` for an archived
  person (as for an unknown one) now answers zeros, as the API text and the spec say.
- **Point 5 (low), fixed: a payment tick outlived the task list.** In "Brief afhandelen" the
  tick resets whenever the set of open tasks changes, so a payment that appeared meanwhile
  is never confirmed unseen.
## 2026-11-23: Installing with only a compose file

Design: `docs/superpowers/specs/2026-11-23-installatie-met-compose-design.md`, plan
`docs/superpowers/plans/2026-11-23-host-installatie-met-compose.md`. The owner follows every
recommendation D1 to D7 of the spec.

- **D1: an own proxy image, `brievie-proxy`.** Caddy with `deploy/Caddyfile` and
  `caddy-publish-root.sh` baked in (`deploy/Dockerfile.proxy`), built, scanned and attested
  like the backend image. Rejected: inline `configs: content:`, which needs Compose 2.23.1 or
  newer, and what a Synology or Unraid ships is unknown. The base is `caddy:2.11.9` pinned by
  digest (multi-architecture). Its binary carries `golang.org/x/net` 0.60.0
  (CVE-2026-78661, fixed in 0.62.0, not yet in a Caddy release; the proxy never parses
  HTML): accepted in `.trivyignore.yaml` until 2027-01-31, like restic's findings. No new
  Python or npm dependency.
- **D2: nightly back-up, a status panel and "Nu back-uppen" in this round.** A periodic job on
  the `backup` queue (02:30, `BRIEVIE_BACKUP_HOUR`; only with a destination; at most one in
  20 hours, a back-up by hand counts) and `getBackupStatus` / `createBackupRun` for server
  admins. The panel shows no live "reachable" or marker state: the api container mounts no
  destination (only the keeper does), so it shows the last runs (late after 36 hours).
  `BRIEVIE_BACKUP_AUTO_INIT` prepares an empty folder once, never with the same-disk override.
- **D3: the recovery sheet through the web.** `createRecoverySheet`: POST only, session only,
  server admin, `reauthenticate` within 15 minutes (403 `reauthentication_required`, as
  `createPairingCode`; the plan's 401 name was not used), `Cache-Control: no-store`, audited as
  `recovery_sheet_viewed`, no value in a log. Only on a compose install (409 otherwise): the
  api of a wrapper install has no back-up password or destination, so its sheet would be
  incomplete. The api volume therefore also holds `backup_password` (derivable from the master
  key unless the owner chose another).
- **D4: four volumes for the secrets.** `secrets` (the vault, only `init-secrets`, `init`, `admin`)
  and `secrets-postgres`, `secrets-api`, `secrets-keeper`, each with only what that service
  needs: the keeper holds no master key, the api no superuser or owner password. One shared
  volume would be weaker than the wrapper. Every secret `X` also reads `X_FILE` (the variable
  wins, so wrapper installs do not change); files are 0400 and refused when a link, over 4 KiB or
  (with `BRIEVIE_STRICT_SECRET_FILES`) open to others. `init-secrets` runs as
  `python -m apps.installer.init_secrets` (not `manage.py`: settings need a secret key and a
  database URL, and that container has no network and no secret), refuses to make a master key
  when data exists and the vault is empty, and imports only from a file.
- **D5: the database is read-only for everyone but `init` during an update.**
  `ALTER DATABASE ... SET default_transaction_read_only = on` plus ending the sessions of the
  app role; `init`'s own connections set it off (`BRIEVIE_INIT_WRITABLE`). A failure before
  any migration lifts it; after one it stays and the way back is printed; a second start resumes
  only when the back-up of the first exists. **Measured in CI (job `compose-update`), against the
  design's assumption:** when `init` refuses, Compose has already removed the old api, worker,
  keeper and caddy containers (they are "Created", waiting for `init`), so a refusal does not
  leave the old version running; it leaves the data and the database untouched and the service
  down until the old number is put back (then it returns, with the same pages and authority).
  The freeze therefore matters for any other session (a console, a script, a container Compose
  left running); the job proves that another session's write fails after a failed migration.
- **D6: other platforms are labelled "Niet getest".** Synology Container Manager, Unraid,
  Portainer, Dockge, Podman (not supported), Docker Desktop on Windows and a Raspberry Pi are
  not tried. One of us tries each step on real hardware before a label changes.
- **D7: this lands before "van buiten bereikbaar".** `compose-parity` (the wrapper's file and the
  compose file have the same services, environment keys, ports, `depends_on` and Caddy
  environment) makes whoever lands second add the tunnel profile to both.
- **`BRIEVIE_COMPOSE_REVISION`** lives in the compose file and as `gate.COMPOSE_REVISION` in the
  image, not in `deploy/release.json` (installed updaters refuse unknown keys there). The
  Dockerfile's `ENV` is kept equal by a test but the container environment overrides it, so the
  code constant is the truth. The compose file's default version must equal `pyproject.toml`
  (`release-check.py`); until the first release that carries it, the file points at images
  that do not exist yet.
- **Oldest Compose: 2.20.2**, installed in CI by checksum (`compose-oldest`). It proves an old
  Compose, not a Synology.
- **Wrapper and compose file side by side**, same project name and volumes, never started
  together; moving over is `init_secrets --import` of `deploy/.env` plus `BRIEVIE_ADOPT_VERSION`
  (job `adopt`). Phase 2, not built: the wrapper using the compose file.
- **`restore_install`** (not in the plan, which only named `admin restore`) is the compose
  restore: it refuses while any service holds a database session, needs `--replace` over data,
  and makes no safety back-up of what it replaces. A new machine puts the sheet's master key
  in the vault first.
- **Tests without PyYAML** (no new dependency): text rules for the file; `drift()` is unit-tested
  with fixtures and run on `docker compose config` output only in CI. The plan's "land each job
  with a deliberately broken fixture" is replaced by `compose-secrets-check.sh selftest`, which
  plants a secret and requires the detector to find it.


### Security review of PR #45 (2026-11-24)

An independent review of the compose-only install. Every point was checked against the code
first; all nine held.

- **Point 1 (high), fixed: the web recovery sheet on a `./brievie` install.** The image set
  `BRIEVIE_COMPOSE_REVISION`, from which `BRIEVIE_COMPOSE_INSTALL` was derived, so the 409
  `recovery_sheet_not_here` never fired in production and a wrapper install could fetch its master
  key through the web (the test set the setting by hand and hid it). Now the image sets no such
  variable (the gate knows its revision from `gate.COMPOSE_REVISION`; `release-check.py`
  compares the compose file with that constant), and only the standalone compose file sets
  `BRIEVIE_COMPOSE_INSTALL=true`, in its shared settings anchor. `tests/test_compose_flag.py` reads
  the Dockerfile, both compose files and the dev file and starts settings in a fresh process; the
  CI job `stack` (the wrapper) asks for the sheet through the web and requires 409, and
  `compose-stack` requires 200 with `no-store` and the grouped master key of the vault.
- **Point 2 (medium), fixed: the printed way back did not exist.** The sentence is built from
  `restore_install.restore_commands` (stop the four services, restore with
  `BRIEVIE_BACKUP_DIR=update-backup`, start); a test compares it with `docs/SELFHOST.md`.
- **Point 3 (medium), fixed: an interrupted back-up left the database frozen and the next start
  asked for a restore.** A `brievie.migrating` setting on the database is set only after the
  back-up and its check, right before the first migration. Frozen without it: nothing was
  migrated, the back-up is made again (and with the old number back, the freeze is simply lifted).
  Frozen with it: the update is finished only when the back-up exists. A back-up that raises
  anything thaws; a migration that raises something unknown stays read-only with the way back.
- **Point 4 (medium), fixed: `--import` with only the master key next to a database.** Refused
  (`import_incomplete`) before anything is written when `pgdata` holds a database and the
  superuser password is not given; documents alone need no password and stay allowed.
- **Point 5 (low), fixed: an unreadable data folder looked like "no data".** `os.walk` now raises
  (`data_unreadable`) and `init-secrets` makes no keys.
- **Point 6 (low), fixed:** the recovery sheet is limited to 6 an hour per admin; both new POSTs
  have a CSRF test; "Nu back-uppen" writes `backup_requested` to the server log.
- **Point 7 (low), fixed:** `init` judges the database (and the gate decides) before it creates a
  role or sets a password, and the space check only runs for an update; a refusal on a new server
  creates nothing, on an existing one touches no role.
- **Point 8 (low), fixed:** `init` gets its own volume `secrets-init` with every password and
  never the master key (no migration or back-up step decrypts a document), and drops all
  capabilities with `no-new-privileges`. Only `admin` still mounts the whole vault (a restore
  verifies pages with the master key).
- **Point 9 (low), fixed:** `BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY_FILE` and
  `BRIEVIE_BACKUP_REST_PASSWORD_FILE`, read from a folder set by `BRIEVIE_BACKUP_SECRETS_DIR`
  (mounted read-only into `init`, the keeper and `admin`); the plain variables still win.
- **Also: the emergency back-up is checked.** After a run reports success, restic's own check (a
  subset of the data read back) runs as a run of its own; a back-up that fails it stops the update
  before anything migrates. SELFHOST says in bold that a refused or failed update takes Brievie
  down until the old version number is set back (the data are intact).
- **Rejected:** none. One deviation: the CI assertion of point 1 on the wrapper stack asks the
  real endpoint (set the server up with the installation code, sign in, POST) rather than only
  reading a setting.
- **Re-review, fixed: a resume that fails at once.** Start 1 applies migrations and fails (frozen,
  `brievie.migrating`); start 2 resumed, applied nothing this time and was read as "nothing
  changed", which lifted the freeze and the mark, so start 3 made a new `pre-update-X` back-up of
  a half-migrated database that the way back (newest with that label) would then pick. A resume
  that fails now stays frozen with its mark and prints the way back; no start can make a second
  back-up while the mark stands. Where a failure left no mark (before any migration), a second
  back-up of the unchanged database is equal to the first, so nothing can shadow it.
  `record` failing after a successful migration no longer thaws: the next start resumes and
  records. The accidental first `up` before an import is handled in SELFHOST (start over).


## 2026-11-24: Van buiten bereikbaar (external access)

Design: `docs/superpowers/specs/2026-11-21-externe-toegang-design.md`, plan
`docs/superpowers/plans/2026-11-21-host-externe-toegang.md` (host tasks T1–T13; the iOS tasks
I1–I3 are a separate branch of `Brievie_ios`). The owner follows the spec's recommendations
B1–B4.

- **Compose decides, the settings page shows.** Exposure is configured in `deploy/.env` (or the
  variables of the compose-only file) and nowhere else. The web interface gets an admin-only page
  "Van buiten bereikbaar" (session only, server admins only) that reads the configuration and
  shows what works and what not; it has no switch and shows no token or secret, only that one is
  set. This replaces SPEC 11's "gebruiker plakt zijn tunnel-token" and SPEC 13's wizard step
  "toegang van buitenaf": the wizard links to the docs.
- **Four ways, derived, no mode variable:** home network (always), VPN (recommended; docs only for
  a VPN into the router, `BRIEVIE_VPN_HOSTNAME` for a VPN on the server), Cloudflare Tunnel
  (`BRIEVIE_TUNNEL_TOKEN` or `BRIEVIE_TUNNEL_TOKEN_FILE`), own reverse proxy
  (`BRIEVIE_TRUSTED_PROXIES`, in v1: B3). `BRIEVIE_PUBLIC_HOSTNAME` is the public name of either.
- **New image `cloudflare/cloudflared`** (2026.10.7, pinned by digest, multi-architecture), only
  under the compose profile `tunnel`, in both compose files. Why: the official, maintained
  connector of Cloudflare Tunnel; there is no alternative for it (Tailscale and WireGuard need no
  container in the stack). Read-only root, all capabilities dropped, `no-new-privileges`, its own
  nonroot user, no published port. The token reaches only this container: as `TUNNEL_TOKEN` from
  `BRIEVIE_TUNNEL_TOKEN`, or as `TUNNEL_TOKEN_FILE` (cloudflared 2025.4 or newer) from a host file
  named by `BRIEVIE_TUNNEL_TOKEN_FILE`, bind-mounted read-only (the advised form on the compose-only
  install: the value then shows in no `docker inspect` and no `compose config`). The api gets only
  `BRIEVIE_TUNNEL_TOKEN_SET` / `BRIEVIE_TUNNEL_TOKEN_FILE_SET` (two variables: compose cannot
  write an "or", and `truetrue` is no boolean).
- **Tunnel hop over plain HTTP** to an internal Caddy listener `http://caddy:8080`, never
  published (S 7.2). Caddy forces `X-Forwarded-Proto: https` and `Host` = the public name there
  (after a 308 to https for a request Cloudflare got over http).
- **Client address and route only from Caddy** (S 7.3): Caddy writes `X-Brievie-Route`,
  `X-Brievie-Client-IP` and `X-Brievie-Peer-IP` itself on every request to the api (`header_up`
  overwrites a client's value); Django reads them only with `BRIEVIE_BEHIND_CADDY` (compose sets
  it on the api) and never reads `CF-Connecting-IP`. Caddy reads that only on `:8080`; on `:443` it
  believes `X-Forwarded-For` only from `BRIEVIE_TRUSTED_PROXIES` (`trusted_proxies_strict`).
- **HSTS is Caddy's alone, per route:** `BRIEVIE_HSTS_SECONDS` (0) on the private-CA names, one
  year on the tunnel and from a trusted proxy.
- **`BRIEVIE_PUBLIC_WEB` is off by default** (B1): through the public address only the app works
  (device token and the unauthenticated pairing paths) until two-step sign-in exists. The 2FA work
  (branch `feat/two-factor`) reads `X-Brievie-Route` through `apps.access.route` and the setting
  `BRIEVIE_SECOND_FACTOR_AVAILABLE` (B2: a second step required on the public route).
- **Docs address** (B4): `https://brievie.com/docs/installeren#van-buiten`.
- **Privacy, said plainly:** with a tunnel Cloudflare can read everything that passes; a VPN is
  encrypted end to end. In `.env.example`, `docs/PRIVACY.md`, `docs/SELFHOST.md` and on the page.
- **Trivy on cloudflared:** the pinned 2026.10.7 (the newest release at least two weeks old on
  2026-11-24) carries CVE-2026-78661 (`golang.org/x/net/html`, unused by the connector) and
  CVE-2026-85091 (`zlib1g` of its Debian base, unused by the Go binary). Accepted in a list of
  its own, `.trivyignore.cloudflared.yaml`, used only by the cloudflared scan, until
  2026-12-15: then the job fails and the pin moves to a 2026.11.x release that is old enough.
- **Trivy on cloudflared, second finding (2026-11-25):** the scan of the unchanged 2026.10.7
  now also reports CVE-2026-124851 (HIGH, `libzstd1` 1.5.7+dfsg-1 of the Debian base; fixed in
  1.5.7+dfsg-1+deb13u1). It is the only cloudflared finding; the CVE ids named in the failed
  run's log (CVE-2026-63209 and others) belong to the restic list of `.trivyignore.yaml`, which
  the log prints. The pin does not move: 2026.11.0 (2026-11-12) is 13 days old, 2026.11.1 and
  2026.11.2 are younger, and the digest of 2026.10.7 is unchanged. Accepted for that package
  only (`pkg:deb/debian/libzstd1`), until 2026-12-15 like the others: cloudflared is a Go
  binary and does not use libzstd. Then the pin moves to the newest release that is old
  enough (2026.11.0 from 2026-11-26) and the entries it no longer needs are removed.

### Security review of PR #53 (2026-11-25)

An independent review of external access. Every point was checked against the code first;
all six held.

- **Point 1 (high), fixed: the route defaulted to private on :443.** Caddy now decides by
  name first and fails closed: a request whose Host is the public name is always public,
  whatever its source; so is one that carries `Cf-Ray` or `Cf-Connecting-Ip` (a tunnel
  pointed at `https://caddy:443`). Only the rest is private. The source address decides only
  whose client address is believed (`trusted_proxies`) and the HSTS of a proxied request.
  Ruling: the public name from an untrusted source is **served as public** (app only while
  `BRIEVIE_PUBLIC_WEB` is off) with the direct peer as client address, not refused: refusing
  would break the app at the moment a proxy's address changes, and app-only already closes the
  web sign-in. Its HSTS stays the home value (Caddy's own certificate answers there). Caddy
  names the exact way in `X-Brievie-Via`; the gate remembers, per kind, when it last saw the
  public name from an untrusted source (and that source when it is a local address, never an
  internet one) and Cloudflare on the https port (`apps.access.observed`, the database cache,
  seven days, at most one write per kind per process per ten minutes). The page shows both as
  problems and names the local address, so the admin finds the proxy's address at home
  without opening the web through the proxy. CI (`stack`, `compose-stack`) sends both cases
  and requires the page to show them.
- **Point 2 (medium), fixed: cloudflared shared a network with the api** (and in the wrapper's
  file with PostgreSQL). Both compose files now give cloudflared only a network `tunnel`,
  shared with Caddy alone; a tunnel ingress set to `http://api:8000` reaches nothing. The api's
  probe of `cloudflared:2000/ready` is gone with it: the page says whether a request came
  through the tunnel listener in the last seven days (`tunnel_not_seen`, a warning), and the
  api makes no outgoing call at all. Defence in depth, ruling: **the api believes
  `X-Brievie-*` only from Caddy's own address** (`apps.common.net.from_caddy`: the socket
  peer must be an address of `BRIEVIE_CADDY_HOST`, compose name `caddy`, resolved per process
  for 30 seconds); a request that reaches the api any other way gets the public route and its
  own socket peer as client address. Rejected: a shared header secret. It would need a new
  secret in both installs (`init-env.sh`, `init-secrets`, a vault file and volume for Caddy,
  the secrets checks), while the peer check needs nothing a user can get wrong; Docker does
  not let a container without capabilities send from another container's address. Cost if
  wrong: a container that can take Caddy's address could pose as Caddy (none of ours can).
  CI (`routes-check.sh isolation`) proves the tunnel network reaches `caddy:8080` and not
  `api:8000`, and that the worker, calling the api directly with forged headers, gets the
  closed route.
- **Point 3 (medium), fixed: two checks could never fire.** The page is opened at home, so
  `public_host_not_forwarded` and `trusted_proxy_without_forwarding` now also read what the
  gate saw on the public route (`host_not_forwarded`, `proxy_without_forwarding` in
  `apps.access.observed`), next to the admin's own request when it came that way. Config-time
  checks at start: `brievie.W005` (a public name without a tunnel or trusted proxy) and the same
  sentence from `./brievie start`; the proxy-address rules of point 4. SELFHOST says what the
  page can know and that its lines appear only after such a request came through.
- **Point 4 (low), fixed: `BRIEVIE_TRUSTED_PROXIES` was not validated.** `brievie.E003` refuses
  an entry that is no address or CIDR (also Caddy's `private_ranges`), `0.0.0.0/0` and `::/0`
  always, and a range wider than a /24 (IPv4) or /64 (IPv6) unless
  `BRIEVIE_TRUSTED_PROXIES_WIDE=true`. An error stops the api, and Caddy waits for a healthy
  api: closed, not open. `brievie.W006` warns about a single address that looks like Docker's
  gateway (`172.16.0.0/12`, ending in `.1`).
- **Point 5 (low), fixed: addresses passed through the party that ends TLS.** On the public
  route `getServerAddresses` and the three pairing operations answer 403 `pair_at_home`
  ("Koppel de app thuis of via VPN"), also with `BRIEVIE_PUBLIC_WEB=true`. Ruling: **the first
  pairing happens only over a CA-pinned connection** (home or VPN); a proof bound to the CA
  cannot be checked by an app that reached the server through Cloudflare's certificate, so the
  spec's second pairing pass with system trust (iOS I2) is dropped. Cost: pairing while away
  needs the VPN. `public_urls` is the https entries of `urls` whose host is the configured public
  name, nothing else. The QR payload gains `public_urls`, additively and only when a public name
  exists (a home QR stays byte for byte the same; version stays 1). The spec says what changes for
  the iOS plan.
- **Point 6 (low), fixed:** cloudflared's metrics listen on `127.0.0.1:2000` inside its own
  container (nothing on the network reads them; the api no longer probes it, point 2), and the
  second accepted Trivy finding is scoped by its package URL (`pkg:deb/debian/zlib1g`): an OS
  package has no file path in Trivy's report. A test requires a scope and an expiry on every
  entry.
- **Rejected:** none.
- **With two-step sign-in merged (PR #52):** main's `brievie.W004` is the two-step rule, so the
  warnings of this review are `brievie.W005` (a public name without a tunnel or trusted proxy)
  and `brievie.W006` (a Docker gateway as trusted proxy). `BRIEVIE_SECOND_FACTOR_AVAILABLE` stays
  false: two-step sign-in exists, but nothing requires it on the public route yet (B2), so the
  red line for `BRIEVIE_PUBLIC_WEB=true` stays true.
- **Point 2, follow-up (found in CI):** the api starts before Caddy, so its first lookup of
  `caddy` found nothing and was kept for 30 seconds, during which Caddy's own requests counted
  as public. An empty answer is no longer kept, and a peer that is not among the known addresses
  triggers a new lookup at once (first with a pause of 2 seconds, which CI showed still let
  Caddy's first request through as public), which also covers a recreated Caddy with a new
  address. Only the stack's own containers reach the api, so the extra lookups are few.
- **Re-review of PR #53, fixed:** (1) a proxy that is not trusted yet and rewrites Host to the
  home name got the private route. A request on :443 that carries `X-Forwarded-For`,
  `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Real-IP`, `Forwarded` or `Via` from an untrusted
  source is now public and remembered as `unknown_proxy` (with its local address) for the page.
  A proxy that sends none of these and rewrites Host stays invisible, so SELFHOST states two
  security requirements: `BRIEVIE_TRUSTED_PROXIES` is set before the proxy is on the internet,
  and the proxy passes the original Host; finding the proxy's address is done from the home
  network only. (2) `createPairingCode` joins `CLOSED_ON_PUBLIC_ROUTE`: the QR (`urls`,
  `ca_sha256`) does not pass the party that ends TLS either. (3) The page says to use the named
  address only if it is your own proxy. (4) `brievie.W006` finds the gateways of the api's own
  networks from `/proc/net/route` (any range, also custom networks such as `192.168.x.0/24`),
  besides the default `172.16.0.0/12` guess.
- **The hook for two-step sign-in's Task 13 (EA B2)** is in place and needs nothing new:
  `apps.access.route.is_public_route(request)` (public for the tunnel, a trusted proxy, the
  public name from any source, Cloudflare's headers on :443, and any request that did not come
  from Caddy's own address; never trust a header for it), `settings.BRIEVIE_PUBLIC_WEB`, and
  `settings.BRIEVIE_SECOND_FACTOR_AVAILABLE` (Task 13 sets it to `True`; `brievie.W002` and the
  page's `public_web_without_second_factor` read it). `begin_sign_in` calls `is_public_route`
  for a password sign-in. Its tests set `BRIEVIE_BEHIND_CADDY=True`, send `X-Brievie-Route`,
  and since point 2 must also make the peer Caddy's: monkeypatch
  `apps.common.net.caddy_addresses` to return the test client's `REMOTE_ADDR` (`127.0.0.1`),
  as `tests/test_access_gate.py` does. With `BRIEVIE_PUBLIC_WEB=false` the gate already refuses
  every sign-in operation on the public route.

## 2026-11-24: Two-step sign-in (TOTP)

Plan `docs/superpowers/plans/2026-11-21-host-tweestapsverificatie.md`, design
`docs/superpowers/specs/2026-11-20-tweestapsverificatie-design.md`. Built: Tasks 1-12, 14
(without the public-route parts) and 16. Not built: Task 13 (it needs `is_public_route`,
`PublicRouteGate` and `BRIEVIE_SECOND_FACTOR_AVAILABLE` of the external-access plan) and
Task 15 (the per-workspace obligation).

### The owner's decisions

- The web interface goes on the internet only after this lands, and after that a password
  sign-in through the public address needs the second step (Task 13, with external access).
  Until then `BRIEVIE_SECOND_FACTOR_AVAILABLE` does not exist; external access adds it as
  false and Task 13 sets it true.
- The per-workspace obligation comes in the later phase, as the plan has it.
- No new dependency: the code (RFC 6238) is computed with the standard library
  (`apps/accounts/totp.py`, tested against the RFC's vectors); no `pyotp`, no `django-otp`.

### The design's rulings, as built

- **Derived keys.** The secret is sealed under `HKDFExpand(master key,
  "brievie/second-factor/v1")` with the account in the AAD; recovery codes are HMAC-SHA256
  under `"brievie/recovery-codes/v1"`. Never change the labels.
- **No session before the code.** A pending step in the anonymous Django session (key
  cycled, five minutes, also for setting up a factor, no secret in it); every normal
  endpoint answers 401. `begin_sign_in` decides for the password, the setup, accepting an
  invitation and completing a reset; `start_session` itself refuses a sign-in without the
  proof of the second step, and only `apps.accounts.signin` calls it (a test greps).
- **A reset link does not skip the code**, and neither does an invitation: an existing
  account with a factor joins the workspace, then its sign-in waits for the code. — Ruling:
  the join commits before the code (the invitation and the password were proof to join).
  Cost if wrong: somebody with both joins a workspace without being able to sign in.
- **The server-wide rule is an environment variable** (`BRIEVIE_REQUIRE_SECOND_FACTOR`:
  none, server_admins, everyone; `BRIEVIE_SECOND_FACTOR_GRACE_DAYS` 0-30, default 7):
  a rule that restrains admins is not theirs to switch off in a page. The hourly session
  job starts the grace of every account it asks and, once it is over, ends the sessions
  that did not pass the second step.
- **Per-account lock with doubling.** Five wrong codes (or recovery codes) within 15
  minutes lock the second step for 15 minutes, doubling up to a day; locked, even the right
  code answers 429; the account gets a notice. Five wrong codes in one pending sign-in, or
  the lock, end the pending step. Ten code attempts per minute per address.
- **Pairing and typing the password again.** With a factor, `createPairingCode` needs a
  session that passed the code (a device token is a factor of its own), and
  `reauthenticate` takes the code as well; a session that typed both has then passed the
  second step. Every password typed again (`reauthenticate`, removing or clearing a factor)
  goes through `services.check_own_password`: axes and the per-account slow-down.
- **Clearing** follows `account_authority` as the code has it (three conditions), decided
  under the locks of a member change (the memberships of the account's workspaces, the
  active server admins, the account's row; then the factor, the recovery codes, sessions,
  devices: the lock order of `apps.workspaces.members`, extended). The admin's own password
  is asked, and an admin with a factor acts only from a session that passed it. The
  member's sessions end, the phones are unpaired unless the admin unticks it, the member
  gets a notice. `manage.py clear_second_factor` does the same for a locked-out server
  admin.

### Rulings made while building

- **Switching off ends what ran under it.** Removing one's own factor ends the other
  sessions, as adding one does; a pending sign-in is bound to the factor's id and to the
  account's session hash, so clearing, replacing or a password change ends half-finished
  sign-ins. Cost: other browsers sign in again.
- **Setting up from a web session needs a recent sign-in or password** (403
  `reauthentication_required`, as pairing): a stolen old session must not enrol a factor
  that then signs the owner out everywhere. Cost: one password prompt.
- **A wrong code answers 401 at sign-in and 400 in a session** (a 401 there reads as
  signed out in the web).
- **The lock's sentence counts the real wait** (minutes, from two hours on hours): with
  doubling, a fixed "15 minuten" would be false after the first lock.
- **A new phone** ("Nieuwe telefoon", Task 16) makes ten new recovery codes: the old ones
  may have been kept with the old phone. The old app works until the new one is confirmed;
  a new phone not confirmed within the hour is forgotten.
- **The admin's clear button** shows on every member's page and answers 404
  `second_factor_not_set` when there is nothing to clear: the member list does not tell
  whether an account has a factor, as it keeps other account facts of shared accounts out
  (security review of PR #43, point 2).
- **Interface words**: "tweestapsverificatie" is "two-step verification" in English (the
  existing log labels already said so), never "2FA".
- **Test values**: no password-like or otpauth literal in tests (GitGuardian scans every
  commit of a PR); values are derived from `TEST_PASSWORD`. gitleaks' allowlist names
  `request.session.session_key`, which its generic rule reads as a key.

### Left for later, and what others must know

- Task 13 (the public route) and Task 15 (per workspace) are not built; see above.
- The web recovery sheet of PR #45 asks the code with the password when the admin has
  two-step verification (it calls `reauthenticate`).
- The iOS app needs no change: it never signs in with a password; pairing a new phone now
  starts from a web sign-in with the code when the account has one.

### Security review of PR #52 (2026-11-25)

Every point was checked against the code first; all held.

- **Point 1 (high), fixed: no window that starts the count again.** Wrong codes counted
  only within 15 minutes of the first, so four guesses per quarter hour never locked
  (about 380 a day, the user never told). Now `failed_count` grows until a right code (or
  a day without a wrong one, `FORGET_AFTER`), every fifth locks for 15 minutes doubling to
  a day (`last_failed_at` replaces `first_failed_at`). The first wrong code at sign-in
  already tells the account (`second_factor_locked`, at most one open notice): it proves
  somebody has the password. Wrong codes inside a session (renewing, removing) tell
  nobody: the person at that session is signed in already.
- **Point 2 (medium), fixed.** The settings copy of a compose back-up holds
  `BRIEVIE_REQUIRE_SECOND_FACTOR` and `BRIEVIE_SECOND_FACTOR_GRACE_DAYS`; `init`, which
  writes it, now gets both. — Ruling: `second_factor_required_since` is never cleared
  again (it was cleared when no rule asked any more): a rule missing for a while (a
  restore without it, a typo) gives nobody a new grace period. Cost if wrong: a rule
  taken away and put back months later asks set-up at the next sign-in, without grace.
  (Not ours, noted for #45: the copy reaches the back-up only through `init`, whose
  environment lacks the other keys of the list, such as `BRIEVIE_SESSION_IDLE_DAYS`.)
- **Point 3 (low), fixed.** `start_session` locks the account's row before it decides on
  the second step, as confirming a factor does; the session middleware signs out a session
  that did not pass the second step of an account that has a factor (one more query per
  request of a session without it). The 403 `second_factor_session_required` of pairing,
  clearing and the recovery sheet stays as a second wall; its tests call the services
  directly, since the middleware stops such a session first.
- **Point 4 (low), fixed.** The SSO pass counts only with the method `sso`, and the method
  `sso` needs that pass.
- **Point 5 (low), the orchestrator's ruling, built.** While a rule asks a factor, the
  account has none and its grace is over, a device token answers 401
  `second_factor_required` ("Stel eerst tweestapsverificatie in op de webinterface.") and
  no pairing code is made (403). Blocked, not revoked: the phone works again once the
  factor is on. The iOS app should show that sentence.
- **Point 6 (low), fixed.** The recovery sheet (the master key) refuses, as pairing does,
  a session without the second step of an admin who has a factor.
- **Point 7 (low), fixed.** Wrong codes when switching it on count on the set-up; the
  fifth ends it (409 `second_factor_setup_missing`: scan a new code). Wrong codes of a new
  phone count for the account's lock.
- **Point 8 (low), fixed.** The recovery-code file goes through `saveFile`, which now
  releases the object URL ten seconds after the click (Safari).
- **Accepted, and written in SELFHOST:** whoever knows the password can keep the second
  step locked (the user sees the notice; an admin can clear), and after a grace period the
  password alone leads to setting a factor up, so the grace should be short.

## 2026-11-24: Archive (Archief replaces Alle post; own documents)

Spec `docs/superpowers/specs/2026-11-24-archief-design.md`, plan
`docs/superpowers/plans/2026-11-24-host-archief.md`.

The owner's answers to "Besluiten voor Stijn" (Stijn, 2026-11-24): every recommendation.

- **B1.** "Archief" replaces "Alle post" in the menu; the old link `/w/<id>/post` keeps working.
- **B2.** Every checked letter is in the archive, also with an open task; "Afgehandeld" is a
  filter.
- **B3.** "Alleen voor deze persoon" is on from the start for identity document, medical,
  payslip and tax return; the user can switch it off.
- **B4.** "Bewaren tot": the trash is allowed with a warning; purge and emptying the trash
  refuse until the date has passed or is removed.
- **B5.** On the iPhone a + on the Archief screen; the round scan button stays for post.

Rulings of the spec, kept as written:

- **AR1.** One `Document` table with `kind` (`letter`, `document`), not a second model: every
  protection (sealed pages, BSN mask, search, visibility, trash, purge, export, RLS) is on
  `Document`.
- **AR2.** `kind` is set by the server at creation and never changes; no API field writes it
  afterwards.
- **AR11.** No `folder_id`: the `Folder` model and `listFolders`/`createFolder` stay (the API is
  additive), nothing points to a folder; labels, person, type and year do what a folder tree
  would. SPEC section 8 strikes `folder_id`.
- **Types.** `Document.Type` gains `identity`, `diploma`, `warranty`, `tax_return`, `medical`.
  `LETTER_TYPES` (the fourteen of before) is what the AI returns and a review confirms (a
  review with an own document's type is 422); `DOCUMENT_TYPES` is the closed list of an own
  document.
- **Database defaults.** `kind`, `title` and `remind_days` keep a Python default (no
  `db_default`: PB decision 5) and get a database default by `RunSQL` (documents 0025).

- **AR7, AR8 (plan Task 2, with the letter-status part of Task 13).** Post that waits is letters
  only: the Inbox states, unread, "Blijft liggen", Mijn post, the letter status and its counts
  all add `kind = 'letter'`, and the three partial indexes of waiting post (`unassigned`,
  `unopened`, `opened`) name it in their condition (documents 0026). An own document has no
  letter status: `letter_sync` keeps its task facts at zero, also in the nightly recompute, so
  its reminder never makes it "Openstaand"; "Brief afhandelen" on one answers 409
  `document_not_a_letter`.
- **AR9 (plan Task 3).** `title` joins the generated `search_vector` with weight A, next to the
  sender. A generated column cannot be altered: documents 0027 drops the GIN index and the
  column and adds both again. Release notes: "Deze update duurt wat langer om toe te passen:
  de zoekindex van alle brieven wordt opnieuw opgebouwd." The typo fallback (trigram on
  sender and summary) does not look at the title.
- **Adding an own document (plan Task 4).** `createDocument`'s metadata takes `kind`, `title`,
  `document_type`, `document_date`, `person_ids`, `label_ids`, `expires_on`, `remind_days`,
  `retain_until` and `private`, all defaulted: an older app makes a letter. A letter with any
  of them is 422 (a new client may not smuggle a title into a letter). `apps.documents.own` is
  the one creator of `kind = document`: checks first (title, an own document's type, sane
  dates, 7/30/60/90, active persons, existing labels), then the caller's membership is locked
  and re-read (a member demoted to read-only meanwhile gets 403), persons and labels go
  through `organise` with a `document_added` line, the addressee list and readers follow at
  the scope's end, and `private` flips it last with the uploader as a reader. The title is
  BSN-masked before it is stored. `kind` and `status` are never taken from the request.
- **AR3, AR5 (plan Task 5).** An own document ends `done` at the end of processing, confirmed
  by its uploader (`confirmed_by = scanned_by`, `confirmed_by_ai` false); a failure ends `done`
  with `failure_code`, and `retryDocumentProcessing` accepts it. Duplicates are compared within
  a kind. No rule runs on an own document (the triggers, a manual run and a rule's test leave
  them out); `confirmDocument` on one is 409 `document_not_reviewable`.
- **AR4, narrowed for this round (ruling of the builder).** The pipeline makes **no AI call** for
  an own document: no proposals (title, type, dates, labels) and no summary. The spec lets the
  AI propose them as suggestions applied by a tap; that needs its own prompt, its own
  validation and the "Brievie stelt voor" block, and nothing would show the proposals yet.
  Without it nothing of an own document's text leaves the server, whatever the AI settings.
  `UploadMetadataIn` has no `summary_by_ai`. Cost: the member fills in what the AI could have
  guessed. Left for a later slice.
- **The archive list (plan Task 7, AR12, B2).** The archive is `listDocuments` with
  `archived=true`: every reviewed (`done`) document of both kinds the member sees, also with
  an open task; `kind`, `document_type`, `year` (the own date, else the upload's), `sender`
  (exactly, a facet's value) and `expiring` (own documents ending within 90 days or past)
  narrow it, on top of `visible_documents`. `searchDocuments` takes `kind`, `year` and
  `archived`. `getArchiveFacets` counts kinds and types in one pass with filtered counts, and
  groups years and the 50 most frequent senders, all over `visible_documents` with
  `status = done`; a value nobody visible has is never counted. `services.list_archive_facets`
  and `own._locked_for_edit` join the seam test's list.
- **AR6, AR7 (plan Task 8).** "Geldig tot" becomes a task of the new type `expiry` ("Verloopt")
  made by one writer, `apps.documents.reminders.start_reminder`, as the system: no creator,
  no assignee, `deadline = expires_on`, `deadline_source = calculated`, description "Geldig tot
  {datum}: {titel}" (never the text), history `reminder_started` with origin `system` and no
  actor. The daily job `start_expiry_reminders` (04:10, no payload) walks every workspace in
  short transactions, at most 500 per workspace a night. A partial unique index
  (`tasks_task_one_reminder`) allows one open reminder per document; a reminder ticked off is
  not made again for the same date, only for a later one. A changed end date moves the open
  reminder; a cleared one ends it (`delete_tasks`). A review may not make an `expiry` task.
  Every change goes through `letter_sync`, which keeps an own document's letter facts at
  zero: the reminder counts in Mijn taken, never as an "Openstaand" letter.
- **B4 (plan Task 9).** `retention.check_removal` reads `retain_until`: until the day has passed
  (Europe/Amsterdam; on the day itself it is still kept) the trash is allowed with a warning
  (`trashDocument` answers it in `warning`; the clients ask first from `retain_until`),
  purge-now answers 409 `document_retained`, emptying the trash leaves it and counts it
  (`EmptyTrashOut.retained`), and the 30-day expiry leaves it in the trash until the day has
  passed. Any editor may clear the date (`updateDocumentDetails`, history
  `retention_changed`). The sentences name the date only.
- **AR10 (plan Task 10).** The export is version 2: next to the page images (kept, so a reader
  of version 1 finds every key it knew) a PDF per document,
  `documents/<year>/<date>_<title-or-sender>_<id8>.pdf`, made by our own writer
  (`apps.documents.pdf`, about 100 lines: each JPEG embedded as it is with `DCTDecode`, the
  page as large as the scan at 144 dpi, no text layer, no new dependency). The pages are
  opened once each, in memory, and written into the ZIP; nothing unsealed touches the disk.
  A page a PDF cannot hold as it is leaves that document without a PDF (`pdf: null`). The JSON
  adds `kind`, `title`, `document_date`, `expires_on`, `retain_until`, `source`, `ocr_text`
  (the stored, BSN-masked text: a change from version 1, which left the text out, as the
  archive spec asks), `people` (name, id, kind), a task's `completed_at`, `history` (kind,
  origin, date; no names or free text), `pdf` and `original` (null until browser uploads
  keep originals).
- **AR13 (plan Task 10).** `createMyExport?scope=all` ("Alles exporteren") is an admin's (the
  role re-read under the membership lock; 403 `not_admin`), web session only, and ignores
  `allow_member_export`; `mine` obeys it as before. What `all` holds is read as the admin
  (`admin_document_ids`, under `export_context` with the admin as reader), so the policies
  leave out every private letter the admin may not read; a letter the admin reads only
  through emergency access is left out too. The build and the download check the admin role
  again (a demoted admin's export fails or is not found). One export row per member, whatever
  its scope; `export_created` records `scope` with the count.
- **Measured at 100,000 documents (plan Task 12, `visibility-perf` on 9be29ef).** The world
  now has own documents (about 21 %, titled with everyday words, no letter facts), end dates
  (about 5 %), 400 senders and 8 years. Slowest median of the 12 state × actor runs, jit off:

  | List | Median | Where |
  |---|---|---|
  | `list_archive` | 58 ms | own, admin |
  | `list_archive_kind_type` | 174 ms | own, sorter |
  | `list_archive_person_year` | 249 ms | own, department member (closest to the budget) |
  | `archive_facets` | 209 ms | E, sorter |
  | `list_archive_expiring` | 167 ms | own, sorter |
  | `menu_counts` (re-measured) | 168 ms | own, sorter |
  | `inbox_counts` (re-measured) | 175 ms | own, sorter |
  | `lingering_letters` (re-measured) | 174 ms | own+D, admin |
  | `list_my_post`, `_unread`, `list_all_unread` | 60, 20, 49 ms | |
  | `list_tasks_all` | 197 ms | own, sorter |
  | `search_with_title` (not gated) | 510 ms | E, sorter |
  | `search_sender` (not gated, as before) | 487 ms | E, sorter |

  Lists: 306 PASS, 0 FAIL. The facets first read the visible rows three times (400–540 ms);
  they are one query now (grouping sets over the seam's own statement, as the member). The
  `(workspace, -letter_date)` index was not needed. **`search_with_title` is not gated**, as
  `search_sender` and `search_common_word` are not (DECISIONS 2026-11-20, M1): every search
  term gets the same plan in this world (the workspace through the policies, not the GIN
  index), 393–510 ms on the same runs and over on main too; the owner can make it gated
  again once search is faster. The job itself is red on this branch and on main alike (a
  run of main dispatched the same day): the duplicate measurement's recall is 0.930 < 0.95
  for a corpus whose dates follow the day it runs; nothing of the archive touches it. The
  one-off time of documents 0027 at 100,000 documents is not measured (the job migrates an
  empty database before it builds the world).

### Security review of PR #54 (2026-11-25)

Every point was checked against the code first.

- **Point 1 (medium), held, fixed: a sender's name in a URL.** `listDocuments` took `sender` as a
  query parameter and Archief put it in the address bar (`?afzender=`), so a name such as a
  care provider or a bailiff reached proxy logs and the browser's history. The archive's list
  is now `POST listArchive` (the filters in the body, the sender among them); `listDocuments`
  has no `sender` any more (it was new in this PR, so nothing breaks). The web keeps the chosen
  sender in the page's state, never in the URL; an old `?afzender=` is ignored. The other URL
  filters name no content: a kind, a type of the closed list, a year, a status, ids of a person
  and a label. A title is never a filter; search stays `POST searchDocuments`.
- **Point 2 (medium), held, fixed: no size limit on an export.** Every page is in the ZIP twice
  (the picture and in the PDF) and nothing measured it first. Now the export's size is estimated
  before a byte is written (twice the pages, the text, a little per document): over
  `BRIEVIE_EXPORT_MAX_BYTES` (default 10 GiB) it is refused when asked (409 `export_too_large`)
  and failed when built (`failure_code` `too_large`); without room for it plus
  `BRIEVIE_EXPORT_FREE_RESERVE_BYTES` (default 1 GiB) on the export disk it fails with
  `not_enough_space` (`MyExportOut.failure_code`, said in words on Mensen). Free space is read
  through `export_files.free_bytes` (looks only). A document's pages are opened one at a time
  for the pictures and again one at a time for the PDF; no list of a document's pages is held.
  One "Alles exporteren" runs at a time per workspace (a transaction advisory lock, then 409
  `export_running_elsewhere`); a member's own archive is not held up by it. Ruling: both limits
  are Django settings with these defaults, not yet passed by the compose files (as
  `BRIEVIE_MAX_PAGES`); the pictures stay next to the PDF (a reader of version 1 needs them),
  so the size stays about twice the pages and is now known in advance.
- **Point 3 (medium), held, fixed: "Bewaren tot" had no audit trail and could block a purge.**
  Every set, move or removal of the date writes the audit code `retention_changed` (the new date
  or empty, the document by its id, never a title), at upload too; the history line stays, but
  the audit row outlives a purge. A date lies at most 20 years ahead (422 beyond; the longest
  Dutch term people meet, a medical file, is 20 years). Ruling, who may override: any editor of a
  live document may set, move or take away the date (as before: nobody is trapped). An **admin**
  and **the person the document belongs to** (an addressee that is the caller's own person) may
  always take it away: also in their trash and also with a read-only role
  (`updateDocumentDetails` with only `clear_retain_until`; anything else of a trashed document
  stays 404, setting or moving the date stays an editor's). `TrashedDocumentOut.can_clear_retention`
  says so per row, and Prullenbak shows "Bewaren tot … niet definitief te wissen" with "Bewaren
  tot weghalen" where it is true. No other member can block an erasure: the person clears the
  date and asks, or the admin clears it and purges. A manager ("Beheerd door") or a sharer is not
  the person and has no override. The refusal's sentence says that an admin can take the date
  away (the admin is the one who purges).
- **Point 4 (low), held, fixed:** reopening a ticked-off reminder while a newer one is open hit
  the unique index (500). `reopenTask` now answers 409 `reminder_already_open` and changes nothing.
- **Point 5 (low), held, fixed:** a new title left the old one in the open reminder's
  description (and so in Mijn taken and the export). `reminders.on_details_changed` (was
  `on_expiry_changed`) now runs on a changed title too and rewrites the description.
- **Point 6 (low), held, fixed:** `setTaskDeadline` could move a reminder's date before the end
  date; ticked off, it was made again every night. A reminder's date is the document's "Geldig
  tot": `setTaskDeadline` on one answers 409 `reminder_deadline_fixed` (change "Geldig tot").
- **Point 7 (low), held, fixed:** the reminder of an own document on nobody's name was "Op te
  pakken" for sorters only, so the uploader of a private one never had it. It is now the
  uploader's own task (`mine.reason_for`, `TaskFacts.reminder_of`, and the same arm in the
  query); another sorter still has it to pick up when it is somebody else's. A reminder of a
  document on a person stays that person's.
- **Point 8 (low), held, fixed:** "Alleen voor deze persoon" was on for the sensitive types in the
  client only. `UploadMetadataIn.private` is now `bool | None` (default absent): absent, an
  identity document, medical, a payslip and a tax return start private on the server too
  (Besluit B3); an explicit `false` is honoured. The field is new in this PR, so its type change
  breaks no client.
- **Point 9 (unverified by the reviewer), tested.** A private own document on another member's
  person, in a workspace where members see only their own post: `make_private` adds the
  uploader as a share before the flip and recomputes the readers as the system, so the flip
  as the uploader succeeds. Who reads it: the uploader (share), the person's account
  (addressee), nobody else, also after processing made it `done`
  (`test_private_on_someone_elses_person_keeps_the_uploader_and_the_person`).

## 2026-11-25: The public route needs the second step (two-step Task 13, external access B2)

Built on PR #52 (two-step sign-in) and PR #53 (external access). The owner's rules: with
`BRIEVIE_PUBLIC_WEB` on, every password sign-in that arrives on the public route needs the
second step; an account without a factor cannot sign in there at all; the answer must not
tell whether the password was right; home and VPN are unchanged; an unknown or missing
route is public (`apps.access.route.is_public_route`, never a header from a non-Caddy peer).

- **Order of checks, and why the plan's 403 was dropped for the password.** The plan had
  `begin_sign_in` answer 403 `second_factor_needed_outside` for an account without a factor.
  It runs only after the password was right, so a wrong password (401) and "no factor"
  (403) would tell an attacker the password. Ruling: `services.login` and
  `services.verify_password` (an invitation with an existing account) check the password
  first, then, on the public route, whether the account has a confirmed factor; without
  one the right password is handled **exactly as a wrong one**: axes counts it (the
  `user_login_failed` signal), the address throttle and the per-account slow-down count it,
  the slow-down is not cleared, and the answer is the one 401 `invalid_credentials` that
  every failed password gets on the public route, whose sentence covers both cases ("Het
  e-mailadres of wachtwoord klopt niet, of tweestapsverificatie staat nog niet aan. Van
  buiten kun je alleen inloggen met tweestapsverificatie. Zet die eerst thuis aan.").
  Without the counting, five right passwords would not lock where five wrong ones do, and
  the lock would tell. The log row is `sign_in_failed` with `step` `second_factor` (admins
  and the account read it, an attacker does not). Accepted: the right password costs one
  more indexed query than a wrong one, next to the hash. Cost: the owner without a factor
  who tries from outside is counted towards the lock as for wrong passwords.
- **The wall in `begin_sign_in`** stays (403 `second_factor_needed_outside`, before any write
  of its own): no session and no pending step on the public route without a factor, and so
  never a pending `setup` (a password alone must not enrol a factor from the internet). The
  callers refuse earlier; this only catches a path that forgets.
- **Setting up the server** on the public route: 403 `second_factor_needed_outside` before
  the setup code is checked or anything is made (the first account has no factor; the code
  comes from the server log, read at home anyway).
- **A reset link** on the public route: the link is checked first (a dead link answers
  `reset_link_invalid` as everywhere), then, for an account without a factor, 403
  `second_factor_needed_outside` before the password changes. The link stays unused and
  usable at home; nobody outside ends the member's sessions or unpairs their phones with
  it. With a factor it completes and the code step follows, as at home. Accepted: the
  holder of a live link learns that the account has no factor (they hold the secret
  already, and can do nothing with it from outside).
- **An invitation** on the public route: account `new` gets 403
  `second_factor_needed_outside` after the dead-link and address checks, before anything is
  made (a new account has no factor); account `existing` goes through `verify_password`, so
  without a factor it answers as a wrong password (above). With a factor the account joins
  and the code step follows (the ruling of PR #52). The invitation stays unaccepted. Where
  it leads: the invitee opens the same link at home or through the VPN; there the normal
  rules apply, including setting up a factor when the server's rule and its grace ask it.
- **A web session on the public route counts only when it passed the second step**
  (`apps.access.middleware.session_allowed`, the hook PR #53 left for this): without it, a
  session started at home without a code could be carried outside. Such a session is not
  ended: outside it is not signed in (401), at home it still works. Also on the public
  route, `reauthenticate` for an account without a factor answers 403
  `second_factor_needed_outside` before the password is checked, so a session there is no
  password oracle (a session that passed the code and whose factor was removed since).
- **Device tokens** are unchanged: the app's token is a factor of its own (S 8).
- **`BRIEVIE_SECOND_FACTOR_AVAILABLE` is `True`** and stays a constant, not a setting: the
  rule itself cannot be switched off. `brievie.W002` and the page's red line
  (`public_web_without_second_factor`, a problem) remain for the case it is false. The page
  adds `public_web_second_factor_required` (ok) and, per the plan,
  `public_web_admin_without_second_factor` (a warning while an active server admin has no
  factor: that admin cannot sign in to the web from outside). Both additive to the closed
  list.

### Security review of PR #56 (2026-11-25)

Every point was checked against the code first; all held.

- **Point 1 (medium), fixed: outside, the password of an account without a factor is not
  checked.** A right password with an outdated hash was rehashed and written, a wrong one
  not: a timing difference once per account after each hasher upgrade. `login` and
  `verify_password` now look the account up first; without a confirmed factor on the
  public route they make one hash of the typed password (`make_password`, as long as a
  check) and take the failure path (same 401, axes, per-address and per-account counts).
  — Ruling: an unknown address still goes through `authenticate` (Django hashes for it
  too). Cost if wrong: none for timing; the refusal row keeps `step` second_factor.
- **Point 2 (low), fixed.** Removing one's own factor sets the current session's
  `second_factor` to false: the step it passed was with the factor that is gone.
- **Point 3 (low), fixed.** `PendingSetupAuth` answers none on the public route, so a
  pending `setup` step begun at home cannot set up a factor from outside.
- **Point 4 (low), fixed.** `UserSessionMiddleware` refreshes a session (last use, client
  address, expiry) only where it counts (`session_allowed`); outside without the second
  step it is refused and left untouched.
- **Point 5 (low), fixed in CI.** `routes-check.sh session` (with the web on outside):
  six wrong passwords for one new address through the tunnel, one `CF-Connecting-IP`,
  each with another `X-Forwarded-For`: the sixth is 429, and another `CF-Connecting-IP`
  is not locked. The per-account slow-down starts after 10, so only the address can make
  the sixth a 429. The 401 of a home session through the tunnel is shown to be the
  session refused: the same request for the same session, marked in the database as
  having passed the second step, gets 200 (then the mark is taken back).
- **Point 6 (low), fixed.** Without `BRIEVIE_BEHIND_CADDY` no request is on the public
  route, so nothing asks the second step outside. The page then shows
  `public_web_without_second_factor` (the red line) instead of
  `public_web_second_factor_required`, and `brievie.W002` warns. — Ruling: the existing
  code, no new one: its sentence is exactly true there and the API's closed list stays as
  it is. Cost if wrong: a developer install with the web on and a public way set shows red.

## 2026-11-25: List headroom at 100,000 letters

The `visibility-perf` gate (median <= 250 ms per list at 100,000 letters, S 4.9.5, P1)
failed at random on `list_tasks_all`, `menu_counts` and `list_persons` (253-261 ms on
CI). The threshold and the gated lists stay; the lists got faster instead. Results and
visibility are unchanged: every read still starts from `visible_documents` (or the task
and people equivalents). The seam test lists the two new readers
(`services._waiting_and_lingering`, `lingering.count_not_opened`); `test_menu_counts`
checks the combined count against the separate ones; the leak tests are unchanged.

- **Covering indexes for the letter policy** (`documents` 0025). A count over the visible
  letters, and the policy check of a task's letter, read a letter row only for the
  policy's columns and the trash, but the rows are wide (text, search vector): one pass
  read about 230 MB. `documents_document_policy` (`workspace, id` INCLUDE the policy's
  columns, `trashed_at` and the counted facts) lets PostgreSQL answer from the index
  alone. `documents_document_review` is now by arrival and `documents_document_unassigned`
  includes the policy's columns.
- **The task list in its own order** (`tasks` 0008, `tasks_task_list_order`:
  `workspace, deadline, created_at, id`). `list_tasks` takes the page's ids in that order
  (the policy runs only until the page is full), then loads those rows with their letters,
  without the letter's text and search vector (`LETTER_TEXT`, also in `my_tasks`).
- **One count per Inbox state for the menu.** `menu_counts` counts the waiting letters
  and the first group of "Blijft liggen" in one aggregate (a `FILTER` on the cutoff), so
  the policy runs once per letter, not twice.
- **Noise.** The gate takes the median of nine timed runs (was five) after one first run,
  which also warms the caches for that list; the "jit on" comparison (never gated) takes
  three. The threshold is unchanged.
- **Migrations use plain `CREATE INDEX` / `DROP INDEX`**, not `CONCURRENTLY`: the build
  locks writes to the table for the seconds it takes at 100,000 letters, and
  `./brievie update` and the compose `init` service migrate with the app stopped, so
  nothing waits. Both migrations are reversible.

## 2026-11-25: Intake without an iPhone, phase 0 and 1 (web upload)

Spec `docs/superpowers/specs/2026-11-20-inname-zonder-iphone-design.md`, plan
`docs/superpowers/plans/2026-11-20-host-inname-zonder-iphone.md` (Tasks 0-8; the scan
folder, Tasks 9-15, is not built yet).

- **The gate (plan Task 0), passed.** CI job `ocr-gate` (`python:3.13-slim`, Debian trixie's
  Tesseract 5.5.0 with `tesseract-ocr-nld`, Pillow 13.0.0) read 12 synthetic Dutch letters
  (4+ invoices, 2 tables, 2 with the deadline in 8 pt small print) at 200 dpi: clean 36/36
  facts (sender, date, deadline) and 12/12 deadlines; scanned variant (0.8° rotation, blur,
  noise, JPEG 70) 36/36 and 12/12. Threshold 35/36 + 12/12 clean, 33/36 + 11/12 scan. The
  job stays as a check on every pull request: a Debian update that worsens OCR shows there.
- **Dependency `pypdfium2` 5.15.2** (Apache-2.0 / BSD-3-Clause; PDFium, Chrome's PDF engine,
  fuzzed continuously; wheels for amd64 and arm64 with no system libraries): counts and
  renders PDF pages. Rejected: `pypdf` (cannot render), poppler `pdftoppm` (an extra system
  tool with a weaker security record), PyMuPDF (AGPL or a commercial licence).
- **Dependency `Pillow` 13.0.0** (MIT-CMU): reads PNG and JPEG (EXIF orientation), writes the
  JPEG pages. `Image.MAX_IMAGE_PIXELS` is set to 40 megapixels, the same as the header check.
- **Debian `tesseract-ocr` and `tesseract-ocr-nld`** (Apache-2.0) in the runtime stage of
  `deploy/Dockerfile`, the image both installs run (`./brievie` and compose-only), in the
  layer that installs the PostgreSQL client and Debian's pending security updates. Pinned by
  the Debian release of the base image; trivy scans them with the image. (Corrected by the
  security review of PR #58: the base image was a tag, not pinned, until that review pinned
  `python:3.13-slim` by its index digest.) Tesseract
  directly, not OCRmyPDF (spec S 1.1): we need page images and text, not a searchable PDF,
  and OCRmyPDF pulls in Ghostscript and qpdf.
- **`ABANDONED_AFTER` is 45 minutes** (was 15): an upload of 30 pages that each need OCR
  takes up to 30 x 60 s before the AI call; a shorter limit would queue it a second time.

### Rulings made while building (intake phase 1)

- **Web session only (overrides spec S 2 "session or device token").** `uploadDocumentFile`
  and `downloadDocumentOriginal` use `auth=session_auth`: a device token gets 401, and on
  the public route both are closed (external access, PR #53; listed in
  `test_access_gate.py`'s closed operations). A future Android app or script can be given
  a device-token endpoint on purpose later; nothing needs it now.
- **Own documents through the same path (archive W3).** `FileMetadataIn` is
  `UploadMetadataIn` without `pages`: `client_id` and the archive fields, checked by
  `own.validate_fields` and created as `create_document_from_upload` does (membership lock
  first, persons and labels through `organise`, `private` last). The web's "Document
  toevoegen" sends title, type, "Geldig tot", "Bewaren tot" and "Alleen voor mij"; persons
  and labels are set afterwards on the document's page.
- **Parsers in a child process.** PDFium (page count in the request, rendering in the
  worker) and Pillow run in a child (`apps.intake.sandbox`), killed after its time: 5 s to
  count, 30 s + 5 s per page to render. (Corrected by the security review of PR #58: the
  first version, a `multiprocessing` spawn, inherited the worker's whole environment,
  master key and database URLs included, and unpickled the child's answer; "without keys"
  was wrong. See that section for what it is now.) PDFium runs without its form environment,
  so a PDF's JavaScript never runs and nothing is fetched. Tesseract is its own process
  (no shell, stdin, 60 s per page, one thread). Images are measured from the header
  before any decoder runs (> 40 MP: `image_too_large`).
- **Every image page is re-encoded** (spec: "kept as is when `jpeg_size` accepts it"):
  the EXIF orientation is applied and the EXIF data (a phone's location) does not reach
  the pages; the sealed original keeps the file as sent.
- **Rate limits are shared with `createDocument`** (`check_upload_limits`, 60 per member
  per 10 minutes, 600 per workspace per hour), checked after the membership. File uploads
  also have lower limits of their own since the security review of PR #58.
- **The upload sits on the Archief page** (the post page of the spec became Archief in
  PR #54); an uploaded letter appears in the Inbox once read, like a scan.
- **No duplicate check yet** (spec S 1.4): `original_sha256` has a partial index per
  workspace for it.

### Security review of PR #58

An independent review before merging found two high and four lower points; each was checked
against the code first and all six held.

1. **The purge removes the original.** `page_files.judge_page_path` accepts exactly
   `<workspace>/<document>/original` beside `<n>.page`, with the same refusals (every path
   judged first, the root judged, no link followed); the purge names it for a letter whose
   `original_kind` is set, so an erased letter leaves nothing on disk and nothing in the next
   back-up. The orphan sweep knows the name (known when the document row has an original;
   it refuses when originals or pages are on disk and none is known, as for pages),
   so an original left by a request that failed after writing it is listed once it is 24
   hours old and removed by `sweep --delete`. The manifest counts `original_files` per workspace (0 in older manifests).
2. **The parser child gets no secret and answers in JSON.** It is started as Tesseract is:
   `python -I apps/intake/parsers.py`, environment `PATH` and `LANG` only, no inherited
   descriptors, the file on stdin. It sets `RLIMIT_AS` (1.5 GiB), `RLIMIT_CPU` and
   `RLIMIT_FSIZE` (its answer: 8 MiB per page) itself before reading, and writes one JSON
   object to a temporary file that the parent measures before reading and checks field by
   field (pages as base64 JPEGs that must start as a JPEG; only known refusal codes pass).
   Nothing is unpickled. The child is started by its script path, not `-m`: with `-I` the
   working directory is not on `sys.path`, and the script imports nothing of the project.
   **Follow-up, not done:** real isolation (its own user or container, no network). The
   child still runs as the worker's user with its network, so a child taken over by a
   crafted file could still read what that user can, such as the parent's
   `/proc/<pid>/environ` or a key file; its clean environment closes only the plain
   inheritance.
3. **No page brings more than `BRIEVIE_MAX_PAGE_TEXT_CHARS`** (20 000), as for a scan from
   the app. The cut is on the OCR text in the worker, not in the child: since point 4 the
   child sends pictures only.
4. **A PDF's text layer is not used; every page is read by OCR** (chosen over comparing the
   layer with OCR: comparing needs the OCR anyway, and a threshold for "the same" would be
   a guess). Hidden or white text, another amount or an instruction to the AI no longer
   reaches the AI. Cost: OCR on pages that had text (the gate read synthetic letters at
   36/36). On top, **a document from a PDF file never confirms on its own**
   (`steps._confirm_guarded`): a person confirms it; a photo can still be confirmed by the
   autopilot. The autopilot may still apply its picks (labels, addressees) as for a scan.
5. **A time budget per file and lower limits for files.** Rendering and OCR of one file
   share `BRIEVIE_FILE_PROCESSING_SECONDS` (600); each step gets at most what is left, and a
   file that runs out fails `file_too_slow`. File uploads have limits of their own,
   `BRIEVIE_FILE_UPLOADS_PER_MEMBER` 50 per 10 minutes (one full selection in the web) and
   `BRIEVIE_FILE_UPLOADS_PER_WORKSPACE` 200 per hour, checked before the limits shared
   with scans (60 per 10 minutes, 600 per hour).
6. **Smaller points.** The download's extension comes from the sniffed kind (a PDF sent as
   `brief.exe` downloads as `brief.pdf`); direction marks (U+061C, U+200E/F, U+2028-U+202E,
   U+2066-U+2069) and control characters are removed from names. A missing or damaged
   original answers 404 `original_unreadable` instead of a 500. An upload that would leave
   less than `BRIEVIE_UPLOAD_FREE_RESERVE_BYTES` (1 GiB) free on the storage disk answers
   507 `storage_full` before anything is written. `ocr-gate` installs Pillow with
   `--require-hashes` from `tools/ocr-gate/requirements.txt` (the hashes of `uv.lock`).
   `deploy/Dockerfile` pins `python:3.13-slim` by its multi-architecture index digest, the
   same as `ocr-gate`; Dependabot raises it. The web build stage (`node:26.13-slim`) stays a
   tag: nothing of it reaches the running image.

## 2026-11-25: Follow-ups of the re-review of PR #58 and the archive list's speed

The re-review of PR #58 (intake web upload) left six points; each is fixed with a test.

1. **A deeply nested answer is a refusal.** `json.loads` of an answer such as 200 000
   nested brackets raised `RecursionError`, which reached the request as a 500. It is now
   `IsolationError("")`, as any other malformed answer.
2. **The timeout kills the child's whole process group, and the child cannot fork.** The
   child starts in a session of its own (`start_new_session`); when it ends or its time is
   up the parent kills its process group with `SIGKILL`, so nothing it forked lives on.
   Because a grandchild could leave the group (`setsid`), the child also sets
   `RLIMIT_NPROC` to 0 before it reads the file: a fork fails. Ruling: 0, not a small
   number, as the limit counts every process and thread of the uid (the worker's
   included); PDFium and Pillow render in the calling thread. Root is not bound by it; the
   server never runs as root.
3. **Processes that hold secrets are not dumpable.** `apps.common.hardening.forbid_inspection`
   calls `prctl(PR_SET_DUMPABLE, 0)` through `ctypes` (Linux only, no dependency; elsewhere
   it does nothing): `manage.py` before any command (so both `procrastinate worker`
   services), gunicorn's master in `on_starting` before it forks its workers (`gunicorn
   --config python:brievie.gunicorn_config` in `deploy/Dockerfile`; the workers inherit
   it), and `brievie.wsgi` for another server. A process of the same user, such as a
   parser child taken over by a crafted file, can then no longer read their
   `/proc/<pid>/environ` or `mem` (and no core dump is written). A kernel that refuses
   stops the process from starting. The parser child itself is started by `exec` and is
   dumpable again, which is harmless: it holds no secret.
   **Follow-up, still open:** the parser in its own uid or a container without network.
   The child can still read every file the worker's user can read (a key file, the
   storage) and reach the network; only the inheritance and `/proc` are closed.
4. **The orphan sweep refuses per kind.** The refusal "files on disk and none of them known"
   held for pages and originals together, so a database that knew pages but no originals
   (a wrong or older database) listed every original as an orphan. It now holds for pages
   and for originals apart. Consequence, accepted: an original left behind while the
   database knows no original at all (the only file upload failed after writing it) makes
   the sweep refuse until a person looks, as one stray page already did in a database
   without pages; it never deletes on a guess.
5. **A restore without the originals fails the check.** `verify_restore` reads, in its one
   read-only transaction, every document whose `original_kind` is set and requires its
   `<workspace>/<document>/original` to be a regular file inside the store (not a link);
   a missing one is a problem naming the document and workspace by id. Only its presence
   is checked, as the original is not needed to prove the master key (a page is opened
   for that). A back-up from before `documents.0033_original_file` has no originals and is
   not checked for them.
6. **The child's answer has a fixed ceiling.** The limit was 8 MiB per page times the
   pages allowed, so a large `BRIEVIE_MAX_PAGES` (an unbounded setting) let the child write,
   and the parent read, parse and decode, gigabytes. The limit is now
   `min(8 MiB x pages, 64 MiB)` (`ANSWER_BYTES_MAX`), the same number as the child's own
   `RLIMIT_FSIZE`, and each page's base64 is refused over 8 MiB on its own. Ruling: 64 MiB
   fits 30 letter pages of about 1.6 MB each as JPEG (letters are mostly white and far
   smaller); a scan's whole upload is 32 MiB (`BRIEVIE_MAX_UPLOAD_BYTES`). A file over it is
   refused as unreadable, as an oversized answer was before.

### The archive's year list (`list_archive_person_year`)

The `visibility-perf` gate (median <= 250 ms, unchanged) failed at random on
`list_archive_person_year` (one person's archive in one year): 210-284 ms on CI, also on
main. The EXPLAIN (ANALYZE, BUFFERS) the workflow keeps showed why: the plan walked all
100,000 letters of the workspace (`documents_document_workspace_id` index, about 30,000
heap blocks, the visibility policy's reader check 84,000 times) to keep 158. Neither the
person filter (`addressee_ids @>`, GIN) nor the year could use an index: under row security
PostgreSQL runs a condition before the policy, and so as an index condition, only when its
operators are leakproof. `@>` on arrays is not, and the year's second arm,
`created_at__date` (`(created_at AT TIME ZONE 'Europe/Amsterdam')::date`), is a conversion
that is not either.

- **The year compares plain columns.** `archive_q` now says `letter_date` in the year, or no
  `letter_date` and `created_at` from local midnight of 1 January up to that of the next
  year (`timezone.get_current_timezone()`, the zone `__date` used): the same local year
  (tested at the Amsterdam midnights). Date and timestamp comparisons are leakproof.
- **An index for it** (`documents` 0034, `documents_document_year`: `workspace,
  letter_date, created_at`), plain `CREATE INDEX` as in 0025: the plan reads one year's
  letters (an eighth of them in the measured world) instead of all.
- Results and visibility are unchanged: the list still starts from `visible_documents`, the
  year only narrows it, and the measured result hashes are the same.
- **Measured** (CI `visibility-perf`, 100,000 letters, median per state and actor): before
  98-179 ms on a good run and 263-282 ms (FAIL) on a bad one; after 28-39 ms, the plan a
  bitmap scan of `documents_document_year`, the same result hashes. No other gated list
  got slower. No temporary EXPLAIN was needed: the workflow's artifact holds one for every
  measured query.
- **Observation, not changed:** `list_archive_kind_type` (90-200 ms) walks the workspace the
  same way; `kind` and `document_type` are leakproof, so an index on them would help it
  when it nears the gate.

## 2026-11-26: Remote access is the user's own tool (supersedes the tunnel of PR #53)

Owner decision. Brievie no longer ships or manages a tunnel: remote access is the user's own
tool (Tailscale, Cloudflare Tunnel, own reverse proxy), set up outside Brievie. Reasons: fewer
moving parts, no second image to pin and scan, and no secret (the tunnel token) to guard in
the stack.

- **Removed:** the `cloudflared` service, the `tunnel` network, Caddy's `http://:8080` listener
  (and its `CF-Connecting-IP` reading), `BRIEVIE_TUNNEL_TOKEN`, `BRIEVIE_TUNNEL_TOKEN_FILE`,
  the `tunnel` profile and `COMPOSE_PROFILES` handling and the tunnel start in `./brievie`,
  `BRIEVIE_TUNNEL_TOKEN_SET` in the api, the checks `tunnel_not_seen`,
  `upload_limit_above_cloudflare`, `cloudflare_reads_along`, `cloudflare_on_https_port` and
  `brievie.W003`, the CI scan of the cloudflared image and `.trivyignore.cloudflared.yaml`
  (so the image's CVE ignores go with it), and the CI steps for the token.
- **Kept, the security core of PR #53:** outside traffic is still told from home traffic, at
  the one https port. A request for `BRIEVIE_PUBLIC_HOSTNAME`, or with a proxy's headers from
  an address not in `BRIEVIE_TRUSTED_PROXIES`, is the public route: app only, the web closed
  unless `BRIEVIE_PUBLIC_WEB` (then the second step is required), pairing 403 `pair_at_home`,
  an unknown Host fails closed. The hooks are `BRIEVIE_PUBLIC_HOSTNAME`,
  `BRIEVIE_TRUSTED_PROXIES`, `BRIEVIE_VPN_HOSTNAME` and `BRIEVIE_PUBLIC_WEB`. The Caddy
  variable `BRIEVIE_TUNNEL_HOST` is now `BRIEVIE_PUBLIC_HOST_MATCH` (internal).
- **Upgrade:** an install with `BRIEVIE_TUNNEL_TOKEN` (or `_FILE`) still set gets a Dutch message
  from `./brievie` (its tunnel no longer starts; set up your own and set
  `BRIEVIE_PUBLIC_HOSTNAME`), never a refused start; a leftover `COMPOSE_PROFILES` line is
  ignored. `COMPOSE_REVISION` stays 1: a removed service needs no new volume or service.
- **API:** additive only. `tunnel` stays in `getExternalAccess` (always `token_set: false`,
  `connected: "not_set"`, now with defaults); the removed check codes were open strings, the
  web holds the sentences.
- **Page and docs:** "Van buiten bereikbaar" shows the hooks read-only and links to
  `https://brievie.com/nl/install/#publieke-toegang` (en: `/en/install/#public-access`);
  SELFHOST section 25 explains a user's own `cloudflared` (service `https://<server-ip>:<port>`,
  `noTLSVerify` or the CA, Host kept) and Tailscale on the NAS (`BRIEVIE_VPN_HOSTNAME` is the
  MagicDNS name).

## 2026-11-26: Intake phase 2, the scan folder

Spec `docs/superpowers/specs/2026-11-20-inname-zonder-iphone-design.md` S 3, plan
`docs/superpowers/plans/2026-11-20-host-inname-zonder-iphone.md` Tasks 9-15. No new
dependency (only the standard library's `os` on top of phase 1).

### The owner's decisions (binding)

- A letter from someone's folder goes straight to that person or department (preset
  addressee, `automatic`, history origin `watch_folder`, no actor, undoable), not as a
  proposal. No per-folder "privé" switch in v1.
- A folder that maps to nobody is never read and nothing in it is moved or removed; the
  Scanmap page lists it with its number of files. Brievie never makes a person from a name.
- Every person with an account and every department (while departments are on) gets a
  folder; others only when an admin makes one ("Map maken"), also inactive ones.
- Naming: `scan` everywhere in code (`BRIEVIE_SCAN_DIR`, `ScanFolderSettings`,
  `getScanFolder`); "inbox" is Te doen/Inbox.

### Rulings of the spec, as built

- **Remove after a verified import, no `verwerkt/` folder.** The file is removed only after
  the letter's transaction committed and the sealed original read back to the same SHA-256;
  a crash in between makes the next round remove it (the row is already `imported`, the
  client id `uuid5(workspace, path, sha256, mtime)` would answer the same letter).
- **A separate `intake` service** (same image, queue `intake`), the only one that mounts the
  share, so a stuck SMB mount cannot stall the pipeline and the worker never sees the share.
- `mislukt/` is never moved or removed by Brievie; a file put back is tried again (its old
  row moved with it to its `mislukt/` path).

### Rulings made while building

- **The `intake` service is locked down beyond the plan:** read-only root filesystem with a
  64 MB tmpfs on `/tmp` (the PDF check's answer file), `cap_drop: [ALL]`,
  `no-new-privileges`, and a network that reaches PostgreSQL only: the compose-only file's
  internal `db` network, and in the wrapper's file a new internal network `scan` that only
  `intake` and `postgres` join. A parser taken over by a crafted file cannot reach the
  internet. It keeps uid 10001 (it writes the `documents` volume, owned by 10001) and gets
  the share's group with `group_add` (`BRIEVIE_SCAN_GID`, default 100).
- **`COMPOSE_REVISION` stays 1.** The service is optional (off unless `BRIEVIE_SCAN_DIR` is
  set); raising the revision would refuse every 0.5.0 compose file on the new image. A
  compose user who keeps the old file has no `intake` service and the page says the server
  has no scan folder. Owner to confirm.
- **Every stop list includes `intake`:** `./brievie`'s `compose_stop` (restore and update),
  the update's start, `restore_install`'s `docker compose stop api worker intake keeper
  caddy` (it writes the database and the documents volume).
- **`intake_scanfile` follows its letter:** it has a key to `documents_document`, so it gets
  the restrictive visibility policies of every child table (a row without a letter stays
  visible); the job runs as the system, an admin's status page sees what they may.
- **The file is checked before the transaction** (`create_document_from_file(...,
  checked=...)`), so no transaction waits for the PDF check; the preset person is read
  again inside the letter's transaction (`PersonGoneError` → `mislukt/` with
  `person_gone`).
- **Paused folders are recorded but never read:** a department's files while departments
  are off get `seen` rows (size and time only) so the page can count them; they are taken
  as soon as departments are on again.
- **Logs hold codes, counts and document ids only;** the file's path is stored exactly in
  `ScanFile.relative_path` (to find it again) and shown nowhere; names on the page are
  BSN-masked. Audit rows: `workspace_setting_changed` with `scan_folder`,
  `scan_folder_per_person` (true/false) and `scan_folder_person` (added/removed); no name.
- **Endpoints** `getScanFolder`, `updateScanFolder`, `addScanFolder`, `removeScanFolder`:
  web session only, admins, closed on the public route. `suggested_name` (from the
  workspace's name) was added so the page can offer a name before one is stored.
- **The web page lives at `/w/<id>/instellingen/scanmap`** (Dutch like the other settings
  pages), file `routes/scan-folder.tsx`, linked from Instellingen for admins when the server
  has a scan folder.
- **Files Brievie writes on the share** (the reason file, the placeholder of a move, the
  probe, the claim) are 0600 (CodeQL): removing them needs rights on the folder only. On a
  plain Linux share the office cannot open a `.reden.txt` then; on a Synology the folder's
  inherited ACL decides. The Scanmap page lists every reason, so nothing is lost.
- **Proof in a container:** CI job `scan-folder-proof` runs the wrapper stack with a share
  owned by uid 20000 and group 100, a link to a file and a link to a folder outside it; a
  dropped PDF becomes a letter and leaves the share, nothing outside changes and both links
  stay.

### Final review of the branch (fresh reviewer, before the PR left draft)

Fixed, each with a test: a workspace folder is claimed with `.brievie-werkruimte` (the
workspace id, O_EXCL), so a name freed by a rename or a deleted workspace never lets another
workspace read the files left there (check `taken`); a long file name no longer blocks a
workspace (the name in `mislukt/` is cut to fit 255 bytes with its reason file, and an
error there is a refusal, not a crash); a name that is not UTF-8 is skipped and any error
stops one workspace's round only; a file the service may not read (mode 000, a hard link)
goes to `mislukt/` as `unreadable` and only taken or moved files count against the 20 per
round; an imported source whose letter was purged is left alone; a removal that fails is
tried again after an hour, not every minute; an imported row whose file is gone gets
`removed_at` (and is purged after 30 days); folder names are compared with `casefold()` in
the service as in the job. Left (minor): the check-then-unlink window of `remove_imported`
(a file swapped under the same name in that instant is removed; a rename-aside would close
it), rows under a previous folder name are not purged.

### Left for later

- A real Synology: whether a DSM ACL for `users` is honoured for gid 100 in a container,
  and whether the scanner's files can be removed by that group (SELFHOST 11b).
- "Post in deze map is privé" and a proposal mode per folder (spec S 3.2a), if asked.
- The pipeline's own parser isolation (its own uid or container) is still the follow-up of
  the PR #58 review; the `intake` service now checks scan-folder files without internet.

### Security review of PR #64 (2026-11-26)

An independent review found one high and five medium points; the owner ruled on each.

- **H1: a killed round no longer stops the scan folder.** `scan_folders` runs under a lock;
  a round of a worker that was killed stayed `doing` and held it for ever.
  `retry_stalled_intake_jobs` (queue `intake`, every 5 minutes, without that lock) gives
  stalled jobs back, as the pipeline and back-up queues do.
- **M1: one odd file never stops a round.** Device, inode, size and mtime are stored as
  signed 64-bit numbers (`scan_files.int8`: an unsigned 64-bit inode keeps its bits, an mtime
  past 2262 is clamped); each row is saved in its own savepoint; a path longer than the column
  is skipped. Skipped files are counted (`skipped_count`) and a round that breaks off sets the
  check to `failing`, so the page no longer says "De scanmap werkt." while nothing comes in.
- **M3, owner's ruling: a workspace's folder is a directory Brievie makes itself, or an
  existing directory that is empty** (a NAS's own `@eaDir`, `#recycle` and dot files aside).
  Anything else is never claimed, nothing is written in it, and the page says
  "Er bestaat al een map met deze naam en er staat iets in." The claim is checked before
  `mislukt/` or the probe file is made. A changed folder name is audited
  (`workspace_setting_changed`, `setting=scan_folder_name`, `value=changed`, never the name);
  linking a person or department to a folder is audited as before (`scan_folder_person`).
  This narrows spec S 3.2a ("an existing directory with exactly the expected name is
  adopted") for the workspace folder; inside a workspace's own claimed folder, an existing
  person's folder is still adopted and "Koppel aan" still links an unknown one.
- **M4: a round is bounded.** At most 500 candidates per folder and 2000 waiting rows per
  workspace are looked at (the rest is counted); a row is written only when it changed; a
  file that stays empty or keeps changing for an hour goes to `mislukt/` (`never_settled`);
  imports wait while 50 scan letters of the workspace are still being read.
- **M5: the compose-only file isolates `intake` as the wrapper's does:** its own internal
  network `scan` with PostgreSQL only (not the shared `db` network that carries the api), and
  its own secrets volume `secrets-intake` with the secret key (the api's: it serves no
  request), the app password and the master key, no back-up password. `init_secrets` fills
  it only when it is mounted, so a compose file without it (0.5.0) keeps working;
  `COMPOSE_REVISION` stays 1.
- **M2, accepted risk:** PDFium counts the pages of a file from the share inside the `intake`
  container, which holds the master key (to seal the original). A child taken over by a
  crafted PDF runs as the same uid. Cheap hardening done: the page-count child can open no
  new file at all (`RLIMIT_NOFILE` set to 0 after it read the file: open descriptors keep working, closing one
  makes no room for another),
  so it cannot read `/run/brievie/master_key` or open a socket; the parent was already not
  dumpable, so `/proc/<parent>/environ` is closed. It can still write to its answer file and
  use the memory it has. "No internet" is no barrier on its own: the share is writable.
  **Follow-up, before a business roll-out: the parser in its own container without keys and
  without network.**

## 2026-12-01: Index for the archive's kind and type

`list_archive_kind_type` measured 90-200 ms in the archive perf job. Same pattern as the
year index (PR #60): a partial index on `status = 'done'` over `workspace, kind,
document_type, -created_at, -id` with the policy's columns included, so the list walks it in
order and the policy reads the index alone. Only equality on plain columns, so the planner may
use it under row security. No perf limit changed; no new dependency.

## 2026-12: Brievie in two containers

Spec `docs/superpowers/specs/2026-12-01-twee-containers-design.md`, plan
`docs/superpowers/plans/2026-12-01-host-twee-containers.md`. Task 1: the process model,
proven in CI (job `two-proof`, `.github/scripts/two-check.sh proof`) before any Brievie
process runs in the new image.

- **New dependency: s6-overlay 3.2.3.2** (ISC licence), the process supervisor of the image
  `ghcr.io/stijnvandepol/brievie` (`deploy/Dockerfile.brievie`). Three release tarballs,
  each added by `ADD --checksum` (the spec said two: the architecture's tarball is picked
  by `TARGETARCH`, so both are pinned): `s6-overlay-noarch.tar.xz`
  `sha256:5379750ed30a84bbd2e2dd74847ba6b5bd29cd0b2e3ea2ec58049b57eb2eda12`,
  `s6-overlay-x86_64.tar.xz`
  `sha256:e6befcc96a437a3831386ecfc51808c5d3e939dc5fe3c02ae9284599e8aa2408`,
  `s6-overlay-aarch64.tar.xz`
  `sha256:b17f17a82e7a515c682a91edaf2ffdabb73f891981b6c1fd712115693a2f8b4c`.
  Unpacked with Python's `tarfile` (the image has no `xz`). Its `s6-overlay-suexec` ships
  setuid root; the bit is removed, as the container always starts as root, and the build
  fails if any setuid or setgid file is left in the unpacked tree.
- **Capabilities measured** (container: `CHOWN DAC_OVERRIDE FOWNER SETUID SETGID KILL`,
  `no-new-privileges`, read-only root): PID 1 (`s6-svscan`, root) `CapEff` = `CapPrm` =
  `00000000000000e0` (`KILL SETGID SETUID`), `CapBnd` = `00000000000000eb`, `CapInh` =
  `CapAmb` = 0, `NoNewPrivs` 1. Each service: its own uid and gid, `CapEff` = `CapPrm` = 0,
  `NoNewPrivs` 1. s6-overlay starts with the three; the fallback of S 3.6 (keep six) is not
  needed.
- **What differed from the spec.** (1) The bounding set stays the container's six:
  `PR_CAPBSET_DROP` needs `CAP_SETPCAP` (measured: `EPERM`). `no_new_privs`, which `entry`
  now sets itself, keeps every exec from regaining the three (S 3.6 corrected). (2)
  `s6-applyuidgid -G` also lists the primary gid among the supplementary groups; a process's
  groups are its gid plus the groups of S 3.3. (3) Services are listed in
  `/etc/s6-overlay/user-bundles.d/user/contents.d/`, not `s6-rc.d/user/`: s6-overlay writes
  into the latter at start, which fails on a read-only root. (4) The services' minute to stop
  is `S6_SERVICES_GRACETIME=60000`; `S6_KILL_GRACETIME` stays 3000. With the spec's
  `S6_KILL_GRACETIME=60000` every stop waited a full minute after the services were down
  (measured: `docker stop --time 30` ended in `SIGKILL`, exit 137). Later tasks: Docker's
  own stop grace (10 s by default) must then be raised for the worker to get its minute.
- **Rulings, confirmed by the owner on 2026-12-02 (O1 to O6 below):** O1, a new image
  `ghcr.io/stijnvandepol/brievie`; O6, PostgreSQL may restart a few times on the very first
  start.

### pgdata in brievie, read-only (plan T3, 2026-12-01)

The `brievie` service mounts PostgreSQL's data read-only (`pgdata:/var/lib/postgresql:ro`)
in the user's two-container file, one line more (40). The key step looks at it only to see
whether a database exists, as `init-secrets` does today: a database without a vault (and
without the back-up's settings) refuses `data_without_keys` and nothing is made, so there is
never a new master key over existing data. Without the mount the start refuses
`pgdata_not_mounted` (fail closed) with a Dutch sentence naming the line. Rejected: relying on
the documents and `backup-config/installation-id` alone, which misses a database whose
settings volume was lost. Cost: `brievie` can read PostgreSQL's files as root during the key
step (they hold no secret Brievie does not already have). Proven in `two-proof`
(`two-check.sh refusals`). The owner may still overrule this.

### No sockets for the parser (plan T5, 2026-12-01)

Every stranger's file (a web upload, a scan from the iPhone, the scan folder) is parsed by
one process, `parser` (uid 10006, no key, no group), over `/run/brievie/parser/parser.sock`
(`apps.parser`); Tesseract runs there too. The filter is `apps.common.nosocket` (standard
library `ctypes`, no new dependency): `no_new_privs`, then a classic-BPF seccomp program
that kills another architecture, refuses x32 numbers and answers `EPERM` for `socket`,
`connect`, `socketpair` and `io_uring_setup` (the server keeps `socket(AF_UNIX)`). Proven by
behaviour in the image on amd64 (`image`) and on a native arm64 runner
(`two-filter-arm64`), and in `two-proof` (`two-check.sh parser`).

- **O3 is "refuse"** (decided by the owner on 2026-12-02). On a kernel that refuses the
  filter the parser does not serve: an upload answers 503 `parser_unavailable`, a scan-folder
  file stays where it is, a letter stays "being read" (`PostponedError`, queued again by
  `requeue_abandoned_documents`), and the server admin's status page shows
  `parser_unavailable`. The other choice, not taken, is one line,
  `apps.parser.server.WITHOUT_FILTER = "uid_only"`: the parser then serves with the uid
  separation only (no key, but a network) and the page shows `parser_unfiltered`. A
  constant, not a setting: the parser's environment is exactly `PATH` and `LANG` (T3), and
  this is the owner's product decision, not each user's.
- **The key step goes on without the filter.** It reads only Brievie's own files, so on such
  a kernel `entry` says so in the log and continues; refusing would stop every install there.
- **Not as the plan wrote it.** (1) The arm64 proof runs natively, not under QEMU: qemu-user
  refuses `PR_SET_SECCOMP`, and the calls it makes are the host's. (2) The wire has one more
  byte: the server answers `TAKEN` (a child runs the request) or `REFUSED` (a header it will
  not run) before the file is sent, so a parser that is busy or gone
  (`ParserUnavailableError`, try again later) is told apart from one that failed on the file
  (`IsolationError`). `ParserUnavailableError` is deliberately no `IsolationError`. (3) The
  socket directory is `2750` (set-group-id), not `0750`, so the socket gets the group
  `parse`; `entry` makes it, as the supervisor keeps no `CAP_CHOWN`. (4) The parser's state
  is `/run/brievie/parser/state`, not `/run/brievie/state.parser`: the parser's uid cannot
  write `/run/brievie`. (5) The parser reads no setting: the file is bounded at 256 MiB and a
  header's time at an hour; the callers keep `BRIEVIE_MAX_UPLOAD_BYTES`.

### The services (plan T6, 2026-12-01)

The probes of T1 are gone; s6 starts `init` (one-shot: wait for PostgreSQL, then
`prepare_server` as today; T7 splits it), then `api`, `worker`, `intake`, `keeper`, `parser`,
`caddy` (after the api) and `publish` (after Caddy), each through `run-as <process>`.

- **The api's socket: the directory is the gate.** gunicorn chowns its unix socket to its own
  uid and gid right after the bind (`gunicorn.sock.UnixSocket.bind`), so a set-group-id
  directory cannot give the socket the group `web`, and the api cannot chgrp it to a group it
  is not in. So `/run/brievie/api` is `api:web 0750` (made by `entry`) and the socket is
  `0666` (`--umask 0o111`): the api and Caddy's group pass the directory, nobody else does.
  The spec's "socket `api:web 0660`" becomes this; what may connect is the same, and
  `routes-check.sh isolation-two` asserts it per uid.
- **"From Caddy" is a uid here, not an address.** The api trusts Caddy's `X-Brievie-*`
  headers only from Caddy (`apps.common.net.from_caddy`, review of PR #53 point 2); in the
  nine services that is Caddy's container address. Over a unix socket gunicorn gives no
  address (`REMOTE_ADDR` ""), so under layout `two` the api asks the kernel who is at the
  other end of the connection (`SO_PEERCRED`) and believes the headers only from Caddy's
  uid (`ids.CADDY`); anything else, a TCP socket, another uid or a kernel that cannot say,
  is the most restricted route, as before. Stricter than an address, and the classification
  itself (Caddyfile, fail closed) is unchanged.
- **The fixed values are `entry`'s, not the run scripts'.** The run scripts cannot see the
  user's settings (s6 has only `PATH` and `S6_*`), and the scan group must be known where the
  groups are set (`become`). So `entry.FIXED_VALUES` holds the literal values of the
  nine-service file per process (`DATABASE_*_URL`, `BRIEVIE_PROXY_COUNT`,
  `BRIEVIE_BEHIND_CADDY`, `BRIEVIE_COMPOSE_INSTALL` for the api alone, Caddy's ports,
  upstream and data directories, `publish`'s places), `entry.DEFAULTS` the `${X:-default}`
  values where Django's own default differs or the process is no Django (the HSTS `0`,
  Caddy's limits and trusted proxies; a test compares every default with the nine-service
  file), and `derived_environment` the public name Caddy matches and intake's
  `BRIEVIE_SCAN_GID`. All of it is in the process's environment file and in
  `allowed_names`, so `two-check.sh` checks every name a running process holds. The run
  scripts keep a umask, a working directory and the command line.
- **Caddy's admin endpoint is off** in this form (`admin {$BRIEVIE_CADDY_ADMIN:localhost:2019}`,
  `off` here): in one container every uid could otherwise reach `localhost:2019` and replace
  the route rules. The proxy image keeps Caddy's default. A fourth placeholder beside the
  plan's three.
- **init keeps the back-up role's database password** (`backup_db_password`, S 3.4 changed).
  `prepare_server` sets the password of `brievie_backup` (roles of the stock postgres image
  are made by `init`), and the role's password must come from somewhere; `init` already holds
  the superuser's password, so it gains no right by it. It still has no restic password and
  no remote destination secret. Plan T7 may move the role step and take it away again.
- **intake runs only with a scan folder, and only with a real group.** `become` starts it
  when `/scan` is a mount point (compared by device with `/`, without looking inside: the
  share is closed to root without `DAC_OVERRIDE`), with `BRIEVIE_SCAN_GID` (default 100) as
  an extra group. Not digits, 0, or any uid or gid of Brievie's own (`web` would open the
  api's socket) is refused with a Dutch sentence and intake idles. Under `BRIEVIE_LAYOUT=two`
  `BRIEVIE_BACKUP_DIR_SET` and `BRIEVIE_SCAN_DIR_SET` are the mount points
  (`apps.common.mountpoint`), never a variable.
- **The settings copy is `entry`'s in this form.** `prepare_server` wrote it at the end as the
  old single uid; `init` (10007) may not write the keeper's back-up config (`0700`). `entry`
  writes it as root after the gate and the ownership pass, `0600` for the keeper
  (`write_settings_copy`), and `prepare_server` leaves it under layout `two`
  (`runtime.settings_copy_store`). A copy that cannot be written starts no service.
- **The image owns the mount points** with T4's owners and modes, so a fresh named volume
  starts right before the ownership pass ever runs.
- **`stop_grace_period: 70s`** in the user's file (41 lines now): Docker's 10 s would kill the
  worker and keeper inside their minute (T1). `S6_CMD_WAIT_FOR_SERVICES_MAXTIME=0`: the
  migrations may take longer than any fixed limit.
- **Not done here:** the fallback volume `update-backup` at `/update-backup` for the
  emergency back-up of an update (the back-up code still expects it at `/backup`); it is
  used only by an update, which is T7's phase `backup` and job `two-update`.

### `init` in phases and the emergency back-up as the keeper (plan T7, 2026-12-01)

**What the back-up uses while the database is frozen** (read before building, as the plan's
first step asks; `runtime._backup`, `backup.services.run_update_safety`,
`run_update_fallback`, `perform_run`):

- the `BackupRun` rows (the back-up's own, and the check run of `restic check`): written
  through Django's default connection. In the keeper that is the **app role**
  (`DATABASE_URL`, `app_password`); the freeze makes every new session read-only, so the
  phase gets `BRIEVIE_INIT_WRITABLE=true` (its sessions set
  `default_transaction_read_only=off`) for that one invocation, never in its environment
  file. The back-up lock is an advisory lock on the same connection.
- the dump: `pg_dump` as the **back-up role** (`DATABASE_BACKUP_URL`, `backup_db_password`,
  read-only by nature, so the freeze does not stop it);
- the repository: restic with **`backup_password`**, and for a remote destination the
  keeper's own S3 or REST settings;
- the files: the documents tree (group `data`), the CA copy (group `authority`) and the back-up
  config (its own), the back-up folder (owner 10001) or the volume `update-backup`.

So the keeper's four files (`secret_key`, `app_password`, `backup_db_password`,
`backup_password`) are enough: **S 3.4 does not change.** What the keeper cannot do is read
or change the freeze (no superuser password): it reads the migrating mark as any session sees
it (`current_setting('brievie.migrating', true)`, set by `ALTER DATABASE`), and when its
phase fails `entry` runs `prepare_server --phase check --thaw` as `init`.

**Rulings made while building:**

- **One word in `/run/brievie/state`** (`apps.installer.state`): `outcome:<fresh|same|update|adopt>`
  after the check, `ready` after the migrations, `refused:<code>`, `failed:<step>`; `write`
  refuses anything but such a word, so no value or path can land there. `entry` empties the
  file and gives it to `init` before the check; both of `init`'s phases write it **in place**
  (the file keeps its owner); the keeper only reads it, no service can write it. The services
  and the health check wait for `ready` (it was `ok`); a hostname refusal is
  `refused:hostname`.
- **No `idle` longrun.** The plan's idle service is not needed: the one-shot `init-migrate`
  (the renamed `init`) runs only on an outcome and otherwise ends at once with 1, so no
  service that depends on it starts, and s6-overlay with no `CMD` and
  `S6_BEHAVIOUR_IF_STAGE2_FAILS=0` keeps the container up by itself. It never sleeps: a
  one-shot that does would hold s6 and `docker stop` up (T6's open point). `two-update`
  measures restart count 0, unhealthy, and the stop of an idle container.
- **The check runs with the group `data` added, for that one call.** The space an update needs
  counts the documents tree when the back-up goes to the fallback volume; `init` has no group,
  and `os.walk` silently counts an unreadable tree as 0, which would let `no_space` pass a
  full disk. The nine-service `init` read the tree through its `:ro` mount; here `init` (a
  short-lived process that already owns the schema) can for the length of the check. Accepted
  rather than walking the tree as root on every start.
- **The back-up folder's own preparation (`BRIEVIE_BACKUP_AUTO_INIT`) is the keeper's phase's
  first step**: `init` has no restic password and may not write `/backup`. `entry` runs the
  keeper's phase for an update or an adoption, and on a plain start only when that setting is
  on (it then makes no back-up). In `init`'s phases `auto_init` and `backup` do nothing.
- **`migrate` finds this update's back-up by its label** (`earlier_backup`): the run's id cannot
  travel through the state file. Without one it does not migrate: it thaws (nothing migrated
  yet) or, while the mark stands, stays frozen and asks for a restore. `--thaw` never lifts the
  freeze while the mark stands. So the phases make one call more than one run (the lookup).
- **The fallback volume `update-backup` is at `/update-backup`** in this form;
  `safepaths.require_backup_mount` accepts that text beside `/backup`, and it is one of the
  production volumes a restore output folder stays clear of. The keeper's phase points
  `BRIEVIE_BACKUP_MOUNT` there only in the fallback branch (the volume is always a mount, so a
  global setting would read as a back-up folder). A restore from it is T8's.
- **`update-releases.py --layout two`** adds a release between the good and the failing one
  whose migration sleeps for minutes, so `two-update` can stop the container while it
  migrates and prove the resume on the first back-up.
- **The owners proof (`two-check.sh owners`) runs beside a PostgreSQL**: the check needs one
  before the ownership pass.

### Restore and one-off commands (plan T8, 2026-12-01)

- **The third line is `docker compose up -d`, not `docker compose start brievie`** (spec
  S 7.6 follows). On a new machine there is no container to start; on the way back after a
  failed update `start` would run the container of the failed version again, where `up -d`
  makes it anew from the old number in the file.
- **`restore_commands` keeps its label.** The plan's `restore_commands(layout)` would drop the
  run name the way back needs (`pre-update-X.Y.Z`); it is `restore_commands(label, backup_dir,
  layout=...)`. In the two-container form the line needs no mount: without a destination of the
  user's the restore reads `/update-backup` itself
  (`restore_runtime.use_update_backup_without_destination`), where plan T7's update makes its
  back-up. With a folder or an address of the user's, the update's back-up is there too.
- **A restore never races a running or half-done start.** It refuses while any session of the
  app, back-up or owner role, or of the superuser (T7's check phase, a migration still running),
  is on Brievie's database. The printed lines stop `brievie` first; a migration that failed
  halfway leaves the database frozen with no session, and the restore drops and remakes the
  database (the freeze goes with it).
- **One-off commands are a closed list** (`apps.installer.oneoff`): `restore_install`,
  `manage <command>`, `ownership [--legacy]`, `import-keys <file>`; anything else runs nothing
  (exit 2). Each runs as a child of `entry` (root, the six capabilities, as `admin` had), with
  the old `admin` service's environment and every key file read from `/vault`; the owners of
  the volumes are set afterwards (after a restore every tree is walked, also below a root that
  already looks right: the restore makes Caddy's authority chain as root). `ownership --legacy`
  is not undone afterwards.
- **`import-keys` is the key step, not a command after it.** The plain key step on an empty
  vault would make a master key first and the sheet's would then be refused as different.
- **The restore stages on `/run/restore`** (the one-off container's tmpfs) in this form: `/out`
  is on the read-only root there and holds the mount of PostgreSQL's password.
  `safepaths.out_dir_rule` accepts exactly these two paths. The installation id is read from
  `/vault`.
- **Found by CI on the read-only root.** A one-off's `HOME` is `/tmp` (restic's cache; the
  services have no `HOME` and restic falls back to `/tmp` as well). `restic restore` sets the
  metadata of `/data` too, the image's read-only root above the three volumes, and exits 1 with
  `ignoring error for /data: lchown /data: read-only file system`: exactly that exit is no
  failure when every line of its output is such an error for a parent of a restored folder (or
  restic's count of errors); any other line still fails the restore
  (`restore.only_read_only_parents`). The restore itself gives Caddy's volume to Caddy
  (`restore.settle_caddy_volume`) before it says it succeeded, so an interrupted one-off leaves
  nothing that the next start's ownership step (which skips a root that looks right) would miss.

### Moving a nine-service install, and the old key copies (plan T9, 2026-12-01)

- **The moving variant** (`deploy/brievie/docker-compose.move.yml`) is the user's file plus
  four lines that mount `secrets-api`, `-keeper`, `-init` and `-intake` at
  `/legacy-keys/<role>`, and their four names; `tests/test_two_move_file.py` holds it equal to
  the user's file otherwise.
- **The wipe (`apps.installer.legacy_keys`) comes last** in a start: after the gate, the
  emergency back-up and the ownership pass, never on a refusal, never in a one-off. It runs only
  when `entry` itself sees all eight vault files as regular, non-empty files (by name; the key
  step's `ok` alone is not taken for it). It removes regular files and links (unlinked, never
  followed) whose name is in `VAULT_NAMES`, **and the old `init-secrets`' own temporary files**
  (`.<name>.tmp-<16 hex>`, which hold a key when a write was interrupted); anything else stays,
  and a directory with such a name keeps the marker away. A role directory counts only when it
  is a mount point. A wipe that fails is said by its errno and tried at the next start; it never
  stops the start (an exit would make `restart: unless-stopped` run the gate again and again).
- **The marker `/vault/legacy-wiped`** is written when all four were mounted and hold no key;
  `entry` publishes it at every start as `/run/brievie/flags/legacy-wiped` (`0644`, empty).
  **It goes again when the old form ran since**: the old `init-secrets` gives the vault to 10001
  at every start and fills the role volumes again, so before the key step gives the vault back
  to root, a vault directory not owned by root drops the marker. Without it, going back to the
  old file and then moving with the plain file would leave copies the admin is not told about.
- **An adoption is marked at once** (outcome `adopt`, complete vault): its data come from a
  `./brievie` install, which kept its keys in `deploy/.env` and never had role volumes, so it
  has nothing to wipe; without this its admin would be told about copies that never existed, for
  ever (the update history of a wrapper install holds versions before 0.6.0). A nine-service
  install always has a recorded version, so its move is an `update`.
- **The admin check `old_key_copies`** (warning, on the page "Van buiten bereikbaar"; the web
  holds its sentence as for every check there) shows in the two-container form while the flag is
  absent and `ServerUpdate.from_version` holds a version before 0.6.0
  (`status.FIRST_TWO_CONTAINER_VERSION`). A server that began in two containers is never told.
- **`update-releases.py --layout two`:** the slow release's `min_upgrade_from` is the installed
  one, so `two-switch` stops a move from the nine-service form while it migrates (spec S 7.5,
  "after the re-own but before a migration finished"); `two-update` is unchanged by it (it
  reaches the slow release from the good one, and the failing one stays a jump too large).

### Moving a `./brievie` install (plan T10, 2026-12-01)

- **`./brievie move` asks the keeper, not the screen.** "A back-up of the last 24 hours" is
  `manage.py backup_status --recent-hours 24`, one machine line `recent_backup=yes|no`
  (`services.succeeded_within`): a succeeded back-up, never a check and never an update's
  emergency copy (`destination_kind` `update`), by its end, and not one dated in the future.
  Any other answer, a failing call or a stopped keeper refuses; nothing is written.
- **The ready file is the user's file with the marked lines filled in**, line by line from
  `deploy/brievie/docker-compose.yml`: the project's name (`COMPOSE_PROJECT_NAME`, else
  `brievie`: another name would get new, empty volumes), the host name, both ports, the
  back-up and scan folders, the scan group, and one added line
  `BRIEVIE_ADOPT_VERSION: "X.Y.Z"` (a pasted file has no `${...}`, so the adoption's version
  cannot come from the shell; once recorded the gate no longer reads it). Each value is
  checked first (a bare name, ports 1-65535, a full path without `:`, quote, `$` or `#`,
  a numeric group) and a value that cannot be written as it is refuses the move. The version
  of the file must equal the running one, or the data would be adopted as another version.
- **Nothing of `deploy/.env` that is secret goes in, and no remote destination either.** The
  keys reach the vault by `import-keys` from the file. `BRIEVIE_BACKUP_REPOSITORY` can hold a
  password in its address, so it is not copied; every other setting the file does not carry is
  named (never its value) for the user to add by hand.
- **`./brievie stop` is new** (spec S 7.4 step 2 names it; the wrapper had none): `compose down`
  without `--volumes`. After the move `./brievie start` and `stop` refuse by themselves: the
  containers then belong to another folder (`check_ownership`).
- **The end of the wrapper is said on stderr** at `start` and `update` (one line), so the
  last lines of a start stay the address, the back-up and the sheet. `update` refuses a
  version whose tag has no `deploy/docker-compose.yml` right after the plan, before the typed
  word, the build or the marker.

### The two-container form becomes the way to install (plan T12, 2026-12-02)

From 0.6.0 `docs/SELFHOST.md` section 24 shows the two-container file
(`deploy/brievie/docker-compose.yml`) as the install, section 24a the move from both older
forms, and README, `docs/SPEC.md` S 11, `docs/PRIVACY.md` and the changelog follow.

**The accepted risks (spec S 12, word for word):**

1. The vault lives in a container with a network and a root process (S 3.7).
2. Process boundaries are Linux users, not containers; `/tmp` and the network namespace
   are shared (S 4).
3. The intake process can reach the internet (S 4).
4. The keeper can change or remove sealed page files, not read them (S 3.3).
5. Every process can reach PostgreSQL's port; the passwords are what protects it (S 4).
6. PostgreSQL restarts a few times on the very first start (S 3.8).

**The owner's questions O1 to O6.** The owner decided all six on 2026-12-02, each as the
recommended answer of the spec, so what is built stays as it is.

- **O1, image name** (decided by the owner on 2026-12-02): a new package
  `ghcr.io/stijnvandepol/brievie`, made public once by the owner. Not `brievie-backend` with
  another entrypoint: the old files rely on that image's `USER` and default command.
- **O2, the keeper and the documents** (decided by the owner on 2026-12-02): accepted that
  the keeper can change or remove sealed page files but not read them (risk 4). The other
  choice, one uid for api, worker and intake with a read-only group for the keeper, is not
  built.
- **O3, a kernel without seccomp filters** (decided by the owner on 2026-12-02): refuse to
  parse. One constant, `apps.parser.server.WITHOUT_FILTER = "refuse"`; the other answer is
  `"uid_only"` (plan T5 above). The spec recommended it only if a Synology test shows the
  filter works; that test is still to be done (Niet getest: nobody has tried the filter on a
  Synology kernel yet).
- **O4, how long the old form lives** (decided by the owner on 2026-12-02): `./brievie` and
  the nine-service file are removed one release later (0.7.0), plan T14.
- **O5, a strict variant for offices** (decided by the owner on 2026-12-02): later and
  optional (the parser or intake as a third container); not in 0.6.0.
- **O6, the first start of PostgreSQL** (decided by the owner on 2026-12-02): the few
  restarts are accepted (risk 6); no line that makes it wait.

**What T1 measured** (above, "Brievie in two containers"): PID 1 keeps `KILL SETGID SETUID`
(`CapEff` = `CapPrm` = `e0`), the bounding set stays the container's six (`eb`) because
dropping it needs `CAP_SETPCAP`, and `no_new_privs` keeps every exec from regaining the three;
each service has its own uid and gid and no capability; `docker stop` takes seconds with
`S6_SERVICES_GRACETIME=60000` and `S6_KILL_GRACETIME=3000`, and the user's file has
`stop_grace_period: 70s`.

**The uids** (spec S 3.3, `deploy/brievie/ids`, `apps.common.ids`): `keeper` 10001, `api`
10002, `worker` 10003, `intake` 10004, `caddy` and `publish` 10005, `parser` 10006, `init`
10007; groups `data` 10010, `web` 10011, `parse` 10012, `authority` 10013; PostgreSQL 999.
**The keeper keeps 10001** because what carries that number lies outside Brievie's volumes:
the user's back-up folder, the files of a remote back-up's secrets and the scan share's group.
Brievie can re-own its own volumes, not a NAS share, an SMB or NFS mount or a USB disk, and
SELFHOST has always told users "owner uid 10001". So that sentence stays true, and the
documents volume (Brievie's own) is the one that changes owner (to `api:data`).

**The legacy period.** In 0.6.0 `./brievie` and the nine-service file still work with the same
code and CI jobs, and get no new feature; `./brievie start` and `update` say they end. The
release after removes them (plan T14, after O4).

**Rulings of the docs.**

- The fenced block in SELFHOST equals `deploy/brievie/docker-compose.yml` but for the version
  (`tests/test_two_compose_file.py`, as the spec's block): the page names 0.6.0, the first
  release with the image, while the file keeps the backend's version until the release bumps
  it. The moving variant's four lines and the move's commands (`--remove-orphans` both ways,
  `ownership --legacy`, `docker volume rm` of the four old volumes, `./brievie move`) are held by
  `tests/test_two_move_file.py`; every paragraph of sections 24 and 24a that names Synology,
  Portainer, Unraid or Container Manager says "Niet getest".
- The 0.6.0 changelog lines stand under `[Onuitgebracht]`: the newest released heading must
  equal `pyproject.toml` (`test_version.py`, `release-check.py`), and the version is bumped by
  the release, not here.
- The new section is numbered 24a, so every pointer to sections 21, 24 and 25 (wrapper,
  `.env.example`, changelog) stays right. The nine-service text stays in section 24 as a labelled
  legacy part: its restore lines are still tested against SELFHOST.
- External access stays the user's own tool (VPN, tunnel, proxy), outside Brievie; the move
  leaves it as it is, and SPEC S 11 no longer lists `cloudflared` as a Brievie container.
- The secret files of a remote back-up in this form (a host folder mounted read-only at
  `/run/backup-secrets`, `..._FILE` under `environment:`) are documented but not proven in CI.
- The two-container file is not yet attached to a release as an asset (the release workflow
  attaches the nine-service file); SELFHOST points to the file at the release's tag. The image
  is published as `ghcr.io/<owner>/brievie:X.Y.Z`, never `latest` (plan T11), and SELFHOST says
  so; a manual run of the release workflow (`workflow_dispatch`) proves its scan before the
  first tag.

### Review fixes of PR #74 (two containers, 2026-12-02)

Two security reviews of PR #74 (runtime isolation; lifecycle and supply chain) found four
medium and twelve low findings. What was decided, finding by finding:

- **The parser runs one child at a time, and is undumpable** (runtime M1). The parser and
  its children share uid 10006. An exec makes a process dumpable again, so a second child
  (a Python child until its own `prctl`, Tesseract always) is a sibling whose
  `/proc/<pid>/fd/0` holds another member's letter; read-level ptrace access is all that
  needs, and Yama does not restrict it. No construction with two children closes that, so
  `MAX_CHILDREN` is 1. The server makes itself undumpable before it binds (its descriptors
  hold every request's files), `parsers.set_limits` makes each Python child undumpable
  before it reads, and both filter modes refuse `ptrace`, `process_vm_readv`,
  `process_vm_writev` and `pidfd_getfd` (numbers from Linux v6.12's `syscall_64.tbl` and
  `asm-generic/unistd.h`; the selftest calls each by number with arguments that fail with
  another error unfiltered). The cost is throughput: a second request waits up to
  `client.QUEUE_WAIT` (120 s) behind the first, then is "busy" (an upload is refused, a scan
  is retried by the pipeline).
- **The parser kills a child by its pid, not only its group** (runtime M2). The child is a
  process group leader, not a session leader, so it may `setpgid` itself into its parent's
  group; `killpg` then finds no group and the child outlives its timeout, holding the one
  slot. `_kill` now sends `SIGKILL` to the pid, then the group, on every path before the
  child is reaped; after `waitpid` reaped it only the group (the pid may be another
  process's by then). The child cannot fork (`RLIMIT_NPROC` 0), so its pid is all of it.
- **A version only `./brievie update` wrote is taken over, in the two-container form**
  (lifecycle M1). SELFHOST 24a has every wrapper user run `./brievie update` first; that
  writes a `ServerUpdate` row and never `updates_installedversion` (only `prepare_server`
  writes that). The gate read the row's target as installed, so the move was `same`: no
  `pre-adopt` back-up, and no adoption mark, so `old_key_copies` stayed for ever.
  `prepare.read_state` now says whether the version was recorded; on layout `two` a derived
  one with data is an adoption (`BRIEVIE_ADOPT_VERSION` equal to the image), and the derived
  version still judges the downgrade and the jump. The nine-service `init` is unchanged. A
  wrapper-made back-up restored on the two-container form is therefore an adoption too, as
  one without any update row already was. CI: `two-adopt` now installs a throwaway release,
  runs `./brievie update` to the next, moves, and asserts `pre-adopt-<next>` and an empty
  `_legacy_codes`; `update-releases.py` bumps the image line of the two-container files so
  `move` accepts the updated install.
- **A failed first move prints the old file's way back** (lifecycle M2). After a migration
  fails halfway, `way_back` printed the two-container restore "with the previous version";
  for data of a version before `gate.FIRST_TWO_CONTAINER_VERSION` (0.6.0, moved here from
  `apps.access.status`, which keeps the name) no two-container image of that version
  exists, so the line could not be typed. Such data now gets the old form's way back,
  `prepare.old_form_way_back`: with the new file `stop brievie` and `run --rm brievie
  ownership --legacy` (the move had given the trees to the new users), then with the old
  file the old `admin` restore of `pre-update-X.Y.Z` from `update-backup` and `up -d
  --remove-orphans`. SELFHOST 24a holds the same lines (a test compares them). The version
  is the criterion because it is what decides whether a two-container image exists; in CI
  every throwaway release is 0.5.x, so `two-update` (two to two) now prints the old form's
  lines too, which only it can reach. CI: `update-releases.py --layout two` adds a
  `broken` release (the failing code, reachable from the installed one) and `two-switch`
  moves into it from the nine-service form, finds every printed line in the log and types
  them.
- **`entry` sets `no_new_privs` first** (runtime L4). It was set only inside
  `drop_capabilities`, after `prepare_server --phase check` (uid `init`) and `--phase
  backup` (the keeper) had run; a compose file without `no-new-privileges` (a NAS interface
  that drops the line) left those two without it. `main` now sets it right after reading a
  one-off's words, before the revision check; a refusal of the kernel starts nothing.
- **The layout of every process comes from the image** (runtime L5). `fixed_environment`
  copied `BRIEVIE_LAYOUT` and `BRIEVIE_IN_CONTAINER` from the container's environment, so a
  pasted `BRIEVIE_LAYOUT: services` started the two-container form with the api, the worker
  and intake parsing a stranger's file in a child of their own again. Both are now written
  with the image's values (`entry.IMAGE_VALUES`, and `oneoff.FIXED` for a one-off); the
  parser gets neither, as before.
- **What the api reads from the parser's directory** (runtime L3). The parser owns
  `/run/brievie/parser`, so a child taken over by a file could unlink `parser.sock` (the
  server listened on, and nobody reached, a name that was gone) or put a link to a key the
  api may read at `state`. `client.state` now opens without following a link, needs a
  regular file of the parser's uid and returns only `ready`, `unfiltered` or `unavailable`
  (else ""); the server compares its socket's name with what it bound on every turn of its
  loop and stops when it changed, so s6 starts it again and it binds anew (a start removes
  whatever but a directory stands at the name, so a planted file cannot stop that).
- **Own temporary places, and both tmpfs mounts bounded** (runtime L1). No service had a
  `HOME`, so restic's cache was `/tmp/.cache/restic` in the one `/tmp` (1777) every uid
  writes, where any uid could make the directory first; and neither tmpfs had a size, so a
  parser child taken over by a file could fill memory. `entry` now makes
  `/run/brievie/keeper-home` (keeper, `0700`; the keeper's fixed `HOME`) and
  `/run/brievie/parser-tmp` (parser, `0700`; the parser's `tempfile` directory), and both
  two-container files mount `/run` with `size=2g` and `/tmp` with `size=512m` (uploads are at
  most 32 MB each; restic's cache, now under `/run`, is the largest user). Accepted: a
  hijacked parser child can still write the shared `/tmp` up to its size until the container
  restarts, which can refuse uploads in the meantime; only a separate `/tmp` per uid would
  close that, a change of the image's mounts beyond this review.
- **Every local source address is public, not only 127.0.0.1** (runtime L2). The spec and
  `isolation-two` covered `https://127.0.0.1:8443` only; a process inside the container that
  connected from `127.0.0.2`, `::1` or the container's own address was not in the trusted
  list and so became private (home), and with `BRIEVIE_TRUSTED_PROXIES` set to the user's
  proxy even 127.0.0.1 did. `entry` now derives `BRIEVIE_LOCAL_ADDRESSES` for Caddy
  (`127.0.0.0/8 ::1/128` plus the container's own addresses from `/proc/net/fib_trie` and
  `/proc/net/if_inet6`, read at the start; the container cannot set it) and the Caddyfile's
  `@local` (after `@direct`, default `127.0.0.0/8` for the nine-service Caddy) sets the route
  public with `via proxy`, as for 127.0.0.1. `isolation-two` tries each source, and
  `two-stack` repeats it with `BRIEVIE_TRUSTED_PROXIES` set. Accepted: a process that goes out
  through the host to a published port arrives from Docker's gateway, like a home device may,
  and stays private; an address added to the container after the start (`docker network
  connect`) counts from the next start.
- **The wipe refuses a role directory that is the vault** (lifecycle L1). SELFHOST 24a has
  the user add four volume lines by hand; one wrong line (`- secrets:/legacy-keys/api`)
  mounts the vault a second time, and the wipe would remove all eight keys from the only
  vault (the next start then refuses `data_without_keys`). `legacy_keys.wipe` now compares
  device and inode of the vault with every mounted role directory first and raises before
  anything is emptied; `entry` says one line and tries again at the next start.
- **The space check never counts an unreadable documents root as empty** (lifecycle L7).
  `ownership --legacy` wrote the documents' directories `0700` (stricter than the old form,
  whose `storage.py` made them by the umask, `0755`), so a later move's check, as `init`,
  could not list the root; `os.walk` swallowed the error and `_tree_bytes` returned 0, which
  could let an update start on a disk that cannot hold its back-up. The legacy directories
  are `0755` again (files stay `0600`, all sealed), and a root that cannot be listed now
  raises: the check says so and stops (`failed:check`, nothing changed). A subdirectory that
  cannot be read (a disk's `lost+found`) still counts as empty.
- **`./brievie move` quotes the name and refuses a folder it cannot print** (lifecycle L6).
  The project's name is written as `name: "<name>"`: a valid name of digits only (2024) was a
  number in YAML. The printed steps hold the install's folder in double quotes and in `-v`;
  a folder with `$`, a backquote, `"`, `:` or `#` (outside the set `move` already allows for
  the back-up and scan folders) is refused before anything is written.
- **`entry` idles instead of exiting** (lifecycle L3). A refusal already left the supervisor
  up with no service, but a capability that could not be dropped (after the check, the
  emergency back-up and the ownership pass) and any unexpected error ended `entry` with 1;
  with `restart: unless-stopped` that looped, each round making another `pre-update` back-up
  while the database stayed frozen. Now such a start writes `failed:capabilities` or
  `failed:entry` and PID 1 waits (`entry.idle_forever`, which ends on `SIGTERM`) without
  ever starting s6 with capabilities it should not have. A one-off command still ends with
  its code.
- **No version tag before all three images are out** (lifecycle L2). Each publish job tagged
  its own digest with the version as soon as it was scanned, so a failing `publish-brievie`
  (its registry scan, a build on QEMU) left `brievie-backend:X.Y.Z` and `brievie-proxy:X.Y.Z`
  public and tagged without `brievie:X.Y.Z` or a GitHub release, and a re-run moved those
  tags to new digests. The publish jobs now only push and scan by digest (rights `contents:
  read`, `packages: write`); the new job `publish-tags`, which needs all three, tags each
  digest, reads the tag back against it and attests it (the only job with `id-token` and
  `attestations`), and `release` needs it. Unchanged and recorded before: the release attaches
  only the nine-service compose file.
- **The wrapper's move has a written way back** (lifecycle L4). After the first start of the
  new file the documents belong to `10002:10010`, so `./brievie start` refuses (its
  containers' check) or, with the new containers removed, the old api cannot read a page.
  SELFHOST 24a now writes the four lines (`stop brievie`, `run --rm brievie ownership
  --legacy`, `down`, `./brievie start`; never `-v`) and `two-adopt` types them after the
  move and checks the old server answers with the same pages.
- **Ruling: the key step runs without the socket filter where the kernel has none** (spec
  S 3.7). The spec promised "enforced by the kernel"; the code (`entry.key_step`) runs the
  key step without the filter when the kernel refuses it, and says so once. The spec now says
  what the code does, and the code stays: the key step runs only Brievie's own
  `init_secrets` on the vault and opens no socket, so the filter is depth there; refusing
  would leave a server on such a kernel unable to start at all. The parser, which parses a
  stranger's file, keeps refusing without the filter (`WITHOUT_FILTER = "refuse"`, O3), so
  there only reading stops, and the status page says it.
- **Accepted: a restore typed during the ownership pass** (lifecycle L5). `restore_install`
  refuses while any role or the superuser holds a database session; during `entry`'s
  ownership pass (minutes on a large tree) nobody does, so a `restore_install --replace`
  typed then without `docker compose stop brievie` runs beside the pass, and `init-migrate`
  follows on a database being replaced. The documented three lines start with `stop`, so this
  needs a user who skips it. A mark in `/run` is invisible to the one-off container, and a
  mark in the database or a volume stays after a power cut and would then block the very
  restore that is the way out. (Corrected after the re-review of PR #87:) a database session
  held for the length of the pass does not have that flaw: `restore_install` already refuses
  while any of `session_roles` holds one, and a session ends with its process, so a power cut
  leaves nothing behind. That is the known cheap guard. It is not built yet because `entry`
  (PID 1) holds no database password by design: the holder would be another child as `init`
  (a phase that connects as one of `session_roles` and waits on its stdin), started before
  the pass and ended after it, and the start must go on when it cannot connect. Until then
  the documented `stop` is the guard.
- **CLAUDE.md now says what the code does**: the restore and `placement.secure_vault` also
  hand trees to their owners (not only `apps.installer.ownership`), and in the two-container
  form the key step comes before the gate (it gives the vault to root and writes
  PostgreSQL's password; the gate comes before any other change).
- **`ownership --legacy` gives Caddy's data back to root** (found by CI while proving
  lifecycle M2). After the old form's way back, the old Caddy (root) and the old `admin`
  restore of the authority write root-owned files into `caddy-data`, while its root still
  belonged to uid 10005 from the move; the next move's ownership pass skipped that root as
  already right, and the new Caddy could not read its own CA. The legacy plan now sets
  `caddy-data` to `0:0 0700` (files keep their modes), so a later move walks the tree again.
- **`./brievie update` checks the new version out with umask 022** (found by CI while
  proving lifecycle L4). The wrapper runs with umask 077, so the files its checkout changed
  were `0600`; the update itself builds from `git archive` and was fine, but a later
  `./brievie start` (the way back to `./brievie`) rebuilt the image from the working tree,
  and the api could not read `/app/pyproject.toml` (health 500). The checkout now runs in a
  subshell with umask 022.


### Fixes of the re-review of PR #87 (two containers, 2026-12-02)

- **A directory at the parser's socket name no longer stops the parser** (N2). A hijacked
  child could `unlink` `parser.sock` and `mkdir` it; every later start failed to bind while
  the state still said `ready`. `_listen` now renames whatever directory is there aside (that
  works whatever it holds) and removes it without following a link; a bind that still fails
  writes `unavailable`, logs one line and exits after a minute, so s6 tries again instead of
  a failing start every second.
- **A parser child can no longer outlive its server** (N1). Child and server share uid
  `parser`, so a hijacked child could `kill(getppid(), SIGKILL)` (or `SIGSTOP`), survive as
  an orphan of PID 1 and look into every later request's child from `/proc`. Four layers:
  (1) the sweep, which carries the guarantee: the parser's run script runs
  `deploy/brievie/parser-sweep` as root before `run-as`, which ends every other process of
  the parser's uid (any of its four uids; a zombie counts as gone) and does not start the
  server while one remains (`apps.parser.sweep`); (2) the children's filter (`all`) refuses
  `kill`, `tkill`, `tgkill`, `rt_sigqueueinfo`, `rt_tgsigqueueinfo` and `pidfd_send_signal`
  whatever pid they name, and both modes refuse `prlimit64` on another pid (it checks uid and
  gid only, so `RLIMIT_CPU` 0 would end the server; pid 0 stays allowed for `setrlimit`) and
  `fcntl` `F_SETOWN`/`F_SETOWN_EX` (a descriptor's SIGIO, with `F_SETSIG` any signal, to
  another process). Numbers checked against Linux v6.12's `syscall_64.tbl` and
  `asm-generic/unistd.h`; the selftest also goes through Python's wrappers, so a wrong table
  number would show. Ruling on "both modes": the kill family is refused in `all` only, as the
  server (`unix_only`) kills its own children; its children run both programs. (3) Children
  are undumpable before they handle data: `parsers.py` sets the flag before it imports PDFium
  and Pillow, and Tesseract is `0711` in the image (an exec of a file its uid cannot read
  leaves the process undumpable; sampled in `two-check.sh parser`); the server's script sets
  the flag before it imports `apps.parser.server`. (4) The server writes its state again
  every 20 s; the api reads a word older than 120 s as `unavailable`, so a stopped or hanging
  server no longer shows as `ready`. CI (`two-check.sh parser`): signal 0 from a filtered
  process of the parser's uid to the server is refused (and allowed without the filter), a
  stray process of that uid is ended by SIGKILL when the parser starts again, and the
  restarted parser answers.
- **`two-switch` and `two-update` set the installed version themselves** (N3). Which way
  back a failed migration prints depends on the data's version against
  `FIRST_TWO_CONTAINER_VERSION` (0.6.0), and the throwaway releases counted up from the
  repository's version, so on the release commit `two-switch` would no longer prove the old
  form's way back, and `two-update` (0.5.x data in two containers, which no real install has)
  printed the old form's lines while it typed the two-container ones. `update-releases.py`
  takes `--base X.Y.Z`; `two-switch` installs 0.5.90 (a first move), `two-update` 0.6.90
  (two containers already), and `two-update` now finds the three two-container lines in the
  log, and none of the old form's, before it types them.
- **An unreadable documents root names its way out** (N4). Since lifecycle L7 such a root
  fails the start (`failed:check`) before the ownership pass that used to set it right, on
  every start. The way out existed (`docker compose run --rm brievie ownership`; one-offs
  skip the check) but nothing named it: the two-container sentence and SELFHOST ("A start
  that cannot read the documents") now do.
- **Unreadable own addresses fail closed, with one line** (N6). `own_addresses` swallowed
  every `OSError`, so where `/proc/net/fib_trie` or `if_inet6` could not be read Caddy's
  `BRIEVIE_LOCAL_ADDRESSES` held loopback only and a process inside was private (home) again
  from the container's own address, silently. Now an unreadable `fib_trie`, or an
  `if_inet6` that exists but cannot be read, logs one line (an errno name, no address) and
  sets `0.0.0.0/0 ::/0`: every source is public (home devices then need what the public
  route needs), at every start until `/proc/net` can be read again. Since the re-review of
  PR #88 (N9) the line says so, and entry publishes `/run/brievie/flags/addresses-unknown`
  while it applies, which the status page shows as the problem `own_addresses_unknown`
  (two-container form only; SELFHOST, "Home devices are treated as outside"). A missing `if_inet6` is a kernel without IPv6 and
  counts as no IPv6 address, not as a failure.
- **`restic check` builds its temporary cache on the keeper's own place** (N5). It used
  `$TMPDIR`, unset, so the shared `/tmp` (512 MB), where a hijacked parser child can also
  write. The two-container keeper now has `TMPDIR=/run/brievie/keeper-home` (its `0700`
  home on the 2 GB `/run`), and `restic_env` passes a set `TMPDIR` on; the nine-service form
  sets none and keeps `/tmp`. **Not measured:** how large that temporary cache gets for a
  large repository. For Brievie's data (many small sealed files) 2 GB looks ample, but a
  failing check refuses every update ("de controle erop is mislukt"); a measurement on a
  repository of a few hundred GB settles it. Also accepted, as before for `/tmp`: the
  parser's uid can fill `/run` (its own directories), which s6's state, the start's state
  file and the keeper's cache share; it ends at the next container start. On a NAS with 2 to
  4 GB of memory the two tmpfs caps together (2.5 GB) are no real bound against running out
  of memory.

### Fixes of the re-review of PR #88 (two containers, 2026-12-02)

- **A state file a child breaks no longer stops the parser** (N7). The beat wrote
  `.state.new` in the parser's own directory, and any `OSError` ended the server; a
  directory planted there, or the directories at mode 000, then failed every later start
  too. `write_state` steps aside whatever is at `.state.new` (and a directory at `state`) as
  `_listen` does for the socket's name, then opens the name anew (`O_EXCL`, `O_NOFOLLOW`,
  `O_NONBLOCK`). A failing write is one line with its errno name and the server serves on;
  its word goes stale, so the status page says unavailable. Any other `OSError` while serving
  exits after the same minute as a failing bind. Not built: the server repairing its own
  directory's mode (it is not in group `parse`, so the set-group-id bit would be lost) or
  the sweep doing it (the run script keeps no `CAP_FOWNER`).
- **A child may not lower another process's scheduling** (N8). `sched_setscheduler`,
  `sched_setparam`, `sched_setattr`, `sched_setaffinity`, `setpriority` and `ioprio_set`
  need only the same uid, and their effect outlives the child. The children's filter (`all`)
  refuses the four `sched_*` calls on any pid but 0, `setpriority` unless `PRIO_PROCESS` with
  who 0, and `ioprio_set` unless `IOPRIO_WHO_PROCESS` with who 0 (who 0 of a group or a user
  reaches the server too). The server's own program is unchanged. Numbers from Linux v6.12's
  `syscall_64.tbl` and `asm-generic/unistd.h`. The selftest proves the refusal by number and
  through Python's wrappers on amd64 and arm64, and that a process still sets its own
  scheduling; `available()` (which decides whether the parser serves) asks only the
  refusals, so a runtime that answers a process's own calls otherwise does not stop reading.
- **The sweep is exact, and a future state time is stale** (N10). A `Z` whose
  `/proc/<pid>/task` holds more than one entry (a leader that exited while threads run) is a
  stray. Each stray is signalled through a pidfd opened before its uid is read again, so a
  pid given to another process is never hit; without pidfds (`ENOSYS`, `EPERM` of an older
  seccomp profile) `kill` by pid. `client.state` reads any time after now as unavailable.

## 2026-12: Brievie in one container, Task 1 measured

Measured in CI (job `one-proof`, `.github/scripts/one-check.sh proof-one`, a copy of the
`brievie` image plus PGDG `postgresql-18` 18.7-1.pgdg13+5 and the s6 tree of
`deploy/brievie/proof/`; temporary, removed in Task 6) with exactly the options of S 12.1
(`read_only`, the two tmpfs, `cap_drop ALL` + the seven, `no-new-privileges`). The runner was
GitHub's `ubuntu-latest`, Docker 29.4.2, kernel with `flock` shared across containers on a
local-disk volume. Each value below is a `MEASURED` line of the log of job `one-proof` in CI run 47091684901 (the PR's final run; the stop and grace wall times were 63.2 s in every run); the spec
(`docs/superpowers/specs/2026-12-03-een-container-design.md`) was corrected where a check
disagreed ("Corrected by Task 1"). No dependency was added to the product; the proof image
adds `postgresql-18` and `locales` only to itself.

- **(a) Lock across containers: holds.** A second container on the same volume gets
  `EWOULDBLOCK` on `/var/lib/postgresql/brievie.lock` while the postmaster (started by a
  uid-999 shell that did `exec 9>>lock; flock -n 9; exec postgres`, descriptor left open) runs.
  After `kill -9` of the postmaster alone, with one backend `SIGSTOP`ped so it outlives it, nine
  children had been alive and eight exited at once, the lock was still held (`EWOULDBLOCK`
  again from the second container), and after the backend ran on and exited the lock was free
  at the next 10 ms poll: `lock_free_after_last_backend_exit_ms=0`. (An idle backend dies with
  the postmaster in milliseconds, so the test has to stop one.) The run script then found the
  lock free and a stale `postmaster.pid` of a Brievie server (below), removed it, and the
  server recovered ("not properly shut down", automatic recovery) and took the lock again.
- **(b) Socket group: holds, after one correction.** With `/run/postgresql` `999:10014 2750`
  and no `unix_socket_group` the postmaster starts; the socket is group 10014 mode `0770`;
  `connect` as `parser` (10006) and `caddy` (10005) gives `EACCES`, as `api` (10002) and
  `keeper` (10001) it connects, and peer authentication as `api` gives `brievie_app`
  (`psql -U postgres` as `api` is refused). **Correction:** `chown 999:10014` before
  `chmod 2750` left the directory at `0750` and the socket in group 999, because without
  `CAP_FSETID` a `chmod` that sets set-group-id is undone when the caller is not in the
  directory's group. Order: `mkdir`, `chmod 2750`, `chown` (S 5.3, S 6.1).
- **(c) Stop timing.** Two longruns that sleep through `SIGTERM` (`timeout-kill` 60000) and
  `postgres` (`down-signal` `SIGINT`, `timeout-kill` 25000, depended on by both):
  `docker stop --time 100` took **63.2 s** and exited **0**. The live service directories read
  `timeout-kill=25000`, `down-signal=SIGINT` for postgres and `60000` for the others. The log
  order was: both services' `finish` lines, then "received fast shutdown request", then
  "database system is shut down". So the stop is the longest `timeout-kill` plus
  `S6_KILL_GRACETIME` (3 s): 60 + 3. **`S6_SERVICES_GRACETIME` applies to neither the whole
  s6-rc stop nor per service**: in s6-overlay 3.2.3.2 only `services-down` reads it, for the
  legacy `/etc/services.d` bundle. A chain of three services sleeping through `SIGTERM` for
  20 s each, with the variable at 15000, took 63.2 s (each ran its full `timeout-kill`). The
  worst case for 0.7.0 is 60 (parallel services) + 25 (postgres) + 3 = 88 s, inside
  `stop_grace_period: 100s`; the variable is not set in the image (S 7).
- **(d) `postmaster.pid` lines 5 and 6, and the 0.6.0 volume.**
  Official `postgres:18`, running: `[/var/run/postgresql]` `[*]`. Brievie's server (command-line
  `unix_socket_directories=/run/postgresql`, `listen_addresses=''`): `[/run/postgresql]` `[]`
  (line 6 empty). They differ, so S 6.3's test tells the two apart. The volume of the published
  0.6.0 stack (file from tag `v0.6.0`, stopped cleanly; `postmaster.pid` gone): root
  `/var/lib/postgresql` **`999:999 1777`**, `18` **`0:0 0755`**, `18/docker` **`999:0 0700`**
  (group root). A fresh named volume of the proof image starts as `999:999 0755`.
- **(e) The claim: holds.** On that volume, with the claim line appended to
  `18/docker/postgresql.conf`, the official `postgres:18` exited **1** with
  `LOG: could not open configuration file "/etc/brievie/postgres/claimed": No such file or
  directory` and `FATAL: configuration file ".../postgresql.conf" contains errors`. A checksum
  of every file's content plus the type, owner, mode and size of every entry of the volume was
  the same before and after (`9c6dfe44e82d127f4e035bacd438efc3cb6d2c9c9e29c97d126c5eed2e260e7a`
  in run 47091684901; it differs per fresh volume).
- **(f) Capabilities: holds.** PID 1 after the drop: `CapBnd` `00000000000000e0`, `CapPrm`
  and `CapEff` `00000000000000e0`, `CapInh` 0, `NoNewPrivs` 1 (the drop here is
  `setpriv --bounding-set=-all,+kill,+setgid,+setuid --inh-caps=-all`). A `docker exec` shell:
  `CapEff` = `CapPrm` = `CapBnd` = **`00000000000001eb`** (CHOWN, DAC_OVERRIDE, FOWNER, KILL,
  SETGID, SETUID, SETPCAP), `NoNewPrivs` 1. The postmaster (uid 999): `CapEff` 0, `CapBnd`
  `e0`.
- **(g) Compressed size delta.** Method: both images are pushed to a throwaway `registry:2`
  on the runner (the daemon's own gzip) and the layer sizes read from the manifests; the delta
  is the layers after the base's. amd64 (base: the `brievie` image of this commit, 190,822,218
  bytes compressed): **+21,863,086 bytes** (20.9 MiB): users and groups 1,343, locale 6,678,344,
  `postgresql-18` 15,179,666, the rest under 2 KB each. arm64 (built under QEMU on the published
  0.6.0 image, 190,819,234 bytes; the delta does not depend on the base): **+21,655,367
  bytes** (20.7 MiB), locale 6,678,563, `postgresql-18` 14,971,707. The server's own `.deb`
  is 7.4 MB (amd64); `systemd` + `libsystemd-shared` (pulled by `postgresql-common`) 5.2 MB;
  `procps` 0.9 MB, `libgcrypt20` 0.8 MB. **No LLVM is installed** (JIT is the separate
  `postgresql-18-jit`, only a Recommends): the estimate of +30 to 40 MB for LLVM was wrong. The
  `locales` package costs 6.4 MiB, not 1.
- **gid 999 was taken.** In the product image the keeper's group (the backend's system group
  `brievie`, renamed) is gid 999: `keeper:x:10001:999`. The proof image moves it to 10001
  (`groupmod`, `usermod`) before `groupadd --gid 999 postgres` (S 4.1).
- **The socket URL (S 18.4, asserted).** django-environ 0.14.0 parses
  `postgres://brievie_app@%2Frun%2Fpostgresql/postgres` to HOST `%2Frun%2Fpostgresql`, and Django
  then fails to resolve it. `...@/postgres?host=/run/postgresql` parses to HOST `''` with the
  directory only in OPTIONS (Django connects through it, but `apps.backup.database` and
  `apps.installer.runtime` read `config["HOST"]`, so they would not). **The form is
  `postgres://<role>@//run/postgresql/<db>`**: HOST `/run/postgresql`, PORT and PASSWORD empty.
  In run 47091684901, as `api` (peer): Django answers `brievie_app`; psycopg with the conninfo
  built like `apps.backup.database._conninfo` answers `brievie_app`; `pg_dump --schema-only`
  with the `libpq_env` variables (`PGDATABASE PGHOST PGPASSWORD PGPORT PGUSER`) exits 0 (720
  bytes). Not exercised: `brievie_backup`, `brievie_owner`, `init`, and `superuser_conninfo`.

## 2026-12: Brievie in one container, Task 2: PostgreSQL 18 in the image

- **New dependencies of the `brievie` image: the `postgresql-18` server and `locales`.**
  `postgresql-18` (PGDG, the repository and signing key `deploy/Dockerfile` already uses for
  `pg_dump`) is installed in `deploy/Dockerfile.brievie` with `--no-install-recommends`
  (so no `postgresql-18-jit` and no LLVM; it does pull `postgresql-common`, `systemd`,
  `libsystemd-shared` and `ssl-cert`, see Task 1 above), and `locales` generates exactly
  `en_US.UTF-8` (the locale a 0.6.0 cluster of the official image was made with); the tables
  behind `locale-gen` are removed in the same layer. No new Python or npm package.
- **Pinned exactly: `18.7-1.pgdg13+5`**, one build argument `POSTGRES_PACKAGE_VERSION` in both
  Dockerfiles (a test keeps the two equal), used for `postgresql-18` and
  `postgresql-client-18`: server and `pg_dump` are one build. It is the newest build in PGDG's
  index for amd64 and arm64 on 2026-12-03. `apt.postgresql.org` lists only the newest build of a
  package, so the sources list has `apt-archive.postgresql.org` (`<codename>-pgdg-archive`) as
  a second source with the same pinned key: the pin keeps resolving after PGDG publishes the
  next minor, and old tags can be rebuilt (orchestrator ruling D6). The hadolint ignore of
  DL3008 for `deploy/Dockerfile` stays (tesseract and the base's packages are not pinned); the
  PostgreSQL client no longer needs it.
- **`libpq5` is pinned as well** (fix round 1): PGDG's unpinned `libpq5` is PostgreSQL 19's
  (`19.0-2`), which CI pulled in with the client. `libpq5` has build numbers of its own, so it
  has its own build argument, `POSTGRES_LIBPQ_VERSION=18.7-1.pgdg13+2` (the build of the 18.7
  sources; the same value in both Dockerfiles, kept equal by a test), not the server's.
- **The sources follow `${VERSION_CODENAME}`** (trixie today), not a literal `trixie`: a base
  image that moves to another Debian release then fails the pinned `pgdg13+` build loudly
  instead of installing another release's package. The spec's literal `trixie-pgdg-archive` is
  that value today.
- **The package's side effects are removed in its own layer**: `postgres` leaves group
  `ssl-cert` (S 5.2: no supplementary group) and the generated `ssl-cert-snakeoil.key` and
  certificate are deleted (no private key in a public image); `image-postgres` asserts both.
- **uid and gid 999 for `postgres`**, created before the package. The keeper's group first
  moves from gid 999 (measured in Task 1) to 10001, files that carried 999 are re-grouped, and
  the build fails when anything else holds 999. Group `db` is 10014 with the members `keeper`,
  `api`, `worker`, `intake` and `init` (`deploy/brievie/ids`, `apps.common.ids`).
- **No setuid or setgid file in the image** (CIS 4.8, S 16.6): the last build step strips them
  from every regular file and fails when one is left. Files only: the documents and authority
  directories keep their set-group-id on purpose. The web build stage `node:26.13-slim` is
  pinned by index digest (CIS 4.2).
- **`S6_SERVICES_GRACETIME` is void and is not set** (Task 1 measured: it has no effect on
  s6-rc services; `Dockerfile.brievie` set 60000 and the plan's Global Constraints named 90000).
  The stop is bounded by the services' `timeout-kill` values; `stop_grace_period: 100s` stays.
- **Size.** The `image` job compares the compressed image with the published 0.6.0 image and
  fails above +100 MB; Task 1 measured +20.9 MiB amd64 / +20.7 MiB arm64 before the locale
  tables were dropped.
- **Gid 999 belongs to `postgres` in the image.** `entry` refuses a scan folder group of 999
  (it is one of Brievie's own ids since `postgres` is in `ids.PROCESSES`), so a host group with
  gid 999 (often `docker` or `systemd-journal`) must be remapped for the scan share.
- **`database_missing` reads a marker, not the keys.** A start writes `database-initialised`
  in `/data/backup-config` (keeper, `0400`) once a cluster exists: after the rename of
  `initdb`, or on any start that finds one (so 0.6.0 volumes get it). An empty `PGDATA` is a
  lost database only next to that marker or a document; the keys and the installation id never
  count, since a first start writes them before its `initdb` and a refused or failed first start
  must be able to start again (review of Task 5, Important 1).

## Task 8 fix round 1 (one container, logs and admin checks)

- **E6 on the first move from 0.6.0 is not detected.** The settings copy of 0.6.0 has no
  `BRIEVIE_BACKUP_DIR_SET`, so a first 0.7.0 start without the `/backup` line says nothing; the
  warning comes from the second start on, and only when the first 0.7.0 start had it mounted.
  The upgrade notes (CHANGELOG, "Voor je bijwerkt") tell 0.6.0 users to keep that line. A better
  signal (the back-up destination recorded in the database) is a follow-up: `BackupRun.destination_kind`
  also records `folder` for the emergency back-up to the `update-backup` volume, so it needs a rule.
- **`secrets_postgres_may_exist` is severity `info`** (a quiet line, not a warning) and has no
  "hide" action yet. It shows while the update history holds a 0.6.x version; the hide action
  (storage and an endpoint) is a follow-up.
- **E1 is a member fact too.** `getMe` (`UserOut`) carries `reading_available` (default true)
  and `reading_unavailable_reason`; the web shows a calm banner in the inbox and the letter
  view. The iOS app follows separately.

## Task 9 fix round 1 (one container, the file and the moving jobs)

- **The key step re-owns a nine-service vault before the gate (reconciled exception to S 6.2
  and S 8.3).** On 0.6.x data from the nine-service file, `placement.secure_vault` gives the
  vault to root (and the update-backup root its owner) before the gate's verdict: the 2C
  design, "the only change entry makes before the gate". S 6.2 says the only write before the
  gate is the lock file and S 8.3 says no owner or key changes; this one owner change stays
  (orchestrator ruling) because the 0.6.0 nine-service file starts again after it (one-switch
  proves it). No content changes: one-switch compares every file's sha256 in every leg and
  loosens owner and mode only for exactly that path in the nine-service leg.
- **The marker of a found cluster is written after the gate.** `database-initialised` was
  written on every start that found a cluster, also before a refusal, so a refused 0.6.0
  volume carried it. Now `claim_step` writes it after the claim (after the gate, the back-up
  and the ownership pass); an `initdb` of this start still writes it at once. Task 12 updates
  S 6.1 and SELFHOST ("on every start that finds a cluster" becomes "on the first start that
  claims it"). A 0.6.0 volume that is refused and then lost has no marker yet (E5).
- **The default HTTPS port is 8443 (S 12.1)**, in `entry.DEFAULTS["init"]` and the api's
  settings, so a file without the line still matches the published 8443. No default HTTP port:
  the one-container file publishes none, so the settings copy no longer records `80`.
- **visibility-perf keeps PGDATA on the runner's disk** (a bind mount owned by 999), never a
  tmpfs, so the measured plans pay the same I/O as before the image's server was used.

## Task 10 (one container, release, supply chain and the PostgreSQL patch trigger)

- **The release publishes one image, `ghcr.io/<owner>/brievie`.** `brievie-backend` and
  `brievie-proxy` are no longer published (S 12.2; the nine-service form goes with Task 11).
  brievie is built on the backend layer, which lives in a registry service on the runner
  (`registry:3.0.0` by digest, a Docker Hub image, only a build aid; buildx with
  `network=host`) and is never pushed to GHCR. Job `build-proof` builds that way for amd64 on
  every run, so a run by hand proves the build without a credential. Assets: `brievie-compose.yml`,
  `brievie-compose.digest.yml` (`pin-compose.py`, now for the one file) and
  `brievie-X.Y.Z.spdx.json`.
- **SBOM and attestations.** Trivy (already pinned, `format: spdx-json`) lists the packages of the
  scanned digest, `actions/attest-sbom` (v4.1.0, pinned by commit; a new action of the same
  GitHub organisation as `attest-build-provenance`) attests it, `gh attestation verify` checks
  the provenance and the SBOM predicate after the tag. The SBOM is of the amd64 image: Trivy
  lists one platform of an index, and the two architectures carry the same Debian and Python
  packages (the files differ in compiled wheels only). Not proven before the first tag: the
  predicate type `https://spdx.dev/Document/v2.3` of the verify step.
- **A new action: `actions/create-github-app-token`** (v3.4.0, pinned by commit; GitHub's own
  organisation). The PostgreSQL patch bot's pull request must start the normal checks, which a
  `GITHUB_TOKEN` pull request does not; the App's short-lived token (one hour, only the
  repository, only Contents and Pull requests) does. The App, its variables and the ruleset
  exception are the owner's one-time setup (SELFHOST S 26, owner decision O1).
- **The guard accepts the five paths of the plan and the files that repeat the version number.**
  `diff_is_patch_only(paths)` is exactly deploy/Dockerfile, deploy/Dockerfile.brievie,
  backend/pyproject.toml, deploy/release.json and CHANGELOG.md. But a version is one number in
  more places (the 0.6.0 release commit changed eight files): `backend/uv.lock`
  (`test_version.py`), `deploy/brievie/docker-compose.yml` (`test_one_compose_file.py`,
  `release-check.py`).
  Without them a bump is a red tree. The guard job therefore reads the diff itself
  (`diff_is_release_patch`): the five places must all change, in the shape of a pin or version
  line, and the follower files only by the version number; anything else, a new, renamed or
  deleted file included, refuses it.
- **The release check compares the pin with PGDG's signed index** (`release-check.py --packages`,
  fed by `postgres-minor.py fetch`: key by the checksum `deploy/Dockerfile` already pins,
  `InRelease` by `gpgv`, `Packages.gz` by the hash that file lists). A tag whose pin is older
  than the newest minor both architectures have is refused, also on a run by hand. Cost: a
  release waits for the bot's pull request when PGDG published in between (about a day at most
  with the schedule, or run `ci.yml` by hand).
- **The bot never tags without a merge.** The tag job runs on the closed, merged pull request
  of `release/postgres-patch` by the App's login, checks the merge commit (on main, one parent,
  guard on its diff with the parent's code, release-check on its tree) and creates the tag with
  the API, which refuses to create one that exists.

## Task 10 fix round 1 (one container, the patch bot's limits)

- **Amendment of O1 and spec S 13.2, pending the owner's confirmation (review finding I3).**
  O1 says the bot's tag needs "a merged commit whose diff is exactly the PostgreSQL pin,
  `backend/pyproject.toml`, `deploy/release.json` and one CHANGELOG entry"; S 13.2 says "exactly
  those four places". A version number lives in more files, and without them the bump is a red
  tree (`test_version.py`, `test_one_compose_file.py`, `release-check.py`). Ruling of the
  orchestrator: the guard also accepts `backend/uv.lock`, `deploy/brievie/docker-compose.yml`
  **changed in the version number alone, line for line**. (Task 11 removed the two
  nine-service paths from `FOLLOWER_PATHS` and the `compose.exists()` branch of `bump`.)
  The owner is asked to confirm in the PR.
- **The bot only releases when main is the last release (C1; a condition O1 implies).** A tag
  of "only PostgreSQL" must not carry other work. The scheduled job and the tag job both
  require that the tree of main equals the tree of the tag of the version being replaced and
  that the CHANGELOG has nothing under Onuitgebracht (`postgres-minor.py clean`). Otherwise the
  scheduled job fails (an issue opens) and the owner's next release moves the pin by hand.
- **The guard is exact (I2).** Both Dockerfiles: the same two pin lines each replaced by a
  strictly newer build of the same major, libpq5 of the same sources; the CHANGELOG gains the
  bot's own entry (`changelog_entry`, the text `bump` writes) and nothing else; every other
  file changes only the version number, line for line.
- **The App's key is an environment secret of `patch-bot` (main only), not a repository
  secret (I4).** The `guard` job has no token; the scheduled job (from main) opens the pull
  request and arms auto-merge only when `guard` is a required check of main; the tag job runs
  on `push` to main in that environment after `detect` found the merge of the App's pull
  request, and checks the commit again with the parent's scripts, including PGDG's newest pin.
  CODEOWNERS names the maintainer for `/.github/`; required code-owner review is the owner's
  ruleset step.
- **The scheduled watch fails closed (I5).** `defaults.run.shell: bash` (pipefail) on the job;
  the open-pull-request lookup counts only a pull request of this repository's branch by the
  App's login, addressed by number.

## Task 10 fix round 2 (one container, the bot's lookup and CODEOWNERS)

- **CODEOWNERS names the maintainer for the release machinery only (orchestrator ruling,
  replaces the catch-all `* @stijnvandepol` of before Task 10).** Paths: `/.github/`,
  `/.github/CODEOWNERS` and `/.trivyignore.yaml`. With "Require review from Code Owners" on
  main, a change to a workflow, to a script a workflow runs or to a scan exception needs the
  maintainer, while the bot's pull request (Dockerfiles, `pyproject.toml`, `release.json`,
  `uv.lock`, compose files, CHANGELOG) matches no pattern and merges on its own. A single
  maintainer cannot approve their own pull request, so the Repository admin role is on the
  bypass list of "Protect main" (SELFHOST section 26, step 5). The ordinary review rules of
  main are the owner's, unchanged.
- **The bot's pull request is found by `app/<slug>`.** `gh pr list --json author` names an
  App `app/<slug>`, the REST API `<slug>[bot]`; `PATCH_BOT_LOGIN` stays the REST name (the
  guard job and `detect` use it) and `bot_pr` derives the other.
- **The environment `patch-bot` is used only by the job that needs the key** (`postgres-pr`,
  after `postgres-minor` found a newer minor, from main), so no deployment is recorded on the
  runs that find nothing to do.

## 0.7.0 Task 11: the older deployment forms are removed

- **One form left.** `deploy/docker-compose.yml`, `deploy/compose/`, `deploy/Dockerfile.proxy`,
  `deploy/init-env.sh`, `deploy/postgres-init/`, the `./brievie` wrapper (all commands, not
  only `start`, `update` and `restore`: the rest of it only drove the removed files) and the
  `services` and `two` compose revisions are gone. `ACCEPTED_REVISIONS` is `{"one": {3}}`.
  `deploy/release.json` says `min_upgrade_from: "0.6.0"`: a 0.5.x install gets `jump_too_large`
  with `go_first` 0.6.0. The move FROM 0.6.0 (`data_without_keys`, `import-keys`,
  `BRIEVIE_ADOPT_VERSION`, ownership `--legacy`, the way-back sentences) stays.
- **Development stack in `tools/dev/` (no new dependency).** `make dev` used `init-env.sh` and
  the nine-service file. `deploy/docker-compose.dev.yml` is now standalone (PostgreSQL 18 only),
  `tools/dev/dev-env.py` writes `deploy/.env` (never overwrites) and `tools/dev/create-roles.sh`
  makes the three roles for it and for the CI jobs that start a bare PostgreSQL.

## 0.7.0 Task 11 fix round 1

- **The sandbox child form fails closed; its removal is scheduled.** `sandbox._run` and
  `TesseractOcr.read` refuse (`ParserUnavailableError`, `ocr_failed`; nothing is parsed) when
  `BRIEVIE_IN_CONTAINER=1` and `BRIEVIE_LAYOUT` is not `one` (`sandbox.child_refused`). Every
  process of the image gets `one`; only a raw `exec` with an overridden layout reached the
  child (root, network, no `nosocket` filter). The child branch, `in_two_layout()` and the
  `services` default stay for the tests (they parse real files with the layout unset). Their
  full removal, with a parser harness in conftest, is on the final-cleanup list, with the
  nine-service `CONTAINER_LAYOUT`, the wrapper-only commands and `compose_too_old_two`.
- **The `owners` proof is back, in the image.** `one-check.sh owners` runs in `one-gate`
  (group `check`): the 0.6.0 tree re-owned, a pass stopped halfway by `chattr +i`, links out of
  the volume, hard links, fifos and setgid, and a third start that is a no-op.
- **Branch protection names (spec S 13.1 amended).** The `one-*` jobs keep their names; the
  owner replaces the required checks `stack` and `restore` by the `one-*` ones in the ruleset
  "Protect main" before the release pull request (list in PR #104).
- **The environment lists are frozen as test data** (`test_one_env_lists_frozen.py`): the
  content proven equal to the nine-service file at f51d344.

## 2026-12: Brievie in one container

Brievie 0.7.0 is one container: the `brievie` image holds PostgreSQL 18 (PGDG packages, pinned)
next to the api, the worker, the keeper, the intake, the parser and Caddy, each as its own Linux
user under s6-overlay. The database has no network port (a unix socket for group `db`, peer
authentication per uid), the file a user pastes is 21 lines without comments, the HTTPS port is
8443 and there is no http port, and 0.6.0 moves over by replacing the file. The design is
`docs/superpowers/specs/2026-12-03-een-container-design.md`; what was measured is in "Task 1
measured" above, and the later tasks have their own entries. This entry records the accepted
risks of its S 15 and the rulings of its S 18, word for word as the design had them at the
last task (the file the plan calls the spec stays the source for everything else), plus what
Task 12 (the documentation) settled.

### Accepted risks (spec S 15)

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

### Rulings (spec S 18)

#### 18.1 Decided by the owner, 2026-12-03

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

#### 18.2 Orchestrator rulings, 2026-12-03 (after the builder check)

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

#### 18.3 Builder-check questions answered in the text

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

#### 18.4 Builder calls (small, decided by the builder)

- The name of the claim's include target: `/etc/brievie/postgres/claimed` (S 6.3).
- Readiness of `postgres` through `s6-notifyoncheck`, with the postmaster as the supervised
  process (S 6.4).
- The lock-file judgement runs as uid 999 (PID 1 has no `DAC_OVERRIDE` after the drop).
- The django-environ form of the socket URL and `pg_dump` with the same URL: proven in Task 1 (S 5.5: the form changed).
- The health check's start period: 10 minutes (S 9.2).
- The warning for a network filesystem under `pgdata` (S 6.3).
- (Task 6 review, ruling) S 6.4 "idles as the other services do" and "no uid-999 process exists after a refusal" are reconciled as: after a refusal the `postgres` service idles as **nobody** (uid and gid 65534, a `sleep infinity` built in `become`, no row in `apps.common.ids`), so no process of uid 999 exists. `one-check.sh no-database-process` asserts it for the refusal jobs.
- (Task 6 review) The volume root `/var/lib/postgresql` becoming `999:999 0700` on a moved 0.6.0 volume (S 8.2) is the ownership pass's job and belongs to the moving task; a fresh named volume gets it from the image.

### Task 12: the documentation

- **The marker of a found cluster is written by `claim_step`** (after the gate, the back-up and
  the ownership pass), not on every start that finds a cluster (Task 9 fix round 1). Spec S 6.1
  and SELFHOST say so; `initdb` of a start still writes it at once. A 0.6.0 volume that is
  refused and then lost has no marker yet (E5).
- **SELFHOST has one install form.** Section 24 is the one-container file (byte for byte, the
  version aside: `tests/test_one_compose_file.py`), 24a is the move from 0.6.0 with the table of
  S 8.4, sections 1 to 12 and 17 to 22 name `docker compose exec brievie brievie-manage ...` and
  the compose lines where `./brievie` stood. The nine-service text and the moving variant are
  gone; their data still move (24a keeps the four-volume cleanup and the `./brievie` leg, which
  the 0.6.0 `./brievie move` still prepares).
- **`brievie-manage` is a closed list and SELFHOST says so** (`manage_exec.COMMANDS`; the lines in
  SELFHOST equal it, `tests/test_one_docs.py`). `create_workspace` and `clear_second_factor` are
  not on it: SELFHOST gives them as `docker compose run --rm brievie manage ...` with Brievie
  stopped. Whether to add them to the list is a follow-up for the owner (they change accounts
  of a running server, which is why the list is closed).
- **Gone with the wrapper, not replaced:** `backup --check` (the repository check with a sample
  read back) and `prepare_setup_token --new` have no command on a running server (a follow-up
  for the owner: put them on the list or document another way). A separate back-up password is a
  line `BRIEVIE_BACKUP_PASSWORD` before the very first start (the key step puts it in the
  vault; `--separate-password` is gone); no CI job covers that route in this form.
- **`test_the_old_forms_way_back_is_the_documented_one` checks lines, not blocks.** The way back
  of the nine-service move now needs `database --release` between the stop and the owners
  (`one_way_back`), so the two old blocks are no longer contiguous in SELFHOST; every line of
  them still is.

## 2026-12: backend audit fixes (robustness)

- **Database time limits.** The app's connections (api, worker, keeper, intake: every process
  that uses `DATABASES["default"]` as the app role) start with `lock_timeout=15s`,
  `statement_timeout=120s` and `idle_in_transaction_session_timeout=15min` in libpq's
  `options` (settings.py, next to `jit=off`). One stuck transaction or a long lock no longer
  freezes every request that wants the same rows. The values are conservative: 120 s is
  gunicorn's own `--timeout`, so a statement that runs longer was already lost for a request;
  the jobs work in short transactions (read for: pipeline steps, intake `prepare`, exports per
  letter, back-up bookkeeping, audit and session purges), and the idle limit measures each
  pause between statements, not a whole transaction. The idle limit is generous on purpose: an
  atomic request opens its transaction when authentication queries, before Ninja reads the body,
  so a slow phone's upload (`createDocument`, up to the upload limit, streamed by Caddy) counts
  as idle; 15 minutes still ends a transaction that hangs for good. Exempt: the owner role (`BRIEVIE_DB_ROLE=owner`: migrations in `init` and
  `make migrate`) and `init`'s writable sessions (`BRIEVIE_INIT_WRITABLE`, the update's back-up
  phase). Not affected: `pg_dump` and its counting transaction and the restore use connections
  of their own (`apps.backup.database`, the back-up and superuser roles). The session-level
  `backup_lock` lives on an idle connection that is not in a transaction, which the idle limit
  never ends. `BRIEVIE_DB_LOCK_TIMEOUT`, `BRIEVIE_DB_STATEMENT_TIMEOUT` and
  `BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT` change them (a number with `ms`, `s` or `min`; `0` is
  off; anything else refuses to start, because the value lands in `options`). They are not in
  the process env lists (`deploy/brievie/env/*`, frozen by `test_one_env_lists_frozen.py`), so a
  compose install runs the defaults; adding them there is a follow-up decision. A lock wait past
  the limit answers 409 `try_again` like a deadlock (`is_try_again`); a statement past it is a
  500 logged by type. Something that legitimately needs longer lifts the limit on its own
  session or transaction (`SET LOCAL statement_timeout = 0`); the scale measurement's seeding
  (`tests/perf/data.build`) does. `CONN_MAX_AGE` stays 0 (not part of this change).
- **The browser upload holds no transaction during the PDF check.** `uploadDocumentFile` is out
  of ATOMIC_REQUESTS (`mark_non_atomic` in `brievie/urls.py`, as health and external access).
  The order stays as before: the rights first (`apps.intake.services.confirm_member`, a short
  transaction: a non-member gets 404 and a viewer 403 before any 422, so nothing tells them
  about the workspace or its limits), then the limits outside every transaction (a refused file
  still counts), then the metadata; `add_file_from_browser` checks the file with no transaction
  open and stores the letter in one transaction that reads the membership again. The sealed
  write of the original stays inside the storing transaction: its path and AAD need the
  document's id, a local write of at most the upload limit is short, and a file on disk without
  its row would be an orphan for the back-up sweep; the rollback still removes it by hand.
- **An unexpected error is logged by type, place and reference, never its message.** The line
  names the type (and the cause's type), the innermost frames as file, line and function, and
  a random reference that the 500 answer also carries in `X-Brievie-Error-Ref`. No `exc_info`:
  a message may quote a letter, and psycopg's DETAIL the values of a row. The rollback of the
  request transaction is skipped for a view outside ATOMIC_REQUESTS (Django refuses it there).
  The session middleware's failed "last used" write is logged the same way.
- **AI calls have a total deadline** on top of httpx's per-operation timeouts: 120 s for the
  OpenAI-compatible API (2 x the 60 s read timeout), 240 s for Claude (2 x 120 s). It is set
  with the clients' event hooks, so the SDK's own client keeps its proxies and socket options;
  once the headers are in, a call ends at most one read timeout past the deadline. The header
  phase itself is bounded per read, not in total (the hooks run when the headers are complete):
  a server that drips header bytes is not cut at the deadline. `apps.pipeline.providers` imports
  `httpx2` (the HTTP library of the `anthropic` SDK, already installed with it) for the hook's
  types: no new package.
- **The nightly back-up runs at `BRIEVIE_BACKUP_HOUR` in server time (TIME_ZONE).**
  Procrastinate reads a cron in UTC, so the job ticks at half past every hour and acts only in
  the chosen local hour (`apps.backup.jobs.is_backup_hour`, pure). When summer time skips the
  hour, the first tick after the gap counts; when winter time repeats it, the 20-hour rule keeps
  it to one back-up. A tick that runs late (keeper busy or stopped; its queueing lock keeps the
  later ticks out meanwhile) counts every hour it waited through (`backup_due`), so a late
  keeper still makes the night's back-up, as the single nightly tick did.
## 2026-12: The private route only from home and VPN source addresses (security audit, finding 1)

- **Private is decided by the source address, not by the absence of proxy headers.** Before,
  `@direct` in `deploy/Caddyfile` was every source that is not a trusted proxy, so a router
  port-forward, a VPS or a NAS in a DMZ put internet visitors on the private route (password-only
  web sign-in, pairing). Now `@outside` (every source that is not a trusted proxy) sets the
  public route first, with via `outside`, and `@direct` sets private only for a source in
  `10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 fc00::/7 fe80::/10` that is not a
  trusted proxy. The later public matches (`@local`, a proxy's headers, the public name, a
  trusted proxy, Cloudflare's headers) win over both as before.
- **Tailscale's IPv4 range only for the VPN name** (security review of PR #142). `100.64.0.0/10`
  is also the CGNAT range of ISPs. `@vpn` makes it private only for a request whose Host is
  `BRIEVIE_VPN_HOSTNAME` (entry derives `BRIEVIE_VPN_HOST_MATCH`, a name that resolves nowhere
  while unset or empty, as for the public name), from a source that is not a trusted proxy.
  Django does the same (`VPN_NETWORKS`, `settings.BRIEVIE_VPN_HOSTNAME`). The existing setting
  is the switch, so no new variable; SELFHOST already told Tailscale users to set it, and the
  CHANGELOG says so before the update. Tailscale's IPv6 range is in `fc00::/7`.
- **The ranges are written out, not Caddy's `private_ranges`.** That shorthand holds loopback and
  lacks link-local; its meaning is Caddy's to change. Loopback is not home: a process on the
  server's side is public (`@local`, review of PR #74).
- **Django checks the peer again** (`apps.access.route.HOME_NETWORKS`, `from_home_network`):
  `private` from a peer outside the same lists, or without a peer, is public. Explicit networks,
  never `ipaddress.is_private` (it counts documentation ranges such as `203.0.113.0/24` as
  private). `tests/test_deploy_caddyfile.py` keeps the lists equal, and `routes-check.sh caddy`
  asserts them in Caddy's own adapted config.
- **Not done: a configurable home range (`BRIEVIE_HOME_NETWORKS`).** It would have to reach
  Caddy through `deploy/brievie/env/caddy` and the compose file, and Django through
  `settings.py`, with a check that refuses wide ranges (as E003 does for
  `BRIEVIE_TRUSTED_PROXIES`). A home network or VPN on public addresses (a public IPv6 prefix)
  gets the public route, which fails closed. Open for the owner.
- **Docker's own gateway is not home unless the owner says so** (owner decision, option (a) of the
  review of PR #142): `BRIEVIE_TRUST_DOCKER_GATEWAY`, default `false`, an api setting
  (`env/api`), written up in `.env.example`, SELFHOST and CHANGELOG. The compose file
  (`deploy/brievie/docker-compose.yml`) has no line for it, on purpose (SELFHOST shows it byte
  for byte): the owner adds `BRIEVIE_TRUST_DOCKER_GATEWAY: "true"` under `environment` by hand. Where Docker hides
  the visitor (Docker Desktop, rootless Docker, the userland proxy for a connection from the host
  itself, IPv6 to an IPv4-only network) every visitor shows the gateway of the container's
  network, an address on the home list, so a visitor from a forwarded port would be home.
  - `entry` reads the gateways once from `/proc/net/route` and `/proc/net/ipv6_route` (the
    default gateway, the next hop of every route, and the first address of every network the
    container is on, any range) and writes the same list as `BRIEVIE_DOCKER_GATEWAYS` for Caddy
    and the api (`apps.access.gateways`, pure). Caddy leaves it out of `@direct` and `@vpn` in the
    same `not remote_ip` as the trusted proxies (so the gateway falls to `@outside`: public); the
    api rechecks the peer against the same list (`route.is_public_route`). Both ways, only the
    gateway is excluded, never the rest of the home list.
  - Trusted (`true`): `entry` writes a range that matches no home address (`127.0.0.1/32`) for
    Caddy and an empty list for the api; the gateway is home exactly as before.
  - Fail closed: if the route table cannot be read, the list is every address (`0.0.0.0/0 ::/0`),
    so nothing is home, with one log line (an errno name, no address), until `/proc/net` can be
    read or the owner trusts the gateway. That list is never called "the gateway" (the warning
    below needs a real gateway).
  - Default is a behaviour change for Docker Desktop and rootless Docker (CHANGELOG): pairing at
    home needs the switch. On Linux Docker (a NAS, a server) a forwarded IPv4 port keeps the
    visitor's address and nothing changes.
  - Hidden-visitor ranges (review of the first change): a hidden visitor can also show an address
    that is no gateway of the container's own networks, so `entry` adds two default ranges to
    the same list (Caddy and the api, `gateways.HIDDEN_VISITOR_RANGES`): `192.168.65.0/24`, the
    network of Docker Desktop's VM (its gateway is `192.168.65.1`), and `10.0.2.0/24`, the
    default network of slirp4netns, which rootless Docker uses (its gateway is `10.0.2.2`). Both
    are the defaults documented by Docker Desktop and by the slirp4netns README; they were
    not measured on a machine here (no Docker Desktop or rootless host). rootlesskit's other
    port driver and pasta take the container's own gateway or the host address and need no entry.
    A home LAN that really uses one of these ranges must set the switch. Not a guarantee: another
    hidden address is still home; the switch is the owner's statement either way.
  - The status page cannot be opened in exactly the case it warns about (the web is closed on
    the public route), so `docker_gateway_only` is also a log line at WARNING, at most once an
    hour per process, when a request from the gateway is seen with the switch off. It names the
    switch and the condition "only if no port on this machine is forwarded from the internet",
    and holds no address. While the switch is on nothing is noted.
  - Warning: `docker_gateway_only` (level warning, the page "Van buiten bereikbaar") while the
    switch is off, a request came from a gateway, and no request came from any other real
    address (`observed` kinds `docker_gateway_peer` and `other_peer`; a kind and a time, no
    address, in the same cache as the other kinds, seven days). Because the web is closed on the
    public route, the 403 page the gateway's visitor gets (HTML only, never the JSON) also names
    the switch. Nothing new is logged.
  - CI: the runner reaches `https://localhost` through the gateway, so the override's default,
    the file the move jobs derive and the one-stack job trust it; one one-stack step turns it off
    and asserts the public route (`routes-check.sh gateway`: Caddy and the api hold the same list,
    pairing answers `pair_at_home`). No sibling container.
  - Not done: a configurable `BRIEVIE_HOME_NETWORKS`, and a status line for the fail-closed case
    (the one log line says it).
- **No settings-page warning yet** for an `outside` request (the audit's suggestion): it needs a
  sentence in `web/`. A follow-up.
## 2026-12: quality gates (audit fix batch C)

- **Coverage floors.** Backend `fail_under = 90` (CI measured 93%) in `[tool.coverage.report]`,
  checked by `coverage report` in the `backend` job on the combined data; the shards run with
  `--cov-fail-under=0` (a shard sees a sixth of the code). Web `thresholds` in
  `vite.config.ts`: lines 90, statements 87, functions 90, branches 82 (measured 93.6, 90.7,
  93.4, 85.3). The floors sit a few points below the measurement and only go up.
- **Complexity gate: ruff `C901`, `max-complexity = 15`.** No new dependency (ruff is already the
  linter). The functions over 15 today (`external_access_status`, `update_details`, `_start`,
  `_run`, `build_steps`, `_record`, `link_member`, `_validate_condition`) keep a per-file ignore
  for their file; the line goes when the function is split. Tests are exempt.
- **Authorization matrix** (`tests/test_auth_matrix.py`): every operation of the OpenAPI schema
  answers 401 without credentials unless it is on the reviewed list of anonymous operations, and
  a device token gets 401 on every session-only operation. A new anonymous operation means a
  change to that list, in review.
- **A session that ends mid-use** (`web/src/api/session-expiry.ts`): a query or mutation that
  answers `not_authenticated` sends the browser to `/login?redirect=<path and query>`; the login
  screen follows `redirect` after sign-in, also after the second step, only when `safeRedirect`
  (`web/src/safe-redirect.ts`) accepts it: one leading `/`, no `//`, no `\`, no control characters,
  no scheme; anything else is the start page (no open redirect).
### Post-claim: a fresh install killed before the claim

- **A cluster the start step made is claimed at once, a found one after the gate.** `StartStepDatabase.start`
  writes the claim line right after `initdb` (then the marker). Before, a `kill -9` or power cut
  between `initdb` and `claim_step` left a cluster whose early or empty `postmaster.pid` was judged
  another server's (`judge_pid_file` trusts that file only on a claimed cluster), so the install
  stayed refused (`old_database_running`). A fresh cluster has no old container to stop and no
  gate to wait for; a cluster found on the volume (0.6.0, before the marker) keeps the order of
  S 6.3 (gate, back-up, ownership, claim). Brievie's own server reads its own `config_file`, so
  the line changes nothing for it. A claim that cannot be written is `failed:database` (no new
  sentence); every refusal of `judge_volume` is unchanged. No CI leg added: the existing
  `one-shutdown` kill legs do not cover a kill before the claim, and a new one would need a
  hook inside `initdb`.

## 2026-12: Caddy rebuilt with klauspost/compress 1.20.2

- The released Caddy 2.11.9 binary bundles `klauspost/compress` 1.20.1: Trivy reports
  CVE-2026-116591 (HIGH, fixed in 1.20.2) and the CI `image` job fails. Caddy's `master`
  has 1.20.3 but no release carries it yet (latest is 2.11.9, checked 2026-12-11).
- The brievie image builds Caddy in a stage on `caddy:2.11.9-builder` (pinned by digest) with
  `xcaddy build v2.11.9 --replace github.com/klauspost/compress=...@v1.20.2`. No new
  dependency: the same module at a fixed patch version; xcaddy ships in the pinned builder
  image. The build needs the Go module proxy; go.sum of Caddy still verifies every other module.
- **Also `golang.org/x/net` 0.64.0 (2026-12-16).** Caddy 2.11.9 bundles 0.60.0; CVE-2026-97044
  (IDNA hostname length) and CVE-2026-97047 (trailers, a reverse proxy's backend) are HIGH and
  fixed in 0.64.0; no Caddy release has it (latest 2.11.9, 2026-11-05). Caddy is a reverse proxy
  on the network, so these are not accepted but fixed with a second `--replace`, the same method.
  The Caddy entry for CVE-2026-78661 (fixed in 0.62.0) in `.trivyignore.yaml` is removed.
- No Trivy ignore. Remove the stage and copy from a digest-pinned `caddy` image again once a
  release has `klauspost/compress` >= 1.20.2.

## 2026-12-13: Plain reading without AI (sender and letter date)

- **Why.** With AI `off` (or no provider) the pipeline stored no proposals at all, so every
  letter to check read "Binnengekomen om ..." in the iOS list and the review's letter date
  started as today. `apps.pipeline.plain_reading` (pure, like `apps.rules.engine`) now reads
  the sender and the letter date from the text, and `run_pipeline` stores them as ordinary
  `Extraction` rows (provider `plain`, a stable value, no model). The list's
  `proposed_sender` and `proposed_letter_date` and the review's proposals already read those
  rows whatever the provider. With a provider nothing changes.
- **Never "AI".** The summary has `proposed_from_text` (additive, default false): true when
  the proposals it shows all come from plain reading. The web detail then heads them
  "Gevonden in de tekst" / "Found in the text", not "Wat de AI las"; iOS can do the same
  (or read `ProposalOut.provider == "plain"`).
- **Only known senders, and only ones the scanner may see.** A sender is proposed only when
  a sender confirmed before has its words, whole and ignoring case and accents, in the new
  letter's letterhead (`rules.engine.letterhead`). The known senders are read **as the member
  who scanned the letter**, through `visibility.visible_documents`: confirmed in the last two
  years, live, and not private (also not a private letter that member reads). So an upload
  cannot ask whether a letter hidden from its uploader exists (a yes/no oracle over other
  members' post), and a private letter's sender never shows on a letter others read. A letter
  without a scanner (scan folder) gets no sender proposal. Guessing a name from an unknown
  first line would propose an address, a department or a slogan as often as a sender;
  learning new senders is left for later.
- **One sender or none.** Only when exactly one known sender matches, or the longest match
  holds every other one as whole words ("Belastingdienst" in "Belastingdienst Toeslagen").
  Two unrelated matches give none: the letterhead holds the reader's address block. A known
  sender that is, or is part of, the workspace's name or a person's name or variant never
  counts. A sender of at most three characters ("ING", "KPN", "NS") counts only written
  exactly so, as a whole word, in the first three lines, on a line that is not the address
  block (no "T.a.v."/"Dhr."/... opening, no postcode); "ing." (the title) is no ING.
- **The letter date blocks rather than guesses.** A labelled date ("Datum", "Dagtekening")
  in the first 3000 characters, on its line or with the label alone on the line above
  (column layouts); else the first date in the letterhead, also after a place of one or two
  capitalised words ("Amsterdam, ..."); else, anywhere in the first 3000 characters, a place
  and a date that make up their whole line ("Teststad, 11 december 2026" below the address
  block, after the first blank line, where Dutch letters often put it; not in running text).
  An unlabelled date with a word before it on its line
  or on the line above that points elsewhere is passed over: betalen, uiterlijk, uiterste,
  vóór/voor, uw brief, brief van, d.d., ontvangen, ingang, afspraak, periode, t/m, tot,
  vanaf, sinds, per, op, geldig, termijn, nummer/nr/kenmerk, a weekday, a compound ending in
  -datum/-nummer/-kenmerk (Vervaldatum, Uiterste betaaldatum, Factuurnummer), or a range
  dash. So are a date after today, older than two years, and a two-digit year ("03-12-26":
  no century is guessed). Linear-time regexes in bounded windows (40 characters before, 25
  after).
- **Never automatic.** The confidence is 0.500: above 0, so the list and the review show it,
  and below `AUTO_APPLY_FROM` and `PRESELECT_FROM`. The autopilot stays off without a
  provider, as before. Rules never see a plain sender (`rules.facts` skips provider `plain`):
  a rule's sender condition and every automatic rule action see only a confirmed sender or
  the letterhead words, exactly as before. `mark_failed` still stores no proposals (a
  follow-up: without a provider a failure comes from a non-AI step).

## 2026-12: a server admin needs a second factor (security audit finding 2)

- **Always, not a setting.** `BRIEVIE_ADMINS_NEED_SECOND_FACTOR` is a constant in
  `settings.py` that nothing in the environment reads (as `BRIEVIE_SECOND_FACTOR_AVAILABLE`):
  `BRIEVIE_REQUIRE_SECOND_FACTOR=none` no longer exempts server admins. The test suite switches
  it off for the tests written before the rule (`tests/conftest.py`); the rule's own tests
  (`tests/test_accounts_admin_second_factor.py`) and `test_backup_sheet_api.py` switch it on or
  do not depend on it. A test-only switch was chosen over giving every test admin a factor:
  about 70 tests sign admins in by password, and the rule's behaviour is covered in one place.
- **Grace from the later of two moments, 14 days.** `AdminFactorRuleStart` (one row, written by
  migration 0019, as `TokenExpiryStart`) and `User.server_admin_since` (set on the grant by
  `account_state._set_flag`, at setup, and again when another admin clears the factor). Not
  `second_factor_required_since`: that one is never cleared by design, and the owner wants a
  restart when an admin clears an admin's factor. When `BRIEVIE_REQUIRE_SECOND_FACTOR` also asks,
  the earlier end wins. Clearing on the command line (`clear_second_factor`) gives no new days:
  the next sign-in sets the factor up (the locked-out admin's way back stays as it was).
- **During the grace a session can only set the factor up.** `SessionAuth` refuses every
  operation outside `SETUP_ONLY_OPERATIONS` with 403 `second_factor_setup_required` (never 401,
  which the web reads as signed out) for a server admin without a confirmed factor whose session
  passed no second step (an SSO session did). Notices, the language and signing out stay open.
  Device tokens of the admin keep working until the grace ends (`must_set_up_first`), and a new
  phone cannot be paired in the meantime.
- **The first admin gets no grace**: `begin_sign_in` with `via=setup` answers the pending step
  `setup`, which the setup page already showed.
- **`createRecoverySheet`** answers 403 `second_factor_required` without a confirmed factor,
  first and always (not behind the test switch), and refuses a session that did not pass the
  code. `createPasswordReset` and `clearUserSecondFactor` refuse a server-admin actor without a
  factor (`check_admin_power`, under the rule). Removing one's own last factor as a server admin
  stays the existing 409 `second_factor_required` of `remove_factor`.
- **No new audit code**: the grant (`server_admin_granted`) and the clear
  (`second_factor_cleared`) already record what starts a grace; the reminder is the existing
  notice `second_factor_required` with the day.
- **The master key waits a day after a new factor (review C1 of PR #145).** With the password
  alone somebody can set up a factor of their own during the grace or at the pending `setup`
  step (trust on first use). So `createRecoverySheet`, `createPasswordReset` and
  `clearUserSecondFactor` need, for a server admin (`check_admin_power`): a factor confirmed at
  least `ADMIN_FACTOR_MIN_AGE` (24 hours) ago, else 403 `second_factor_too_new` naming from
  when; and a session that typed a code of that factor after it was confirmed, at sign-in or
  `reauthenticate` (`UserSession.code_passed_at`, migration 0020), else 403
  `second_factor_session_required`. Confirming a set-up or a new phone marks the session as
  passed for signing in but clears `code_passed_at` (`SecondFactorPassed.by_setup`,
  `_keep_only_this_session`); a new phone starts the day again (`confirmed_at` moves). When a
  server admin sets up or replaces a factor, the account gets `second_factor_set_up` and every
  other active server admin `admin_second_factor_set_up` (two notices; the audit row
  `second_factor_added` already exists, so no new audit code). The day is a constant, not a
  setting; the CI stack moves the factor back in the database to reach the sheet. A day was
  chosen over 72 hours: long enough for a notice to be seen on a working day, short enough not
  to stand in the way of a first install (the sheet can wait a day; nothing else does).
- **Device tokens keep member access during the grace (review I2, accepted by the owner).** The
  setup-only gate is in `SessionAuth` only. A phone paired before the update, or before an admin
  clear, keeps working for the 14 days, but every operation a device token can reach is a member
  or workspace operation: every server-admin, people-admin and backup endpoint is
  `auth=session_auth`, and a new phone cannot be paired (`createPairingCode` is blocked in a
  setup-only session). After the grace `must_set_up_first` stops the token with 401
  `second_factor_required` (tested in `test_accounts_admin_rule_in_production.py`). Blocking
  phones during the grace as well would cut off the scanning of a household for no gain in
  admin power.
- **The production value is pinned (review I1).** A test reads `brievie.settings` itself (not
  `django.conf.settings`, which the conftest switch changes) and asserts the rule is on with 14
  days; a second set of tests runs everyday admin flows (members, invitations, AI settings, the
  log, back-up status, pairing, a reset link) with the rule on and a settled factor.
- **Round 2 (re-review of PR #145).** The day is a detection window, so it must not be
  blinded:
  - **The other admins cannot be locked out from a fresh factor (I-A).**
    `second_factor_policy.check_power_over` puts the `check_admin_power` conditions on every
    action against another active server admin: `endUserSessions`, `revokeUserDevice`,
    `updateMemberRole` and `removeMember` (which switches the account off with the last
    membership). Members and the actor's own account are not held up.
  - **`createPairingCode` too (M-d).** A server admin's phone waits for the day and a session
    that typed the code. So a new install pairs its first phone a day after the setup. That is
    the price of not letting a password-only enrolment add a device.
  - **The account's own notice stays (I-B).** `second_factor_set_up` cannot be dismissed for
    `FACTOR_NOTICE_KEPT` (7 days), by anybody. `getMe` carries its sentence as
    `security_alert` for 7 days. `getMe` is the one account read a device token has: device
    tokens may not read notices, a choice made earlier and tested. So the owner's
    already-paired phones can show it. The iOS app has to be changed to show the field; it
    is not in this repository. There is no mail or other channel outside the server, so with
    one server admin the defence stays "notice the sign-out and act on the server". SELFHOST
    says so.
  - **Clearing evicts (I-C).** `clear_factor` makes a server admin's password unusable,
    whether another admin clears it (`clearUserSecondFactor` answers `new_password_needed`)
    or the CLI does (`clear_second_factor` prints the `reset_password` line). Every session
    already ended. So whoever had the old password cannot set up a factor again. The real
    owner comes back through a reset link or `reset_password`. The notice texts say "clear the
    factor and choose a new password".
  - **No warning for the setup's own factor (M-a).** The self-notice is skipped only on the
    server's own setup: the pending step `setup` with via `setup` (only `setupServer` makes
    it), and no other active server admin. A first version keyed on an empty `last_login`
    failed open for an admin who never signed in (made on the command line, password known);
    that account is warned now, as everyone else.
  - **The web asks for the password and code in place (M-b).** `ConfirmDialog` and the role
    dialog show a password-and-code form on `second_factor_session_required`, then run the
    action again (`components/code-again.tsx`).
- **Round 3 (re-review 2 of PR #145).**
  - **The preview judges as the change (R2-I1).** `previewVisibilityChange` passes the
    session to `change_role`, so a role change of another server admin that needs
    confirmation is judged in the preview by the same `check_power_over` as the write. The
    preview no longer answers 403 for ever.
  - **Own devices too (R2-I2).** `revokeDevice` puts the `check_admin_power` conditions on a
    server admin, so a fresh session cannot unpair the owner's phones, the channel of
    `security_alert`. A phone that signs itself off (its own token, its own device) is
    exempt. Another phone is revoked from the web, by another admin, or on the server.
  - **The server's own setup counts at once (R2-M6).** For `createPairingCode` and the
    recovery sheet only, never for an action on another account, the session that
    `setupServer` started passes without the day. All of these must hold:
    - `created_via` `setup`, with the second step passed;
    - the current factor was confirmed at that session's pending step, so before the session
      started, and within an hour of the account being made;
    - no other active server admin exists.

    Only `setupServer` makes such a session, while no account exists and only with the setup
    token from the server's volume. Whoever holds that token can print the sheet on the server
    anyway. No count or age alone decides it, unlike the first M-a version, which failed open.
  - **Workspace admins keep their rule (R2-M1).** `check_power_over` applies only to an actor
    under the server-admin rule. A workspace admin who is no server admin acts on a server
    admin's membership as before, and cannot switch an account off.
  - **Clearing stops what the account handed out (R2-M4).** Clearing a server admin's factor
    also revokes the open invitations (audit reason `second_factor_cleared`) and reset links
    that account made since the factor was confirmed. An invitation already accepted stays.
    The invitations are locked before the account's row, in the lock order of
    `apps.workspaces.members` (re-review 3 I1). The account action takes them between the
    memberships and the server admins, and the command takes them first.
  - **`UserOut` validated again (R2-M3).** A response schema holding a made `UserOut` runs its
    resolvers again with that `UserOut` as `obj`. The resolvers now keep the value it already
    has.
  - **Kept:** the 7-day undismissable notice (R2-M5), as it is.

## 2026-12: From letter to done

Design: `docs/superpowers/specs/2026-12-09-termijnen-uitleg-betalen-design.md`; plan:
`docs/superpowers/plans/2026-12-09-termijnen-uitleg-betalen.md`. Slices 0 and 1 are built first (the
words, the search measurement, the heads-up); the rest follows task by task.

### The owner's answers to B1 to B15 (9 Dec 2026)

Every question was answered as advised ("Besluiten voor Stijn" of the design).

| # | Question in short | Answer |
|---|---|---|
| B1 | Default retention (home 5 years, organisation 7), switched on for new workspaces; the autopilot notice goes up one version | ja |
| B2 | Real estate (10 years) through a label "Woning" / "Onroerend goed" with its own term | ja |
| B3 | The default only on new letters, with a button for existing ones, never by itself | ja |
| B4 | Heads-up: one setting per person, default 7, 2 and 0 days ahead, also for the iPhone | ja |
| B5 | The calendar link works at home only (private route); "also from outside" is a switch per link after signing in again | ja |
| B6 | The calendar link is built after the heads-up and after a short check of who uses it | ja |
| B7 | A QR code only once the big Dutch bank apps read it; copy buttons always | ja |
| B8 | Payment details only after a person confirms, never by the autopilot | ja |
| B9 | The objection term counts from the letter date, as a proposal, and the sentence is checked by a lawyer before release | ja |
| B10 | Notes shared with everyone who sees the letter, no private notes | ja |
| B11 | An admin may remove another's note (only on letters he sees; the history says who) | ja |
| B12 | Compound words with our own word list in the repo (no outside dictionary) | ja |
| B13 | "Als je niets doet" only when the letter says so literally | ja |
| B14 | Storage check: a part every night (20 minutes), a full round in about a week | ja |
| B15 | No e-mail or push in this round (Mijn taken MT13 and letter status B3 stay) | ja |

### My choices (not questions)

- **The objection rule is a typed table** (`apps.tasks.nl_terms`), not a YAML file: it is checked by
  `mypy --strict` and by tests, and a rule that is not in the table cannot be read from a file.
- **Compound words: option D** of S 11, a second column of parts written by Brievie
  (`parts_vector`), with its own index. No change of the generated `search_vector` (its rewrite would
  lock the table on a NAS), no dictionary from outside (no dependency, no licence line), no trigram
  over the text (too slow, 2026-11-20).
- **The IBAN is sealed with the workspace key, with a digest** next to it for the comparison with
  earlier letters (S 8.2); nothing prints it in a log or an audit row.

### Slice 0: the search measurement (plan Task 1)

`backend/tests/perf/test_search_parts_measure.py`, in the job `visibility-perf` (it runs with the
rest of `tests/perf`, so the workflow file is unchanged). Throw-away: it adds `search_parts` and
`parts_vector` (GIN) with `ALTER TABLE` to the test database, fills them with a stub splitter (a
short list of tails, optional linking letters, tail and head emitted), and drops them again; no
migration, no product code. 10,000 generated Dutch letters (`duplicates_corpus`), read as a member
through `visible_documents` under forced row-level security with `jit` off. Per term, the lookup of
`search._exact` (the newest 1,000 ids) as it is and as `search_vector @@ q OR parts_vector @@ q`,
nine timed runs, the median. Gate: exact searches under 100 ms, the gated lists under 250 ms; if red,
Task 9 stops and the numbers are reported.

The numbers (job `visibility-perf`, run 48305406992 on 9 Dec 2026, GitHub runner, 4 CPUs,
PostgreSQL 18.7 with the image's configuration, `shared_buffers` 128 MB, `jit` off). 10,000 letters,
the stub put 11.4 parts on every letter; the table is 178 MB, the text GIN index 37 MB and the
throw-away parts index 352 kB. Medians of nine runs, ms, the lookup of the newest 1,000 ids as a
member under forced row-level security:

| term | text only | with the OR | hits | hits with the OR |
|---|---|---|---|---|
| verzekering (part of "zorgverzekering") | 15.8 | 18.1 | 497 | 1000 (cut) |
| bijdrage (part of "ouderbijdrage") | 11.6 | 8.7 | 1000 | 1000 |
| belasting | 7.1 | 6.4 | 1000 | 1000 |
| klantnummer (in every letter) | 2.8 | 3.4 | 1000 | 1000 |
| zorgverzekeraar noord (a sender, two words) | 14.5 | 15.9 | 250 | 250 |
| premie verzekering (two words) | 12.5 | 15.2 | 497 | 497 |

The gated lists on the same world: `list_documents` 24.5 ms, `inbox_counts` 10.9 ms (limit 250).

**Gate passed** (exact searches under 100 ms, lists under 250 ms): the OR costs 0 to 3 ms here, so
Task 9 may go on. What the numbers do not say, honestly: (1) under forced row-level security the
planner reads the workspace's rows (a bitmap heap scan on the workspace index with the policy as a
filter, 1,969 heap blocks) and uses neither GIN index, for the text index and the OR alike, so the
time follows the size of the workspace, not the index: the cost of the OR is small because the
`@@` test is cheap per row, not because an index answers it. At 100,000 letters the plain search
is already 393 to 473 ms (`tests/perf/report.py`, not gated) and the OR will add the same few
percent to that; it was not measured at that size. (2) The stub is not the product splitter: it knows 18 tails, the real list will hold 300 to 500
words, so parts per letter, the size of the parts index and the per-row cost of the OR may be higher;
Task 9 measures again with its own list (the plan's search measurement of slice 8).
(3) A part hit can fill the newest-1,000 cut (`verzekering`: 497 exact hits, 1,000 with the OR),
so a letter found only through its text may fall out of the candidates when many letters have the
part; Task 9 must weigh the parts below the exact hits (weight D) and decide whether the exact
step keeps its own cut.

### Slice 3: the objection term (plan Task 4)

- **The phase-1b rule "no calculated deadlines" is lifted for one rule only**, `awb_6_7` (Awb
  art. 6:7 and 6:8: six weeks from the day after the letter date). A review may send
  `deadline_source = "calculated"` only with `deadline_rule = "awb_6_7"`, on a `decision` or
  `assessment` and an `object` task; the server recomputes the date from the confirmed letter date
  and refuses any other with 422 `deadline_rule_mismatch`. Every other calculated date stays
  refused. A second rule moves the table from code to data.
- **The proposal is derived when a letter in review is read**, not stored: `getDocument` adds a
  proposal `objection_deadline` (with `deadline_rule`) when the letter names bezwaar
  (`nl_terms.names_objection`, bounded windows, linear) and the AI found no printed date for the
  objection. Older clients ignore the unknown field. Nothing is proposed for a future letter date
  (a misread) or a term that ended.
- **The Algemene termijnenwet is not applied** (a term ending on a weekend or holiday runs to the
  next working day): Brievie errs early, and the sentence says "tot en met" plus "Staat er in de
  brief een andere datum, dan geldt die". The jurist check of this wording (B9) is an owner action
  before release.
- **The autopilot never confirms it.** `decide_confirmation` and `mentions_term` are unchanged (the
  usual wording already names a term). One more guard in `steps._confirm_guarded`, outside the pure
  decision: a `decision`/`assessment` that names bezwaar without a dated `object` task waits for a
  person, also when the letter says no term. `confirm_automatically` refuses a calculated date.

### Slice 4: payment details (plan Task 5)

- **Betalingskenmerk check digit.** A 16-digit reference is accepted only when its first digit is
  the check digit over the other fifteen: weights 2, 4, 8, 5, 10, 9, 7, 3, 6, 1 repeating from the
  right, check = 11 - (sum mod 11), 10 becomes 1 and 11 becomes 0. Source: Belastingdienst,
  "Specificatie Betalingskenmerk bepaling" v1.5 (2025); all its 27 examples pass. The weights were
  taken from a public description and confirmed against those examples, not read from the
  document's text. Limit: this is the Belastingdienst's algorithm; other senders print free
  references, which are kept as read ("Omschrijving") with no check. Note for PRIVACY: a
  Belastingdienst reference holds BSN digits.
- **BSN masking keeps payment numbers.** `mask_bsns` masked digits within 30 characters after the
  word "BSN", which ate eight digits of a grouped IBAN or reference printed there. A span wholly
  inside a valid IBAN (mod 97, SEPA length) or a check-digit-valid 16-digit reference is now left
  alone (`apps.common.payment_ids`, linear, like the UUID exemption). An invalid one is still masked.
  Bounded after review: a reference is spared only when a word within 40 characters before it
  names it ("kenmerk", "omschrijving", "referentie", "onder vermelding", "o.v.v."), since one in
  eleven 16-digit numbers passes the check digit by chance; "Burgerservicenummer 1036 0000 1263
  0001" is masked. The payment numbers are only looked for when the text holds something to mask.
- **The IBAN at rest**: `Task.iban_sealed` (AES-GCM with the workspace key, the task in the AAD) and
  `iban_digest` (HMAC-SHA256 of the normalised IBAN under a key derived from the master key with the
  workspace id in the info, `crypto.derive_iban_digest_key`). Payee and reference are plain columns.
  The IBAN is opened only for `getDocument`; lists say `has_payment_details`. Not sealed: the AI's
  proposal row (`Extraction`) and the letter's own text, which hold it like every other value.
- **Only a person confirms them**: the review confirm (new defaulted fields) and `confirmTaskPayment`
  ("Klopt" on a letter the AI confirmed). `confirm_automatically` refuses a task with any payment
  field, and the autopilot never builds one.
- **A change never wipes and always leaves a trace** (review of PR #133, I1). Only a filled-in value
  that differs changes; an empty or partial body clears nothing (a detail is removed only by naming
  it in `clear`, second review of PR #133). Every change writes one history line on the letter, `task_payment_changed`, with the
  actor and the names of the changed fields in `note`, never a value. No audit row: the audit log's
  closed list is for administration (members, devices, settings, exports), and a payment detail is
  letter content like a task's date (`task_deadline_set` is history only too).
- **Second review of PR #133, minors.** A task made at review with payment data writes the same
  `task_payment_changed` line as an edit (fields only). `confirmTaskPayment` takes `clear` (names
  of details to take away; same rights and history line; 422 `validation_error` for an unknown
  name or one also given a value). Two accounts printed close together stay refused
  ("betaal aan NL1 of NL2" proposes neither; the person fills in the one meant): a "nearest
  account wins" rule was tried and dropped, because the own account next to the payee's must
  never be proposed. An account counts only with no other account within 60 characters of it
  or of the pay instruction (one NFC-normalised string, so lengths agree). Migration numbers
  `documents/0037` and `0038` clash with `feat/build-b3..b5` and `feat/build-c4/c5`; the
  integration branch resolves them with merge migrations.
- **Who may change them** (my reading of "the assignee or an editor who may work the task"): a task
  given to a member is changed by that member or a workspace admin (403 `forbidden` for the others);
  a task given to nobody by every member who may edit the letter, as for ticking it off or filling
  in its date. A viewer never; a letter the member does not see, or in the trash, answers 404.
- **The IBAN check** (`seen`, `first`, `differs`) compares digests with the `pay` tasks of earlier
  letters of the same sender (case-folded), read through `visible_documents`, so a letter the member
  may not see or one in the trash does not count.
- **AI fields** `factuur.iban`, `begunstigde`, `betalingskenmerk` are non-null strings ("" = absent),
  so strict structured output gains no union types. A value is proposed only when its quote is in
  the letter, at most 200 characters, prints it, and its check holds; nothing on a direct-debit
  letter. With several IBANs in the letter, only one whose quote has a pay instruction within 60
  characters of that IBAN and no other IBAN in that window (`payment.pays_to`). A 16-digit reference
  must be printed as one number in the quote and the letter (`reference_spans`), never pieced
  together from the quote's digits; other numeric references stand alone (no digit glued on). The AI trial set was not run for these fields.
- No new dependency.

## 2026-12: Retention defaults (design A, Task 8)

- **The date.** `retention.default_until`: 31 December of (the letter's year, else the confirm's
  year) plus the years. Approximates the fiscal "end of the calendar year" rule; for a lawyer or
  bookkeeper to check. Defaults 5 (home) and 7 (business) live in `workspaces/services.py`, set at
  creation only; existing workspaces and existing letters are not changed (an empty
  `retain_until_source` with a date means "set before the source was kept"). A backfill is a button.
- **Which years.** The longest of the workspace's and the labels' years; a tie names "default".
  Letters of the types `information`, `other` and an unknown type get no term, from the workspace or a label (review ruling). A default never shortens or replaces a later date, and is not set
  when it is past already. `retain_until_source`: "" / `manual` / `default` / `label`; a hand edit,
  also clearing the date, makes it `manual`, and a `manual` source is never touched by a default or the backfill.
- **When.** At confirm (`review._store_confirmation`), when a label with years is added
  (`organise.add_label`), and at the end of a person's `set_labels`. History line
  `retention_changed`, origin `system`, no actor. Not audited per letter; the settings are
  (`retention_default_changed`, `label_retention_changed` with the label's id) and the backfill
  (`retention_backfill_run`, count). Label years: admin only (403 otherwise).
- **Autopilot.** `AUTOPILOT_NOTICE_VERSION` 3 adds the sentence of spec S 9.1. An older
  agreement keeps its older scope (`Autopilot.retention` false: no default on an automatic confirm
  or an automatic label add); the first person's touch gives the date. The sentence does not name
  label terms, as the spec words it: flagged for the owner.
- **Twin purge.** `retention.check_removal` allows purging a duplicate whose kept twin (taken from
  the latest `trashed` event with origin `merge`, related letter) is live, not marked for purge and
  retained as long or longer; otherwise it fails closed. The signature is unchanged.
- **Backfill.** `retention_backfill.run` (job `apply_retention_defaults`, queueing lock per
  workspace) works in batches of 200 as the system, over every letter; the button's count is what
  the admin sees (`visible_documents`).
- No new dependency.

- Origin `rule` counts as automatic for the notice gate (`organise.RETENTION_AUTOMATIC_ORIGINS`); `AUTOMATIC_ORIGINS` itself is unchanged, as it also marks links `automatic`.
## 2026-12: Toegang tot je post

Spec `docs/superpowers/specs/2026-12-09-hulp-meekijken-postkamer-design.md` (S), plan
`docs/superpowers/plans/2026-12-09-hulp-meekijken-postkamer.md` (P). Stijn answered B1 to B13
*ja* on 2026-12-09, each exactly as recommended in S 16.

### The owner's answers (S 16)

- **B1.** Delegation comes back as one concept, "toegang tot je post": a person gives a member
  sight of the post on their name, at a level, until an end. It is an arm of
  `brievie_my_post_ids` with the end as a predicate (`ends_at > pg_catalog.now()`), so nothing
  waits for a job to close it.
- **B2.** The words are Meekijken (`see`, "View"), Helpen (`handle`, "Help"), Hulp ("Helper")
  and Vervanger ("Substitute").
- **B3.** "Namens" is a mention in the history ("Anne namens Mama"), not a third level.
- **B4.** A hulp is never in arm 1 ("Iedereen ziet alle post", "Beheerders lezen alle post") or
  arm 4 (sorting), in SQL.
- **B5.** An end date is required for a hulp (at most 12 months, renewable) and a vervanger (at
  most 90 days); between full members it may be left out.
- **B6.** Private post goes in only by the person's own tick, with the password typed again.
- **B7.** An admin never puts private post in a grant for a person without an account, care
  post included.
- **B8.** An admin never sets a vervanger for a person with an account; illness is emergency
  access.
- **B9.** A hulp creates the account at home or over the VPN; the two-step rule stays.
- **B10.** Nothing seen through a grant goes to the phone's calendar or widget.
- **B11.** The mailroom is validated first (conversations, a jurist); no code is planned.
- **B12.** A server admin may create a workspace in the web interface (R40 changes; the line
  follows with that task).
- **B13.** After a restore every grant pauses until the person or an admin confirms it again.

### Earlier rulings

- **R43 is withdrawn** (B1): delegation is no longer "later".
- **R40 changes** (B12): a server admin may make a workspace in the web as well as with
  `manage.py create_workspace` (`createWorkspace`, Tasks 19 and 20; see "A new workspace in
  the web" below). The kind's values stay as R40 set them.

### Plan rulings (P)

- **P1.** Read-only enforcement ships with the first slice: `brievie_own_post_ids`,
  `visibility.only_through_grant`, `grant_read_only` and `grant_not_allowed` land with the level
  `see`, so a `see` grant can never edit, share, publish or trash.
- **P2.** The three core audit codes (`post_grant_created`, `post_grant_changed`,
  `post_grant_ended`) ship with the service, so a grant never exists without its row.
- **P3.** The phone's calendar is filled from `listTasks`; B10 is held by the app through
  `through_grant` on tasks, and the iOS rule must ship before the hulp does.
- **P4.** The restore step only sets `suspended_at`; the bookkeeping job writes the audit row and
  the notices afterwards (only `record()` writes audit rows).
- **P5.** The service is `apps/people/post_grants.py`; `visibility.record_grant` keeps its name
  and meaning (the `access_granted` history line).
- **P6.** Care post follows S 4.5 and B7: a scanned Zorg letter is private, so an admin-made
  grant does not show it.
- **P7.** `recompute` comparing `(user, reason, expires_at)` lands with shares that have an end
  date.
- **P8.** Renewing a suspended grant is `updatePostGrant` with the preview again.
- **P9.** Slice order G, W, iOS notes, V, A, R, WS, then H and P.
- **P10.** One slice-local error code, `grant_level_unavailable` (422): `handle` is refused until
  the slice that allows it, and `includes_private` until the private-post slice, so no slice
  half-supports a level. Deleted once nothing raises it.

### Builder calls (slice G)

- **`only_through_grant` compares without emergency on both sides.** The plan says "the full
  condition holds and the condition without grants does not". Taken literally, a letter read
  only through emergency access would also count as "only through a grant" and its never-actions
  would answer `grant_not_allowed` instead of `emergency_read_only`. So both sides leave out the
  `emergency` reader rows: emergency access keeps its own code, unchanged.
- **A grantee's opening is not an addressee's opening.** `documents.reading` asks
  `brievie_own_post_ids` (not `brievie_my_post_ids`) whether the opener is an addressee, so a
  `see` grant never marks the person's letter "geopend" for them (S 4.3: "Gelezen" for
  themselves only). The grantee's own `opened_at` is still written (S 7, "laatst geopend").
- **An end in the past is refused** with 422 `validation_error` ("Kies een einddatum in de
  toekomst."); S 6 names no code for it.

### After the security review of PR #124

- **A grant holds only in the world it was given in, in SQL (I1, M7).** The arm in
  `brievie_my_post_ids` also asks:
  - the person is a person, not a department, and not the receiver's own;
  - a person's own grant (`origin = person`) holds while the person is still linked to its
    giver; an admin's while the person has no account;
  - the receiver has been a member since before the grant (`created_at`), so a removal and a
    new invitation bring no old sight back.
  The services keep the books: removal ends the receiver's grants (`member_removed`) and the
  ones the member gave (`person_unlinked`, a new end reason). A link change ends what no
  longer holds (`person_unlinked`, `person_activated`). Each end is audited as the system.
- **Only a new grant is checked by `PostGrant.save()` (I2).** Ending and suspending always
  work.
- **"Alles exporteren" leaves out letters seen only through a grant (I3).** This is
  `visibility.grant_only_ids`, the same question as `only_through_grant`.
- **Tasks follow the edit question (I4).** Whoever may only look (a `see` grant, emergency
  access) is no assignee, and an assignment to them is released (`visibility.editors`).
- **An expired but open grant is closed by `give` (M4)**, audited `expired`, before "heeft al
  toegang" is asked.
- **A "try again" database error in a grant question is raised (M5)**, not read as a refusal.
- **The restore check knows `brievie_own_post_ids` and the four `post_grant_*` policies
  (M2).** It checks each only in a back-up that has the migration that made it
  (`workspaces.0011`, `people.0007`).
- **Emergency access and grants (M9).** Opening emergency access gives no emergency row on
  letters the admin already reads through a grant. If the grant ends during the hour, those
  letters close with it, and the audit's `document_count` leaves them out. Accepted: it
  narrows sight, never widens it.

### The grant API and the bookkeeping job (plan Tasks 8 and 9)

- **An end is a moment (review M10).** `ends_at` is the moment access ends. A client that
  picks a day sends the last moment of that day in Europe/Amsterdam (23:59:59), and every
  display shows the day of `ends_at` there. The audit's `until` is that day.
- **`updatePostGrant` keeps what is left out.** An empty `level` keeps the level; `ends_at`
  left out of the body or sent as null keeps the end, and `no_end: true` (default false)
  says "no end" (a gain: it needs the preview of the change, `previewPostGrant` with
  `grant_id`). Both at once is 422 `validation_error`. (Review of PR #126, M6, done in b3:
  first null meant "no end", which a generated client cannot tell from left out.)
- **The list leaves out a grant whose end passed at once**, also before the job recorded
  it; a paused grant is listed (`suspended`), so "Gepauzeerd na herstel" can be shown.
- **"Laatst geopend" is its own moment per grant (review of PR #126, I1).**
  `PostGrant.last_opened_through_at` is written by `post_grants.note_opening` when the
  receiver opens (`markDocumentRead` on a confirmed letter) a letter they see only through
  the grant (`only_through_grant`). So it counts no co-addressed letter, no letter seen by
  another right and no opening before the grant. It moves on every opening, and "Markeer
  als ongelezen" leaves it. A trashed letter cannot be opened. It is one moment per grant,
  never which letter, and has no audit row. It is shown to the person and admins only.
- **The job only keeps the books.** `record_ended_grants` (every quarter hour, one at a time)
  and the nightly check end expired rows (audited `expired`), release task assignments and
  remove the receiver's running (`pending`) member export; a finished one holds no grant
  letter and stays (review M1). Sight itself closed at the database already.
- **A grant whose end passed is not found for a stop or a change (review M4, M5)**, also
  before the job recorded it: neither would book the expiry. Renewing is a new grant, which
  records the expiry first (M4 of PR #124).
- **A member's removal locks its grants at once (review M2)**: received and given, one
  id-ordered statement, as the job locks its rows.
- **The batch questions ask the helpers once per member (re-review N3).** `grant_only_ids`
  and `editors` read `brievie_my_post_ids`, `brievie_own_post_ids` and the other helpers in a
  `MATERIALIZED` CTE per member, as `viewer_pairs_sql` does, not per letter.
  `grant_only_ids` answers at once without a query over the letters when the member has no
  grant sight at all (`has_grant_sight`), which is the common case. Both are measured in
  `visibility-perf` (`task_flags_my_tasks`, `through_grant_my_tasks`; the admin export's
  full pass `export_grant_only_ids` is measured and shown, not gated: an export is no list
  of S 4.9.5) on a world with 25 grants and 5 future hulpen.
- **`through_grant` on tasks (P3)** is the same question for the letters of the listed tasks
  only; the app keeps those tasks out of the phone's calendar and widget.

No new runtime dependency.

### Helpen: what a `handle` grant may change (plan Task 12)

- **"May edit" is `brievie_handle_post_ids`.** It is the text of `brievie_my_post_ids` with one
  more predicate on the grant arm (`g.level = 'handle'`), so the end, the pause and the walls
  are never a second copy (a test compares the two texts). No policy calls it; the restore
  check knows it from `workspaces.0012`. `can_edit`, `require_editable` and the batch
  `editors` use it; `only_through_grant`, `grant_only_ids` and `through_grant` stay on
  `brievie_own_post_ids`. P10's `grant_level_unavailable` stays for private post only.
- **The allowed list of S 4.3 is closed.** Through a grant a helper may: confirm the review
  (sender, type, date, summary, tasks, labels; the same addressees again), take the AI's
  confirmation back (`reopenDocument`), "Brief afhandelen", set labels, take or say no to a
  label proposal, undo a rule's label, work the tasks (complete, reopen, wait, date, snooze),
  and scan for the person. Everything else on the letter answers 403 `grant_not_allowed`:
  addressees (also in a confirm, an undo, a proposal said yes or no to, a new person),
  private or public (also in a confirm), "Delen met", trash, restore, purge, AI retry,
  "Bewaren tot" and an own document's details, and both duplicate choices (a merge trashes
  a letter and moves addressees; "two letters" is for good). A `see` receiver keeps
  `grant_read_only` first: the read-only check runs before the new ones.
- **The writers ask it too, not only the endpoints.** `organise.set_addressees`,
  `add_addressee` (by a hand, not a rule or the autopilot) and the addressee undo,
  `visibility.make_public` and `set_shares` refuse through a grant. `make_private` refuses a
  hand through a grant (the Zorg label by hand included: the whole label change is
  refused), and when a rule or the Zorg label makes the letter private during a helper's
  request (actor: the system) the helper is not made its reader and the flip is the
  system's: the letter closes for them. So no share or reader row outlives a grant's end.
- **A task goes only to the helper or to the person's account.** Through a grant,
  `assignTask` answers 403 `grant_not_allowed` for any other member, an admin's right to
  take someone's task does not come with the grant, and `listTaskAssignees` offers only
  those two. A helper is an editor, so the person may give them a task.
- **The role still caps.** A `viewer` with `handle` reads only (the endpoints' role checks;
  `can_edit` says no).
- **The spec's closed list of end reasons gains `person_unlinked`** (review of PR #126, M12):
  the person was unlinked from the account that gave the grant, or the giver left. It is a
  `PostGrant.EndReason` since b1 (`people.0008`); the spec file is not in this repository,
  so this line is where its list is completed.

### "Namens" and the vervanger (plan Tasks 13 and 14)

- **"Namens" is a mention, never an actor.** `DocumentEvent.on_behalf_of` (and its name, a
  copy) is set only by `visibility.new_event`, the one writer of a history line (an AST test
  holds the rest of the code to it; the duplicate merge's `bulk_create` keeps no actor of a
  helper). It is set for a change by hand (`user`, `suggestion`, `undo`) of a member who is
  no addressee and manages none, on a letter a grant opens to them
  (`visibility.opened_by_grant`: the grant arm's own SQL, so the end and the pause hold); on
  two granted addressees the first by name. The actor stays the member; a rule's or the
  system's line names nobody, and no audit row carries it. The web shows "Anne namens Mama
  rondde een taak af": the actor's part of the existing line, not the plan's literal
  "Anne namens Mama: taak afgerond", so every kind of line reads the same.
- **The server knows a vervanger by `PostGrant.preset`** (plan Task 14, Step 1): `""` or
  `substitute`, sent by the dialog at giving, part of the confirmation token, never changed
  afterwards and no audit value (S 7's keys). A vervanger needs an end (422
  `grant_end_required`) of at most 90 days from the moment of giving or renewing (422
  `grant_too_long`); the cap is not a guess from the workspace kind. Without a preset a
  grant between full members may have no end (B5, Thuis).

### After the review of PR #128 (helpen's side doors)

- **I1: a helper's confirm leaves the addressees the person's.** Through a grant,
  `sets_organisation` with the same addressees confirms the letter and its labels, but
  leaves open addressee proposals open (only label proposals are said no to) and keeps
  `automatic` on the addressee links, so the person can still undo the autopilot's pick.
  Everyone else's confirm is unchanged.
- **I2: scanning gives a helper no scanner's rights, also after the grant's end.**
  `only_through_grant` counts "scanned it, not done yet" as one's own only for someone whom
  none of the letter's persons ever gave a grant (`_OWNS` with `_HELPED_FOR`: open, paused
  or ended, any level; also in the batch `grant_only_ids` and `has_grant_sight`, so a
  former helper's "Alles exporteren" leaves such a letter out). One definition everywhere,
  the same as `make_private`'s (`scanned_as_helper`); a colleague who once had a `see`
  grant from the person counts too (re-review of PR #128, I1 and minor 3). A helper who scans for the person keeps the
  review (confirm, labels, tasks; addressees while none is the person's yet), never the
  never-actions. `reopenDocument` through a grant answers 403 `grant_not_allowed` when the
  scanner would see the letter again by scanning alone (the scanner arm would outlive the
  grant); the message says whether the caller or someone else scanned it. `make_private`
  and "Privé maken" never keep as a reader a scanner who holds or held a grant from one of
  the letter's persons (`post_grants.ever_granted`, read only to take away): private post
  never reaches a helper, also after the grant's end. The persons are read from the
  addressee links as well as the column, and a confirm sets the addressees before the
  labels, so a confirm that names the person and makes the letter private (chosen, the
  Zorg label or a rule) does not miss the helper (re-review, I2). Any other scanner keeps
  the letter, as before.
- **Private post never reaches a helper, by any route (second re-review of PR #128).**
  - Every writer that sets persons and labels together sets the persons first (the
    confirm, an own upload, a merge), so a Zorg label that makes the letter private knows
    its persons. The autopilot already did; a rule plans its addressees as proposals once
    it makes a letter private.
  - `only_through_grant` is asked on the letter's links (the column is synced only at the
    end of an `addressee_scope`). Where everyone sees all post (Thuis) nobody is "only
    through a grant", so `make_private` also treats as a helper a non-admin whom a person
    on the letter ever gave a grant, unless the letter is on their own person, department
    or managed person (`visibility.helper_of`; third re-review). A helper never makes the
    person's letter private by hand (403 `grant_not_allowed`; 409 `grant_letter_private`
    when the same request made it the person's: a confirm or an upload), and is never
    kept as its reader when a label, a rule or the confirm's retry makes it private (the
    flip is the system's; `set_document_visibility` adds back only whom `make_private`
    kept). The order of the requests does not change the outcome.
  - **Ruling of the third re-review (replaces "no scanner with any grant on a letter
    without persons"):** a letter made private before any person is on it keeps its
    scanner as its reader, also a helper: private stays private, nobody else in the
    household sees it. The scanner's share goes only when a person who ever gave them a
    grant is named on the letter.
  - **The hand-over.** A confirm by the letter's scanner who helped its person, that names
    the person (or makes the letter private once it is theirs), hands the letter over:
    the person reads it, the scanner keeps nothing, and the confirm succeeds with
    `can_read` false; also for an admin who once helped. 409 `grant_letter_private` stays
    for a helper who is not the scanner.
  - The confirm that names the persons makes a Zorg letter private when the label is on,
    care is private, and the last visibility line says the flip was skipped (never after
    someone made it visible again); it tries only when someone would read it, so a
    letter on a person without an account gets no repeated `private_skipped` lines.
  - `DocumentShare.kept_as` says why a share was made: "" chosen ("Delen met"),
    `scanner` or `actor` kept by `make_private`, `admin` (see below). When a private
    letter gets persons (the end of an `addressee_scope`), a `scanner` or `actor` share
    goes for someone one of them ever gave a grant and who has no other right (addressee,
    department, "beheerd door"); of an admin only the scanner's keep, never what she made
    private herself. A history line without an actor and an audit row say so. A kept share
    stays a keep when "Delen met" only sends it again (the dialog sends every current share
    back, so that is no choice; re-review 4, I1). Only a share the save adds is chosen: to
    let a helper keep the letter for good, untick and tick them again (with history and
    audit lines). Over-dropping fails closed.
  - **Never nobody's.** When a helper is left out (or their keep goes) and nobody else
    would read the letter (a person without an account and no manager; Thuis has emergency
    access off), the workspace's admins read it (`kept_as=admin` shares). It never becomes
    visible to the household by this, and never unreadable: also the admin whose own keep
    just went gets the letter back as an admin (re-review 4, I2).
  - The confirm's retry of a skipped Zorg flip is skipped again only when nobody is
    signed in and nobody would read it. A signed-in confirmer leaves it to `make_private`:
    it keeps them, or (a helper) leaves them out, and the confirm answers 409
    `grant_letter_private` unless they scanned it.
  - **A helper never shares the person's letter with himself** ("Delen met", 403
    `grant_not_allowed`; in Thuis he sees a visible letter anyway, but the share would
    outlive the grant). Putting his own person on the letter as a co-addressee stays a
    member's right: then he is no helper of that letter.
  - **The scanner's hand on a letter that is already the person's: office and Thuis
    differ.** In the office the confirm answers 403 `grant_not_allowed` up front (the
    letter is his only through the grant). In Thuis he sees it as a household member, so
    `visibility:"restricted"` hands it over (200, `can_read` false). It only narrows sight,
    and the person can make it visible again; accepted.
  - **An admin who once helped: the order of the requests can matter.** With the Zorg
    label first (the autopilot) her `scanner` keep goes when the person is named and she
    reads it only as an admin if nobody else would. With Zorg and the person in one confirm
    of her own she is kept as `actor`, the rule for every member who makes a letter private
    herself. Accepted: it is the general actor rule, nothing extra for a helper.
  - **A hand-over where the person is never named** keeps the helper-scanner as the only
    reader, without a notice. That is the ruled residual of "the scanner keeps it until
    the person is named": he held the paper, so he gains nothing.
  - Accepting the person's chip on a private letter hands it over silently (no
    `keep_own_access`; the answer is built for a letter he no longer reads). UX only, no
    leak.
  - `set_addressees` judges the hand once, on the letter as it was, so the order of the
    addressees does not change the answer.
  - A merge judges the hand once too, before it adds `other`'s persons.
  - A side effect of "any grant ever": someone who once had a grant from a person, also an
    ended `see` grant, can no longer correct or undo the addressees of a letter of that
    person they scanned (403 `grant_not_allowed`); the person or an admin does it.
- **Left for slice H:** the policy's scanner arm still lets a former helper read (and
  confirm, label, work on tasks of) a letter they scanned while it is not done: left in
  review at the end, or reopened by the person. Closing it needs the policy itself (for
  example a `brievie_granted_ever_person_ids(uid)` in the scanner arm), a migration and a
  visibility-perf run.
- **M9: a letter a rule or the Zorg label makes private in a helper's confirm** is left for
  the person: 409 `grant_letter_private`, nothing stored (before: 409 `would_lose_access`).
- **M1: a vervanger helps.** `preset=substitute` needs level `handle` at giving and at a
  change (422 `validation_error`); the dialog locks Helpen while Vervanger is ticked.
- **M2: the 90-day cap holds for the preset only.** A `handle` grant without a preset may
  have no end between full members (B5); the hulp's cap (slice H) is derived from
  `is_helper`, never from a client's field.
- **M4: "namens" only where the grant alone opens the letter** (`opened_by_grant` asks
  `only_through_grant`'s question and `visibility = 'workspace'`).
- **M7:** `post_grants.giving_accounts` counts `handle` grants only.

### Audit, notices and the pause after a restore (plan Tasks 15 to 18)

- **`post_grant_suspended`** (values `member`, `reason`: `restore`) completes the closed
  list (audit migration 0015). Every path writes a pause into the books exactly once
  (`suspension_recorded`): the job, the nightly check, a renewal or an end that comes
  first. A grant that is paused and whose end passed is recorded paused, then ended.
- **P4: the restore pauses, the job records.** `close_interrupted_runs` runs
  `suspend_restored_grants` right after `pg_restore`, before any service, in one transaction
  with closing the runs and settling the queue (not the load's: `pg_restore
  --single-transaction` commits on its own). Per workspace with `brievie.workspace_id` and the actor `system` set, so it
  works for the restore's superuser and for the table's owner alike (the forced RLS binds
  the owner). The SQL lives in the seam module (`visibility_sql.SUSPEND_OPEN_GRANTS`); a
  dump without `people_postgrant` (`to_regclass` is null) pauses nothing. The function
  still returns the runs closed; the grants paused are a count in the log. The job then
  writes the audit row and the notices, releases and ends the receivers' running exports.
- **P8 and B13: only the person renews.** Renewing is `updatePostGrant` after
  `previewPostGrant`; a paused grant counts as a gain, also with the same level and end, and
  a token from before the pause is outdated (the pause is in the token's key). An admin
  cannot renew a person's grant (that would be the reinstatement B13 forbids); the
  checklist's "of een beheerder" applies once admins give grants (slice H, Task 23).
- **Notices.** `post_grant_received` (giving, and a change that gives more, a renewal
  included), `post_grant_ending` (both sides, three days before, once per grant and end
  date: `PostGrant.ending_notice_for`), `post_grant_ended` (both sides; never to whoever
  ended it). Values `person`, `member`, `level`, `until` (an ISO date, shown as "12
  januari" in the reader's language) only. "The reason in words" has no value key: an end
  by a third party (an admin) names them as the notice's actor, an expiry says "de
  einddatum is voorbij", every other end says only that it stopped.
- **A fifth notice, `post_grant_suspended`**, tells both sides of a pause (the plan names
  four codes; a pause is neither an end nor a gift). `post_grant_given` has no sender yet:
  only the person gives and changes until the admin's grant (Task 23).
- **No web change for notices:** the web shows the server's sentence per workspace.

### Fail closed after a restore, and the fixes of the review of PR #130

- **I2: a restore that did not finish never serves.** Chosen: a mark of the database
  (`ALTER DATABASE ... SET brievie.restoring = 'on'`, `apps.installer.freeze`), set by
  `restore_database` before `pg_restore` starts and reset by `close_interrupted_runs` in
  the transaction that pauses the grants, as its last statement. Every start refuses while
  it is set: `prepare.judge` reads it with the database's state, before the gate and before
  anything changes (`refused:restore_incomplete`, a Dutch sentence that says to type the
  same restore command again). Why this one: a setting of the database is outside the
  dump and outlives a killed one-off, a dropped connection or a queue that cannot be
  settled; it needs no file in a volume (the three layouts mount different ones) and no
  change to `pg_restore`. The load and the pause in one transaction (option b) cannot be
  had: `pg_restore --single-transaction` commits by itself and takes no statement after the
  dump. Every layout starts through `prepare_server` (`init`, or the supervisor's check in
  one container), so one check covers them; `one-gate` proves it in one container
  (`restore_incomplete` leg), `tests/test_restore_incomplete.py` the failure between load
  and pause, the retry that clears it, and a load killed half way. A retry is the same
  restore (`--replace` drops and refills the database, marked again). The hersteltest's
  scratch database gets the mark too and is dropped. `thaw` leaves it alone.
- **I1: both ways into a paused grant ask the restore question.** "Opnieuw bevestigen" and
  "Wijzigen" on a paused grant open the preview first, say the helper can view the post
  "weer" (never "langer") and ask "Had je deze toegang gestopt nadat de back-up gemaakt
  was? Kies dan Annuleren en daarna Stoppen."; the person's pause notice asks the same.
  Any confirmed change of a paused grant brings it back, a shorter end or a lower level
  too (tested): the person confirmed the preview, and a paused grant is never changed
  without it. The `updatePostGrant` description says so.
- **Minor rulings.** A second restore leaves a grant the dump holds paused as it is
  (`suspended_at IS NULL` in `SUSPEND_OPEN_GRANTS`): one audit row, one pair of notices.
  `post_grants.keep_books` records the ends (and the ending notices) even when the
  pauses' books fail, then raises that failure, so the job fails and runs again. The
  notice side is read from the stored key (`person` for the receiver), not from a name that
  can be empty. The raw context helper is `raw_system_context_params(workspace_id)`: the
  system only, and `tests/test_actor_callers.py` allows `RAW_CONTEXT_SQL` in `context.py`
  and `backup/restore.py` alone. Not changed: the receiver's row reads "Je kunt de post van
  X bekijken" next to the badge "Gepauzeerd na herstel" (B3's sentence; the badge says it).
  Release: the pause ships with the first grants, so PRs #126, #128 and #130 are released
  together (P9).

### A new workspace in the web (plan Tasks 19 and 20, B12)

- **`createWorkspace`** (POST `/api/v1/workspaces`, `auth=session_auth`: a device token gets
  401; on the public route only a session that passed the second step, through
  `session_allowed`). `apps.workspaces.services.create_workspace_as_server_admin` checks the
  second step first (`has_factor` without `session_passed_second_factor`: 403
  `second_factor_session_required`), then, in one transaction, takes
  `lock_active_server_admins` and requires the caller among the active server admins (403
  `forbidden`), so a switch-off of server-admin rights running at the same time is either
  before or after, never half. It reuses `create_workspace` (the kind's values of R40, the
  workspace's own data key, the admin's person, the start set of labels), exactly what setup
  and the command make, and writes the server audit row `workspace_created` (`kind`), with
  the caller as actor (the command records the system). A blank name answers 422 with the
  command's sentence. No new error code, no new audit code, no new dependency.
- **The answer is `WorkspaceOut`** (`role` `admin`), the shape of `listWorkspaces`, so the
  switcher needs no new type. No colour and no phone for one workspace (S 14 items 2 and 3):
  not decided, so not built.
- **Where it lives in the web.** There is no single server page: the server admin's items
  sit in the account menu (Serverlogboek, Back-up, Herstelblad, Van buiten bereikbaar). "Nieuwe
  werkruimte" joins them, as the page `/server/nieuwe-werkruimte` (server admins only; the
  route sends anyone else to the start). The page carries B12's sentence "Wil je post
  scheiden binnen je organisatie? Maak afdelingen." above the form, reuses the setup's two
  kind cards and name field, and after creating refreshes the workspace list before it opens
  the new workspace's Mijn post, so the switcher shows it at once.
- **After the review of PR #132.**
  - *Throttle:* `createWorkspace` allows 10 per caller per hour (`CallerThrottle`
    `workspace_create`, `10/h`, one count per caller). The 11th gets 429 `too_many_attempts`.
    Each workspace brings a key, a person and the whole start set, so a script loop or a stuck
    retry must not fill the switcher. Ten an hour is far above what a server admin needs.
  - *Name:* `services.clean_workspace_name` refuses every control, format, line-separator and
    paragraph-separator character (Unicode Cc, Cf, Zl, Zp: new lines, tabs, zero-width, bidi
    controls, a byte-order mark) with 422 "Gebruik in de naam geen onzichtbare tekens en geen
    nieuwe regel." It turns runs of spaces (also a no-break space) into one. Emoji built
    with a zero-width joiner are refused too; plain emoji and accents stay. Only the web
    path checks this. Setup and `manage.py create_workspace` keep `strip()`, unchanged.
  - *Same name twice:* 409 `workspace_name_taken` when the caller already belongs to a
    workspace of that name (any capitals, after cleaning). The check runs under
    `lock_active_server_admins`, so two calls of the same admin (a retry after a time-out)
    run one after the other and the second sees the first. Another admin may use the same
    name: the switcher only shows a member's own workspaces.

## Export, integration and intake, slice 2: a rule on chosen letters

- **`runRuleOnDocuments` is a second job, not a parameter of `apply_rule_to_existing`.** The walk
  over all letters pages by id and has one queueing lock per rule; chosen letters are a list
  (1 to 500, deduplicated) and two choices are two asks, so `apply_rule_to_documents` has no
  queueing lock. It takes the first 50 ids, runs them under the asking admin's context and
  queues the rest as a new job (priority -1, as the walk), so a letter that arrives goes first.
- **The same guards as the walk, per batch:** the rule is read again (deleted or switched off
  stops the rest), a member who left stops it, letters only (never an own document), not
  `processing`, `LIVE`, and an id the asker may not see is not found under the row policy.
  Nothing says why an id was skipped, so the endpoint cannot be used to probe for letters.
- **Audit `rule_run` gains the value key `count`** (the number of distinct ids asked for, never
  the ids). `runRule` still writes the row without it.
- **The web offers the choice only on a result that belongs to the saved rule:** the form must
  equal what was last saved or loaded and the rule must be on; otherwise the result carries a
  hint to save first, so "Toepassen op N gekozen brieven" never applies an older rule than the
  one that was tested.

## 2026-12: the in/out layer, slice 3 (outbound base)

Export-integration spec S 5, plan Task 3. No endpoint, no screen: the guard, the consent and
delivery tables, the `deliver` job skeleton and the `courier` process.

- **httpcore becomes a direct import, pinned `>=1.0.9,<1.1`.** It was already installed (httpx
  depends on it). `apps.common.outbound` drives `httpcore.ConnectionPool` with its own
  `NetworkBackend` (`PinnedBackend`) instead of httpx: httpx 0.28's `HTTPTransport` takes no
  network backend, and swapping its private `_pool` would break silently on an update.
  httpcore reads no proxy variable from the environment (httpx's `trust_env` does), so a
  `HTTPS_PROXY` cannot send a call past the judge. The pin keeps the minor version the CI job
  `outbound-pin` proved; a new minor is a new proof.
- **The pin, proven first.** `PinnedBackend.connect_tcp` dials the judged address for the one
  judged origin (name and port) and refuses any other origin and any unix socket; httpcore
  starts TLS on that connection with the origin's name as `server_hostname`, so SNI and the
  certificate check use the name. `outbound-pin` proves it on a runner: the name resolves to
  an unroutable decoy (192.0.2.10 in /etc/hosts), the server on 127.0.0.1 sees SNI and Host
  with the name, the same server with a certificate for another name fails, the system bundle
  does not trust the throwaway CA, a 302 is not followed, a 1 MiB answer is cut at 64 KiB and a
  server that drips a byte every half second ends at the call's deadline. The fallback of
  S 5.2 (a socket of our own) was not needed.
- **One deadline for the whole call.** httpcore's timeouts are per read or write; each read and
  write of a pinned connection gets the time left until the call's end (60 s), so a dripping
  receiver cannot hold a `courier` slot.
- **`judge_address` allows only what is global or one of the private ranges** (10/8,
  172.16/12, 192.168/16, CGNAT 100.64/10, fc00::/7); everything else that is not globally
  routable is refused, besides the named refusals of S 5.2. 6to4 and Teredo addresses are
  refused whole (they tunnel to an IPv4 address the judge cannot see); IPv4-mapped and NAT64
  (64:ff9b::/96) addresses are judged as the IPv4 address inside. A scoped IPv6 answer is
  refused. When the container's own addresses cannot be read (`/proc/net`), every call is
  refused (fail closed).
- **A 4xx other than 401, 403, 413 and 429 is `rejected`**, a failure code the spec's list
  lacks; it gives up at once.
- **A process of its own, `courier` (uid 10008, groups `data`, `parse`, `db`).** It runs
  Procrastinate's queues `outbound` and `mail` and nothing else, so a receiver that waits 60 s
  never holds up a letter's processing (S 5.1). `data` to open pages to send, `parse` for the
  mail rounds of a later slice, `db` for the socket as `brievie_app` (peer map line). No scan
  group, no back-up password; key files `secret_key` and `master_key` (it opens a sealed
  integration secret). Its environment list is `BRIEVIE_COMPOSE_REVISION` and
  `BRIEVIE_HOSTNAME` only. No compose change: the one-container image starts it under s6
  (`timeout-kill` 10 s, like intake). The compose-era `restore_install` stop command names
  the nine services and is not changed; the one-container restore stops the whole container.
  Its memory use on a NAS is not measured yet.
- **Consent per address, written only by `apps.integrations.settings_service.configure`**
  (a grep test). `Integration.consented_address` is the address the admin agreed to; a call
  goes only while it equals `address`. The history `OutboundConsentEvent` keeps host, port and
  the SHA-256 of the full address, never the address itself (a path or query may hold a
  token); it has no foreign key but the workspace, so removing an integration or a user keeps
  the history, and `brievie_app` may not UPDATE, DELETE or TRUNCATE it (migration REVOKE,
  tested as that role, like `AIConsentEvent`).
- **An integration secret is sealed with its kind, workspace, id and address in the AAD**
  (`paperless-secret-v1|` or `webhook-secret-v1|`, then the three joined by `|`), so it opens
  only for the address it was given for; a new address drops the stored secret.
- **A delivery follows its letter.** `OutboundDelivery` carries the document's visibility
  policies (`restrict_to_visible_documents`) and is removed with the letter. Its row is locked
  and written as the system (`tests/test_actor_callers.py` names the module); whether the
  member who started it, or the owner for a rule, still reads the letter is asked as that
  person through `visible_documents` at the moment of sending (S 5.6). A rule never sends a
  private letter or an own document; a member's private letter goes only with the second
  sentence confirmed. An owner who is no longer an admin pauses the integration
  (`owner_not_admin`).
- **Retries, a ruling: seven attempts in all** (the first, then after 1, 5, 15, 60, 240
  minutes and 12 hours), only for a code that can heal (`unreachable`, `timeout`,
  `server_error`, `rate_limited`, `interrupted`, `own_addresses_unknown`). The spec's "6
  attempts (1, 5, 15, 60, 240 min, then 12 h)" lists six delays; each delay is followed by an
  attempt, so the six are retries after the first. An automatic delivery that meets 1000
  waiting for its integration is recorded as `gave_up` with `queue_full` (visible in the log
  of deliveries), not silently dropped. Finished rows go after 30 days.
- **An attempt is counted before the call** (review of PR #127, I1). `prepare` counts it and
  sets `started_at` in its own short transaction; `finish` clears it. A row still marked when
  a job finds it again was interrupted (a stop with its 10 s `timeout-kill`, an OOM, a
  restart): that attempt is recorded as `interrupted`, which heals, so the next one waits its
  delay and the seven-attempt cap holds. The receiver may have the interrupted one; the
  senders (slices 4, 5) carry the delivery id so it can drop a repeat.
- **One waiting delivery per letter and way out** (review of PR #127, I2): a partial unique
  index on (integration, document, kind) where `state = 'waiting'`, and `queue_delivery` takes
  a transaction-level advisory lock on the same three before its check, so two queuings at
  once (a rule run and the confirm trigger, a double click) make one row; the loser's
  `IntegrityError` reads as "already queued". "Opnieuw sturen" adds a row only when none waits.
- **A delivery whose job was lost gets a new one** (re-review of PR #127, N1; the old M8).
  The periodic job `requeue_lost_deliveries` (every 15 minutes, queue `outbound`, at most 200
  rows a round, one short transaction per workspace, rows locked `skip_locked`) gives a new
  `deliver` job to a `waiting` row that was due more than 30 minutes ago and has no `deliver`
  job `todo` or `doing` (a job that failed outside the call, e.g. `finish` during a database
  restart). The new job goes through `prepare`: a row still marked `started_at` is recorded
  as `interrupted`, so nothing is sent twice by the sweep and the seven-attempt cap holds.
  Procrastinate's stalled jobs stay `retry_stalled_courier_jobs`'s.
- **"Already queued" means exactly that** (N2): an `IntegrityError` on queuing is swallowed
  only when a waiting row for the same integration, letter and kind is there; any other is
  raised. **A delivery is always queued for an integration** (N3): the column stays nullable
  for what a removed integration leaves behind (and slice 6's mail, which brings its
  recipient into the key), and `queue_delivery` refuses a null one, so the unique index's
  null-as-distinct never matters.
- **Framing headers are the client's alone**: Host, Content-Length, Connection,
  Transfer-Encoding, Expect, Upgrade and TE from a caller are dropped in any case
  (`outbound.request_headers`). `own_addresses_unknown` logs one error line per process per
  hour, not one per attempt.
- **A rule never sends what the autopilot confirmed** (S 5.6; review of PR #127, I3): the
  job's last check skips (`no_longer_allowed`) a rule's delivery (`started_by` null) of a
  letter with `confirmed_by_ai`. A member's button or manual rule run records the member and
  still sends it.
- **A stored secret that does not open stops the delivery** (`secret_missing`, the
  integration marked `broken`); nothing goes with an empty secret.
- **Own addresses unknown is loud.** When `/proc/net` cannot be read, every call is refused
  with `own_addresses_unknown` (it heals: retried) and an error line without the address;
  `one-check.sh stack` proves the courier uid can read them.
- **Known limits, accepted for now** (review of PR #127): name resolution has no own timeout
  (the resolver's retries come before the call's 60 s); the docker gateway and the NAS's LAN
  address are private and so allowed, though they can reach Brievie's own published port
  (senders fix the payload, admin only); failure codes tell an admin whether a host or port
  answers (no bodies are ever shown); a change of `ca_pem` needs no new consent (to be audited
  with the endpoints of Task 4).
- **No transaction open during the call.** `run_delivery` reads in one short transaction,
  calls outside any, and writes the outcome in another; it raises when called inside an
  atomic block (a transactional test proves both).
- **Left for later slices**: the endpoints, audit codes and notice text (Task 4), the real
  Paperless and webhook senders (`SENDERS` is empty, so a delivery of a kind without one gives
  up as `unsupported`), the mail columns (Task 6) and a setting that closes the private
  ranges server-wide (the judge has the switch, `allow_private`; nothing sets it yet).

## 2026-12: the in/out layer, slice 4 (webhook and `send_to`)

Export-integration spec S 5, S 7.3, S 8.1, S 12; plan Task 4. No new dependency.

- **`send_to` is a rule action of an automatic rule only**, to an active integration of the
  workspace with consent in force (`apps.rules.facts.sending_integration_ids`). The engine
  never plans it on a hope (an open proposal), never for a private letter or one the same run
  makes private, and once per integration however many rules name it. A rule keeps naming an
  integration that stopped (saved again without change); it then sends nothing.
- **When a rule sends** (S 5.6): on a person's confirm (origin `rule`, runs as the
  integration's owner) and on a manual run (`apply_rule_batch`, origin `rule_run`, runs as
  the member who started it). Never on `processed`, never for a confirm by the autopilot
  (`confirmed_by_ai`; `test_autopilot_confirm_sends_nothing`), never a private letter or an
  own document. A manual run sends a letter the autopilot confirmed: a member chose to.
- **M7, a ruling: an explicit `OutboundDelivery.origin`** (`member`, `rule`, `rule_run`)
  instead of inferring a rule from a null `started_by`. A `member` or `rule_run` row whose
  member is gone (SET_NULL) is skipped (`no_longer_allowed`), never run as the owner. The row
  also keeps the rule (SET_NULL) and its name for the history line.
- **M10, a ruling: a delivery belongs to the consent it was queued under.** `Integration.
  consent_id` is the `OutboundConsentEvent` of the consent in force (written only by
  `settings_service.configure`, cleared by `withdraw`); `queue_delivery` copies it to the row,
  and `prepare` skips (`no_longer_allowed`) a row whose consent is no longer the one in force:
  another address, a withdrawal, or a new consent to the same address. Nothing queued for A
  ever goes to B. A paused integration resumed by a new consent gets that admin as owner.
- **M6: a change of `ca_pem` is audited, not consented.** Every changed setting of an
  integration (`name`, `address`, `plain_http`, `ca_pem`, `secret`) gives one
  `integration_changed` row with only `{"setting": ...}`; no value, address or name of the
  integration is in the log (`TargetKind.INTEGRATION`, id only). A new address needs consent
  as before.
- **N6: the last failure and the last test are on the integration**
  (`last_failure_code`/`_at`, `last_test_code`/`_at`), including `own_addresses_unknown`, so
  the Koppelingen page says why nothing leaves. A success clears the failure.
- **The webhook.** `POST` of compact JSON in a fixed key order (`version`, `event`,
  `delivery`, `workspace`, `letter`, `link`, `sent_at`): ids, a link and the time, no content.
  `Brievie-Delivery` carries the delivery id, the same for every attempt, so a receiver drops
  a repeat (slice 3's interrupted attempt). `Brievie-Signature: t=<unix>,v1=<hex>` with
  HMAC-SHA256 keyed by the secret as shown (UTF-8) over `<t>.<body>`; `webhook.verify` checks
  a 5-minute window with `compare_digest`; a published vector is in the tests. Any 2xx is
  success. The secret is `secrets.token_urlsafe(32)`, made by the server, sealed as in slice 3,
  answered once with `Cache-Control: no-store` (create, a new address, "Nieuw geheim").
- **The link's base**: the first web address (`apps.common.links.web_urls`), else
  `https://BRIEVIE_HOSTNAME[:BRIEVIE_HTTPS_PORT]`, else a bare path. The courier's
  environment list gains `BRIEVIE_HTTPS_PORT`, `BRIEVIE_PUBLIC_HOSTNAME`, `BRIEVIE_PUBLIC_URLS`,
  `BRIEVIE_PUBLIC_WEB` and `BRIEVIE_VPN_HOSTNAME` for it (no secret).
- **Endpoints** (`apps.integrations.api`, all `auth=session_auth`, admins): list, preview,
  create, update (PATCH), renew-secret, test and delete. The preview judges only the form and
  a numeric address (no lookup inside a request); where a name points is judged at every
  call. **The test is a courier job** (`check_integration`, 202, 10 an hour per caller): the
  request never calls out (ATOMIC_REQUESTS), and its outcome lands in `last_test_code`.
  Delete withdraws the consent, skips what waits (`no_longer_allowed`, as the system) and
  removes the row. **Paperless cannot be added yet** (422 `integration_kind_unknown`): only a
  kind with a sender (`deliveries.SENDERS`) is offered, until slice 5.
- **The throttle** (S 5.5): a manual run's batch that sends to an integration with 200 or more
  waiting deliveries is deferred 5 minutes with the same `after`, so it resumes where it
  stopped. A batch holds at most 50 delivery locks (advisory locks live until the batch's
  transaction ends): the batch size is 50 divided by the number of integrations the rule sends
  to. `tests/test_rules_throttle_callers.py` makes every manual walker ask `throttled`.
  `apply_rule_to_documents` (`runRuleOnDocuments`, Task 2, PR #122) is not on this branch; it
  is held to the same test when it lands.
- **History** `sent_to` is written when the delivery is sent, not when queued: origin `rule`
  with the rule's name and no actor, or the member; `note` is the integration's name (the
  admin's word, BSN-masked), never its address.
- **A rule that sends is the web's** (review of PR #129, I2). `createRule`, `updateRule` and
  `runRule` answer 401 `web_session_required` to a device token when the rule in the request
  or the stored rule has a `send_to` action: a paired phone or a stolen token cannot make,
  change (also not to take the send out) or run a rule that sends letters away, as
  `sendDocument` is session-only (S 12). A web session on the public route counts only after
  the second step (`session_allowed`, in `SessionAuth`). A rule without `send_to` keeps the
  device token, so nothing existing breaks; the operations stay open on the public route
  (`OPEN_ON_PUBLIC_ROUTE`) and their contracts are unchanged (401 was already listed). The
  check sits in the endpoint (`_sending_needs_the_web`), before the service.
- **A new secret repairs a broken webhook** (review I1): `renewIntegrationSecret` on a webhook
  stopped with `secret_missing` returns it to `active` with the consent unchanged (same
  address, certificate and plain-http tick; `settings_service.configure` decides it). A paused
  webhook starts again only by the consent given again: the page asks the preview for the
  integration's own address and sends `consent_address` after "Ik ga akkoord", as the first
  time. The preview of an existing integration uses its stored kind (N1).
- **A rule sends a confirmed letter only** (review N6, N12): `_sendable` for origin `rule` and
  `rule_run` requires `done`, and a manual run queues nothing for a letter nobody checked yet
  (`needs_review`): that one goes by the confirm trigger once a person confirms it. A letter
  reopened after its confirm waits for the next confirm (its delivery is skipped,
  `no_longer_allowed`). A member's own "Versturen" keeps sending an unconfirmed letter.
- **"At most one sent" lasts as long as the sent row** (review N11): `queue_delivery` dedupes
  on `waiting` and `sent` rows, and `sweep_finished` removes sent rows after 30 days. A
  re-confirm or a new run after that sends again; the receiver drops a repeat on its own
  `delivery` only within one delivery. Accepted for slice 4: a re-send after a month is a
  person's act (a confirm or a run). A slim sent marker is for later if receivers ask.
- **The test codes tell a network's answers apart** (review N9): `last_test_code` says
  `unreachable`, `timeout`, `tls_failed` or `server_error` for the address, so an
  administrator can learn whether a private host and port answers. Accepted: each address
  needs that administrator's recorded consent, the test is throttled (10 an hour per caller),
  and an administrator of a home server can already reach that network. The codes stay,
  because they are what makes "Test" useful.
- **A test never signs with an empty key** (review N8): `jobs._checker` answers
  `secret_missing` for a webhook without a secret, as `webhook.send` refuses.

## 2026-12: the in/out layer, slice 5 (Paperless-ngx)

Export-integration spec S 5, S 7.2, S 12; plan Task 5. No new dependency (the client is
`apps.common.outbound.call` and the standard library).

- **The CI job `paperless-proof` is the source of every Paperless fact below.** It runs
  `ghcr.io/paperless-ngx/paperless-ngx:3.5.1@sha256:8508853b8a0f8394074260957d0be186c8c64f346973b24a7583de4580f306b9`
  with `redis:8.4.0-alpine@sha256:4eec4565e45aa0b3966554c866bc73211e281b0b3d89fe9a33c982e6faca809d`
  (both pinned by digest, test-only, never in an image Brievie ships), probes the API through
  the guarded client (`allow_plain_http`, the container's bridge address) and then runs
  `apps.integrations.paperless_api` end to end, failing on any check that does not hold
  (`.github/scripts/paperless-proof.py`). A new Paperless version is a new digest and a green
  run of this job.
- **Observed on 3.5.1** (CI run of 10-12-2026):
  - `/api/` answers 302 to `schema/view/`, with or without a token; the guard follows no
    redirect, so Brievie never calls `/api/` and always uses the trailing slash (`/api/tags`
    answers 302 too). A wrong or missing token answers 401 on every listed endpoint.
  - API versions 9 and 10 answer, 8 and 11 answer 406; the default is 10 (`X-Api-Version: 10`,
    `X-Version: 3.5.1`). Brievie pins `Accept: application/json; version=10`.
  - Correspondents, document types and tags: `name__iexact` matches the same name in any
    case and not a part; an unknown filter is ignored (so the client checks the name again
    itself); creating an existing name answers 400 `{"error": ...}`, another case is a new
    object; a made object gets `matching_algorithm` 1 (any word) unless Brievie sends 0
    (none), which it does, so Paperless never auto-assigns Brievie's names to other files.
    Odd names (quotes, slashes, accents) round-trip.
  - Rights: the client runs end to end as a user with only `add_document`, `view_document`,
    view and add of correspondents, document types and tags, and `view_paperlesstask`
    (without the last, `/api/tasks/` answers 403); SELFHOST lists exactly these.
    A user with view rights only gets 403 on a create and does not see the
    administrator's objects; a user without `add_document` gets 403 on `post_document`. Both
    end in `paperless_forbidden` on the delivery and the integration's last failure (a
    401 is `unauthorized`, as for a webhook); neither stops the integration.
  - `post_document` answers 200 with the task id as a bare JSON string; a bad `created`
    answers 400. `/api/tasks/?task_id=` (version 10) is a page whose row has a lower-case
    `status` (`pending`, `started`, `success`, `failure`), `result_data.document_id` and
    `related_document_ids`; an unknown task is an empty page. A file Paperless cannot read
    ends `failure` with `result_data.error_message` (`paperless_consume_failed`).
  - **The same file posted twice becomes two documents** (both tasks `success`, a new id
    each, `duplicate_documents` empty): Paperless 3.5.1 does not refuse a duplicate, so the
    code `paperless_duplicate` is kept only for a task that names one.
  - A document's `checksum` is the **SHA-256** of the original (the metadata's
    `original_checksum`, 64 hex), not MD5. `checksum__iexact=<sha256>` finds exactly that
    document; `checksum=` and `original_checksum__iexact=` are not filters and answer every
    document. The client therefore asks `checksum__iexact` and counts a hit only when the
    document's `/metadata/` names the same `original_checksum`.
- **Idempotency.** The receiver cannot carry Brievie's delivery id, so the sender looks the
  file up by its SHA-256 right before the hand-over and treats a hit as sent
  (`remote_id` `doc:<n>`). The file is byte-identical on a retry (the original, or
  `documents.pdf.write_pdf`, which writes no date or random id). Not closed: Paperless
  consumes asynchronously, so a retry while the first copy still waits in Paperless's queue
  finds nothing and posts a second copy. The first retry comes after a minute; a lost answer
  to an accepted post is rare. Accepted for slice 5.
- **The re-check before the hand-over** (review of PR #129, N7): `deliveries.recheck` runs in
  its own short transaction just before the file goes, after the names were looked up: the
  delivery still waits, the consent in force is still the one it was queued under at the same
  address, the integration is not paused, the letter is still sendable for its origin
  (`_sendable`: trashed, processing, private without the member's confirm, a rule and an
  unconfirmed or autopilot-confirmed letter), the member it runs as still exists (an
  administrator for a rule) and still reads the letter. Otherwise the delivery is `skipped`
  (`no_longer_allowed` or `integration_paused`), nothing is posted and the integration is not
  marked failed (`test_private_after_queue_is_skipped`).
- **What goes**: the original file (or a PDF of the page images), the title "<afzender> –
  <datum>" in Dutch (an own document: its title), the letter's date, the sender as
  correspondent, the Dutch type, the labels and the tag `brievie` (option `tag`). Never the
  text, the summary, the tasks or the persons. Every value is cleaned of control characters
  and BSN-masked; the file is read through the guarded page and original functions as the
  member (or owner) the delivery runs as. At most 25 MB.
- **Sent means handed over.** The delivery is `sent` (and the history `sent_to` written) when
  Paperless accepted the file; `confirm_paperless` then asks for the task after 30 s, 2 and
  10 minutes and records the document (`doc:<n>`) or `failed` with the code, which the letter
  page shows. A task still running after the last ask stays "Wordt verwerkt".
- **The token** is typed by the administrator (create, a new address, or on its own), checked
  as printable ASCII without spaces (422 `token_missing`), sealed as in slice 3 with the
  workspace, integration and address in the AAD, and never answered, logged or audited. A new
  address needs a new token.
- **`sendDocument` and `listDocumentDeliveries`** are `auth=session_auth` (a device token gets
  401; on the public route a session counts only after the second step), like `send_to`'s
  rule operations. A ruling: the spec gave the list default auth; it is session-only because
  it names where letters go, and the phone app has no use for it yet. A viewer and an
  emergency reader see the deliveries but get no targets and 403 on a send. The link to the
  document in Paperless is answered to administrators only (S 14 shows the address to
  administrators only). A private letter needs `private_confirmed` (409
  `document_private_needs_confirm`); a confirm for a letter that was not private when queued
  is not kept, so a client that always says yes confirms nothing. One audit row
  `document_sent` per member's send (the letter by id, the integration's kind only).
- **Queued in batches**: a member sends one letter at a time; a rule's manual run already
  queues in batches of at most 50 with the throttle of slice 4.
- **Review of PR #131.**
  - I1, I2: `prepare` and `recheck` send only as a member who still may: the account is
    switched on, the role is at least member (a member made viewer, or a rule's owner no
    longer admin, sends nothing more), and the letter is read through the seam other than
    only through an hour of emergency access (`deliveries._may_send_as`). Otherwise
    `skipped` (`no_longer_allowed`), no retry. A switched-off rule owner skips likewise; the
    integration is paused only when the owner is no longer admin.
  - M1: a correspondent, type or tag is made in Paperless only after `recheck` said yes right
    before it (`find_or_create(may_create=...)`); a letter that may no longer go stops there
    (`skipped`). A name already in Paperless is only looked up.
  - M6: the checksum look-up comes first. A hit is taken as this delivery's document
    (`doc:<n>`), whoever put it there: any document the token sees with exactly these bytes.
    Nothing is made or changed for it (its tags and correspondent stay as they are), and the
    administrator's link points at that copy. Accepted: it is the same file, and a second
    copy is worse.
  - M2: when the poll cannot go on (the integration stopped, its consent moved, the key no
    longer opens) or the last round had no answer, the delivery stays `sent` with
    `failure_code` `paperless_unconfirmed` ("Verstuurd, niet bevestigd door Paperless"); not
    `failed`, because Paperless took the file.
  - M3: a task row counts only when its `task_id` is this task's.
  - M4: `sendDocument` allows 60 sends a minute per caller (one count over every letter,
    `CallerThrottle("send_document", "60/m", per_path=False)`), then 429.
  - M5: `recheck` also compares `plain_http`, `ca_pem` and the key that opens now with the
    ones the attempt prepared; a change skips it (`no_longer_allowed`). The call itself can
    still race a change (seconds), as for the address.
- **Second review of PR #131, minors.** The checksum is asked twice: first (no name is made for
  a copy Paperless holds), and again after the names, so a copy that arrived meanwhile is this
  delivery's document and nothing is posted twice. The last `recheck` stands right before the
  post, after that second ask. The first ask sends the letter's SHA-256 (a hash, to a server
  that already holds the file) before any wall; accepted. `_poll_target` reads the delivery
  under `FOR UPDATE`. The token is opened once per run, in `prepare`; `recheck` compares the
  stored ciphertext (`Prepared.sealed_secret`). A key sealed again meanwhile (a re-save, a
  rewrap, a restore) is not a refusal: `recheck` answers `key_changed` (healable) when nothing
  else stops the letter, the attempt is retried and `prepare` opens the key as it is now; a
  letter that may not go still skips. `skip_waiting` stays an integration's removal: a waiting
  row of a switched-off account is skipped by its own job (`prepare`, no send), at the latest
  after the longest retry delay (12 h).

### Docker Hub: a copy of the attested digest

- **Decision (identity and NAS install spec S 12.1, slice 1):** `ghcr.io/<owner>/brievie` stays the
  source of truth. The job `publish-dockerhub` of `release.yml` copies the digest that was scanned,
  tagged and attested there to `docker.io/$DOCKERHUB_REPOSITORY:$VERSION` with
  `docker buildx imagetools create`, reads the tag back (`test "$copied" = "$DIGEST"`) and runs
  `gh attestation verify` for the provenance and the SBOM on the Docker Hub name. It needs
  `[check, publish, publish-tags]`, runs in the environment `dockerhub` with `contents: read` only,
  and is skipped unless `github.event_name == 'push'` and the repository variable
  `DOCKERHUB_REPOSITORY` is set, so a release is unchanged until the owner opts in. The release
  job does not wait for it; a failed copy is re-run (idempotent for one digest).
- **Rejected: a rebuild for Docker Hub.** A second build is a second digest the scans and
  attestations do not cover.
- **Rejected: a second push from `publish`.** It would push before the digest was scanned and
  tagged, and would give the publishing job a Docker Hub credential next to its `packages: write`.
- **Rejected: a `latest` tag** (as on ghcr.io): the update gate refuses a too-large jump, so a
  `latest` pulled by a NAS screen could leave an install that does not start.
- **No new dependency:** `imagetools` is part of the already pinned `docker/setup-buildx-action`.
- **Not verified until the first release after the owner set the variable and secrets:** that
  `imagetools create` keeps the index digest across registries (the read-back fails the job if
  not; the fallback is `regctl` or `crane`, each a new CI tool with its own line here), and
  whether `gh attestation verify` also checks the subject name (the statements say `ghcr.io/...`).
  If it does, the job attests the Docker Hub name too (`subject-name: docker.io/...`,
  `push-to-registry: false`, adding `id-token: write` and `attestations: write` to this job only).

## 2026-12: Setup checklist derives from history

- The lines "Herstelblad bewaard" and "Back-up gemaakt" read the server audit row
  `recovery_sheet_viewed` and the back-up history. Both can expire (audit purge, trimmed
  history), so a line may reopen after the retention term. Accepted: nothing new is stored for
  it, and a reopened line only asks the admin to do a cheap step again.
- "Alleen ik" is a per-browser marker (`localStorage`), not server state.
- Not built: "Inloggen via organisatie" (`sso_enabled` is always false until slice 4).

## 2026-12: the open export (version 3)

- **The export holds the original file** (integration spec S 6, owner decision B11): `originals/<id>.<pdf|jpg|png>`
  next to the page photos and the PDF, opened sealed one at a time and checked against
  `original_sha256`. A file that is gone, cannot be opened or no longer matches fails the whole
  export with `failure_code` `original_damaged`: an export must not hold a file that is not what
  was stored. The size estimate adds `original_size`; an export of uploads grows by about half.
  The LEESMIJ says the BSN is readable in the originals as on the page photos.
- **A schema ships in every ZIP** (`brievie-export.schema.json`, JSON Schema 2020-12; the same
  bytes are `apps/documents/export_schema.json` and `docs/api/brievie-export.schema.json`, and a
  test compares the three). It stays within `type`, `properties`, `required` and `items`, so the
  test checks a written export with a small walker and no `jsonschema` package is added.
- **`brievie-index.csv`**: UTF-8 with BOM, `;` between cells, a cell that would start a formula
  gets a leading `'`. Column names are fixed English identifiers, not translated.
- **Ids and lists** (`version: 3`, every key of version 2 stays): `label_refs`, a task's `id` and
  `assigned_to` (a display name), and top-level `labels` and `people`, built only from the letters
  that are in the export, never from a workspace query.

## 2026-12: the compose file explains itself

- **The user's compose file is in block style, with comments and two variables** (reverses the
  one-container ruling of 2026-12-03: 21 lines, no comment, no `${...}`). Owner's wish; checked against Immich,
  Paperless-ngx, Vaultwarden, Mealie and Jellyfin (short block files, optional lines marked by
  comments or commented out; only Immich substitutes variables, and it needs a `.env` with
  required values, which a pasted stack does not have: hence defaults here). What you fill in at the top, what is optional (written
  out, commented out) below it, and what you leave alone (revision, hardening) last. The same
  settings as before: a scratch check parses the old and the new file with the defaults filled in
  and finds equal data (the volumes as `name:` with no value, which Compose reads as `{}`).
- **Only `BRIEVIE_HOSTNAME` and `BRIEVIE_PORT` are variables, each as `${NAME:-default}`.**
  A paste into Portainer or Container Manager has no `.env`, so the default is what runs and
  the file starts exactly as before (`verander-mij.local` is still refused, 8443). Never `:?`: a
  required variable would fail the paste instead of reaching the refusal that names the
  problem. One variable sets both the left side of `ports` and `BRIEVIE_HTTPS_PORT`, so the two
  cannot differ any more. The image line and `BRIEVIE_COMPOSE_REVISION` stay literal and
  without a comment behind them: `pin-compose.py`, `release-check.py`, `update-releases.py`,
  the start gate and the CI jobs that edit the file anchor on them.
- **No new `BRIEVIE_COMPOSE_REVISION`.** The gate accepts a number and the file's comment says
  to add one "when a release needs a new service or volume". This change adds neither and
  changes no setting, so revision 3 stays and a file of 0.8.0 keeps starting. A comment says it
  is for the person; the CI jobs that insert the back-up folder or the adoption line now match
  a list item (`      - update-backup:/update-backup`) instead of the end of a flow list.
- **`deploy/brievie/.env.example` is in the repository, not a release asset.** The file works
  without it; the assets stay `brievie-compose.yml` and `brievie-compose.digest.yml`. The
  website's install pages show the file and must be updated after the release (another
  repository).

## 2026-12-15: a separate parser container for kernels without seccomp filters (Synology)

Design: `docs/superpowers/specs/2026-12-15-parser-container-design.md`. Owner's decision
(2026-12-15), after the owner's Synology (DSM 7, kernel 4.4.302+) showed no `Seccomp` and no
`NoNewPrivs` line: fix E1 with a separate, optional parser container without a network. This
departs from "one container" (2026-12-03) for those machines only; the standard file stays one
service and nothing changes where the kernel has the filter. O3 (refuse without the filter) still
holds for the built-in parser.

- **The same image, another entrypoint** (`/app/deploy/brievie/parser-external`): one version,
  one gate, one scan, one SBOM, one release. Not a second image.
- **The wire is the existing parser socket**, in a tmpfs volume `parser-io` (local driver,
  `size=1m,nr_inodes=64,uid=0,gid=10012,mode=0750`) that both containers mount at
  `/parser-io`, the brievie container read-only (connecting to a unix socket needs no write
  access to the mount). No TCP, no new protocol, the same limits and timeouts.
- **Found automatically** (`apps.parser.client.choose`): the built-in parser when it serves,
  else the parser container when its state says `ready`, else unavailable. No setting.
  `sandbox._run`, the member banner and the status page all go through it. The status page has
  one new code, `reading_external` (level `ok`); the built-in parser says nothing, as before.
- **Server and children are different users** (security review 2026-12-15, design S 4a): the
  server is root of the parser container with group `parse` and only `SETUID`, `SETGID` and
  `KILL`; every child drops to uid and gid `parser` without groups before it reads
  (`server.drop_to`), so it cannot write `/parser-io` (`root:parse 0750`), bind a socket there,
  signal the server or write the state. The first draft (uid 10006 with no capability) is
  rejected: there a child of the server's own uid could take over the socket's name.
- **The client authenticates the peer** (`SO_PEERCRED`, after `connect`, before a byte): uid 0
  for the parser container, uid 10006 for the built-in parser; anything else (or unknown) is
  `ParserUnavailableError`. This also closes the `lstat`/`connect` race. The external state
  counts only as a regular file of uid 0.
- **The parser container fails closed**: it serves only as uid 0, gid 10012 with `CapEff`
  exactly `0xe0`, and without the filter only when `/sys/class/net` lists nothing but `lo`;
  with the filter it installs it as the image does.
- **A second complete file**, `deploy/brievie/docker-compose.parser.yml` (assets
  `brievie-compose-parser.yml` and its digest copy), not `profiles` (no way to switch one on in
  a pasted stack; forbidden by the Compose 2.20.2 rule), not an override (Container Manager takes
  one file), not a commented block (three edits). A test keeps it equal to the standard file plus
  the parser's additions. The image is named once, with a YAML anchor (`&brievie-image`) the
  `parser` service follows; `release-check.py` and `pin-compose.py` accept the anchor,
  `update-releases.py`, `as-version.py` and `postgres-minor.py` edit both files.
- **No new `BRIEVIE_COMPOSE_REVISION`**: the image does not need the service; a file of 0.8.x
  keeps starting and simply has no parser container.
- **Accepted risk (new)**: in the parser container without seccomp, a child taken over by a
  file can make unix sockets and files in `/tmp` (512 MiB tmpfs), for as long as its own
  request runs. It has no network, no capability, no key, no document and no other letter (one
  child at a time), and cannot reach `/parser-io` or the server. The server itself runs as root
  of a container with three capabilities; it never parses a file. Peer uids assume one user
  namespace for both containers (Docker's default).
- No new dependency. CI: job `one-parser` (a seccomp profile that refuses new filters stands in
  for the kernel). **Not proven**: the real Synology kernel; the owner tests it before a release
  says "works on Synology".

## 2026-12-16: Trivy on restic, five Go findings (CVE-2026-97044, -97047, -97048, -97049, -97053)

- The scan of restic 0.19.1 (Go 1.26.4, `golang.org/x/net` 0.55.0) reports five new HIGH
  findings; the fixes are Go 1.26.12 / 1.27.5 and x/net 0.64.0. restic 0.20.0 is built with
  Go 1.27.4 and x/net 0.62.0, so a bump does not fix them; the pin stays.
- Accepted in `.trivyignore.yaml` until 2027-01-31, each for what Brievie does with restic: the
  keeper and admin run it as a client with a fixed environment (`restic_env`: no proxy
  variable, so 97053 cannot apply) against a folder, a REST server or S3. restic starts no HTTP
  server in a release build (`ListenAndServe` is behind the `debug` tag) and has no
  ReverseProxy, which leaves 97047, 97048 and 97049 (server, reverse proxy and multipart
  parsing) without a path. 97044 (a long invalid hostname in IDNA conversion) can only come
  from the destination's own redirect or the administrator's own address; it costs CPU in one
  restic run, and a hostile destination can already refuse every run.

## 2026-12-17: easy deploy and a first start that goes by itself (0.9.3)

Found on the owner's Synology: the installation code gone after a recreate, an update stopped
by an empty back-up folder with only "the back-up failed", a bare `failed:backup` in the health
check, a database ERROR every minute and a W005 that sent a tunnel user after a setting he did
not need.

- **The compose file: one file, three parts, no anchors, no new variables.** Part 1 is what a
  user fills in (`BRIEVIE_HOSTNAME`, the port, advised the `/backup` line), part 2 lists the
  optional settings as commented literal lines, each with its default above it, part 3 the
  hardening. The effective configuration is unchanged (`docker compose config` gives the same
  JSON as 0.9.2), so the revision stays 3 and no installed file must change. Part 2 names only
  settings that reach a process (an environment list in `deploy/brievie/env`, or `entry` for
  `BRIEVIE_BACKUP_AUTO_INIT` and `BRIEVIE_SCAN_GID`; a test checks it and the variable table);
  there is no mail setting in the environment, so none is listed, and no `BRIEVIE_SETUP_TOKEN`
  line with a value (a placeholder someone forgets to change would let anyone set up the
  server). Rejected: more `${VAR:-default}` (a `.env` splits the settings over two places, and
  whether Container Manager and Portainer take one as SELFHOST describes is not verified; the
  two variables of part 1 stay, a paste without `.env` still works), YAML anchors in the
  standard file (Docker Compose reads them, proven by `compact-parity.py`; Portainer and
  Container Manager are not verified, so the standard file stays anchor-free and the compact
  form stays documentation), `profiles` (no switch in a pasted stack), part 2 in
  `deploy/brievie/.env.example` (it keeps only the two variables of part 1; an optional setting
  stays one line in the one file).
- **The parser container stays a second file, not a default service.** Merging it would give
  every host a second, idle container, and the tmpfs volume `parser-io` is unproven on a real
  Synology: if Container Manager refuses it, the standard file would fail for the very users
  it is meant to help, where today only the parser file would. The standard file's header now
  sends a Synology on DSM 7 to `brievie-compose-parser.yml`. Revisit once the owner has run the
  parser file on his NAS.
- **The installation code: a new code at every start before the setup, not a stored copy.**
  Only the hash is stored, so a code cannot be shown again; storing it sealed would add a key
  use, a migration and plaintext at rest for a value needed once. The api's start runs
  `prepare_setup_token --at-start`, which replaces the code while no account exists and prints
  it (still the one secret in the log, DECISIONS 1a); a recreated container prints one again,
  and only the newest works, so an old log copy is worth less than before. It prints nothing
  once an account exists, and never prints `BRIEVIE_SETUP_TOKEN`. `prepare_setup_token` joins
  `brievie-manage` as the api, so a running server needs no stop for a new code (the follow-up
  of 2026-12-08). Accepted: a restart of the api while someone types the code makes them read
  the log again.
- **`destination_not_ready` names `/backup` and the way on; no new command.** The sentence
  names the fixed mount (never a path the user typed, as `BackupError` promises), and the update's
  back-up now carries its reason code (`BackupResult.reason`) to the start's sentence, which
  gives the one-off form (`brievie-manage` refuses before `ready`). The explicit way to adopt
  an empty or unmarked folder already exists: `backup_init` (refuses a prepared folder, takes
  over a restic repository only with the right password, never overwrites) and
  `BRIEVIE_BACKUP_AUTO_INIT` (empty folder, other disk). A `--adopt-empty` would repeat them.
  Nothing is prepared by itself.
- **The health check says where the reason is**, after the state it always printed
  (`brievie: failed:backup: ...; ... docker compose logs brievie`); the prefix stays.
- **Each worker queues only the periodic jobs of its own queues** (`apps.common.periodic`,
  Procrastinate's `PROCRASTINATE_ON_APP_READY`, reading the worker's `--queues`). The ERROR every
  minute was no normal dedupe: `intake` idles without a scan folder, so its `scan_folders` job
  waited forever and every other deferrer hit the queueing lock's unique index each minute
  (seen in a local run of 0.9.2: two `todo` jobs of queue `intake`). A log level cannot hide a
  PostgreSQL ERROR without hiding real ones, so the cause goes. A worker on every queue
  (development) keeps every periodic job. The registration lines (`procrastinate.periodic`,
  `procrastinate.blueprints`, one per periodic job in every Python process at import) are
  WARNING-only; the worker's job lines stay. A stuck job of an older version stays `todo` and
  runs when a scan folder is mounted.
  Accepted: a periodic job is now queued only by its own worker, so while that worker is down
  nobody queues it (before, another worker queued it to wait). When the worker comes back, its
  deferrer queues the ticks it missed within Procrastinate's catch-up window (`MAX_DELAY`, 10
  minutes); a daily job whose worker was down longer than that at its hour waits for the next
  day. The jobs are maintenance rounds that already tolerate a lost tick.
- **W005's hint** says a tunnel on the same machine may leave `BRIEVIE_TRUSTED_PROXIES` out and
  never to put Docker's own address there (SELFHOST section 25).
- **The start writes one block after its checks** (`apps.installer.banner`, printed by `entry`
  once the check and the back-up passed; before the migrations, so it says "start", not
  "ready"): the address, how to get a code (without the code line's own word, which CI counts),
  how letters are read (the parser container when `/parser-io` is mounted; else the kernel's
  `Seccomp:` line in `/proc/self/status`, none meaning the parser file is needed) and the
  back-up folder. Rejected: printing it from `init-migrate` (that uid cannot look into a
  keeper's folder).
- **An empty, root-owned mounted `/backup` becomes the keeper's** (`apps.installer.backup_folder`,
  amends spec S 7.3): the folder only, through a descriptor opened without following a link,
  judged again on the descriptor; on every start that passed the check. `ownership.apply` keeps
  refusing `/backup`. A folder with anything in it, or of another user, is not touched: changing
  a user's files is theirs to decide; the start says the uid and the `chown` command once.
  Writable for everyone (`o+w`) counts as writable; ACLs are not judged (the back-up says it).
- **The public route's page** says only that managing and signing in work on the local address
  and that this address is for the app (no address, no setting). The API's JSON 403 keeps its
  sentence: the app shows that one.
- **Compose: no `healthcheck:` key** (the image has one; a key would change the effective
  configuration and revision 3), the "it fails" lines as comments, the fixed-network example in
  SELFHOST only (the gateway is read from the network, so any private range keeps the
  home/outside judgement).
- No new dependency. **Niet getest**: Container Manager and Portainer with the new file (it
  only adds comments), the one-off `manage backup_init` after a stopped update on a NAS.

## 2026-12-17: a start that failed shows within seconds (0.9.4)

- **The health check waits instead of a start period; the container still idles.** A refusal
  or failure (`failed:backup`, an api that keeps restarting on `brievie.E003`) stayed "starting"
  for the 10-minute start period (11 min 44 s in the Synology simulation). Measured with a probe
  project: Docker shows "starting" while a check has not answered yet, also after the start
  period; a container that exits under `restart: unless-stopped` shows "Up (health: starting)"
  most of the time and "Restarting" only briefly. So: `HEALTHCHECK --interval=5s --timeout=10m
  --retries=3` without a start period, running `health --wait`, which holds its answer while a
  start works (until the old 9 minutes, then a long update is healthy as before), answers at once
  for `refused:*`/`failed:*`, and says "the api keeps restarting" when it saw three api pids in
  one wait. A hitch of a running server is waited out 30 s per answer: three answers are about
  the old twenty. Measured locally: `failed:backup` unhealthy 10 s after the state (18 s after
  `up`), E003 unhealthy 34 s after `ready`, a fresh start healthy after 21 s and an update after
  22 s, neither ever unhealthy. Rejected: exiting PID 1 (repeats the check and the back-up each
  round, shows as "Up", breaks the idle contract of PR #74 L3), a marker that skips the check on
  the next round (strands an install its owner has fixed), only a shorter start period (a slow
  update on a NAS would show "unhealthy"). `one-check.sh idle` now also asserts Docker's own
  verdict within a minute. A plain `health` (people, CI) answers at once, as before.
- **In one container only the api judges the request settings** (`check_external_access`): the
  courier has `BRIEVIE_PUBLIC_HOSTNAME` for its links but not the proxy list, so it said W005 with
  a good list. A test pins the two facts it rests on (only api and Caddy get the list, only the
  api is behind Caddy). Not done: giving the courier the proxy list (it serves no request).
- **Measured on 0.9.3, nothing to repair:** `brievie-manage backup_status` prints 7 lines, none
  "Registering task" (the loggers of #165); no `procrastinate_jobs_queueing_lock_idx_v1` error in
  5.5 minutes over the 5-minute and hourly ticks, fresh, after 0.9.2 ran first (its two stuck
  intake jobs stay `todo`, harmless: nobody else queues them) and with a scan folder (none left).
  The 18 errors and 36 lines of the simulation were 0.9.2.

## 2026-12-17: a clean compose file (0.9.5)

- **The explanation leaves the file; the hardening is one shared block.** On the owner's wish
  the user's files hold only what runs and at most about five comment lines (the docs link with
  the Synology pointer, that the name must be a fixed IP or a known name, the back-up folder's
  uid 10001 or `BRIEVIE_BACKUP_AUTO_INIT`, the two example folders; the parser file adds "do not
  change" above its service). The optional settings with default and one line, and why each
  hardening line is there, are tables in SELFHOST section 24. The hardening (`restart`,
  `read_only`, `cap_drop: ALL`, `no-new-privileges`, log rotation) is `x-hardening: &hardening`,
  taken over with `<<: *hardening`; each service keeps its own `cap_add`, `tmpfs` and
  `stop_grace_period`. Nothing of the hardening was removed. This reverses the 0.9.3 line that
  kept the standard file free of anchors: the owner's Synology runs the anchor form (the compact
  form of section 24b). Measured: `docker compose config` gives the same `name`, `services`,
  `volumes` and `networks` as 0.9.4 for both files; the only addition is the extension key
  `x-hardening` itself, which Compose ignores. Revision stays 3; the image line, the two
  variables and the revision line are unchanged, so the release scripts and `one-move-lib.sh`
  anchor on the same lines. The parser file keeps the anchor name `&brievie-image` (the release
  scripts read it). Kept as they were: `${BRIEVIE_HOSTNAME:-verander-mij.local}` and
  `${BRIEVIE_PORT:-8443}` (no cleaner form proven on Synology, Portainer and Compose alike).
  **Niet getest**: Portainer with the anchor form; Compose 2.20.2 is checked by `one-oldest`.


## 2026-12-17: what the start says, the back-up owner, early setting checks, links (0.9.6)

- **The start block tries the filter.** It said "in deze container" from the `Seccomp:` line of
  `/proc/self/status`, while on a kernel with that line and no working filter the parser refused
  (0.9.5 test report). The start now runs the parser's own test (`nosocket.available`, a forked
  child, also as root it installs the same filter) unless `WITHOUT_FILTER` says the parser serves
  without it. A test that errors counts as not working (said, the start goes on). The container
  stays healthy: letters are kept, the block and one English line say to use the parser file.
- **An empty back-up folder of another user becomes the keeper's**, when it is a mount point,
  empty and not on the disk of the data (the device check of `destination.initialise`); owner,
  emptiness and disk are judged again on the opened descriptor. This widens the 0.9.3 line (root's
  only): a folder made in a NAS's file manager belongs to that user, and the promise "no terminal"
  failed there. Emptiness is now what protects such a folder: one with anything in it is never
  changed. A disk that cannot be judged leaves the folder. Root's empty folder keeps the 0.9.3 rule
  (no disk check), so 0.9.5 installs see no change. The uid a Synology's File Station gives:
  **Niet getest**.
- **A setting that cannot work refuses the start** (`refused:setting`, before the key step, so
  nothing changes): the ints, yes/no words, the second-factor rule and the setup token's length,
  each the rule the process itself applies (`apps.installer.setting_values`). One trade-off: a
  yes/no word django-environ does not know (`ja`, `aan`) was silently a no; it now refuses the
  start. Such a line never did what its writer meant, and "false" stays allowed. A test ties the
  rules to the table "Optional settings"; the proxies (E003), the scan group, the names and the
  repository have checks of their own. The sentence names the setting and the rule, never the
  value (the setup token is a secret).
- **Invitation and reset links carry the home address**, also with `BRIEVIE_PUBLIC_WEB` on
  (`links.link_base_url`: the first of `BRIEVIE_PUBLIC_URLS` that is not the public name; the
  `create_workspace` command the same). With it on, the link went to the public name, where a
  new account and a reset are refused (`second_factor_needed_outside`), so the person got a link
  that could not work and named no address that could. Considered: the address the inviter is
  signed in on (an admin signed in outside still gets a link that fails for a new account), and
  only a sentence (leaves the broken link). The smallest safe change is the address where the
  flow works; the existing `home_network_only` now judges that address, so the window says "Deze
  link werkt alleen op je thuisnetwerk" when it is a home name; no API field changes. Lost: an
  existing account with two-step verification could accept on the public name; it now accepts at
  home or through the VPN, like a new one.
- **No input to a command that asks is a sentence.** `reset_password` (and `configure_ai`'s key)
  without a terminal and without a pipe ended in `EOFError`; it now says what to type and that
  nothing changed (exit 1). A pipe still works (`one-check.sh` pipes the password through
  `docker exec -i`), now without Python's `GetPassWarning` traceback-like line; getpass's own
  "Warning: Password input may be echoed." stays (a pipe echoes nothing; under a terminal it
  does not appear, measured with a pty).

## 2026-12-18: the container log is English (0.9.7)

- **What goes to the container log is English, whatever language Brievie speaks to people.** The
  start block, the refusal sentences, the health check, the setup code line (`Setup code: …`),
  the back-up and parser lines and the output of every management command (`brievie-manage`,
  `docker compose run --rm brievie …`, `reset_password` and `prepare_setup_token` included). The
  log is read by whoever runs the server, often with a search engine or an AI and often in a
  forum thread: one language, the one those tools and threads use. The web interface, the app,
  e-mail, the recovery sheet and the API's `message` stay Dutch first, through gettext.
- **How:** the texts stay `gettext` with a Dutch msgid (one catalogue, one source, the English
  already in `backend/locale/en`), and the log's processes run in English
  (`apps.common.log_language`): `entry` and the other steps before Django set `LANGUAGE_CODE`
  to `en` in their bootstrap settings; `manage.py` marks a command (not `procrastinate`) and
  `apps.common` activates English once Django is ready; the system checks use `log_gettext`
  (English in every process, gunicorn too). Considered: English literals in the code (two
  sources for one sentence, the status page and the log would drift) and switching
  `LANGUAGE_CODE` to `en` (every e-mail, notice and preset label would change language).
  Choice for the commands the owner types on the NAS (the order allowed either): English too,
  through gettext, so their output equals the log's and a quote can be searched once.
- **What a command makes for people stays in the server's language** (`server_language`,
  `stored`): a back-up run's reason (shown on the status page), the preset labels and rules and
  the invitation's maker of `create_workspace`, the recovery sheet. The workers
  (`procrastinate worker`) are not marked: their jobs write mail and notices.
- **Lost:** a Dutch reader of the log reads English (B1-level sentences, the same words as the
  web interface's English). Every grep on the old Dutch lines breaks: CI's, the docs', and a
  user's own (`grep Installatiecode` is now `grep 'Setup code'`). A test fails when a line in
  `deploy/` holds Dutch words (the API's own message in Caddy's fallback excepted).
- **The start block names the setup code only while it is needed:** the check phase writes
  `accounts=0|1` to the facts file (`admin_flags`; an older facts file without it still reads),
  and the block leaves the two code lines out once an account exists. With an own
  `BRIEVIE_SETUP_TOKEN` no code is in the log, so the block says to use that one.

## 2026-12-18: the settings almost everyone changes are in the compose file (0.9.7)

- **The compose files hold a fill-in block**: `BRIEVIE_HOSTNAME`, the port, `BRIEVIE_SETUP_TOKEN`,
  `BRIEVIE_PUBLIC_HOSTNAME`, `BRIEVIE_PUBLIC_WEB` (each `${NAME:-default}`, so a `.env` or
  Portainer's stack variables fill them too) and `BRIEVIE_BACKUP_AUTO_INIT: "true"`. People
  stopped at "which line do I add, and where"; now they change a value. SELFHOST's table "What
  you fill in" names exactly these lines (a test ties it to the file); "Optional settings" keeps
  the rest. Six lines more (five settings, one comment); the hardening is unchanged, so
  `BRIEVIE_COMPOSE_REVISION` stays "3" (no test asked otherwise: the revision says the form of
  mounts and hardening, not which environment lines are there).
- **An empty value is not set**: the setup token, the public name (Caddy's match, the routes,
  `ALLOWED_HOSTS`, W005 all read empty as none), and the start's checks (`setting_values`). A
  test runs the settings and the checks with the file's empty values (no warning, no public
  route), and CI's `one-oldest` checks the running container. `BRIEVIE_TRUST_DOCKER_GATEWAY` is
  never in the file: with a public name it would count every visitor as home.
- **No built-in setup code.** Empty means a code in the log, as before. A known example value
  (`verander`, `voorbeeld`, `changeme`, `example`, `placeholder`, `your-` and the like, or fewer
  than six different characters) is not used: the setting reads as empty, the log says so in one
  line and prints a code. Not a refused start: after the setup the code does nothing, and an
  install that still carries such a line would otherwise stop at its next update. Shorter than
  16 still refuses the start (0.9.6). The block says `openssl rand -hex 12` (24 characters).
- **The back-up line is ready but off** (`# - ${BRIEVIE_BACKUP_DIR:-/volume1/brievie-backup}:/backup`).
  The order asked for an active line with a default (such as `./backup`). Measured against the
  code, that is not safe: a mount at `/backup` makes every install a folder destination
  (`BRIEVIE_BACKUP_DIR_SET`), so the back-up before an update no longer goes to the volume
  `update-backup`; a default folder next to the compose file or a Docker volume is on the disk of
  the data, so `BRIEVIE_BACKUP_AUTO_INIT` refuses to prepare it (`same_disk`), and a mounted
  folder without its marker stops every update. A fresh install with the default and an
  existing install that takes over the new file would both lose updates. Portainer resolves a
  relative path inside its own data folder (**Niet getest**). Considered: treating an empty
  same-disk volume as "not set" (changes the back-up rules in a compose change). Lost: a person
  still removes one `#` and names a folder; the line and the table say how.

## 2026-12-20: auto-init prepares only the first back-up destination (0.9.8)

Review B1 of 0.9.7: with `BRIEVIE_BACKUP_AUTO_INIT: "true"` fixed in the compose file, every
start prepared any empty folder at `/backup`. An unplugged USB disk leaves exactly that (an
empty folder of root on the system partition, mounted through a bind of a missing host path),
and the same-disk check (`st_dev`) misses it whenever the data are not on the root file system
(a Synology's `/volume1/@docker`, btrfs subvolumes). The back-ups then silently went to a new
repository on the system partition. "Prepares an empty folder once" (2026-11-23)
and "Nothing is prepared by itself" (0.9.3) now hold literally:

- **Once per installation, not per folder.** `apps.backup.services.ever_prepared`: a record
  `destination-prepared` in `/data/backup-config` (written by `initialise_destination` for an
  own destination, by hand or by auto-init, and by any start with auto-init that sees a ready
  folder), or a back-up that succeeded to an own destination (`folder`, `rest`, `s3`; installs
  prepared before 0.9.8 have no record). A failed run does not count: it records `folder` for
  an unprepared mount too. The update's fallback (`update`) never counts.
- **Fails closed.** A record that cannot be read, or a database error, counts as prepared. A
  missing `backup_backuprun` table (a first start runs before the migrations) counts as none.
- **Refused with one English line**, and nothing is written into the folder. The nightly back-up
  and an update then stop on `destination_not_ready`, as in 0.9.6. A new disk is prepared by
  hand (`backup_init`), which is the person's own decision.
- **The record lives in the config folder**, so it is in every files snapshot and survives a
  restore; a restore onto a new machine with a new, empty disk prepares it by hand too.
- Rejected: remembering the last folder's identity (device, inode): a re-plugged disk can get
  another device number, and a NAS share has none that is stable. Rejected: comparing with the
  settings copy's `BRIEVIE_BACKUP_DIR_SET` (true for the unplugged disk's empty bind too).
- The example back-up line of the compose file points to a USB disk
  (`/volumeUSB1/usbshare/brievie`, as on brievie.com), not to `/volume1`, the data's disk on a
  Synology (**Niet getest** on a real Synology).
- The start's block names `BRIEVIE_BACKUP_AUTO_INIT` only while it is off; with it on it says
  that only the first, empty folder is prepared.
- Short example setup tokens (`changeme`, `voorbeeld`) are not used rather than refused (review
  K1): the example check comes before the length check, in `brievie.settings` and in the start's
  own check. A short own code still refuses ("or leave it empty": the line is in the file).
- The block says how letters are read as `apps.parser.client.choose` decides: the built-in
  parser when its filter works, also when a parser container is mounted (it then says the
  parser container is not needed here); the parser container only where the filter fails.


## 2026-12-21: browser test of 0.9.8 (web, accounts, closed page)

- **`BRIEVIE_TRUST_DOCKER_GATEWAY` is in the compose file's fill-in block, `false`**, with a
  one-line comment (Docker Desktop only, never with a public name or open port). This reverses
  "never in the file": a tester on Docker Desktop could not find the switch, and the closed page
  named a setting that was nowhere to be seen. The default stays off, so nothing changes for an
  install that does not touch it; both compose files, the spec block and SELFHOST stay equal.
- **The closed page trusts Caddy's word**: `Via: outside` with a private peer means a hidden
  visitor (a Docker gateway), also when the api's own gateway list misses that address. A peer
  that is neither global nor loopback gets a softer hint. The page's style is a file
  (`/_brievie/closed.css`, served by the gate) because Caddy's CSP has `style-src 'self'`.
  The cause on the tester's Docker Desktop is not proven; CI checks the page on Linux.
- **Docker Desktop advice only on a Docker Desktop kernel** (review of PR #179): the page and
  the log name Docker Desktop only when `uname -r` is that of its VM (`linuxkit`, WSL 2,
  OrbStack); elsewhere the gateway means the userland proxy (a visit from the machine itself,
  IPv6) or rootless Docker, and the advice is another device over IPv4 first. A fail-closed
  gateway list says the networks could not be read; a Tailscale address is told about
  `BRIEVIE_VPN_HOSTNAME`; neither of those two logs the gateway warning.
- **Trusted gateway with a public name is said, not refused (yet)** (review of PR #179):
  every start logs one English line. The review asked for a refusal; CI's one-stack runs this
  combination on purpose (home over the runner's gateway and the public-name route in one
  stack, `routes-check.sh caddy`), so a refusal first needs that job split. Open.
- **Guessable passwords are refused without a new dependency**:
  `apps.accounts.passwords.GuessablePasswordValidator` strips digits, punctuation and spaces from
  both ends and checks the core against a short Dutch list and Django's own common-password list,
  and refuses short repeats. Rejected: zxcvbn (a dependency and a large word list for one check).
- **A letter "collected by direct debit" needs a statement and no offer anywhere**: a clause
  must state it (`_DIRECT_DEBIT`) without an offer word, and no sentence of the letter may offer,
  condition, deny or ask about it: a question about it, a heading ending in `:`, or a clause with
  a word about direct debit (`incasso`, `machtig...`, `afgeschreven` ...) and an offer word
  (`kunt`, `wilt`, `machtiging`, `afgeven`, `al`, `gemakkelijk`, `betaal`, `indien`, `wanneer`,
  `niet`, `geen` ...). In doubt the payment block stays: a missing one can cost a reminder, a
  superfluous one only a look (so "U betaalt via automatische incasso; wanneer ..." keeps it).
  A sentence ends at `?`, `!`, an empty line, or a full stop before a space or the end (not the
  dot in "€ 1.250,00"); a clause at `;`, `:` or a comma not before a digit. Linear: one split
  each, then three bounded regexes per clause. Rejected: showing the block with a "check this"
  line (a new field and card state for a rare case).
- **A task made at review writes no "payment details changed" line**: the details are the
  task's first ones, not a change (reverses a minor of the PR #133 review).
- **HTTP/3 is off** (`protocols h1 h2`): no compose file publishes a UDP port and Alt-Svc named
  the inner port. Rejected for now: a catch-all site for visits by IP address (K16): the
  Caddyfile keeps one site, and a second one changes which certificate answers.

## 2026-12-21: a missing back-up disk, and a server that cannot read (0.9.9, Synology test of 0.9.8)

- **An older settings copy counts as "prepared before" (K1).** 0.9.7 auto-initialised a folder and
  left no record; without a back-up yet there was no other trace. The copy of the last start
  (`/data/backup-config/env`) now carries `BRIEVIE_SETTINGS_COPY_FORMAT=2`. A copy without that
  line that says `BRIEVIE_BACKUP_DIR_SET=1` was written by 0.9.8 or older with a folder mounted,
  which may have been prepared: it counts, and the record is written at once (the next copy
  carries the format line). A copy that cannot be read, or says nothing sensible, counts always (fail
  closed). A copy that saw a folder counts only while the database belongs to a version before
  0.9.8 (or that cannot be told; the keeper's role `brievie_app` may read `InstalledVersion`):
  0.9.8 records a prepared destination itself, so its copy would only block a folder 0.9.8 let be
  prepared (review of PR #180, B-3). The record makes it permanent until a folder is prepared with
  `--new-disk`; it is also written on a start without a folder, so the evidence survives the next
  copy. This is not the rejected use of 2026-12-20 (telling the same folder from another one): it
  only says that a folder was there. Known cost: an update from 0.9.7 or older with a mounted
  folder that was never prepared stays refused until `backup_init --new-disk`; the texts say so.
- **`backup_init` asks for `--new-disk` after an earlier destination (K2)**, with the same
  evidence. Every text leads with "connect the disk" and names one command form
  (`docker compose exec brievie brievie-manage …`). The one exception is the text of an update
  that stopped: Brievie is not running then, so it names `docker compose run --rm brievie manage
  … --new-disk` (`brievie-manage` refuses before the server is ready).
- **Connecting the disk needs a restart.** The container keeps the empty folder Docker gave it at
  its start; every text says "connect it and restart Brievie", none "it goes on by itself".
- **The status knows it from the start (B3)** through a root-written flag (`backup-not-ready`,
  set by the start's banner step from what it saw in `/backup`, made again at every start so its
  time is that start's also where `/run` is no tmpfs): the api cannot read the keeper's folder. A back-up that succeeds after the flag was set overrides it, because a `backup_init`
  in the running container cannot remove a flag of root's. Additive field `destination_ready`
  (default `true`).
- **A PDF is refused with `reading_unavailable` where reading cannot happen at all (B2)**,
  rather than kept. Keeping it would need the page count without the parser, that is PDFium in
  the api process on a stranger's file without the filter: against the parser rule. The answer
  stays 503, says nothing was kept and names `brievie-compose-parser.yml`; it is given only for
  the built-in parser's own refusal word (written once, so its age does not count) with no
  parser container mounted or speaking, else `parser_unavailable` ("try again later"); app scans (images,
  checked without the parser) are still kept and wait. `reading_unavailable_reason` and the
  status texts no longer promise that new post is kept.
- **Health check every 15 s, two failures (B7)**: a probe starts a Python process, which costs a
  small NAS CPU all day. A refusal still reads "unhealthy" within about 30 s; each answer still
  waits out a hitch of 30 s.

## 2026-12-21: AI privacy, part A: letters kept from the AI and the send log

Design: AI privacy (exclusions, masking presets, preview and send log), goals 1, 2 and 7. Parts
B (presets, masking, the last guard) and C (preview, notice, web screens) follow. Revised after
the independent review of PR #182 (switch-off rights, the second attempt, the notice version).

- **A private letter never goes to an external service; a local one may read it.** Inside the
  own network only when both the provider (`provider_for` names it `local`) and the stored mode
  say `local` (`settings_service.send_state`): the two are read by separate statements, so a
  mode changed in between, or a state nobody expects (no settings row, a test's fake provider),
  keeps a private letter in (fail closed). Precedence of the reasons: private, the letter's
  flag, a label; a private letter kept back for any reason is logged `excluded_private`, also
  locally, so the log (read by admins who may not see the letter) never tells its flag or label.
- **Decided when the reading starts, under the row lock, and again before every attempt**
  (`steps._may_send`, also before the second try after an unusable answer): a short
  transaction locks the letter again, reads the AI settings again (AI off now, consent gone:
  nothing is sent and nothing logged; another mode: judged as it is now) and asks the same
  question, since who sees a letter, its flag and labels can change meanwhile. A letter no
  longer `processing` by then is not sent either. A letter made private while a request runs
  has gone with it; that window cannot be closed without a transaction open during the call
  (refused: CLAUDE.md).
- **A kept letter is read as with AI off**: plain reading with the scanner's known senders, the
  proposals are `plain_reading`'s and the autopilot is not asked (it keys on who read the
  letter). Name matching and the rules run as always.
- **"Niet naar AI" on a letter (`Document.never_to_ai`) and "nooit naar AI" on a label
  (`Label.never_to_ai`) keep it from every service, also a local one**: the person said "not to
  AI", not "not outside". Switching either **on** is open to whoever may change the letter or
  edit the label, the app included: it only narrows what is sent. Switching it **off** lets
  text go out again: a letter's only by whoever switched it on (`Document.never_to_ai_by`, a
  user id without a foreign key; the uploader when set at upload) or an admin, a label's only by
  an admin, both only from a web session (401 `web_session_required`, 403 `forbidden`). The
  letter's change is a history line (`details_changed`, note `never_to_ai_on`/`never_to_ai_off`,
  its own sentence in the web); the label's is an audit row `label_ai_exclusion_changed`
  (`{"on": bool}`, the label by id), on and off. Switching on never removes what an earlier
  reading proposed; it stops later readings (a retry).
- **A label counts only when it is on the letter as the reading starts.** A new letter has no
  labels yet (rules and the AI propose them after the reading), so a label stops a retry or a
  later reading, not the first. The same holds for a letter a rule or `care_is_private` makes
  private during its first reading. Evaluating the rules before the AI call is the follow-up:
  it changes the order of the organise step.
- **Only "Zorg" is a sensitive preset.** The presets have no debt or justice label; none was
  invented. A new home workspace gets "Zorg" marked; no migration touches an existing label, and
  applying the preset again changes no existing label (a missing "Zorg" comes back marked). A
  suggestion for existing workspaces is the follow-up.
- **The send log (`AIRequestLog`)** is a workspace table under forced RLS, append-only for
  `brievie_app` (REVOKE in its migration, as the audit log), with no foreign key (a purged
  letter or deleted workspace would need DELETE through a cascade): the letter is a plain id.
  It holds the host (as `Extraction.provider`: `local` for the own network, never the full
  address), model, preset (`full` until part B), outcome, counts per masked category (only
  `bsn` so far, counted as `[BSN]` in what was sent) and the version of the external notice the
  consent in force was given under. Never text, prompt, key or names. One row per reading, not
  per attempt: `failed` means a request was made and gave no usable answer (the text may have
  left); a letter kept back before the second try is logged with that reason. A job's retry is
  a new reading with its own row. Rows are written only by `send_log.record`, each in its own
  short transaction, never during the call; AI off writes none.
- **The notice version is stored with the consent** (`AISettings.external_notice_version`,
  written only by `settings_service.configure`: `EXTERNAL_NOTICE_VERSION` when consent is
  granted, kept while it stays at the same address, 0 without an external service). There was
  no version of that notice before: `EXTERNAL_NOTICE_VERSION = 1`, and pipeline 0007 fills 1
  for every consent in force. Raising the notice later leaves older rows and consents saying
  what was agreed to.
- **Purged after 180 days by `brievie_purge_ai_request_log(workspace)`**, a `SECURITY DEFINER`
  function like the audit purge (enters the workspace's context, `pg_temp` last), with the 180
  days inside it by the database's clock: no caller can ask for a younger cut-off. The nightly
  job `purge_ai_request_log` (queue `pipeline`, 03:27) calls it per workspace.
- **`listAiRequestLog`**: admins, web session only, newest first, `limit` 1 to 200 (default
  50); the next page by keyset `before` + `before_id` (the last row's `created_at` and `id`), so
  rows of the same moment are never skipped. The keyset compares whole milliseconds, as the API
  shows `created_at` (Django's JSON encoder drops the last three digits).

## 2026-12-21: our own pure masker before an external AI, not Presidio or GLiNER (AI privacy, PR B1)

- **A small Dutch masker in `apps/pipeline/masking`, no new dependency.** Presidio has the
  framework but no Dutch recognisers at all (no BSN, postcode, kenteken, Dutch phone numbers) and
  needs a spaCy model per language (Dutch NER F1 about 75 on news text, lower on letterheads and OCR
  noise); its reversible mode is encrypt/decrypt, so the tag map would be ours anyway. GLiNER2-PII
  covers Dutch but weighs 0.5 to 1.2 GB, has no published CPU latency or Dutch accuracy, and would
  be the first model the server runs; Deduce is GPL-3.0 and clinical. What a household letter
  needs is mostly known locally: the workspace's own persons, addresses, IBANs and customer
  numbers (the dictionary layer, the highest recall for this product), and identifiers with a
  checksum or a fixed Dutch shape (IBAN mod-97, postcode, phone, e-mail, kenteken side codes,
  btw-id, numbers after "klantnummer", "kenmerk", "polisnummer"). Pure functions, linear-time
  regexes with bounded quantifiers like `apps.common.privacy`, no Django import (a test reads the
  package's imports).
- **Typed, numbered tags, restored before validation.** `[PERSOON_1]`, `[IBAN_2]`: one tag per
  entity per letter, every alias of a person shares it, the same value always gets the same tag.
  No surrogates (a fake but valid IBAN could be paid). The map lives in memory for one request
  and keeps every form the letter printed, so a quote the AI copied is restored to the exact words
  of the letter and `quote_in_text`, the IBAN checks and `quote_names` keep working. An unknown or
  malformed tag makes that string invalid; nothing is guessed.
- **Dates and amounts are never masked**: a span that touches one is dropped, unless it is a fixed
  shape that holds it whole (`06-12-34-56-78` is a phone number) or a date of birth: a date right
  after "geboortedatum", "geboren op" or "geb." becomes `[GEBOORTEDATUM_n]` (names category). No
  other date is ever masked, so deadlines, payments and reminders work as before.
- **A known person's surname and given name count wherever the letter capitalises them**
  ("Bakker belt", "BAKKER, P.", "Dhr J de Vries"), with initials and a "surname, initials" order
  masked with them. A whole name and a surname of more than one word count in any case ("jan de
  vries", "de vries"); a single surname word in lower case only right after a salutation, title,
  initials or a known given name ("dhr. groot", "j. bakker"), so "een groot bedrag" stays.
- **One principle between masker and guard: the guard stays strict and fails closed; the masker
  masks everything the guard would flag.** Over-masking costs a word of context, a block costs
  the AI for the whole letter. So both read the same postcode set (every four digits and two
  letters, any case, except a stoplist of units and short words such as "mg", "ha", "je", kept
  as two equal lists; capitals after a year in a capitalised sentence excepted), the same name
  rules, a name split by spaces, hyphens or a line break ("Jan de Vr-\nies"), every `@` between
  two words, and a phone number over a tab, thin space or one line break. A test runs the
  fixture and every review probe through both presets: the guard never blocks the masker's
  output and every planted value is gone.
- **Every value found is masked wherever the letter repeats it (since the container test of
  21-12).** In production `known_entities()` gives the masker persons and senders only: Brievie
  stores no address, IBAN or customer number. "Lijsterbeslaan 17" above a postcode was masked,
  the same street in a sentence further on went out. So after detection a second pass masks
  every other place the letter writes a value found (word by word, spaces and line breaks
  ignored, case ignored except for names, punctuation only cut at the outer edges), with the
  same tag. A street with a house number is also read on its own in running text: a word
  ending in a Dutch street word (straat, laan, weg, plein, gracht, kade, singel, dijk, hof, pad,
  steeg, dreef, park, plantsoen, erf, baan, markt, wal, haven, veld and a few more; not "ring",
  "dam" or "plaats", which end too many other words) and a number with its addition; a bare
  year is no house number. The guard reads the same shape with its own rule. A fixture test
  feeds the masker exactly what production gives it and asserts every planted value is gone.
  Also from that test: a given name in lower case after a salutation ("Beste daan,"), a name
  with an "s" after it ("Verbeeks"), "3571kb" ("kb" is off the stoplist), a plate in lower
  case, an `@` written "&#64;" or "[at]", and a sender written otherwise ("BV" for "B.V.") are
  masked, and the guard reads each of them.
- **OCR and tables (the container retest of 21-12).** Both layers read the address, contact and
  number shapes also with an l, I, O or o beside a digit as that digit ("Lijsterbeslaan l7",
  "357l KB", "O6-87654321"; same length, so the letter's own characters are masked) and with
  letters spaced out by OCR joined ("l i j s t e r b e s l a a n  1 7", "3 5 7 1  K B"; one space
  dropped, two read as one, mapped back to the letter). Each extra reading is one linear pass. A
  known given name in lower case counts anywhere in a line that opens with a salutation ("Beste
  X en sanne,", "Lieve Sanne & daan"). A date of birth is also found across a colon or table bars
  ("Geboortedatum   : 12-08-1984", "| Geb. datum | 12-08-1984 |") and after "geboren" alone.
- **A sender's postbox stays as written** ("Pensioenfonds | Postbus 1110 | 6400 BC Heerlen"): a
  postbox is the sender's, not the reader's, and the AI uses it to tell the sender. It is masked
  only as the street line of an address block (the line above a postcode), as before; its
  postcode is always masked. A postbox next to a person's name is no case Brievie has seen.
- **Names in lower case in a list without a greeting** ("verhuizing van sanne, verbeek") are left
  by the masker (a comma between: no form of one person) and read by the guard across the
  comma: such a letter is stopped, nothing is sent. Known and accepted.
- **The guard shares no decision with the masker** (`guard.py` imports none of its detector,
  shape or span modules; only the tag format, text folding and the BSN rule): a miss in one is
  not a miss in the other. Its rules: every word of a known name with a capital or after name
  context, a whole name and the words after the given name in any case, never hidden by a date
  around it, every name and number compared with case, accents,
  spaces, line breaks and punctuation dropped (a split IBAN or "Jan de Vr-\nies"), any IBAN shape,
  any run of nine digits or more that is no plausible date or amount (its own reading; across a
  line break only as a ten-digit number from 0), any `@` (also with a space beside it), every
  four digits and two letters except the stoplist. Any hit blocks the request. The fixture
  asserts zero hits on every masked letter and a hit on every unmasked one; the label list is
  filtered with the same guard. A date protects a span only when its day and month exist.
- **A string of the answer that cannot be restored** becomes `""` (the schema's "not printed"),
  a list item holding one goes, and a `waarde`/`bron` pair is emptied whole. An empty IBAN never
  means direct debit (validation reads that from the letter), so it only drops the IBAN proposal.
- **Known limit, said plainly:** a third person's name that the workspace does not know is only
  masked under `strict`, and only after a title ("dhr.", "mevrouw", "t.a.v."). A NER model can be
  added behind the same `detect` seam later, with its own line here. Roles for `strict`
  (`[ONTVANGER]`, `[PARTNER_1]`, `[KIND_1]`) are the caller's input: `Person.kind` knows only person
  and department today.

## 2026-12-21: AI privacy, PR B2: presets in the pipeline, the first reading, previews, notice v2

Design: AI privacy, goals 3, 5, 6, 8 and 9 and the first-reading gap of goal 2. Builds on the
merged exclusions and send log (#182) and the pure masker (#183). No new dependency.

- **`masked` is the default, also for every existing workspace** (migration, database defaults
  too). `strict` and `full` are chosen per workspace; `masked` and `strict` each mask four
  categories (names, addresses, contact, numbers) that can be switched off one by one. The BSN
  is always masked. Both fields are written only by `settings_service.configure_privacy`
  (admin, session-only `updateAiPrivacy`, one `ai_privacy_changed` audit row per change; the
  preset, a category on/off, the notice version). A local service ignores the preset (the
  whole BSN-masked text, as before) but keeps the stored value. A state nobody expects (no
  settings row, a stored `local` with another provider) sends `masked`: fail closed.
- **`full` needs the current notice (version 2) agreed to**, as the autopilot's `notice_outdated`:
  `full` agreed to under version 1 runs as `masked` until agreed again (409
  `ai_privacy_ack_required` without `acknowledged`). What is agreed to is the whole external
  notice v2 for the service in force with `full` chosen (`privacy_notice`; `getAiPrivacy.notice`
  and the command show it), so the stored version is a notice the admin saw. Version 1 consent stays valid for `masked`
  and `strict`: they send less than version 1 described. `configure_privacy` writes
  `external_notice_version` too, when `full` is agreed to with consent in force.
- **One builder for what leaves** (`apps.pipeline.outgoing`, pure): masks the text and both
  lists, then runs `guard_scan` on exactly `providers.user_message` (letter, cut, and lists).
  The pipeline and both previews call it, so a preview shows what would really leave. A guard
  hit sends nothing; the letter takes the route without a provider, logged `blocked_by_guard`
  with the guard's counts per category (never text). A failure inside masking is treated as a
  block (fail closed).
- **Known entities are names only.** `Person` stores no address, IBAN or customer number, so the
  dictionary holds the persons' names and, under `strict`, senders of letters confirmed before
  (as the scanner may see them; never a private letter's sender). The patterns find the rest. A
  person the letter names with a name match of `PRESELECT_FROM` or more is the recipient
  (`[ONTVANGER]` under `strict`); partner and child roles need a household role Brievie does not
  store yet. Under names masking only persons the letter names are offered, as their tag.
- **Restore before validation.** `outgoing.parse_answer` restores tags (`restore_payload`) before
  the schema check, so `quote_in_text`, IBAN/`pays_to`, `quote_names`, new-person names and the
  summary see the letter's own words. An unknown or malformed tag empties that string or drops
  that list item (logged as a count). The prompt tells the model to copy codes as they are.
- **The first reading, before the AI call** (`apps.pipeline.first_reading`, `judge` pure): the
  workspace's active rules run on the letter's text and settled facts (confirmed sender and
  type only, labels, addressees, dismissed proposals) to a fixpoint, together with
  `holds_on_settled`. A rule that would add a never-to-AI label keeps the letter from every
  service; one that would make it private (an automatic `make_private`, or Zorg where
  `care_is_private`) keeps it from an external one. A proposal counts (fail closed); a label
  dismissed on the letter does not. Private wins (`excluded_private`). A rule on the AI's own
  document type cannot be foreseen; the next reading catches it.
- **The second attempt stopped after the first left is logged `failed`**, with the first
  request's counts: text did leave, so "kept" would be untrue. One row per reading, as before.
- **Previews never store or log.** `previewAiRequest` (any member who may read the letter,
  through `visible_documents`; a hidden letter answers like a missing one) and
  `previewAiPrivacySample` (admin; a made-up letter with the caller's workspace person and
  label lists only) are session-only and answered `Cache-Control: no-store`. They run as the
  member, the pipeline as the system and the scanner: where those see other rules, persons or
  senders the two can differ, never by more than the member may read. A letter kept for
  another reason than the guard shows no text.
- **Notice version 2** says "gemaskeerd", never "anoniem"; the service is a processor; what each
  preset sends and which is chosen; where each known service processes (Mistral in the EU;
  OpenAI and Claude in the US or elsewhere, Claude without an EU-only option); about 30 days of
  retention unless zero data retention, which Brievie cannot enforce; no training per the
  terms, read on 2026-12-21 (`TERMS_CHECKED_ON`); the owner's role; switching off does not
  delete what was sent; another address asks again. Another model at the same address keeps
  the consent (as before, and as the autopilot rule in CLAUDE.md needs); the notice says so.
- **Review of #185, decided:**
  - *Names are always masked under `masked` and `strict`* (422 `ai_privacy_names_required`; the
    policy adds `names` for a stored row too). Without names the letter goes as `full` sends
    it, and `full` needs its own agreement; one rule ("choose Full to send names") is clearer
    than "full needs v2 once the effective policy equals full". The other three categories
    stay switchable.
  - *The masker and the guard know every person,* archived ones and departments included
    (`persons.every_person`); the choice list stays the active persons. Knowing more only masks
    more.
  - *A label marked "nooit naar AI" is never offered,* under every preset (`steps.ai_labels`,
    also in both previews): its name stays home, as the notice says, and the AI cannot pick it.
  - *The first reading counts the persons name matching will preselect* (`PRESELECT_FROM`) as
    addressees: the autopilot may apply them and the rules hope for them, so an addressee rule
    is foreseen (fail closed).
  - *Agreeing to `full` under a newer notice is a consent row* (`AIConsentEvent` `notice_agreed`,
    with `notice_version` and `preset`), in the append-only history beside the purgeable audit
    row; a grant stores its notice version and preset too. Rows from before hold 0 and "".
  - *The masker's dictionary fails closed.* Reading persons outside a workspace context raises
    (RLS would show nobody, and every name would leave); `outgoing.prepare` blocks the request
    (`blocked_by_guard`) when names are masked and a person in the choice list is not in the
    dictionary. A stored row without `names` under `masked`/`strict` reads with `names`, as it
    is applied.
  - Known, not changed here: under `strict` the known senders are those the scanner may see
    (none for an intake without a scanner; changed in the pre-release review below); the
    workspace's own name is not in the dictionary;
    the retention and training lines use one check date for the three known services.

## 2026-12-21: AI privacy, pre-release review (before 0.10.0)

Findings of the pre-release test of #182 to #189 (A1 to A6 and A10), fixed before the tag.

- **An answer that lost a value is never confirmed automatically (A1).** Restoring the
  answer drops a string or list item that holds a code that was never sent (`outgoing.Answer.dropped`).
  A dropped action could be the one without a date that `decide_confirmation`'s term rail
  needs, and a letter can ask the model to write such a code. So the pipeline does not
  confirm when anything was left out (`steps._whole_payload`), under every preset and for a
  local service too; the letter stays a proposal. Applying the other picks is unchanged:
  each is judged on its own. `decide_confirmation` stays pure.
- **`strict` masks every settled sender of the workspace (A2, F3 of the review).** The
  senders the masker and the guard know are read as the system (`steps.senders_to_mask`:
  confirmed letters, private ones too, the last two years, at most 2000), so a letter from
  the scan folder (no scanner), from a scanner who left or who cannot see the earlier
  letters has its known sender masked as the notice promises. A sender known only from
  private letters (debt counselling, mental health care) is the most sensitive kind: it is
  masked in every other letter too (`KnownEntities.uncounted_senders`), but every count
  shown is that of the same letter masked without them (`outgoing.prepare` masks twice when
  there are any): a private sender that overlaps or displaces a counted name, address or
  number changes no count. A guard stop that only such a sender causes is logged without
  counts. So the send log an admin reads, who may not see the private letter, is the same
  with or without it; the member's preview reads the member's own senders and does not
  change either. Outside a workspace context the read raises (fail
  closed, as the persons). This reaches no member: it only masks more in what goes to the
  service, as a tag that names nothing, and the send log shows counts to admins only. Plain
  reading keeps the scanner's senders (its proposals are shown to members), and the preview
  keeps the member's: a preview can show a sender the pipeline masks, never the other way
  round.
- **Two-letter names and halves of a double surname (A4).** Both layers know a name word of
  two letters ("Jo", "Ad", "Li", "Ng"), but only as written, with a capital, right after a
  salutation, title, initials or a known given name, or in a salutation line ("Beste Jo,",
  "Geachte heer Ng,", "dhr. E. Ng"); never split, never with an "s" after it, so "Ad hoc"
  and "Ma 12 januari" stay. Each half of a hyphenated surname counts as a surname ("mevrouw
  Jansen", "A.M. van den Berg" for "van den Berg-Jansen"). Under `strict` a known name word
  inside a titled name widens to the whole titled name, so "Dhr. Van der Berg" never goes
  as "Dhr. Van der [PERSOON_1]".
- **Dates of birth (A3).** After "geboortedatum", "datum van geboorte", "d.d. geboorte",
  "geb. datum", "geboren" or "geb.", past colons, table bars, one line break and up to three
  words (none after a full stop), the first date is masked, also as eight digits
  ("Geboortedatum:\n12-08-1984", "Geboortedatum kind:", "Geboren te Utrecht op",
  "12081984"). "Geboorte" alone or in a compound ("na de geboorte", "geboortezorg") names no
  date of birth: its dates are deadlines and appointments. The guard has its own rule for
  the same shape (it had none).
- **No guard exceptions for over-blocking (A5, A6, after the security review of this PR).**
  The guard stays as strict as it was; the masker masks what it flags. A word ending in a
  street word with a bare number before a month ("Kerstmarkt 14 december", also a real
  "Dorpsstraat 14 december") is masked as an address with its number ("[ADRES_1] december"):
  the day of such a date is lost, but a house number never leaves. With an addition
  ("betaalweg 12-08-2026") the date wins and the guard stops the letter. The masker reads digit groups
  with the guard's separators (tab, brackets, en dash, thin spaces), so "(030) 123 45 67"
  with contact off, "Nr. 12345 (6789)" and "Seizoen 2026-2027 (12 lessen)" are masked as a
  number rather than stopping the letter. An exception for two years in a row was tried and
  dropped: digits beside it could hide a long number.
- **The send log tells what each request was (A10).** One row per reading, except when both
  tries left under another privacy (the preset changed in between): then the first request
  gets its own `failed` row with its own preset and counts, so the log never says a letter
  went more masked than it did.

## 2026-12-22: AI privacy, review of PR 192: the masker reads as far as the guard

The independent review of the pre-release fixes found letters the guard stopped forever
because the masker read less than the guard (F1), names and dates of birth both layers
missed (F2), and ordinary letters still stopped (F4). The guard is nowhere looser; the
masker catches up, and both learn the missed forms, each with its own code.

- **Name context, the same in both layers.** "hoi" and "Aan:" are name context; a title
  may be followed by initials without dots ("De heer E Ng"); a salutation opens a line or a
  sentence ("Dank. Beste Mei en Jo,") and runs on past commas ("Beste Sanne, Ed en Jo,")
  until a full stop or the like; a known given name counts with its comma ("Mei en Jo, Li")
  and is the first word of any name of two words or more (also "Jo"). A two-letter name
  written first counts before a comma and initials or a known given name ("Ng, E.", "Li,
  Mei"). Each half of a double given name is a given name ("Beste Marie,").
- **One word of a double name is masked wherever it stands with a capital**, also where
  it opens a sentence: "Berg uw fiets op." becomes "[PERSOON_1] uw fiets op." That is the
  accepted cost; a sentence-start exception (tried, and flagged by the security review)
  let "Jansen heeft gebeld." through. No list of common words either. A test documents it.
  In lower case such a word counts after name context or in a salutation line ("Beste anne
  en berg,", "geachte mevrouw jansen"), in both layers.
- **The guard is nowhere looser than on 25d67c0.** Every changed rule is a superset of
  main's (checked by code and by 631,230 verdicts on 21,041 texts over 30 policies: no
  category main flagged now passes).
- **Dates of birth: one reading, written twice.** After the word that names it: colons,
  table bars, dashes, two line breaks and up to five words of any letters (also with an
  apostrophe or a slash: "'s-Hertogenbosch", "Alphen a/d Rijn"), none after a full stop;
  then a date, also with spaces around its separators ("12 - 08 - 1984"). A sixth word or a
  word glued to digits ends the reading in both layers. A deadline right after "geboren en
  ..." can now be masked as a date of birth (over-masking, never a block).
- **The masker reads its own result again** (`masker.detect`, up to three times): each span
  found as one blank character, as the guard reads tags. What lost to an overlapping span
  ("F-2026-118804 3511 AB", the address wins) or what a masked "M." or cut date no longer
  hides is then masked too; a name read across a masked span is masked piece by piece. A
  number that reads as a BSN once the tags are one character is masked as one. Both cost
  some over-masking in rare letters; a blocked letter costs the reading.
- **Street words and dates.** A street word before a whole numeric date ("Gerechtshof
  12-03-2026") is masked alone and the date stays; no house number has a year. A street
  after a part of a known address ("3511 AB Utrecht Kerkweg 12") is masked without the
  words before it. The letters of a postcode whose digits are the year of a date ("12-08-2026
  Ng") are masked alone. "Gerechtshof 3 juni" stays "[ADRES_1] juni": the accepted cost of
  never sending a house number.
- **Digit runs read alike.** The masker groups digits as the guard does, also across one
  line break for a phone number ("06\n1234 5678"), and under contact masks every run the
  guard reads as a phone number ("(030) 2026-2027", "010.12.03.2026").
- **Numbers.** A letter prefix never crosses a line break ("Ng\n06 12 34 56 78" kept the
  phone number unmasked behind a name). An IBAN that OCR's reading turns into a phone
  number ("nl91abna0417164300") is masked under contact when numbers are off.
- **The send log's first row** carries its own notice version as well as its preset.
- `tests/test_ai_masking_property.py` generates 9000 letters from these shapes over every
  preset and choice of categories: none may stop at the guard, and each planted value is
  gone under every choice that masks it.
- **A postcode is never half masked.** Four digits after a date's day and month are its
  year only when they are a credible year (1900-2099) and the two letters after them are
  not both capitals ("12-08-2026 Ng"): then the letters alone are masked. Otherwise the
  postcode is masked whole, also where it cuts the date ("14 december 2026 AB" becomes
  "14 december [POSTCODE_1]"; the year is the cost). A street read from a postcode's
  letters ("3511 AB Kerstmarkt 14") starts after them. The guard flags four digits that are
  no credible year between a date's day and month and a postcode tag.
- **A sender with an "s"** ("Rabobanks", "Reclassering Nederlands") is masked as the guard
  reads it, so neither the outcome nor the counts of a letter tell of a private letter's
  sender, and a shared sender so written no longer stops a letter for good.
- **Salutations and closings.** A greeting word with a capital mid-line opens a salutation
  ("... nl Beste Sanne, Ed en Jo,"), and the line after a closing ("Met vriendelijke
  groet,\nJo") is name context, in both layers.
- **Known limits.**
  - The member's preview reads the member's own senders, so where a private letter's
    sender occurs it can differ from the real request: always to the safe side (the real
    request masks more), but the kind and numbering of tags can shift ("Mr. [AFZENDER]"
    against "Mr. [PERSOON_1]"). For that reason the AI's result can differ slightly too (a
    person tagged as sender gets no proposal).
  - A date within reach of the word BSN can be masked as `[BSN]` after other masking
    (`_bsns_through_tags`). A term the AI then cites from it is not in the stored text, gets
    confidence 0 and is never auto-confirmed; the term is lost, nothing false is stored.
  - Masking with thousands of senders (two runs where private senders exist) is about 4x
    slower than main at 480,000 characters (10-13 s); still linear, one letter in a
    background job.

## 2026-12-21: AI privacy texts before 0.10.0 (notice v2 stays v2)

- **The notice says what is being done.** Agreeing to `full` while AI is on opens with "Je
  kiest Volledig voor werkruimte ..." (`external_notice(..., choosing_full=True)`, used by
  `privacy_notice`), and the command asks to type the word "om Volledig te kiezen". Switching
  an external service on keeps "Je zet AI aan".
- **No promise the code cannot keep.** "Een BSN gaat nooit mee" became "Een BSN dat Brievie
  herkent"; Gemaskeerd names "de namen van je personen" (other names stay) and Streng names
  the titled names, the known sender and that the AI then suggests no labels. A label on
  "Nooit naar AI" keeps a letter only once the label is on it; the notice and the label
  screens say so, as PRIVACY does.
- **Processor and training.** For a known service the notice says it is a processor under the
  service's terms for its API, and that whether this holds for your plan (a free key, for
  example) is in those terms: no unverified "only to read the letter" claim. For another
  address it says Brievie does not know. The
  training line no longer states that a named service does not train, nor anything else
  about it: it points to the service's terms (Brievie did not verify each plan, a free key
  for example). This supersedes "no training per the terms" in the B2 entry above.
  `TERMS_CHECKED_ON` still dates the reading.
- **Version.** These changes send nothing more and v2 was not released: `EXTERNAL_NOTICE_VERSION`
  stays 2. Dropped: raising it to 3 (every agreement under the unreleased v2 text would ask
  again for nothing).


## 2026-12-22: pip-audit accepts Pillow GHSA-rr9w-vmjp-9cg9 for now

- **Advisory.** GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940 (medium), Pillow <= 13.0.0: an
  `ImageMath` integer divide or modulo of INT32_MIN by -1 on a mode-I image traps the process
  (a crash). PyPI has no fixed release (13.0.0 is the latest, `fixed_in` empty), so the
  required check `backend` failed on every change.
- **Why it does not apply.** Brievie never imports or calls `ImageMath` (nor does Pillow 13.0.0
  itself outside that module). The only product use of Pillow is the parser child
  (`apps/intake/parsers.py`, run by `apps.intake.sandbox`): `Image.open(..., formats=["JPEG",
  "PNG"])` (no TIFF), `ImageOps.exif_transpose`, `convert("RGB")`, `thumbnail`, `save` as JPEG,
  and PDFium's `to_pil`. A 16-bit PNG can open as a mode-I image, but nothing evaluates image
  arithmetic on it. Tests, `tools/ocr-gate` and `.github/scripts/one-check.sh` only draw
  synthetic letters (`ImageDraw`, `ImageFont`, `ImageFilter`). Trivy does not gate on it (it
  scans HIGH and CRITICAL with `ignore-unfixed`), so `.trivyignore.yaml` is unchanged.
- **Narrow.** `--ignore-vuln GHSA-rr9w-vmjp-9cg9` on the two pip-audit commands of `ci.yml`
  (`backend`, `audit-python`) only; `test_ci_schedule.py` fails when anything else is ignored.
- **Removal.** As soon as a fixed Pillow is on PyPI: bump Pillow (`pyproject.toml`, `uv.lock`,
  `tools/ocr-gate/requirements.txt`), drop the flag and empty `ACCEPTED_PYTHON_ADVISORIES`.

## 2026-12-22: AI privacy: a given name beside its surname counts in any case

The browser test before 0.10.0 found a known name that left in lower case: "verbeek, sanne"
(also on 25d67c0) and the "sanne" of "sanne, verbeek". The second was new: main's guard
stopped that letter, and the masker of PR 192 masked "verbeek" alone, after which the guard
no longer saw a whole name. So "no category main flagged now passes" held for the guard on
one text, not for the masker and the guard together.

- **The rule, in both layers with their own code.** Two words of one person's name (a
  middle name too, never a particle or a single letter: "jan t/m mrt" is no "Jan van 't
  Hof") right beside each other name that person in any case and either way round,
  past at most six spaces, line breaks and marks and up to three particles ("verbeek sanne",
  "verbeek/sanne", "vries, jan de", "jan, de vries"). Each gets its own tag, so two persons
  on two lines are never read as one. The given name of one person beside the surname of
  another stays a word. It only adds to what the guard flags.
- The first word is a given name also where it looks like a particle ("Al Bakker", "Le
  Nguyen") or is an initial ("D. Verbeek"), but not a Dutch particle ("Van der Meer").
- **A whole name across a comma or a bracket** is masked piece by piece where the guard
  reads it as one, also when a masked name stands between the two halves.
- An initial after a surname is never the first letter of a name with a decomposed accent
  or an apostrophe ("bakker, D'Arcy" kept "'Arcy"; also on 25d67c0 with a capital).
- The cost: "een groot, mark" is masked when Mark Groot is a person.

## 2026-12-23: AI privacy: six weak spots of 0.10.0

Found by the research into making AI use configurable (22 December). No new dependency.

- **Sending more needs an agreement, sending less never does.** 0.10.0 asked only for `full`: an
  administrator could leave addresses, contact details or numbers readable while the notice
  agreed to said they become codes. `settings_service.shared_items` names what a choice lets
  through beyond `strict` with everything masked; a choice that adds an item to what is in force
  asks (`sends_more`), so `strict` to `masked` asks too. The agreement is a `notice_agreed` row
  with `shared`.
- **Notice version 3** says a category can stay readable, that label names can be kept back, and
  that what the letter is about (health, money, debts) goes along under every preset. A category
  switched off under an older notice is masked until agreed again (`LESS_MASKED_FROM_NOTICE`), as
  `full` is under notice 1. `full` agreed to under notice 2 stays valid: that notice said it all.
- **The screen lets the server decide.** It saves, and opens the notice on a 409
  `ai_privacy_ack_required`; `more_notice` is the text. The client names what is added.
- **Label names are a switch** (`AISettings.privacy_label_names`, on: as the notice said until
  now). Off, the AI makes no label picks; rules still do. Not chosen: off by default (every
  workspace would lose its label suggestions with an update) and a list of sensitive names (it
  would miss most).
- **`local` refuses an Ollama cloud model** by its tag (`is_cloud_model`), when saving and in
  `provider_for`. Not checked: a copy under another name (`ollama cp`); asking Ollama's own API
  would tie `local` to one product. The model field and PRIVACY say so. A workspace that had such
  a model before the update keeps it stored, and every page with the AI line warns
  (`AiStatusOut.cloud_model`).
- **One send log row per request**, instead of one per reading: a second try sends the text again.
  A second try that may not go adds no row. Supersedes "One row per reading" of 21 December.
- **"Niet naar AI" on a letter that was read** names the service, from the letter's own proposals:
  every member who reads the letter sees those already; the send log is for administrators.
- **A request goes only to the service in force.** `send_state` compares the provider's address
  and kind with the stored settings just before each request. Before, a workspace that moved from
  an external service to `local` (or to another address) while a letter was read could still
  send that letter to the old service, without consent in force.
- **A category left readable that the notice in force did not name** (from `full` under notice 2
  to `masked` without numbers) is stored without a question, since it sends less, and masked until
  the notice is agreed to.
- **Known limit.** `configure` checks the address of a consent, not the privacy choice shown with
  it: another administrator who changes that in between gets a row with the newer choice.
- **More care words** in the start set, for new labels only. "Diagnose" is left out: a garage
  writes it too.

## 2026-12-23: CI: port 443 is held by GitHub's own proxy; the jobs publish on 127.0.0.1

In every round one to four compose jobs failed with "failed to bind host port 0.0.0.0:443/tcp:
address already in use", each time others (32 of 443 jobs on 21-23 December).

- **The holder, measured** with a kernel trace (bpftrace on `inet_csk_get_port`) and `ss` from
  the first step on (runs 51323085420 and 51323980529): `/opt/hca/outbound-proxy` (systemd unit
  `egress-outbound-proxy.service`, "Actions egress proxy outbound listener") listens on
  `127.0.0.2:443` for the whole job. GitHub has it on part of the runners only, which is why it
  looked random: of the 16 runners that started the stack as `dast` does, the 4 with the proxy
  failed and the 12 without it passed; on the 2 with it in the second run every start failed.
  A port published without an address binds `0.0.0.0`, which overlaps `127.0.0.2`. Any listener
  there gives the same error.
- **It was not a port left by a stopped container**, as `compose-up.sh` (9 December) said: most
  failures were the first container of the job.
- **The retry hid it.** After a failed bind Docker 29.4.2 starts the container on the second try
  with no published port at all (8443 is missing too) and reports success. `one-scan` and
  `one-parser` passed that way, `one-stack` failed a minute later. The script is gone.
- **The fix:** `.github/scripts/publish-on-loopback.sh`, a step of every job that starts a
  stack, sets the bridge option `host_binding_ipv4` to `127.0.0.1` in the runner's Docker
  daemon. `127.0.0.1:443` is free and the only address the checks speak to. The user's compose
  file and those of older releases run unchanged, on the same ports.
- **Proved** in run 51324550213, where a temporary step held `127.0.0.2:443` on every runner: all
  14 jobs that start a stack passed, with the same steps as on `main` plus this one.
- **Not tested any more by the start alone:** that Docker binds the ports on every address of the
  host, IPv6 (`::`) included. That is Docker's default, and no check used another address.
- **Not done:** stopping GitHub's proxy (it is part of their platform), another port than 443
  (the jobs prove the port that a moved install keeps), a retry.

## 2026-12-25: AI and privacy, part A: tasks, the pause and one page

Design: `docs/superpowers/specs/2026-12-23-ai-en-privacy-design.md`; plan:
`docs/superpowers/plans/2026-12-24-ai-en-privacy-deel-a.md`. No new dependency.

### The nine decisions of the plan

1. **Label names under `strict` need notice version 4** (`STRICT_LABELS_FROM_NOTICE`). Notice 3 said
   that `strict` never sends them, so this is the one place where this part can send more. Until an administrator agrees they stay back there.
2. **The own network keeps the whole person list** (at most 50, as before): the text stays inside
   the network there. At a service on the internet `full` now lists only the persons Brievie
   recognises in the letter, as `masked` and `strict` did already. A task that is off holds on
   the own network too.
3. **A stored "labels off" now holds on the own network.** It was ignored there. One switch that
   means the same everywhere is clearer. It sends less, and the release notes say so.
4. **The migration switches label names off for `strict`, except on the own network** (pipeline
   0012), also with AI off. They never went along there, so a stored "on" becomes what was
   applied; else the page would show "Streng, aangepast", which nobody chose.
5. **Switching AI off ends a pause**, another service or model keeps it: AI switched on again later
   must be on. Resuming asks a short yes on the screen and no agreement: a choice that is made during a
   pause asks for itself, as always.
6. **A letter read during a pause says so** (`Document.ai_kept_reason` `paused`). It is not sent
   later by itself: the page says that plainly.
7. **The list per letter shows only requests that left** (`sent`, `failed`). Why a letter was kept
   can name a label the reader may not see.
8. **The own network never asks for agreement**: the notice is about a service on the internet.
   Moving to such a service asks for everything that is on then.
9. **Choices save at once, per switch, and the API takes only the changed switches**, so an older
   page cannot switch another one back on. `updateAiAutopilot` works the same way now: a switch
   that is not sent stays as it is stored.

### Rulings that bind later work

- **An agreement is to a fingerprint** (`settings_service.fingerprint`: the address, the notice
  version, the preset, categories, label names and tasks). It comes with the notice of a preview and
  goes back with the yes. A yes that is needed and comes without one, or with one that no longer
  fits, is refused (409 `ai_consent_required`) and stores nothing: else a page that stood open could
  agree to something nobody read. The command showed the notice itself and checks it too. This
  closes the "Known limit" of 23 December (`configure` checked the address only).
- **One agreement covers the whole stored choice**, also a part that waited for a newer notice: one
  version number cannot hold two agreements. So the notice and the page name everything that is
  added, not only the switch that was pressed.
- **A missing field that was asked makes the answer unusable** (the summary, the actions, the
  invoice): "no actions" must be said, or the autopilot could confirm a letter whose deadline nobody
  saw. The lists of persons and labels may be missing, as before; but an answer without
  `nieuwe_personen`, when persons were asked, is never confirmed by itself, nor is one without
  `op_naam_van` when the request held a list of persons (without a list the field is not asked). An
  empty list is an answer: "nobody". What was not asked is removed before the check, so it cannot
  spoil the answer.
- **The last look comes after masking, right before each request** (`steps._last_check`), and compares
  the whole snapshot the request was made from (`_Reading.still_holds`): the stored service with its
  sealed key, everything of `SendState`, the text, language, persons and labels, and under `strict`
  new senders. A list of "what may change" would miss the next setting. A difference makes the request
  anew once; a second one postpones the job (`PostponedError`), so the letter does not fail and nothing
  loops. A text that already left never goes to another service. Left over: from the end of that
  check to the bytes on the wire (building the message and the connection). Closing that would need
  the letter's lock during the call.
- **The pause is named only where it is the reason** (`_kept_reason`): a letter that is private or
  marked would not have gone either and has no reason, as without a pause.
- **Confirming needs the tasks `actions`, `payment` and `persons`.** Without them nobody notices a
  deadline, a payment or an unknown name. `configure_tasks` switches `auto_confirm` off, and a task
  that comes back does not switch it on again. The pipeline judges the tasks of the request itself,
  since a switch can change while a letter is read.
- **Under `full` everybody who shares a recognised name is listed.** With one of them left out the AI
  could take a known person for a new one. The cost is a few namesakes more.
- **Under `strict` a label that holds what is a code in the letter stays back**, also when label
  names are on: else the list would tell what the text hides. A label too many may stay back: every
  word of a known person's name counts, also when the letter does not name them, so with a person
  "Mei Groot" the label "Mei" stays home. The street of an address in the letter counts too.
- **A label with only a part of a sender's name goes along under `strict`**, because only recognised
  names count: a sender "Zorg en Welzijn" would otherwise keep the label "Zorg" home.
- **`brievie-manage` passes one variable of the caller on**, `BRIEVIE_AI_API_KEY`, and only to
  `configure_ai` (`manage_exec.FROM_CALLER`): the command advises it, and an argument would show the
  key in the process list and the shell's history.
- **The instruction asks for a list only when it goes along**, as the schema does: no labels, or no
  known person in the letter, then no line about them (`providers.instructions`).
- **Under `masked` a label with a value that is a code in this letter stays back** (an address,
  number or contact detail, not a name). It sends less than 0.10.1, so nobody is asked. Where nothing
  is masked (`full`, the own network) no label is held back.
- **The forms of the known names are made once per pass** (`KnownEntities.once`), and the pass that
  only counts leaves out the labels: 2000 + 500 senders with 100 labels took 86 seconds, now under one.
- **Leaving the own network with `strict` stored switches label names off**, also by switching AI
  off: nobody chose there that they may go to the internet.
- **During a pause the autopilot does nothing**, also with an answer that was already under way: it
  stays as proposals. Whoever pauses wants the AI's effect to stop. A request that fails meanwhile
  does not fail the letter; it is read without AI.
- **A label a rule applies during a pause sets no retention date**, also when a person runs that
  rule by hand: `retention.automatic_allowed` reads `autopilot_in_force`, so a pause counts as the
  autopilot off. A person's confirm or change of the labels still sets it.
- **Every reader of a letter sees the model per letter** (`listDocumentAiRequests`): the letter's
  proposals already name it (`ProposalOut.model`). `getAiStatus` keeps the model in use for
  administrators; it belongs to their form.
- **No counts per letter under `strict`.** A known sender is a code there, also one known only from a
  letter this reader may not see, so a count tells whether the sender is known. Leaving out the names
  alone is not enough: a sender inside an address, a number or near "BSN" moves the other counts.
  The administrators' log keeps the counts.
- **The notice keeps "de hele tekst van de brief" for `full`**, though at most the first 30,000
  characters go: it states at most more than is sent, never less. The page itself says "Brievie
  maakt niets tot een code, behalve een BSN dat Brievie herkent".
- **"Wat ziet de AI?" does not promise the exact request under `strict`:** the pipeline may know
  senders that the reader may not, and turns them into a code too.
- **The made-up letter and the summaries on the page show what is in force** while a service is in
  use, not what waits for a newer notice: the page never says that more goes than does. While
  nothing goes out they show what is chosen, and say so.
- **An unknown stored mode sends nothing** (`send_state`, `provider_for`): fail closed.

Supersedes: "the send log is for administrators" (23 December) and "the send log shows counts to
admins only" (21 December) for one letter's own requests; the whole log is still theirs. Also the
page name "AI" (17 November).

### Known limits

- A letter read during a pause cannot be read by the AI afterwards at all: `retry_processing` takes
  only a failed one (409 `document_not_failed`). Part C of the design is about
  that.
- A letter that becomes private after an AI service on the internet read it has already gone.
- A press on a switch that waits for another save is lost when the page is left.
- A page that stood open during the update cannot give an agreement (409): refresh it.
- A restore brings back the AI settings of the back-up, also a pause or agreement ended since
  (SELFHOST, section 8).
- `shared` is empty in rows from before this version. For those the API derives from the stored
  counts only which of addresses, contact details and numbers were readable.

## 2026-12-25: AI and privacy, part B: letters no AI reads

Design: `docs/superpowers/specs/2026-12-23-ai-en-privacy-design.md`; plan:
`docs/superpowers/plans/2026-12-25-ai-en-privacy-deel-b.md`. No new dependency.

### The ten decisions of the plan

1. **"Nooit" holds for every AI**, also on the own network, as the flag on a letter and on a label do.
2. **A new workspace starts without exceptions.** "Eerst vragen" for health arrives with part C, and
   part C sets it; "Nooit" as a default would leave those letters without AI and without a button.
3. **A surname or first name that several persons share does not count by itself**, else one choice
   stops the post of the whole family. With an initial or first name that fits it counts, also when
   the initial fits somebody else too. A full name, a written variant, or a name only this person
   has counts anywhere in the letter. Departments count like persons.
4. **A sender counts in the first 1,000 characters** (`choice_rules.SENDER_REACH`), not only in the
   first block: many letters start with the reader's address. A letter that names the sender there for
   another reason stays home too. A sender that a person confirmed does not count: a letter has none
   when it is read, and "Wat ziet de AI?" must say what happens to a new letter like it.
5. **The scan folder is a row in the same table**, not a column of `AISettings` as the design says: one
   list, one writer, one audit code.
6. **The list of persons that goes along does not change.** On the own network it still holds the names
   of persons on "Nooit". Leaving one out would tell every member who is on the list
   (`previewAiRequest` shows it) and make the AI pick a wrong namesake. For the same reason `full` can
   send such a name to a service on the internet: with a letter that holds a name they share.
7. **The log shows an administrator no row about an exception for a letter they may not read** (wider
   now, see below). Hiding the reason is not enough: with one sender on "Nooit" the row itself tells
   that this sender wrote. What stays: a `sent` or `failed` row tells that no choice held, and the
   audit log beside the send log shows that a letter has no row.
8. **The letter names the kind, never the name.** A member can learn with a letter of their own whether
   a name is on the list; a missing summary would tell the same.
9. **Letting letters go again asks for a short yes** (409 `ai_exclusion_confirm_needed`) and no new
   notice: nothing here sends more than notice 4 says.
10. **Subjects are recognised in Dutch only.** The page says so.

### Rulings that bind later work

- **The log leaves out every row that says nothing was sent** (`send_log.NOT_SENT`, `blocked_by_guard`
  too) about a letter the reader may not see, not only those of a choice. A label "nooit naar AI" with a
  rule "contains X" searched hidden post in the same way; that was possible in 0.10.0 and 0.10.1. The
  cost: an administrator no longer sees that somebody else's private letter stayed home.
- **Subjects: catch rather than spare, and stop tuning.** The first word lists missed too much on 36
  letters nobody had tuned on; those joined the letters to tune on, and 72 new ones were read once:
  health 15 of 16, debts 15 of 16, justice 12 of 16; 6 of 24 others kept by mistake, 16 of the 24 made
  to be hard; 5 of the 48 letters about a subject also got another one. Those numbers are the floor in
  `test_pipeline_subjects.py` and stand in PRIVACY. The lists changed a little after that and gave the
  same numbers; that is no second measurement. A higher number needs new letters.
- **A subject is found by words alone**: some count by themselves, some only beside another, and some
  phrases do not count (`SubjectWords`). General words of adverts and flyers ("huisarts", "apotheek",
  "diagnose") count only beside another, so a two-line letter with just that word goes. "Uw huisarts",
  "je huisarts" and "jouw huisarts" count by themselves: those speak to the reader.
- **A sender of three characters or fewer counts as typed or in capitals** ("ING", not "ing."). Not
  case-insensitive: "Ing." is a title.
- **The choice follows the person, not the name.** A rename or cleared variants change what counts
  without a question, also by a member who may edit that person, and so does a new namesake. A refusal
  would tell members who is on the list. Administrators get an audit row instead,
  `ai_exclusion_names_changed` with only a `reason` (`renamed`, `namesake`): a code of its own, as no choice
  changed. `exclusion_settings.note_names` writes it, called by every writer of a person's names. It takes
  no lock, so a choice made at the same moment as a namesake can miss its row. Archiving
  gives none: archived persons count and are namesakes as before. Deleting a namesake gives none
  either: the name then counts for more.
- **A first name written out counts by its first letter** beside a shared surname ("Johannes de Vries" for
  Jan), unless somebody known with that surname has it. Some namesakes' letters stay home. `initials.py`
  is frozen after this: more misses ask for a coarser rule, not for another form.
- **At most 4,000 places of surnames are read in a letter** (`initials._MAX_PLACES`); past that everybody
  with a surname that still stands there counts.
- **A name of two characters counts as stored or in capitals** ("HR", not "hr."), like a short sender; one
  of one word, two or more characters long, in a script without capitals counts wherever it stands.
- **Deleting a person removes the choice, with an audit row; archiving keeps it.** Lock order: the
  person, then `AISettings`.
- **Fail closed.** A choice that cannot be read or judged fails the letter (`internal_error`); nothing
  leaves. An unknown stored choice raises too.
- **No reason once text left.** A letter with a `sent` or `failed` row gets no choice as its reason
  (`steps._left_before`), as the page would then say that it stayed home.
- **The page of the log is measured apart** (`tests/perf`, `SEND_LOG_THRESHOLD`, median of 1 s): it checks
  the letter of every row that was not sent, not only those of one page. The limit was chosen before
  the first run. 250 ms is for lists that are open all day; this page is opened now and then, and
  100,000 rows in 180 days is about 550 letters a day.

Supersedes: "the whole log is still theirs" (part A, above) and "the send log is for administrators"
(23 December): they read it all, except what was not sent about a letter they may not see.

### Known limits

- With a shared surname "(J.) de Vries", "DE VRIES (J.P.)", "Naam de Vries Voorletters J.P." and "Hof, L.
  't" are missed, and
  "e.a. de vries" in small letters for somebody with the initials E.A. A traffic fine counts as debt too, as the name of the
  collector holds "incassobureau".
- "Gelezen zonder AI" can name a choice although the text left before: when the worker was killed during
  the request (the row is written after the answer), or when the letter is processed again after its
  rows were purged (180 days). Closing the first needs a row before the request. Rare, and nothing
  extra leaves. The reason `paused` does not look at earlier requests at all (part A).
- A letter kept home cannot be read by the AI later, also when the choice is taken off (part C).
- A restore brings back the choices of the back-up: one made since then is gone, and those letters go.
- A rule "contains X, put on person Me" still lets an administrator read new letters of others that are
  not private. That is what the rule does, not the log.

## 2026-12-28: a release only from a tested commit

Found by the audit of 28 December. A tag on any commit was published, tested or not.

- **`release.yml` asks for a green CI run of the tagged commit**, in job `check`, before anything is
  built (`.github/scripts/release-tested.py`, `actions: read` on that job only), and the commit must
  be on `main` or a `release/...` branch. `ci.yml` therefore also runs on a push to `release/**`.
- **Only a push run counts.** A scheduled run and one by hand skip the jobs that judge the code and
  are green all the same; a pull request's run tests the merge with its base.
- **It waits for a run that still goes** (45 minutes), since the PostgreSQL bot tags right after its
  merge. Not chosen: failing at once (every bot release would need a hand).
- **A script of its own**, not a rule of `release-check.py`: that one also runs without a token
  (before a tag, in the bot's `tag` job, in the tests), and needs no flag to skip this.
- **The bot's branch `release/postgres-patch` is left out** of both: its pull request runs CI, and
  its release comes from `main`.
- **`setup-node` in `ci.yml` keeps no cache.** With a release branch as trigger zizmor reports it
  (cache poisoning). So the `web` job takes no packages from an earlier run; its cost is a download
  per run. This holds for `web` only: `setup-uv` in the other jobs keeps its default cache.
- **It guards against mistakes, not against somebody with push rights.** They can push a
  `release/x` branch with a `ci.yml` of their own, or tag a commit from before this gate, whose
  `release.yml` does not ask. Rulesets close that, in the owner's GitHub settings: one on the tags
  `v*` (SELFHOST section 26, step 4) and one on the branches `release/**`.

## 2026-12-29: the API is compared with release 0.10.2 too, with three named exceptions

- `openapi_0_10_2.json` joins the snapshots of the contract test (178 operations; 1b and 1c cover
  52). Every release adds its own (CONTRIBUTING, "After a release").
- Three request fields went from boolean to boolean or null since 0.10.2 and are accepted by name in
  `ACCEPTED_CHANGES` (`test_openapi_contract.py`): `AiAutopilotIn.auto_confirm` and `auto_organise`,
  and `AiPrivacySampleIn.label_names`. Their operations were session-only in 0.10.2 already, so no
  device token reaches them, and a boolean still validates. Leaving `label_names` out did change: it
  used to mean true and now follows the preset (9d969d5f).
- The rule itself is not looser: an exception holds for one release, one field and one exact change,
  and the test fails when it no longer applies.
- **2027-01-01: 0.10.3 and 0.10.4 are compared too**, with the same three exceptions and no other.
  Both were released without the page AI and privacy, so they still have the old shape of those
  three fields.

## 2026-12-29: slow connections, and where the AI on the own network is

Audit of 28-12, report 05, B1 and B3.

### Slow connections

The api answers 8 requests at once (gthread, 2 x 4). Caddy passed a body on as it came in, and its
own idle time (1 minute) starts again at every byte, so eight sign-ins of one byte a minute stopped
everybody, without an account. Values, all in `deploy/Caddyfile` (Caddy 2.11.9):

- **A general body is at most 64 KiB, and complete before the api hears of it** (`max_size 65536`,
  `request_buffers 65537`: a full buffer is passed on without waiting for the rest). A larger one gets
  413 `payload_too_large` from Caddy, at once when its length is declared. Not 2.6 MB, the api's own
  limit (the first version): one HTTP/2 connection may have 250 streams, so it could hold 650 MB, in
  the container that PostgreSQL shares; now 16 MiB. Caddy 2.11.9 has no option for the number of
  streams (`httpcaddyfile/serveroptions.go`). Not a 64 KiB buffer under the old limit either (the
  second version): eight sign-ins that stopped after 64 KiB still held every request.
- **What was checked in `docs/api/openapi.json`:** all 77 operations with a JSON body, in characters.
  `createIntegration` and `updateIntegration` about 25,000 (a CA certificate of 20,000);
  `runRuleOnDocuments` 500 ids, about 20,000 (the service's limit, the contract has none);
  a rule with 20 conditions about 10,000; `handleDocument`, `markDocumentsRead` and `reorderRules` 200
  ids, about 8,600; every other one below 4,000. `test_every_other_request_fits_the_general_limit` counts them again for each new operation.
- **Exceptions, with a handle of their own:** the two uploads, and `confirmDocument` with the old limit
  (`BRIEVIE_MAX_BODY_BYTES`): `deadline_quote` has no maximum, and a full form with quotes of 500
  characters is about 62 KB. Safe, as their auth runs before the body is read: Ninja's `_run_checks`
  comes before `_get_values`, `SessionAuth` and `DeviceTokenAuth` read headers only, and no middleware
  reads a body (`tests/test_common_unread_body.py`, with a body that fails when it is read).
- **Caddy serves `/assets/*` itself** (`file_server`, `/app/webdist` in the same image). Django did,
  and eight clients that asked for the largest script and read nothing held every request. Not
  `response_buffers`: that is memory for anyone who asks. The headers stay those of WhiteNoise and
  Django. A file that is not there goes to the api, so no 404 gets the header that keeps it for years.
  `PublicRouteGate` does not see these requests, so entry derives `BRIEVIE_WEB_ROUTES` from
  `BRIEVIE_PUBLIC_WEB`: with the web closed outside, the public route still gets the api's 403.
  `/static/*` (Django's own files, 1 MB and more, used only by a developer's docs) answers 404.
- **`read_header 15s`** (default 1 minute). It bounds the TLS handshake too, so not shorter: a busy NAS.
- **`read_body_idle 30s 8192`**: 30 seconds, then 8 KiB/s on average from the start.
- **Uploads: `read_timeout 1m 8192`, not buffered.** 32 MiB for anyone who asks would trade a
  stopped api for a full memory. A slow upload does hold a request of the api, but only for a caller
  with a session or a device token: `SessionAuth` and the token refuse an unknown one before the body
  is read. A weak uplink of 256 kbit/s is about 31 KiB/s, four times the rate asked; the full 32 MiB at
  exactly the rate would take 69 minutes, but the database ends a transaction that is idle for 15
  minutes, so a 32 MiB upload needs about 36 KB/s. Not changed here.
- **No `read_body` and no `write`**: hard limits would cut a large scan and the download of an export.
  `write_idle` (1 minute per 64 KiB) and `idle` (5 minutes, holds no request of the api) stay at
  Caddy's defaults. There is no long poll and no event stream in the API.
- **Proof:** `routes-check.sh slow` (job `one-stack`): 16 readers of the largest script that read
  nothing, 16 bodies of 70,000 bytes that then stop (413 at once), 64 stalled or trickling requests, a
  normal request in between, all the slow requests ended by Caddy, and a slow upload of 75 s by a
  member that is not cut.

Open:

- **Somebody without an account can still fill the memory** with many connections, each with bodies of
  64 KiB that never end: Caddy has no limit on the number of connections, and the container has no
  memory limit by default (audit B6). SELFHOST section 22 advises one; the compose file does not set
  it, as that would change existing installs.
- **A signed-in member** can hold requests with uploads at the lowest rate, or by reading page images
  and exports slowly.

### The AI on the own network

- **`local` goes through the pinned client of the integrations.** `is_on_own_network` accepted a name
  without a dot and `.local` unseen; `apps.pipeline.own_network` now looks it up once per request and
  dials only an answer on the own network (`outbound.judge_own_network`). It is an httpx transport, so
  the provider's request, deadline and errors did not change. No new dependency.
- **One rule for an address, when saved and when dialled** (`outbound.may_be_on_own_network` and
  `judge_own_network`, with a parity test). Before, `0.0.0.0` and `198.18.0.1` were saved and then every
  letter failed. **Any name may be saved** (`nas.lan`, `host.docker.internal`): the connection decides,
  so a public name is saved too and then sends nothing. What the connection cannot use at all (port 0
  or 99999, `[v1.x]`) is refused as an address that is not valid; spaces around it are left out.
- **Own network** is loopback, RFC 1918 and unique local IPv6. Not link-local, the place of a cloud's
  metadata service. Loopback stays allowed, unlike for an integration: `localhost` was accepted, and
  development uses it.
- **One address at home is enough**, unlike for an integration, where every answer must pass. A device
  at home often has a public IPv6 address in DNS too; only its private addresses are dialled, in order,
  the next one when there is no connection. The promise holds, as the connection is what counts.
- **Open product choice: 100.64.0.0/10.** It is Tailscale's range, and also that of internet providers
  (CGNAT), where another customer may answer. Refused for now, as it was when saving; an integration
  may still use it. Whoever runs the AI on another machine over Tailscale cannot use mode `local`.
- **Refused is permanent, `ai_address_refused`, and tells why**: on the letter, with a button to read
  it again, and in the send log as `address_refused` (on the side of "nothing was sent", so only for
  who may see the letter). Not `failed`: that means that text may have left. A name without any answer stays `ai_unavailable` and is tried again.
- **Judged at the request, not when saving.** A lookup in the web request would say something about
  another moment, and holds a transaction open.
- **`external` keeps its own clients.** It needs https with a checked certificate and an agreement for
  the address, and a literal private address is refused when it is saved. A *name* that leads to a
  private address is not refused: that can be a gateway in the house, and the text then goes less far
  than the notice says. Refusing it is a product decision.
- **httpx no longer logs addresses** (INFO, the whole URL of every request).
- An answer of a local service is cut at 2 MiB (then unusable). An external one has no cap yet.

Known limit: an administrator of a workspace can still make Brievie post to devices in the house and
see from the failure code whether something answers; that is what "AI on the own network" does.

Supersedes: "resolving AI hosts ... before each call" (content L2, 2026-11-20) for `local`, and
"aligning them is a follow-up" (slice 3) for `local`.

## 2026-12-29: A back-up warning on every page but its own

- **For server admins only, from `getBackupStatus`** (audit 28-12, 03 B2); `web/src/backup-warning.ts`
  derives the problem. A member's browser never asks: `checkPerson` empties the answer without asking
  again. Asked every 5 minutes, every 30 seconds while a back-up runs, and on a page change only when
  that pause is over, also after a failed try. The last answer stays when the server cannot be
  reached; a 403 shows nothing.
- **Two additive fields.** `first_backup_at`: the first night after the first account was made, while
  it is still to come. Nothing records since when a destination is set, so an older installation that
  gets its first one is warned at once until a back-up succeeds. `running_too_long`: the open run is
  queued or running for more than 6 hours. The server judges it, so no browser clock counts, and the
  answer itself changes when the time is over.
- **"No destination" and "the first one is still to come" can be hidden, each on its own, for the
  browser session** (`sessionStorage`, a user id only, cleared at sign-out): the first can be a choice,
  the second is no problem yet. The rest never can.
- **A folder that is not ready goes before late and failed**: it is their cause.
- **No live role**: every page draws the banner anew, and a screen reader would repeat it.
- **The recovery sheet has a line to write the folder on.** The container sees that `/backup` is a
  mount, not which folder of the host it is; `BRIEVIE_BACKUP_DIR_HOST` still prints it.
- **`manage backup --check` is out of SELFHOST.** The one-off queues the run for the keeper, which is
  stopped then, and gives up after 120 seconds. A weekly check by the keeper is still open.

## 2026-12-29: restic 0.20.0 and pypdfium2 5.16.1, 25 Trivy exceptions gone

- **restic 0.20.0** (2026-11-19, the newest release) replaces 0.19.1, again from the official image
  pinned by index digest, in `deploy/Dockerfile` and in CI's job `backend-tests`. It is built with
  Go 1.27.4 (the `GO_VERSION` of the builder image that its provenance names) and
  `golang.org/x/net` 0.62.0. The repository format stays version 2, and the release notes change no
  option, default or exit code that `apps.backup` uses. `restore` now refuses a snapshot whose
  names could make it write outside `--target` (restic #22180).
- **25 of the 30 exceptions** in `.trivyignore.yaml` are removed: for each, the version in 0.20.0 is
  at or past the fixed version that OSV gives. Kept, with the same date (2027-01-31) and the same
  reasons as on 2026-12-16: CVE-2026-97044, -97047, -97048, -97049 and -97053 (fixed in Go 1.27.5
  and x/net 0.64.0).
- **New: CVE-2026-97050** (`encoding/json`, HIGH, Go 1.27.0 up to 1.27.4, fixed in 1.27.5). 0.19.1 with
  Go 1.26 did not have it; 0.20.0 does. Hostile JSON can make decoding use CPU and memory out of
  proportion to its size. **Accepted by the owner on 2026-12-30**, in `.trivyignore.yaml` until
  2027-01-31 like the other five: restic decodes JSON only from the back-up destination (the key
  files as they are, everything else after decryption with the repository key), so it takes a
  hostile or taken-over destination, the cost is one restic run of the keeper or admin, and such a
  destination can already refuse every run. Not checked: how much memory one such run can take
  before the container's limit stops it.
- **pypdfium2 5.16.1** (2026-12-26) replaces 5.15.2: PDFium goes from build 8138 to 8230. It had no
  exception in the scan and no advisory on OSV; an advisory for the PDFium inside it need not
  appear there, so it is updated without waiting for one.
- Supersedes "a bump does not fix them; the pin stays" (2026-12-16): still true for those five, but
  the bump does fix the other 25.
## 2026-12-28: The autopilot confirms only when every term is a task

An audit ran ordinary sentences through `decide_confirmation`: "zes weken de tijd", "binnen 48 uur",
"voor eind december" and an appointment on a date were confirmed, and a second term beside a payment
was lost. The notice already promised that such a letter waits; its text and version stay. (The
entry of 2026-12-30 below adds the hard rule, and with it a sentence to the notice.)

- **Every term must be the deadline of a task** (`autopilot._leaves_a_term`), instead of counting terms
  against tasks: a count passes two tasks on the first day while the second term is lost, and counts a
  day named twice as two. A term without a printed day ("binnen 14 dagen") always stops the letter, as
  a task's deadline is always a printed date.
- **Any day in the future** stops a letter without actions or with an action without a deadline. Beside
  dated tasks only it must be a term: a day after a term word, or any day in a letter that names an
  appointment. "Per 1 januari wijzigt ons tarief" beside a dated payment does not stop it.
- **A date without a year** that passed at most 120 days ago is that day ("uw brief van 2 november");
  any other is read as the next one, except after "uw brief van" and the like: that day was.
- **A term counts from the letter's date**, not from today: a letter that waited may hold one that has
  passed. On the letter's own date the term word must stand on the same line, as in a table that date
  often comes right under "Vervaldatum". A table read as one line ("Factuurdatum Vervaldatum 3 november")
  cannot be told from a term and waits.
- **A day that does not exist** ("vóór 31 november") after a term word is a term no task has: a misread.
- **A hyphen at the end of a line** may break a word ("bin-/nen") or not ("Let op-/binnen 14 dagen"). The
  letter is read both ways, and a term in either counts.
- **`term_phrase` quotes the new terms too** ("Datum nodig"), not a demand to act at once or an
  appointment: those hold no date to fill in. "Over twee weken" and "voor vrijdag" only when the letter
  names no other term, and "t/m vrijdag" or "termijnbedrag" only when there is nothing else at all.
- **Known costs.** These wait now, also with a correctly dated payment: an invoice that says "binnen 14
  dagen" beside its printed due date or has a period "t/m" a day ahead, "over 12 maanden", "u heeft 2
  jaar garantie", "al 25 jaar voor u", "zo snel mogelijk" about the sender, and "vandaag", "morgen",
  "volgende week" or a part of a weekday ("dinsdagavond") in any sentence. A weekday with a day and no
  year after a term word ("uiterlijk dinsdag 1-12") waits too, also when the payment is due that very
  day. Without a dated task also "bel voor een afspraak" and a day ahead that asks nothing.
- **Known misses.** Of 128 hard sentences written to break it, 36 still confirm without a task and 59 beside
  a dated payment (97 and 128 before). By class:
  - a bare period: "ligt zes weken ter inzage", "de opzegtijd is een maand", "na acht weken verhoogd";
  - an event instead of a day: "voor de kerstvakantie", "voor de ingangsdatum", "tot het nieuwe jaar";
  - a bare weekday or count: "kom maandag", "for Friday", "by Friday, 5 pm", "na 14 dagen";
  - vague words: "tijdig", "eerstdaags", "binnen korte tijd", "betaal nu";
  - a form of a date that is not read: "15/1", "uiterlijk 18.12", "uiterlijk vr. 18e", "Vr. dec 18", "Friday, 18e", "15-01 09:45", "geldig tot 01/2027", "de vijftiende
    januari", "in januari";
  - damage by OCR: "b1nnen", "binnen14", "15 januarl", "15-O1-2027", and a word broken by a soft hyphen or U+2010;
  - beside a dated payment also every day ahead without a term word ("wij schrijven het rond 28 november
    af", "verwacht op 15 januari"), and two duties on one day of which the AI found one.

## 2026-12-30: The autopilot never confirms a letter without a dated task

The owner chose the hard rule: **a letter without at least one task that has a deadline is never
confirmed by the autopilot** (`autopilot.decide_confirmation`). It comes on top of the term patterns of
2026-12-28, which stay as they are, and of every other rail.

- **Why.** With the patterns alone, 36 of the 128 hard sentences still confirmed with no task, or with
  one without a date: the letter then shows as handled and nobody sees the term. More patterns do not
  end that; asking for a dated task does.
- **Measured.** Those 36 sentences are in the tests now (`UNREAD_TERMS`), each without a task and with an
  undated one: none confirms (`test_a_term_no_pattern_reads_never_confirms_without_a_dated_task`).
- **What it does not solve.** Beside a dated task the known misses of 2026-12-28 remain: the 59 of 128
  beside a dated payment were not touched and not measured again.
- **Also not solved: the rule asks for a date, not for the right one.** A task whose deadline the AI
  read from an unrelated date in the letter meets it. Found in review (2026-12-30), both confirmed
  before this change too: a task dated on the letter's own date ("Datum 14 november 2026") beside
  "Het plan ligt zes weken ter inzage" on a letter read that same day, and a task on "Per 1 januari 2027
  wijzigt ons tarief" beside "Opzeggen kan nog tot het nieuwe jaar". Not in a test yet.
- **Cost, accepted.** A letter that only informs, and a letter whose only tasks have no date, always wait
  for a person, also when they name no term at all
  (`test_a_letter_without_a_dated_task_waits_also_when_it_names_no_term`).
- **The notice** says it in one sentence. `AUTOPILOT_NOTICE_VERSION` stays 3: the autopilot does less
  than what was agreed to, not more, so nobody has to agree again.
- **`_leaves_a_term` keeps its check for a letter without tasks.** It cannot be reached now, but
  without it the function would skip its strictest check for such a letter.

## 2027-01-01: 0.10.4: repairs without the page AI and privacy

0.10.4 is 0.10.3 with the repairs of `main` (pull requests 210, 212, 213, 214 and 216), on the branch
`release/0.10.4`. The page "AI en privacy" (202 and 204) waits until a lawyer has read its notice, so
none of its code, texts, endpoints or migrations is here.

- **No migration.** On `main` the send log has the outcome `address_refused` (`pipeline/0014`), and that
  migration follows the page's own. Here a refused address of an AI on the own network is logged as
  `failed`, whose text says "De tekst kan wel verstuurd zijn": too careful, as nothing was sent. The
  letter has the failure code `ai_address_refused` (a free text field) and says what to do. Not
  `blocked_by_guard`: that says personal data was found. As every `failed` row, each administrator
  sees it, also about a letter they may not read; it tells no more than a `sent` row would. An update
  to a later release runs the migrations of `main` after `pipeline/0010`; rows already written keep
  `failed`.
- **Self-confirm** has the hard rule and the term patterns. Not that it needs the AI tasks for actions,
  payment and persons: those choices are on the page. 0.10.3 always asks for all of them.
- **Left behind with the page, found in review:** on `main` the autopilot confirms nothing when the
  answer leaves out `op_naam_van` or `nieuwe_personen` (part of 202). Here, as in 0.10.3, a missing
  field reads as an empty list, so a model that skips the addressee can still get a letter confirmed.
  Not ported: it is the page's change and was not tried on this code. It comes with the page.
- **Notices.** The notice for an external AI service is the one of 0.10.3 (version 3). The autopilot
  notice gains the one sentence of 2026-12-30 and stays version 3.
- **Shard weights** of test files that exist only on `main` are left out.
- **Already in 0.10.3:** the CI repair for port 443 (199). **Left out:** the contract test against 0.10.2
  (215), which changes nothing in the product.

## 2027-01-02: Three small findings from the test of 0.10.4

- **`updateAiSettings` allows 30 tries per 10 minutes** (was 10), like `updateAiAutopilot`. An
  administrator looking for the right address of an AI on the own network was locked out for
  minutes after about ten tries. Still per caller and path, for the reason given with the first
  limit. Refused tries (422) keep counting: leaving them out needs machinery of its own. The web
  form already shows the server's sentence for a 429, so nothing changed there.
- **A `backup_init` that prepared the folder ends "the back-up folder is not ready".** The flag of
  the start is root's and the command runs as `keeper`, so the message stayed until a back-up had
  succeeded (see 2026-12-21, B3). The command now leaves a succeeded `BackupRun` of the new kind
  `init`, which the keeper may already write, and `destination_ready` accepts one that finished
  after the flag was set. It is written only after the marker, only for a folder and never for an
  update's fallback. It is no back-up, and the policy text ("Er is nog geen back-up")
  leaves it out. Not every reader asks for a kind: `status_summary` (last failure, interrupted and
  open run), `close_interrupted_runs` after a restore and `_earlier_backup` of an update do not.
  They are safe because an `init` row is always succeeded, has no label and is never open or
  failed. So nobody may write a failed or open `init` row. The migration changes choices only. The
  automatic preparation of a start writes none: that start looks at the folder itself. When the row
  cannot be written, the command still succeeds and the old behaviour remains.
  Rejected: only explaining the wait in the text (the page would still say something untrue), and
  letting the command remove the flag (it has no right to, on purpose).
- **That `backup_init` also ends the failure of a night without the folder.** A failed run with the
  reason `destination_not_ready` is history once a succeeded `init` row finished after it; otherwise
  the page kept telling the administrator to run the command they had just run. Only that reason:
  any other failure stays, also an older one that the `destination_not_ready` failure had covered,
  because no back-up succeeded since. One rule, `services.current_failures`, for the page and for
  `backup_status`.
- **A body that stalls keeps the bare status 499.** `read_body_idle` ends it, and over HTTP/1.1 the
  client gets `499` without a body instead of `{"code", "message"}`. Read in the source of Caddy
  2.11.9 and Go's `net/http`, not tried: the failed read cancels the request's context, the
  proxy's transport reports `context.Canceled`, and `reverse_proxy` then writes the status itself
  (`w.WriteHeader(499)` in `proxyLoopIteration`) and returns no error. So `handle_errors` never
  runs and a `handle_errors 499` block would do nothing. (`statusError` also makes a 499, and that one
  would reach it, but every `context.Canceled` has been answered before it.) It is the same with the body buffered
  (`request_buffers` 65537: the buffer keeps the read error for later) and on the upload route (0).
  A body needs a patched Caddy, which we do not want for this: only a client that stalls for 30
  seconds or stays under 8 KiB/s (an upload: a minute) sees it, and it may not be reading at all.
