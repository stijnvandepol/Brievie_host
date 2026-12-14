# Identity, NAS folders and installation: design

Date: 2026-12-09. Covers `Brievie_host` (backend, `web/`, `.github/workflows/release.yml`),
a short list of screens for `Brievie_ios`, and an outline for the website (a separate
repository). Design only; nothing here is built. Plan for the slices that do not wait on a
decision: `docs/superpowers/plans/2026-12-09-identiteit-nas-installatie.md`.

**Neighbours, and what this document does to them.** Two earlier designs already cover most
of the identity part and are not repeated here:

- `2026-11-17-fase-1d-leden-rollen-sso-design.md`, cited **D**: D 5.3 (OpenID Connect,
  Authlib), D 9 (the provider settings, the flow, which account, the provider down, the app),
  D 10 (second factor).
- `2026-11-19-zichtbaarheid-postkamer-inrichting-design.md`, cited **ZW**: ZW 6 (directory
  groups to departments, "Test inloggen", the Keycloak CI job, the manual Entra check, no LDAP),
  ZW 8 (folders per person on the NAS), and ruling R40 (the seven-step wizard was withdrawn:
  one choice at installation).

Since then three things changed that those designs could not know:

1. **Two-step verification was built** (`2026-11-20-tweestapsverificatie-design.md`, host #52
   and #56), with rules that now bind in `CLAUDE.md`: every way in goes through
   `apps.accounts.signin.begin_sign_in`, and on the public route a password sign-in needs a
   confirmed factor. The code already has a hook for SSO (`UserSession.Method.SSO`,
   `second_factor.passed_by_sso`), and that hook skips the public-route wall (section 4.3).
2. **The scan folder with folders per person and department was built** (host #64,
   `apps.intake.scan_folder`, `ScanFolder`, `ScanFolderSettings.per_person`). The owner's
   wish "een eigen map per persoon om in te scannen" exists today.
3. **Brievie is one container** (0.7.0, `2026-12-03-een-container-design.md`, cited **1C**):
   fixed uids per process, a read-only root, no wrapper script, no `.env`, a compose file of 21
   lines where an optional host folder is one quoted item in the `volumes` list (`/scan`,
   `/backup`). ZW 8's `./brievie archive link`, `BRIEVIE_UID` and the separate `archiver`
   container cannot exist any more.

This document therefore does four things: it makes SSO buildable on today's code (sections
3-9), it re-fits the NAS folders and the "setup in a quarter of an hour" wish to the one
container (sections 10-11), it designs the Docker Hub release and the website's Docker section
(section 12), and it turns the unclear wish "Brievie alleen in de app" into questions ("Besluiten voor Stijn", B9).

## 1. Intent

- An office that already has accounts (a Synology NAS with its users, Microsoft 365, a
  Keycloak) lets its people sign in to Brievie with those accounts, and Brievie follows the
  office's groups for departments, without anyone being locked out when the provider is down
  and without weakening "private means private" or the second-step rules.
- The owner's own test case comes first: **sign in with a NAS account through Synology SSO
  Server**.
- A NAS user gets post per person in and, if wanted, out of Brievie as files, without editing
  anything but the one compose file.
- Installing stays "paste one file, open one page", and somebody who never saw Brievie is
  scanning their first letter within a quarter of an hour. That number is a hypothesis to
  measure, not a promise.
- The image is found where NAS users look for images: Docker Hub, with the same proof of
  origin as on GitHub's registry.

## 2. Goals, non-goals, anti-goals

**Goals**

- G1. One generic OpenID Connect client, proven against Synology SSO Server, Keycloak (in CI)
  and, by hand, Microsoft Entra ID before the site names it.
- G2. A clear position per identity option the owner named (Synology SSO Server, Synology
  Directory Server / Active Directory, LDAP): build, reach through a broker, or refuse.
- G3. SSO that fits the second-step rules, the account-state rules and accounts without a
  password; a way in for a server admin that never depends on the provider.
- G4. The compose/UI boundary for everything a NAS needs, written down once.
- G5. A setup checklist that tells a new admin what is still missing, derived from the
  server's state; and a measured setup time.
- G6. The release publishes the same digest to `ghcr.io` and Docker Hub, attested once,
  verifiable from both names.

**Non-goals (this round)**

- SAML, SCIM, back-channel logout, several providers per server, provider-initiated sign-in
  (D, ZW 6.9 hold).
- A direct LDAP or Active Directory bind (ZW R48 holds, section 3).
- Sign-in through SSO inside the iOS app (D 9.5 holds: pair from a web session).
- A new install wizard with choices (R40 holds).
- Brievie without a server (B9: questions only).
- A scan folder inside a person's home folder (section 10.2), and writing copies into one
  (section 10.4) before the owner's NAS proves it.

**Anti-goals** (would make this work a failure even if it runs)

- An SSO sign-in from the internet that passes no second step anywhere.
- A directory group that makes somebody an admin, a server admin, a sorter or a mailroom
  member; a missing groups claim that empties a department.
- A server whose only server admin can no longer get in because the provider is down,
  misconfigured or gone.
- A client secret, an authorization code, an ID token or a group value in a log line, an
  error message or a URL that Brievie builds.
- A readable copy of a private letter in a folder the letter's readers do not own; a copy
  that stays on the NAS after the letter was trashed, purged or made private.
- A Docker Hub tag that points at anything but the digest that was scanned and attested.

## 2a. Constraints

Everything in `CLAUDE.md` binds. The rules this design leans on most:

- **Sign-in**: `begin_sign_in` is every way in and the only caller of `start_session`;
  `start_session` refuses without a `SecondFactorPassed`; on the public route a sign-in needs
  a confirmed factor (changed for SSO only as in 4.3, which needs the owner's yes, B3).
- **Secrets**: the client secret is write-only and sealed, never logged or answered, like the
  AI key; no token, code, password or group value in logs or error messages.
- **Single writers**: roles only through `apps.workspaces.members`, account state only through
  `apps.accounts.account_state`, department membership only through `apps.people.services`,
  audit rows only through `apps.audit.services.record` (closed code list), and every writer
  that narrows sight releases assignments (`tests/test_task_release_callers.py`).
- **Data**: every new workspace table is a `WorkspaceModel` with RLS enabled and forced;
  server tables (`SsoProvider`, `ExternalIdentity`) follow `UserSession`.
- **API**: only under `/api/v1`, additive, typed, camelCase `operation_id`, `auth=None` said
  out loud, every non-2xx an `ApiError`, nullable fields primitives with defaults, no
  `anyOf`; administering endpoints `auth=session_auth`.
- **Endpoints thin**, one service call; every mutating service in `transaction.atomic`; no
  transaction open during a call to the provider (4.2).
- **Files**: destructive file code only in a guarded module whose tests stay under
  `tmp_path`; no host path in code (SPEC 11).
- **Dependencies**: Authlib (B1) and Keycloak as a CI service each get a `DECISIONS.md` line;
  a CI copy tool only if `imagetools` cannot copy (12.1).
- **Texts**: Dutch B1 first, English through `make messages` / `pnpm extract`, terms from
  the glossary ("Inloggen via organisatie" exists).
- **Compose**: the 21-line file is not changed by anything here; optional items (`/archief`,
  `extra_hosts`) are documented like `/scan` and `/backup`, and SELFHOST says "Niet getest"
  on every Synology line until the owner's run.

## 3. Which identity options, and which not

| Option (as the owner named it) | What it is | Position | Why |
|---|---|---|---|
| **Synology SSO Server** | A DSM package that is an OpenID Connect provider for the NAS's own accounts, and for the domain or LDAP accounts the NAS is joined to | **Build first** (generic OIDC; the owner's NAS is the first real test) | Speaks OIDC, so no Synology-specific code. It is also the broker that turns Synology Directory Server and LDAP accounts into OIDC |
| **Synology Directory Server** (AD-compatible domain) | A domain controller on the NAS | **Through SSO Server**, not directly | Its users reach Brievie as OIDC identities once the NAS (and so SSO Server) is joined to that domain. Brievie never binds to the domain |
| **Active Directory** (Windows) | A domain controller | **Through a broker**: Entra ID (via Entra Connect), AD FS (it has OIDC), or Keycloak / Authentik with LDAP federation | Plain AD has no OIDC. A direct bind means handling every password, LDAPS certificates and bind secrets (ZW R48) |
| **LDAP** (Synology LDAP Server, OpenLDAP) | A directory, not a sign-in protocol | **Through a broker** (Synology SSO Server when the NAS is an LDAP client, Keycloak, Authentik) | Same as AD; a directory gives users and groups, not a safe browser sign-in |
| Microsoft Entra ID | OIDC | Build (generic); manual check before claiming (ZW 6.8) | Most offices with Microsoft 365 |
| Google Workspace | OIDC | Build (sign-in only); groups not in the token as far as known | ZW 6.1 |
| Keycloak, Authentik, Authelia | OIDC | Build (generic); Keycloak is the CI provider | ZW 6.8 |
| **Refused** | Kerberos or NTLM ("Windows sign-in"), SAML, the DSM log-in API ("log in with your NAS password" posted to DSM), QuickConnect as the issuer, several providers at once | **Not built** | Kerberos needs a domain-joined server and browser setup; SAML: D 5.3; the DSM API would put every NAS password through Brievie; QuickConnect is a relay, not a stable issuer, and SSO Server itself refuses it (research notes, Synology's spec page) |

**Mijn keuze**: one protocol, one provider per server, and every directory reached through a
broker that speaks OIDC. For a Synology office that broker is on the NAS already.

**Not verified** (and therefore slice 3 of section 16, Task 1 of the plan): which claims Synology SSO
Server puts in the ID token (subject format, `email`, `email_verified`, a groups claim and
its form for local, domain and LDAP groups), whether its discovery document is complete
(`jwks_uri`, `S256` in `code_challenge_methods_supported`), whether it accepts a redirect
address on `.local` or on port 8443, and whether it sends `amr`. The research notes say only:
the SSO Server's own address must be a domain name with a valid certificate (no IP, no
QuickConnect), and domain or LDAP names with special characters are not supported. Nothing
about groups was confirmed from Synology's own documentation.

## 4. Settled points that D and ZW left open

### 4.1 Where the settings live

There is no server settings table yet (`AISettings` and `ScanFolderSettings` are workspace
tables). New server table **`SsoProvider`** in `apps.accounts` (one row at most, the
`SetupToken` singleton pattern; a server table like `UserSession`, so no RLS):

| Field | Note |
|---|---|
| `enabled` | off by default; while off nothing about SSO shows to anyone |
| `display_name` | the button text, "Inloggen met {display_name}" (e.g. "Synology") |
| `issuer` | exact, compared byte for byte with the discovery document and the token |
| `client_id` | |
| `client_secret_sealed` | **write-only**, sealed under a key derived from the master key with `(issuer, client_id)` in the AAD, the AI-key pattern (`_key_aad`); opens nowhere else; never in a response (responses carry `has_client_secret`), a log or an audit value |
| `scopes` | default `openid email profile`; `groups` added by the admin when the provider needs it |
| `groups_claim` | default `groups` (ZW 6.1) |
| `allowed_domains` | email domains that may be linked or created (D 9.1) |
| `auto_create`, `sso_only`, `link_by_email` | D 9.1, all off |
| `provider_asks_second_step` | new, off (section 4.3) |
| `ca_certificate_pem` | optional, public: the provider's own certificate authority, pasted in the page (replaces D's `BRIEVIE_OIDC_CA_FILE`: a Synology admin without SSH cannot place a file in a read-only container) |
| `device_reconfirm_days` | D 9.4 / ZW 6.4: 90, or 14 while a group mapping exists; at least 7 |
| `discovery_checked_at`, `discovery_problem` | the last "Controleren" result, a code only |

**Mijn keuze: everything SSO is set in the web, nothing in compose.** The compose rule
("a secret setting `X` also reads `X_FILE`") is for the server's own secrets; the provider's
client secret is a setting a server admin types, like the AI key. The one compose concern is
name resolution (section 9.2).

### 4.2 The callback: a web route that posts to a typed endpoint

D 9.2 named `GET /api/v1/auth/oidc/callback`. A redirect endpoint cannot answer an
`ApiError` body or the 202 "next step" the web already understands. **Mijn keuze**:

- The redirect address is a **web route**: `https://<address>/inloggen/organisatie`.
- That page reads `code` and `state` from its query, removes them from the address bar at once
  (`history.replaceState`), and posts them to **`completeSsoSignIn`**
  (`POST /api/v1/auth/sso/complete`, `auth=None`), which answers exactly like `login`: 200
  `UserOut`, 202 `SignInStepOut` (the code step, section 4.3), or an `ApiError`.
- The page loads nothing from another host, and Caddy's `Referrer-Policy "same-origin"`
  (`deploy/Caddyfile`) keeps the query out of any referrer to another site. The code is single-use, bound to the PKCE verifier and to the `state` in
  this browser's session; leaking it after use gives nothing.
- **The token exchange runs outside any database transaction**: `completeSsoSignIn` is a
  non-atomic view; it reads the pending state, calls the provider (token endpoint, JWKS when
  not cached; `httpx`, 10-second timeout, no retries inside the request), validates the ID
  token, and only then opens one short `transaction.atomic()` for the account choice (D 9.3),
  the group sync (ZW 6.3) and `begin_sign_in`.
- `startSsoSignIn` (`POST /api/v1/auth/sso/start`, `auth=None`, body
  `{"purpose": "sign_in"|"link"|"reauthenticate"|"test", "invitation_token": ""}`) answers
  `{"redirect_url": "..."}`. It keeps `state`, `nonce`, the PKCE verifier, the purpose and the
  invitation (by id, not the token) in the browser's server-side session for 10 minutes, one
  at a time. Nothing secret goes in the URL Brievie builds beyond what OIDC requires.
- **The redirect address is never taken from the `Host` header.** It is chosen from the
  addresses Brievie already knows (the home address and `BRIEVIE_PUBLIC_URLS`) matching the
  request; the provider must have each of them registered. The settings page lists them with
  a "Kopieer" button.

### 4.3 The second step, and the public route

Today `begin_sign_in` starts an SSO session with `passed_by_sso` before the public-route
wall. That is only right when the provider really asked a second step. Nobody can tell that
from the outside for Synology SSO Server (DSM's own two-step is per user and optional), and
Entra decides per conditional-access policy. **Proposal (B3)**:

- An SSO sign-in counts as having passed the second step only when the admin switched on
  "Je organisatie vraagt zelf een tweede stap" (`provider_asks_second_step`) **and**, when
  the ID token carries `amr`, it names a second factor (`mfa`, `otp`, `hwk`, `swk`, `sms`,
  `fpt`, `face`; RFC 8176 values). Without `amr` the admin's statement is taken.
- Otherwise the SSO sign-in is treated like a password sign-in for the second step:
  the account's own code when it has a factor (the pending step of `signin.py`, with
  `method=sso`); without a factor, on the public route the sign-in is refused before any
  session (403 `second_factor_needed_outside`, the existing code and sentence); on the home
  route the existing requirement and grace rules apply.
- `passed_by_sso` stays the only way a `SecondFactorPassed` of method `sso` is made, and is
  called only by `begin_sign_in` after that check. `sessions.PASSED_METHODS` keeps `sso`.
- **`sessions._require_second_step` changes with it.** Today it refuses a session whose
  method is `sso` unless the proof is of method `sso` (and the reverse; review of #52). Under
  this rule an SSO session can also carry a `totp` or `recovery_code` proof, or
  `passed_without_factor` on the home route. The check becomes: a proof of method `sso` only
  for a session of method `sso` (kept), and a session of method `sso` accepts `sso`, `totp`,
  `recovery_code` or `none` under the same factor and requirement checks as a password
  session. A test pins both directions.
- The two-step design's S 8 ("SSO sign-ins satisfy every requirement") is amended by this
  section.
- Today nothing calls `begin_sign_in` with `method=sso` (there is no SSO sign-in yet), so the
  hook is dormant, not a live hole; this rule must be in place before slice 4 ships.
- The `CLAUDE.md` line "On the public route ... a password sign-in needs a confirmed factor"
  becomes "a password or SSO sign-in" with the exception above; the change is listed for the
  build (section 13).

Cost if wrong: with the switch on and a provider that asks nothing, an SSO account from the
internet is one stolen provider password away. That is why the switch is off by default and
the page says what it promises: "Zet dit alleen aan als je organisatie bij elke inlog een
tweede stap vraagt, ook buiten kantoor."

### 4.4 Accounts without a password

An account made through an SSO invitation has no usable password (`set_unusable_password`).
Everything that asks the password again today, and what replaces it:

| Today (code) | Without a password |
|---|---|
| `login` | the unusable password never matches: the same 401 `invalid_credentials` and counting as a wrong password |
| `reauthenticate` (`services.reauthenticate`, the 15-minute window of `sessions.REAUTHENTICATION_WINDOW`; needed by `createPairingCode` and the server-admin pages) | "Opnieuw inloggen via je organisatie": `startSsoSignIn` with purpose `reauthenticate` sends `prompt=login` and `max_age=0`; the callback must return the **same** linked identity (issuer and subject) as the session's user, and checks `auth_time` is within the last five minutes; then `mark_reauthenticated(with_second_factor=<4.3>)`. A different identity answers 403 `sso_other_account` and changes nothing |
| `removeMySecondFactor` (`check_own_password`, via `second_factor_remove`) and `clearUserSecondFactor` (`user_actions`, via `second_factor_clear`) | the password field gets a default `""`; an account without a usable password passes with a session reauthenticated through SSO within the last five minutes, plus the code as today. A required input field becoming optional must still pass the contract test against `openapi_1b.json` / `openapi_1c.json` (to check at build; if it refuses, a new optional field `sso_reauthenticated: bool = False` instead) |
| `changePassword` | not shown; the endpoint answers 409 `no_password` ("Je logt in via je organisatie. Je hebt bij Brievie geen wachtwoord.") |
| Reset links (`createPasswordReset`; a server admin for anyone, a workspace admin only for a member of that workspace alone who reads no private post there, as SELFHOST says) | still possible: a deliberate break-glass that gives the account a password. With "alleen via SSO" on, that password still signs in only a server admin (4.5). Audit as today |

An account that has both (it was linked from its account page, D 9.3 point 3) keeps its
password; unlinking the identity (`unlinkMySsoIdentity`) is allowed only when a usable
password exists (409 `last_way_in` otherwise).

### 4.5 Break-glass: a server admin always gets in

- D 9.4 holds: "alleen via SSO" never applies to a server admin, and a server admin always
  keeps a usable password (a server admin made from an SSO-only account must set one first:
  `set_server_admin` refuses with a sentence, `apps.accounts.account_state` checks it).
- **New (mijn keuze)**: "alleen via SSO" can only be switched on when every active server
  admin has a confirmed second factor (409 `server_admin_needs_second_factor`), and after a
  successful "Test inloggen" by the same admin within the hour (ZW 6.5). The password of a
  server admin is then the only password left on the server; it gets the strongest guard.
- On the server, through `docker compose exec brievie brievie-manage ...`: `reset_password`
  and `set_server_admin` exist. `clear_second_factor` exists only as a one-off with Brievie
  stopped (`docker compose run --rm brievie manage clear_second_factor ...`, SELFHOST: "
  `brievie-manage` has no `clear_second_factor`"). That works, but stops the server for
  everyone. Add it to `apps.installer.manage_exec.COMMANDS` (process `api`), and add a new
  `sso_off` there (switches `enabled` off, keeps every setting and link, audit row with actor
  system). Both print Dutch sentences, never an address or a value.
- The sign-in page always keeps the small link "Inloggen met wachtwoord" while SSO is on.

### 4.6 Account state

- Only `apps.accounts.account_state` switches an account on or off (CLAUDE.md). An SSO
  sign-in for a switched-off account is refused: 403 `account_off`, "Dit account staat uit.
  Vraag de beheerder om een nieuwe uitnodiging." (the person proved who they are at the
  provider, so saying this leaks nothing).
- **A sign-in never switches an account on**, also not with "automatisch aanmaken" and a
  matching group: a switched-off account comes back only through an invitation, as today.
  The admin's act outranks the directory.
- Removing a member (`apps.workspaces.members.remove_member`) and `deactivate_account` work
  as today and stop sessions and devices at once; the provider is not asked.

### 4.7 The provider is down

D 9.4 holds: sessions and paired phones keep working; only new SSO sign-ins stop. Added:

- `startSsoSignIn` and `completeSsoSignIn` answer 503 `sso_unavailable`, "Inloggen via je
  organisatie lukt nu niet. Probeer het later opnieuw, of vraag de beheerder." when
  discovery, the token endpoint or the keys cannot be reached within the timeout.
- Discovery and the key set are cached in the process (24 hours, and refreshed once on an
  unknown `kid`), so a provider that is briefly down does not stop a sign-in that only needs
  the keys.
- Server admins get at most one notice a day (`sso_unreachable`), with the code of what
  failed (`discovery`, `token`, `keys`, `certificate`), never the provider's answer.

## 5. Groups to roles and departments

ZW 6.2-6.4 hold, with one change and three precisions.

- **Change: the mapping is a workspace table, edited by that workspace's admins.** ZW 6.2 made
  `DirectoryMapping` a server table for server admins. A server admin is not necessarily a
  member of every workspace, departments are workspace content, and `CLAUDE.md` asks every
  workspace content table to be a `WorkspaceModel` with forced RLS. So:
  `DirectoryMapping(WorkspaceModel)`: `group_value`, `label`, `department` (a `Person` of kind
  department, nullable), `access_role` (`""`, `member`, `viewer`); unique on (`workspace`,
  `group_value`, `department`). The provider stays the server admin's; the page "Groepen uit
  je organisatie" appears in a workspace only when SSO is enabled.
- **Through the one writer only.** A role changes only through
  `apps.workspaces.members.change_role` (under the membership lock, `last_admin`, the task
  release on a demotion), a department membership only through
  `apps.people.services.add_department_member` / `remove_department_member` (which release
  assignments; `people/services.py` is already in `tests/test_task_release_callers.py`). Those
  functions check that the actor is an admin; they get an internal entry for the actor kind
  `sso` (the audit actor kind exists since migration 0001), with the same locks and releases,
  and no admin check. The sync module (`apps/directory/sync.py`) is the only caller of that
  entry, and a test says so.
- **Never upwards.** A claim never makes an admin, a server admin, a sorter
  (`set_sorts_post`), a mailroom member, a department lead, and never changes an admin's role
  (ZW R47). Only `member` and `viewer`; the highest mapped role wins.
- **Three states** (ZW 6.3): claim present and matching, present without a match (memberships
  of directory-managed departments are removed), absent or Entra's overage marker (nothing
  changes; audit `directory_claim_missing`). Group values are parsed in three forms (a list of
  strings, a comma-separated string, an object whose keys are the values, the Zitadel form),
  a leading `/` is kept as received, at most 300 values; anything else counts as absent.
- **Sight.** A sync that adds a department membership widens the user's own sight; one that
  removes narrows it and releases tasks. The admin's preview happens when a mapping is saved
  (ZW 6.2); the sync at sign-in is not previewed (it can only follow the mapping) and leaves
  one notice to the user (`directory_departments_changed`).

## 6. Data model

| Table / field | App | Kind | Note |
|---|---|---|---|
| `SsoProvider` | accounts | server, singleton | 4.1 |
| `ExternalIdentity(user, issuer, subject)` | accounts | server | D 9.3; unique (`issuer`, `subject`); `last_sign_in_at`, `last_groups` (JSON list, at most 300), `groups_state` (`present` / `missing` / `overage`), `groups_seen_at` |
| `DirectoryMapping` | directory (new app, ZW 6.10) | workspace, RLS forced | 5 |
| `UserSession.Via.SSO` | accounts | choice | new value `sso`; `Method.SSO` exists |
| `Device.reconfirm_by` | devices | date, nullable | set when paired from an SSO session; a device past it answers 401 like an expired token; moved forward at each SSO sign-in of the same user (D 9.4) |
| `sessions.session_policy` | accounts | code | SSO: `maximum` 12 hours (D 9.4); the comment "part C caps SSO here" is that hook |
| Audit codes | audit | migration | `sso_identity_linked`, `sso_identity_unlinked`, `directory_mapping_changed`, `directory_claim_missing`, `test_sign_in_used`, `sso_switched_off_by_command`; `sso_settings_changed` exists. Values are codes and ids only; a group value is never an audit value (it can be a name) |
| Notices | accounts | | `sso_unreachable` (server admins), `directory_departments_changed` (the user), `device_reconfirm_soon` (the user, 3 days before) |

## 7. API sketch (additive, `/api/v1`)

Server admin, `auth=session_auth`, a recent reauthentication (`sessions.recently_authenticated`)
and, when the admin has a factor, a session that passed it (`session_passed_second_factor`):
the guard `createRecoverySheet` and pairing already use:

- `getSsoProvider` `GET /server/sso` → `SsoProviderOut` (every field of 4.1 except the
  secret; `has_client_secret`; `redirect_addresses: list[str]`; `problem: str = ""`).
- `updateSsoProvider` `PUT /server/sso` ← `SsoProviderIn` (every field with a default;
  `client_secret: str = ""` means "unchanged"). 409 `server_admin_needs_second_factor`,
  409 `test_sign_in_required`.
- `checkSsoProvider` `POST /server/sso/check` → `{ "ok": bool, "problem": str }`, codes
  `issuer_mismatch`, `no_s256`, `unreachable`, `certificate`, `not_json`.
- `getTestSignInResult` `GET /server/sso/test` → the last test's claim names, group values,
  `groups_state` and "what Brievie would do" (ZW 6.6), for the admin who ran it, kept 1 hour.

Anyone, `auth=None`: `getSignInOptions` `GET /auth/options` → `{ "sso": bool,
"sso_label": str, "sso_only": bool }`; `startSsoSignIn`, `completeSsoSignIn` (4.2).
Errors of `completeSsoSignIn`: 400 `sso_state_invalid`, 400 `sso_token_invalid` (one code
for every validation failure; the reason goes to the log as a code), 403
`sso_not_invited` ("Vraag de beheerder om een uitnodiging."), 403 `account_off`, 403
`second_factor_needed_outside`, 403 `sso_other_account`, 503 `sso_unavailable`, 429 (the
sign-in throttle).

Signed in, `auth=session_auth`: `unlinkMySsoIdentity` `DELETE /me/sso` (409 `last_way_in`).
Linking uses `startSsoSignIn` with purpose `link` (needs a recent reauthentication).

Workspace admin, `auth=session_auth`: `listDirectoryMappings`, `createDirectoryMapping`,
`deleteDirectoryMapping`, `previewDirectoryMappingChange` under
`/workspaces/{id}/directory-mappings`. 409 `department_managed_by_directory` on the existing
department member endpoints for a mapped department.

Every schema: nullable fields primitives only, inputs with defaults, no `anyOf`, explicit
camelCase `operation_id`.

## 8. Screens

**Web, sign-in page.** With SSO on, a large button "Inloggen met Synology" above the form;
the form stays (folded behind "Inloggen met wachtwoord" when "alleen via SSO" is on). The
page `/inloggen/organisatie` shows "Even geduld, je wordt ingelogd ..." and then either the
start page, the code step, or one sentence with a "Probeer opnieuw" button.

**Web, server admin: "Inloggen via organisatie"** (under Server; ZW 6.6 order): the redirect
addresses to copy first, then provider, "Controleren", "Test inloggen", settings. For
Synology a short guide is linked (section 9). Example texts:

- "Plak deze adressen in Synology SSO Server bij 'Omleidings-URI'."
- "Je organisatie vraagt zelf een tweede stap. Zet dit alleen aan als dat bij elke inlog
  gebeurt, ook buiten kantoor."
- "Synology stuurde geen groepen mee. Brievie verandert dan niets aan afdelingen."

**Web, workspace admin: "Groepen uit je organisatie"**: the mapping list (label, value,
department, role), "Koppel aan afdeling" from the last test, the preview on every change.

**Web, account page.** "Inloggen via organisatie: gekoppeld (Synology)" with "Ontkoppelen"
(only with a password), or "Koppel je account" (purpose `link`). "Opnieuw inloggen via je
organisatie" wherever the password is asked again today, for an account without a password.

**iOS.** No SSO screen (D 9.5). New: the 401 of a device past `reconfirm_by` shows "Log
opnieuw in op de website van Brievie via je organisatie. Daarna werkt de app weer." The
three-day notice is shown in the app's notices like any account notice.

## 9. Synology SSO Server in practice

### 9.1 The test the owner runs (Task 1 of the plan)

On the owner's NAS, by hand, with a checklist in the plan: install SSO Server, give it a
domain name with a valid certificate (the NAS's DDNS name with Let's Encrypt is the expected
case), register an OIDC application with the Brievie redirect addresses, add two local
groups and two users, sign in through a small throw-away script outside Brievie that prints
the discovery document and the claim names of an ID token (not the values of personal
claims). The answers decide: the groups claim (exists? form? local versus domain groups?),
`email_verified`, `amr`, the accepted redirect forms (`.local`, port 8443), and how long an
ID token lives.

### 9.2 Name resolution from inside the container

Brievie's `api` process must reach the SSO Server's name. On a NAS that name usually
resolves to the public address of the router; whether the router sends traffic from inside
back in ("hairpin") differs per router. Two answers, both documented, neither in the 21-line
file: a local DNS entry (DSM's DNS Server or the router) for that name, or one optional
compose item `extra_hosts: ["nas.example.synology.me:192.168.1.10"]`. "Controleren" names
this case: "Brievie kan Synology SSO Server niet bereiken op dit adres. Zie de uitleg over
'extra_hosts'." Niet getest.

### 9.3 Certificates

The SSO Server's certificate is checked against the system store plus `ca_certificate_pem`
when given. Brievie's own `.local` certificate authority does not matter to the provider: the
browser carries the redirect, the provider never calls Brievie (D 9.6).

## 10. Folders per person on the NAS

### 10.1 What exists, and the boundary

| Lives in compose (host decisions) | Lives in the web (Brievie decisions) |
|---|---|
| the image version, the name, the port | which workspace uses which folder name |
| `/scan`: one quoted volume item; the share's group (`BRIEVIE_SCAN_GID`, default 100) | "Mappen per persoon en afdeling", "Map maken", "Koppel aan ..." (`ScanFolder`) |
| `/backup`: one quoted volume item | the back-up schedule and status |
| later `/archief` (10.3): one quoted volume item, and one per home folder (10.4) | which person a folder belongs to, who switched copies on, private letters or not |
| `extra_hosts` when the provider's name does not resolve (9.2) | everything SSO |

The rule (as for external access, DECISIONS 2026-11-24): **compose decides what the host
gives the container; the web decides what Brievie does with it, and shows what it found.**
No host path ever appears in code or in the database: code knows `/scan`, `/backup` and
`/archief` only (SPEC 11, "geen paden naar de NAS in de code").

**Scan folders per person are built** (intake spec 3.2a): one shared scan root, a folder per
workspace, a subfolder per person with an account and per department, adopted when made by
hand with the exact name, unknown folders listed and never read. That answers the wish "een
eigen map per persoon om in te scannen". Nothing new is designed for it.

### 10.2 A scan folder inside a person's home folder: not now

Possible in theory with a nested item (`"/volume1/homes/anne/Scans:/scan/kantoor/Anne"`),
but on DSM a home folder is readable by its user and the administrators only; letting the
container's group in means giving that group rights on each home folder, by hand, per person.
The shared scan root with per-person subfolders gives the same result with one set of
rights. **Mijn keuze**: not supported until a user asks for it and the owner's NAS shows that
Docker makes the nested mount point without changing the outer share's rights. Niet getest.

### 10.3 Readable copies out of Brievie ("archiefmap"): re-fitted, and B6

ZW 8 holds in substance (one way; `ArchiveCopy` with a hash; a copy removed only while it is
still the file Brievie wrote; safe file names; private letters only in the addressees'
folders; the warning text of ZW 8.5). What changes for one container:

- **Who writes.** A new s6 service `archiver` with a fixed uid of its own and the share's group
  from `BRIEVIE_ARCHIVE_GID` (default 100), the pattern of `intake` and `/scan` (1C S 5).
  It reads the sealed pages through the worker's storage code, holds the master key, writes
  only under `/archief`, never chmods or chowns, and creates with `O_CREAT | O_EXCL`, mode
  0660, then renames, so the folder's inherited rights decide (ZW 8.2). Its own Procrastinate
  queue `files`. It exists idle when `/archief` is not a mount.
- **No wrapper, no `BRIEVIE_UID`, no generated override file**: ZW 8.3 is replaced by 10.4.
- **Private letters (stricter than ZW, mijn keuze).** A private letter is copied only into
  the folder of an addressee who **switched it on themselves** ("Ook mijn privébrieven als pdf
  in mijn map", default off). An admin can switch copies on for a workspace, never for
  somebody's private post. A readable file on a NAS is readable by whoever administers the
  NAS, which is exactly whom "private means private" protects against.
- **Removal follows the letter.** A copy is removed (if still Brievie's file) when the letter
  is trashed (restore writes it again), purged, made private for a folder that is not an
  addressee's, loses that addressee, or its person switches copies off (that last one only
  through the explicit "Verwijder de kopieën die Brievie schreef", ZW 8.3).
- **Only the archiver touches `/archief`.** Trash runs in the api request and purge in the
  worker and keeper; neither has `/archief` mounted, and neither should. So every removal is
  a job on the archiver's `files` queue, enqueued in the same transaction as the change
  (`remove_copies(document_id)`, ids only), and the file work happens in that job through one
  guarded module `apps/documents/archive_copies.py` (judge the path as a pure function first,
  `/archief` only, no links followed, hash checked), the pattern of `export_files.py` and
  `page_files.py`; its tests create and remove files only under `tmp_path`.
- **When that job cannot run or fails** (archiver down, NAS offline, a file changed by hand):
  the `ArchiveCopy` row stays with `remove_pending` set, so the job retries hourly, and the
  admins see it on the page ("2 kopieën konden niet weg. Brievie probeert het opnieuw.").
  `ArchiveCopy` keeps the file's path and hash, not the letter, so a purge of the letter does
  not stop the removal of its copy: the row outlives the letter until the file is gone or a
  person confirms it was changed on purpose. A purge does not wait for the copy (the letter's
  own data is gone either way); the page and `docs/PRIVACY.md` say that a copy can outlive a
  purge by the time the NAS is unreachable. The retention hook (`retention.check_removal`)
  enqueues the same job.
- **Size**: L (service, queue, guarded module, copy and removal in every path that changes
  sight, the page, leak and erase tests, the NAS proof).

### 10.4 A person's own output folder

One quoted volume item per person, written by the admin in compose, e.g.
`"/volume1/homes/anne/Brievie:/archief/anne"`. Brievie never guesses who a folder is for
("voorstel, bevestig, onthoud", research report "Brievie in een bestaande organisatie"): the
page "Archiefmap" lists the directories directly under `/archief` (a mount point is shown as
"aparte map"), and the admin links each to a person or department (`ArchiveLink(workspace,
person, directory)`, by id; a renamed person keeps their folder). It proves writing with a
fixed probe file, as the scan folder does, and says in a sentence what failed (uid, gid,
rights). Unlinked directories are not written to. Synology home folders and group rights:
Niet getest, part of the owner's NAS proof (ZW 8.6 list).

## 11. Setup in a quarter of an hour

R40 holds: one choice at installation, no wizard with steps. The time goes elsewhere. Today's
path, read from the code: paste the file, change the name, start; open
`https://<name>:8443`, accept the certificate; type the installation code from the container
log (`setup.tsx`: "Je vindt de installatiecode in het logboek van de Brievie-container");
the form (Thuis or Organisatie, name, account, password); the page "Zo is Brievie nu
ingesteld" (`setup-summary.tsx`) with "Wat nu?" links.

**Proposal: that page becomes a checklist that knows the server's state** (mijn keuze, size
M). Each line is derived, not stored, except one marker, and links to the page that exists:

| Line | Derived from | Done when |
|---|---|---|
| Herstelblad bewaard | the server audit row `recovery_sheet_viewed` that `createRecoverySheet` already writes | one row within the audit retention |
| Back-up | the keeper's status (`/backup` mounted, repository initialised, last run) | a back-up succeeded |
| App gekoppeld | the admin's devices | one device |
| Mensen toegevoegd | persons and invitations of the workspace | at least one other person, or "Alleen ik" ticked |
| Post binnen | letters in the workspace | the first letter |
| Scanmap (optional) | `/scan` mounted, scan folder on | shown only when `/scan` is mounted |
| AI (optional) | `AISettings.mode` | shown as a choice, never "not done" |
| Inloggen via organisatie (optional, Organisatie only) | `SsoProvider.enabled` | shown as a choice |

Nothing new is stored. One read endpoint `getSetupChecklist` (server admin, `session_auth`), booleans and counts
only. The checklist stays reachable from Instellingen until every required line is done.

**Measure before promising.** Five people who never saw Brievie (two on a Synology, three on
Linux or a Mac with Docker), a stopwatch from "file pasted" to "first letter visible in the
app", the image download timed apart (a NAS on a home line can take longer for the download
than for everything else), and every question they ask written down. The site says "in een
kwartier" only if four of five make it. The Paperless research rates the evidence for this
wish as weak (one comment on AlternativeTo); the measurement is the evidence.

## 12. Docker Hub and the website

### 12.1 The release to two registries

`ghcr.io/<owner>/brievie` stays the source of truth: the compose file, `release-check.py`,
the tests and SELFHOST name it. Docker Hub gets **a copy of the same digest**, never a
rebuild.

New job `publish-dockerhub` in `.github/workflows/release.yml`:

- `if: github.event_name == 'push' && vars.DOCKERHUB_REPOSITORY != ''` (the owner opts in by
  setting the repository variable, e.g. `brievie/brievie`; until then the job is skipped and
  a release is unchanged). A run by hand (`workflow_dispatch`) never logs in to Docker Hub,
  like every other publishing job.
- `needs: [check, publish, publish-tags]`: it copies only a digest that was scanned, tagged
  and attested on `ghcr.io`.
- `environment: dockerhub` (a GitHub environment whose deployment rule allows tags `v*` only),
  holding the secrets `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN`; `permissions: contents:
  read` only (no `packages: write`, no `id-token`).
- Steps: fail with a clear message when either secret is empty; `docker/login-action` (the
  pinned version already in the file) for `docker.io`; `docker buildx imagetools create
  --tag "docker.io/$DOCKERHUB_REPOSITORY:$VERSION" "$BRIEVIE_IMAGE@$DIGEST"`; read the tag
  back and `test "$copied" = "$DIGEST"` (the same check `publish-tags` does on ghcr);
  `gh attestation verify "oci://docker.io/$DOCKERHUB_REPOSITORY:$VERSION" --owner "$OWNER"`
  for the provenance and the SBOM.
- **Attestations.** The provenance and SBOM attestations name a digest and live in GitHub's
  attestation store; the same digest on Docker Hub is covered by them, which the verify step
  proves on every release. Whether `gh attestation verify` also checks the subject *name*
  (the statement says `ghcr.io/...`) is not verified; if it does, the job attests the Docker
  Hub name too (`actions/attest-build-provenance` and `attest-sbom` with
  `subject-name: docker.io/...`, `push-to-registry: false`, which adds `id-token: write` and
  `attestations: write` to this job only). Pushing the attestations into Docker Hub as OCI
  referrers is not needed for verification and is left out.
- **No `latest` tag** (mijn keuze, as on ghcr): `entry`'s update gate refuses a too-large jump,
  so a `latest` pulled by a NAS screen could leave an install that does not start.
- **Not verified**: that `imagetools create` copies across registries keeping the index
  digest (the read-back check catches it; the fallback is `regctl image copy` or
  `crane copy`, each a new CI tool with a DECISIONS line).
- The GitHub release does not wait for Docker Hub; a failed copy is re-run with "Re-run
  failed jobs" (the copy of the same digest is idempotent).
- Tests that change: `test_release_workflow.py` and `test_one_release.py` (the new job: only
  on push, the variable guard, the environment, its permissions, no `latest`, the read-back
  and the verify). `BRIEVIE_IMAGE` stays as it is.

**Owner actions** (in this order): choose the namespace (B7); on Docker Hub make the public
repository `brievie`; make an access token with read and write rights (an organisation access
token limited to that repository when the namespace is an organisation; whether a free
organisation is still possible is not verified); in GitHub make the environment `dockerhub`
with the tag rule, put the two secrets there, set the variable `DOCKERHUB_REPOSITORY`; write
the repository's short description and overview on Docker Hub by hand (a link to the site and
to `ghcr.io`); optionally apply for Docker's sponsored open source programme (what it
requires and gives now is not verified). Docker Hub's limits for anonymous pulls were not
checked for this design.

### 12.2 The website's "Docker" section (outline, brievie.com repository)

No person names; roles only ("de beheerder", "wie de NAS beheert").

1. **Brievie draait als één container.** What is in it (one line per part, SPEC 11), the
   seven volumes, the one port.
2. **Waar je het image haalt.** `ghcr.io/stijnvandepol/brievie` and the Docker Hub name; the
   same image, the same digest; the compose file uses ghcr.
3. **Is dit echt ons image?** `gh attestation verify` for both names, and what the SBOM is.
4. **Kies hoe je het draait.**
   - Synology Container Manager (Niet getest until the owner's run): project, paste, name.
   - `docker compose` on Linux.
   - Portainer, Dockge, Unraid (Niet getest).
5. **Het compose-bestand regel voor regel.** All 21 lines, each with one sentence: what to
   change (version, name, port, the last two always together) and what never to change.
6. **Mappen op je NAS.** `/scan` (scanmap, with the DSM rights steps of the intake design),
   `/backup`, later `/archief`; how to add one quoted item; the group number.
7. **Bijwerken.** Change the version, start again; what the update gate refuses and why.
8. **Inloggen via je organisatie.** Synology SSO Server first, `extra_hosts`, links to the
   provider guides (ZW 6.7).
9. **Problemen oplossen.** Log, status page, the installation code, rights on a folder.

## 13. Security, privacy and abuse

| Case | What stops it |
|---|---|
| Stolen provider password, sign-in from the internet | 4.3: Brievie's own code unless the admin states the provider asks one (and `amr` agrees) |
| Code or state replayed, token from another issuer, wrong audience, old nonce | PKCE `S256`, `state` and `nonce` in the server-side session, single use, ID-token validation (signature, `iss`, `aud`, `exp`, `iat`, `nonce`); one error code outward |
| Provider sends somebody else's email | An email never signs in; only (`issuer`, `subject`) after a link (D 9.3); `link_by_email` off by default and only with `email_verified` and an allowed domain, never for an admin |
| Invitation link passed on | D 9.3 holds: the invitation does not pick the account by the provider's email |
| Directory admin adds themselves to a mapped group | gains department sight (intended), never admin (5); every change audited with actor `sso`, the user notified |
| Groups claim missing after a provider change | no change, audit, admin notice (5) |
| Provider down or gone for good | sessions and phones continue; server admins use their password; `sso_off` on the server (4.5, 4.7) |
| Somebody leaves the organisation | removed in Brievie: at once; only disabled at the provider: web within 12 hours, phones at `reconfirm_by` (14 days with a mapping). Said plainly on the page |
| Client secret | sealed, AAD-bound, write-only, never logged, never answered |
| Logs | codes, ids and counts; never a token, code, secret, email, subject or group value |
| Archive copies | 10.3: opt-in, private only by the person, removal through one guarded module, warning text |
| Docker Hub token leaks | it can push to one repository; the job only copies a digest attested on ghcr; users who verify see a foreign digest fail. Kept in an environment limited to `v*` tags |

To update at build (not in this document's commit): `CLAUDE.md` (the public-route line, the
new single writers `apps/directory/sync.py` and `apps/documents/archive_copies.py`),
`docs/DECISIONS.md` (Authlib with its version and the alternative, Keycloak as a CI service,
the Docker Hub copy, the answered "Besluiten voor Stijn"), `docs/GLOSSARY.md` ("Inloggen via
organisatie" exists; add "archiefmap", "Groepen uit je organisatie"), `docs/SELFHOST.md`
and `docs/PRIVACY.md` (archive copies, SSO data flow).

## 14. Failure modes and error codes (new)

`sso_state_invalid` (400), `sso_token_invalid` (400), `sso_not_invited` (403),
`account_off` (403), `sso_other_account` (403), `sso_unavailable` (503), `no_password`
(409), `last_way_in` (409), `server_admin_needs_second_factor` (409),
`test_sign_in_required` (409), `department_managed_by_directory` (409), `mapping_exists`
(409), `archive_not_mounted` (409), `archive_folder_not_writable` (409). Each with a Dutch
B1 sentence and its English. Existing codes reused: `second_factor_needed_outside`,
`invalid_credentials`, `too_many_attempts`, `last_admin`.

## 15. Tests that must exist

Logic first, as unit tests (no provider, no container):

- ID-token validation with tokens signed by a test key and a JWKS stub: each failure
  (signature, `iss`, `aud`, `exp`, `nonce`, unknown `kid`, `alg: none`) gives
  `sso_token_invalid`; a valid one passes.
- `state` used twice, a pending state of another browser, older than 10 minutes.
- 4.3 as a table: route x `provider_asks_second_step` x `amr` x factor present, against the
  outcome (session, code step, 403).
- 4.4: every password-again path with an SSO-only account; reauthentication with another
  subject refused.
- 4.5: "alleen via SSO" refused without factors for all server admins; a server admin's
  password still works with it on; `brievie-manage clear_second_factor` and `sso_off` are in
  `COMMANDS`.
- 5: the three claim states; group parsing of the three forms; never admin, sorter or lead;
  a removal releases tasks (extend `test_task_release_callers.py`); `DirectoryMapping` under
  forced RLS (workspace A cannot read B's mappings) as the app role.
- Leak tests: the client secret, a code, a token, a subject and group values never appear in
  a response other than the admin's test result, in a log line, or in an audit value.
- Archive copies (when built): the path judge as a pure function; removal only of matching
  hashes, under `tmp_path` only; a private letter never in a non-addressee's folder; trash and
  purge remove the copy.

CI jobs:

- `sso-keycloak` (ZW 6.8): Keycloak at a pinned digest with the realm file, the real flow
  through `startSsoSignIn` and `completeSsoSignIn` with `httpx` following the provider's form;
  sign-in, mapping, group move, disabled user, missing claim.
- `release.yml` is proven by its text tests and by the first real release; a run by hand
  still publishes nothing.

By hand: the owner's Synology (9.1, 10.4); Entra once before the site names it (ZW 6.8).

## 15a. Migration and rollout

- **Everything is off by default.** Without a filled-in "Inloggen via organisatie" page no
  user sees anything of SSO; without a mapping no group changes anything; without an
  `/archief` item the archiver idles; without the repository variable the release is
  unchanged.
- **Migrations add only**: new tables (`SsoProvider`, `ExternalIdentity`, `DirectoryMapping`,
  later `ArchiveLink`, `ArchiveCopy`), one nullable field (`Device.reconfirm_by`), one choice
  value (`UserSession.Via.SSO`) and audit codes (a migration like `0011_backup_requested_code`).
  No existing row changes. The audit and `AIConsentEvent` revokes stay as they are.
- **No compose revision change**: `BRIEVIE_COMPOSE_REVISION` stays `"3"`; nothing is required
  in the file. The archiver is a new s6 service in the image, idle without `/archief`.
- **The 4.3 rule ships with slice 4**, not before: until then no SSO sign-in exists.
- **Back-ups**: the new tables are in the database back-up; the sealed client secret opens
  only with the master key, as the AI key (the recovery sheet already carries that key).
- **Docker Hub** takes effect at the first release after the owner set the variable and the
  secrets; older versions are not copied back (a user on an older version keeps pulling from
  ghcr, which the compose file names).
- **iOS**: an app without the reconfirm message still gets a 401 and shows the existing
  "sign in again" path; the new text comes with the next app release.

## 16. Build order (small slices that ship alone)

Size: S about 5 tasks, M 10-15, L 25-30.

| # | Slice | Size | Waits for |
|---|---|---|---|
| 1 | **Docker Hub copy** (12.1) | S | building: nothing; switching on: B7 and the owner's secrets and variable |
| 2 | **Website Docker section** (12.2), site repository | S | 1 for the second name |
| 3 | **SSO proof**: the Synology checklist on the owner's NAS, Authlib on Django 6.1 with `httpx` (nonce, custom CA, discovery), the Keycloak CI job skeleton | S | nothing (plan Task 1) |
| 4 | **SSO sign-in** (D 9 with 4.1-4.7): `SsoProvider`, the page, "Controleren", start and complete, invite-first, linking, break-glass commands, 12-hour sessions, device re-confirm, audit | L | 3, B1, B3 |
| 5 | **Groups** (ZW 6 with 5): `apps/directory`, mappings, sync, "Test inloggen", notices, Keycloak job complete | M | 4, B4 |
| 6 | **Setup checklist** and the measurement (11) | M | nothing (independent of SSO) |
| 7 | **Archive copies** (10.3, 10.4) | L | B6, the NAS proof |
| later | Back-channel logout and SCIM (ZW 6.9), sign-in in the app, the Graph lookup for Entra overage | | a paying organisation |

Slices 1, 3 and 6 can run in parallel. Validate before building: slice 5 with offices that
have a directory (which provider, how many groups, do they want departments to follow it),
slice 7 with five to ten home and office users (do they want readable copies at all, given
that the full export exists), and the measurement of slice 6 is itself the validation of the
quarter-of-an-hour claim.

## 17. What not to build

- A direct LDAP, AD or Kerberos sign-in; SAML; the DSM log-in API (section 3).
- A wizard with steps and choices (R40); detection of NAS users or home folders from inside
  the container (the research found it unreliable).
- Groups that grant admin, sorter, lead or mailroom rights; creation of departments from
  group names.
- Storing refresh tokens to check the provider every night (a secret per user for a gap that
  removal in Brievie closes at once).
- A Docker Hub rebuild, a `latest` tag, a second compose file per registry.
- Archive copies of letters without a name (ZW 8.1), or of shares.
- Anything for "Brievie zonder server" before the owner answers B9.

## 18. What could not be verified

Synology SSO Server's claims, groups, `amr`, redirect rules and discovery; whether Docker on
DSM makes nested mount points and how DSM rights reach a container process (ZW 8.6 list);
Authlib's nonce handling, custom CA bundle and Django 6.1 support (D 5.3 left it open);
cross-registry copy by `imagetools create` keeping the digest; whether `gh attestation
verify` checks the subject name; Docker Hub organisation pricing, access-token scopes,
anonymous pull limits and the open-source programme; Entra ID Free and the groups claim
(ZW 6.8). Each is either a task with a proof or a line the site may not claim until proven.

## Besluiten voor Stijn

Antwoord per regel met ja of nee. "Mijn keuze" in de tekst is al besloten, tenzij je hier
iets anders zegt.

- **B1. Authlib als OIDC-bibliotheek** (nieuwe afhankelijkheid, D 5.3 koos hem al; met
  `httpx`, dat er al is). Advies: **ja**, eerst bewezen in taak 1. Kosten als het fout is:
  één module (`accounts/oidc.py`) vervangen.
- **B2. Synology SSO Server als eerste en enige geteste NAS-route; Directory Server, AD en
  LDAP alleen via SSO Server, Entra, Keycloak of Authentik, nooit direct.** Advies: **ja**.
  Kosten als het fout is: een kantoor met alleen een Windows-domein zonder Entra moet eerst
  een broker installeren; dat kost hen een middag of ons een verkoop.
- **B3. Een inlog via de organisatie telt buiten (publiek adres) alleen als tweede stap als
  jij als beheerder zegt dat de organisatie die zelf vraagt; anders vraagt Brievie zijn eigen
  code.** Dit verandert een regel in `CLAUDE.md`. Advies: **ja**. Kosten als het fout is: met
  "nee" kan iemand met alleen een gestolen NAS-wachtwoord van buiten in Brievie.
- **B4. Groepen uit de organisatie bepalen afdelingen en de rol lid of alleen lezen, nooit
  beheerder; de koppeling regelt de beheerder van de werkruimte, niet de serverbeheerder.**
  Advies: **ja**. Kosten als het fout is: weinig; het verschil is wie de pagina ziet.
- **B5. Zolang "alleen via organisatie" aan staat, moet elke serverbeheerder
  tweestapsverificatie hebben, en `clear_second_factor` en een nieuwe `sso_off` komen in
  `brievie-manage`.** Advies: **ja**. Kosten als het fout is: zonder dit is het
  wachtwoord van de serverbeheerder het zwakste punt van de hele server.
- **B6. Leesbare kopieën in een archiefmap op de NAS nu nog niet bouwen; eerst bij 5 tot 10
  gebruikers vragen of ze die willen (de volledige export bestaat al).** Als je ze wel wilt:
  privébrieven alleen als de persoon dat zelf aanzet. Advies: **ja, eerst vragen**. Kosten als
  het fout is: ±25 taken bouwen voor iets wat niemand gebruikt, en onversleutelde post op een
  NAS die iedere NAS-beheerder kan lezen.
- **B7. Docker Hub-naam: een organisatie `brievie` (image `brievie/brievie`) in plaats van je
  eigen naam.** Advies: **ja, als een gratis organisatie nog kan; anders je eigen naam**.
  Kosten als het fout is: later verhuizen betekent een tweede naam bijhouden of gebruikers
  laten overstappen.
- **B8. Het compose-bestand blijft `ghcr.io` gebruiken; Docker Hub is een kopie om gevonden te
  worden, zonder `latest`.** Advies: **ja**. Kosten als het fout is: een NAS-scherm dat alleen
  `latest` aanbiedt, laat de gebruiker zelf een versie kiezen.
- **B9. "Brievie alleen in de app, zonder server (één gebruiker)".** Niet ontworpen. Eerst
  deze vijf vragen:
  1. Als je telefoon kwijt of kapot is: waar staan je brieven dan nog? Alleen op de telefoon,
     in je eigen iCloud, of bij ons?
  2. Voor wie is dit: iemand die Brievie wil proberen voordat hij een server neemt, of iemand
     die nooit een server wil?
  3. Mag de AI dan buiten de telefoon (eigen sleutel, of een dienst van ons), of moet alles op
     het toestel blijven?
  4. Moet zo iemand later kunnen overstappen naar een eigen server, met al zijn brieven en
     taken mee, en moet een partner of helper ooit kunnen meekijken?
  5. Wie betaalt de opslag en de AI: is dit een gratis app, een betaalde dienst, of een
     proefversie?

  Drie mogelijke lezingen, met ruwe kosten:
  - **a. Alles op de iPhone** (scannen, lezen, termijnen en taken op het toestel, opslag lokaal
    of in iCloud). Kosten: **XL**. De logica (pijplijn, regels, termijnen, taken) staat nu op de
    server en zou een tweede keer in Swift moeten bestaan; dat botst met "de app is dun"
    (SPEC 11). Geen web, geen delen.
  - **b. Een server van ons voor één persoon** (gehoste variant: de gebruiker installeert
    alleen de app). Kosten: **L in code** (werkruimtes zijn al gescheiden, SPEC 11 "klaar voor
    een gehoste variant"), maar **hoog buiten de code**: hosting, beheer, wij worden verwerker
    (verwerkersovereenkomst, DPIA), en het raakt beslissing 1 en 3 van SPEC 21.
  - **c. Een eenvoudige stand "Alleen ik" op de eigen server** (geen mensen, rollen of
    afdelingen in beeld). Kosten: **S-M**. Lost "zonder server" niet op, wel "te ingewikkeld
    voor één persoon".

  Advies: eerst de vijf vragen; als het antwoord op vraag 2 "proberen" is, is **c** plus een
  goede installatie (punt 11) waarschijnlijk genoeg, en **b** pas met de beslissingen over
  Connect.
