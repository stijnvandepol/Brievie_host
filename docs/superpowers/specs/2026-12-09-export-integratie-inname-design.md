# Export, integration and intake: the in/out layer

Date: 2026-12-09. Branch `docs/design-c` (host), base `feat/one-container` (0.7.0). Design
only; no product code. Plan: `docs/superpowers/plans/2026-12-09-export-integratie-inname.md`.

Covers four wishes from `.superpowers/wensen.md` (the Paperless comparison of 21-11 and the
research "Wat Paperless mist voor Brievie" of 8-12, row 4 and 5 of its table) and the
integration notes of the research "Brievie in een bestaande organisatie" (20-11; read through
its memory note, the report itself was not read for this design):

1. A full, open export that another system can read.
2. "Stuur naar Paperless" (push only, never an import into Brievie) and a signed webhook to a
   ticket system.
3. Mail intake (Brievie fetches a mailbox over IMAP) and server OCR as the default path for
   people without an iPhone.
4. A rule run afterwards on a chosen set of letters, and forwarding a letter as an e-mail.

Cited as "S 5.2" and so on. Neighbours: `2026-11-20-inname-zonder-iphone-design.md` ("IN S 4"
is its mail outlook), `2026-11-24-archief-design.md` (export version 2, AR10/AR13),
`2026-12-03-een-container-design.md` ("1C S 5.1", the process table) and the AI consent design
`2026-11-17-ai-consent-design.md`, whose pattern the outgoing calls copy.

## 1. Intent

Brievie seals every page, so without a way out a user's post is locked in. The research says it
plainly: the open export and a bridge to Paperless are "een vertrouwensvoorwaarde, geen
verkoopargument". Paperless is for what you keep; Brievie is for what asks something of you. A
household that already runs Paperless must be able to keep doing that, and an office must be
able to hand a letter to its ticket system without Brievie becoming a ticket system.

The other half is the way in. Today a letter enters by the iPhone app, a browser upload or the
scan folder. A lot of post arrives as a PDF in someone's mailbox; the family pattern the
research found ("één iPhone-scanner, de rest mailt naar één adres, regels per afzender bepalen
de eigenaar") is exactly what Brievie's people and addressees are made for.

All four parts share one new thing: **Brievie calls out**. Until now only the AI call leaves the
server, and only with recorded consent per address. This design adds one guarded way out,
used by every outgoing call (Paperless, webhook, SMTP, IMAP), with the same rules as the AI:
consent per address, a write-only secret sealed with its workspace and address, and nothing
private leaving without a person choosing it.

## 2. What exists (read in the code on `feat/one-container`, 3bc2da2)

- **Export.** `apps.documents.export.write_export` writes a streamed ZIP (version 2): a PDF per
  document under `documents/<year>/` (our own writer `apps.documents.pdf`), the page JPEGs
  under `pagina's/<id>/`, `brievie-export.json` (sender, type, dates, summary, masked
  `ocr_text`, people, labels by name, tasks, history kind/origin/date) and `LEESMIJ.txt`.
  `member_export.create_my_export` builds it in a job for scope `mine` (own post, obeys
  `allow_member_export`) or `all` (an admin's "Alles exporteren", read as the admin, so private
  letters the admin may not read are left out). Files only through `export_files.py`; size
  limits `BRIEVIE_EXPORT_MAX_BYTES`, `BRIEVIE_EXPORT_FREE_RESERVE_BYTES`. **Gap:** the JSON
  key `original` is hard-coded `None`, although intake phase 1 now keeps the uploaded file
  (`Document.original_kind`, `original_sha256`, sealed at `intake.original_path`).
- **Intake.** `apps.intake.services.create_document_from_file` (checks the file, seals the
  original, queues `process_document`; idempotent on `client_id`; `preset_addressee` with
  `automatic` and history origin `watch_folder`). `Document.Source` already has `mail`. The
  scan folder (`apps.intake.scan_folder`, queue `intake`) is the model for a polled source:
  rows per seen file (`ScanFile`), codes not names in logs, bounded rounds, a stalled-job
  retry.
- **Parser.** Every stranger's file is parsed by the `parser` process (uid 10006, no key,
  `nosocket` seccomp filter; ops `count`, `render`, `ocr`; `apps.parser.client.ask`). On a
  kernel without seccomp filters (Synology) it refuses (O3, E1): uploads answer 503
  `parser_unavailable`, the status page says "Brieven lezen is op deze server niet
  beschikbaar".
- **OCR.** Tesseract 5.5 `nld` in the parser; the CI `ocr-gate` passes 12 synthetic letters.
  Not measured on real letters.
- **Rules.** `apps.rules.engine` (pure), `executor.execute`, triggers `on_processed` and
  `on_confirmed`. `runRule` (admin, session) already applies a rule to *all* existing letters
  in batches of 50 as the member who started it (R7, `apply_rule_batch`, queue `pipeline`,
  priority -1). `testRule` evaluates an unsaved rule on the newest 500 letters and returns up
  to 50 matches. Actions: `add_label`, `add_addressee`, `make_private`.
- **AI consent pattern.** `apps.pipeline.settings_service.configure` is the only writer of
  `AISettings.consented_base_url` and `AIConsentEvent` (append-only for `brievie_app`); the key
  is sealed with `_key_aad(workspace, base_url)`; `is_on_own_network` judges an address.
- **Processes (1C S 5.1).** `worker` runs only queue `pipeline` (one worker: the export, rule
  runs and letters share it). `intake` runs queue `intake` and idles unless `/scan` is a mount.
  Every process except the parser can open network sockets; Caddy listens on `:8080`/`:8443`
  inside the container, so loopback and the container's own address reach Brievie's own web.
- **No SMTP, no IMAP, no outgoing HTTP** except the AI providers. No integration table.
- API enums (`source`, `origin`, rule action `type`) are plain strings in the contract, so new
  values are additive.

## 3. Goals, non-goals, anti-goals

Goals:

- **G1** An export that holds every letter a reader may see, its original file, its data in a
  documented JSON with a published schema, and a CSV index; readable without Brievie.
- **G2** A letter (or a chosen set) can be sent to a Paperless-ngx instance with title, date,
  correspondent, type and labels.
- **G3** A signed webhook tells a ticket system or n8n "this letter needs attention", with an id
  and a link only.
- **G4** A household or small office lets Brievie fetch PDFs from one mailbox; each allowed
  sender maps to a person.
- **G5** A member forwards one letter as an e-mail (to the accountant, to Moneybird's inbox).
- **G6** An admin applies a rule to the letters they pick from the rule's test result.

Non-goals (v1): import from Paperless or anything else; two-way sync; OAuth2 mail sign-in
(Microsoft 365, Google Workspace); mail to an address per workspace (Brievie Connect, SPEC 11);
a letter made from a mail's text body; the MijnOverheid notification mails (SPEC 8 idea; the
mailbox makes it possible later); direct connectors (TOPdesk, ZGW); an incoming status
endpoint for ticket systems, and the field "externe verwijzing" (a ticket number on a task)
that the organisation research proposed: both wait for an office that uses the webhook; iOS
screens for any of this.

Anti-goals: a private letter leaving the server without a person choosing that letter; a
secret (token, password, webhook secret) in a response after it was set, a log or an audit
row; a webhook carrying letter content; Brievie reaching its own api, the container's
loopback or a cloud metadata address because an admin typed it; a mail from a stranger
becoming a letter.

## 4. Constraints that bind (from `CLAUDE.md` and earlier decisions)

- Every new table: UUID `id`, `created_at`, `updated_at`; workspace tables subclass
  `WorkspaceModel` with RLS enabled and forced. Delivery rows and mail rows follow their letter
  (a key to `documents_document` gets the letter's restrictive policies, as `intake_scanfile`).
- Thin endpoints, one service call, `transaction.atomic` services, every non-2xx an `ApiError`
  with a Dutch B1 sentence plus English (`make messages`, `pnpm extract`).
- API under `/api/v1`, additive only; new response fields have defaults; nullable fields are
  primitives; no `anyOf`.
- Administering endpoints are `auth=session_auth` (a device token gets 401) and closed on the
  public route; answers that show a secret once set `Cache-Control: no-store`.
- `apps.audit.services.record()` with codes from the closed list; ids not names for documents
  and integrations; never an address, a mail address or a token.
- Jobs in an app's `jobs.py`, ids only, enter `workspace_context` themselves, no transaction
  open during an external call.
- Text is BSN-masked before it is stored, logged or sent; files are sealed on disk.
- The rules engine stays pure.
- No new dependency without a DECISIONS line (S 16).
- The parser is the only reader of a stranger's file; O3 ("refuse" without seccomp) is the
  owner's decision and is not reopened here.

## 5. The shared part: one guarded way out

### 5.1 A process that calls out: `courier`

A new s6 service **`courier`** (uid **10008**, groups `data`, `parse`, `db`; listens on nothing)
runs Procrastinate queues **`outbound`** (Paperless, webhook, SMTP) and **`mail`** (IMAP).
Why not the `worker`: it runs one job at a time for letters; a Paperless upload that waits 60
seconds, or a mailbox that does not answer, must never hold up reading post. Why not `intake`:
it idles without a scan share and holds the share's group; the process that dials addresses an
admin typed should not also see the NAS share. (mijn keuze; memory cost in B1.)

`courier` gets a key copy like `worker` (it opens pages to send and seals originals of mail
attachments) and the parse socket (every mail goes through the parser, S 9.3). It joins
`deploy/brievie/ids`, `apps.common.ids`, the stop lists and the `timeout-kill` table (10000 ms).
It is always started; with nothing configured it only waits on its queues.

### 5.2 `apps.common.outbound`: where a call may go

One module, the only one that opens an outgoing connection for an integration (the AI
providers keep theirs; aligning them is a follow-up). Pure part `judge_address(url, resolved,
own_addresses, allow_plain_http) -> Verdict`, tested by table; impure part `open_client(url)`.

- **Scheme:** `https` (port any but 0). `http` only when the admin ticked "Zonder https (alleen
  op je eigen netwerk)" for that integration *and* every resolved address is private or CGNAT
  (100.64/10, Tailscale). Same for IMAP/SMTP: implicit TLS (993/465) or STARTTLS; plain only
  under the same tick.
- **Refused always**, after resolving every A/AAAA answer: loopback, unspecified, link-local
  (169.254/16 and fe80::/10, where clouds keep metadata), multicast, reserved and broadcast,
  every address of the container's own interfaces (Caddy listens there), IPv4-mapped, 6to4 and
  Teredo forms of these, and the numeric host forms `is_on_own_network` already refuses.
  Private ranges are **allowed**: Paperless usually runs on the same NAS or LAN.
- **Pinned:** the connection goes to the judged address, not to a second lookup (DNS
  rebinding). Host header and TLS SNI carry the name; the certificate is verified against the
  name. Built with httpx's transport over an `httpcore` network backend that dials the judged
  IP (S 16: httpcore becomes a direct import). **Unverified:** that this works with TLS SNI in
  the pinned httpx/httpcore versions; Task 3 proves it first, and if it fails the fallback is a
  socket made by us and handed to httpcore.
- **No redirects** (a 3xx is failure `redirected`). Connect 5 s, whole call 60 s (an upload of
  25 MB on a LAN), response read at most 64 KiB, the body never stored, logged or shown: only
  the status code and our failure code. So Brievie is no oracle for scanning a network.
- **TLS:** the system CA bundle; no "accept any certificate" switch. A Paperless on the LAN
  with a self-signed certificate uses `http` under the tick, or a certificate from its own CA
  pasted as PEM (stored with the integration, not secret). (mijn keuze)

### 5.3 Consent per address, written in one place

New app **`apps.integrations`** with `settings_service.configure(...)` as the only writer of
`Integration.consented_address` and of **`OutboundConsentEvent`** (append-only: a migration
REVOKEs UPDATE and DELETE from `brievie_app`, tested as that role, as `AIConsentEvent`). The
admin sees, before the first save and again when the address changes, what leaves:

> "Brievie stuurt brieven naar **paperless.thuis.lan**. Daar gaan heen: het bestand van de brief,
> de afzender, de datum, het soort brief en de labels. Op de pagina's is een BSN gewoon te lezen;
> Brievie kan dat op een foto niet weghalen. Wie in Paperless mag kijken, ziet deze brieven."

In the web this is the AI settings' mechanism (`2026-11-17-ai-settings-web-design.md`):
"Opslaan" first calls `previewIntegration`, which answers the notice and the exact address the
server resolved; the admin agrees in a dialog ("Ik ga akkoord"); the save carries
`consent_address`, and the server refuses (409 `consent_required`) when it differs from the
address it would use now. The event records actor, kind, address and the notice version. Another host, port or path asks again.
A webhook's notice says only ids and a link leave. Consent is per workspace.

### 5.4 Secrets: write-only, sealed with workspace and address

A Paperless token, a webhook secret and a mailbox password are sealed with the workspace key,
AAD `b"<kind>-secret-v1|" + workspace_id + "|" + integration_id + "|" + address` (own prefix
per kind, never the AI's `_key_aad`). They open nowhere else: a changed address leaves the
old secret unopenable, so the form asks for it again. No response, log line, audit row,
history or export holds one. The **webhook secret is made by Brievie** (32 random bytes,
base64url), shown once with `no-store`, and can be renewed (the old one stops at once).

### 5.5 Deliveries: an outbox, retried by Procrastinate

`OutboundDelivery` (workspace model, key to the document, so the letter's policies apply and a
purge removes it): `integration`, `document`, `kind` (`paperless`, `webhook`, `mail`), `state`
(`waiting`, `sent`, `failed`, `gave_up`, `skipped`), `attempts`, `next_attempt_at`,
`failure_code`, `remote_id` (Paperless task or document id; for mail empty), `started_by`
(member or null for a rule on confirm), `recipient` (S 10). **No payload is stored**: the job
builds it at send time from the letter as it is then, so a letter made private or trashed
meanwhile is `skipped` (`no_longer_allowed`), never sent.

The row and its job (`deliver(delivery_id)`, queue `outbound`) are written in the same
transaction as whatever caused them, so nothing is sent for a rolled-back change. The job:
short transaction to read and lock the row and check the rules of S 5.6; no transaction during
the call; short transaction to write the outcome. Retries: 6 attempts (1, 5, 15, 60, 240 min,
then 12 h), only for codes that can heal (`unreachable`, `timeout`, `server_error`,
`rate_limited`); `refused_address`, `unauthorized`, `forbidden`, `redirected`, `too_large` give
up at once. A stalled-job retry as for `intake`. At most one `sent` per (integration,
document, kind) unless a member asks "Opnieuw sturen", so a rule run twice sends nothing twice.

**A throttle, not a cap.** A manual rule run (S 8.2, or `runRule` on all letters) that meets
200 waiting deliveries for an integration does not queue more: its next batch is deferred by
5 minutes and tries again, so "send the whole archive" drains at the receiver's pace instead of
failing. Only an automatic delivery on confirm that meets 1000 waiting ones is refused
(`queue_full`, shown on the Koppelingen page): then the receiver has been down for a long time.

### 5.6 Who a call runs as, and what may go

- **A member's act** (Paperless button, forward, a manual rule run): runs as that member. The
  job checks through `visibility.visible_documents(membership)` that they still may read the
  letter and are still a member; else `skipped`.
- **A rule on confirm** (S 8.1): runs as the integration's **owner**, the admin who gave
  consent. The job checks the owner is still an admin and may read the letter. A changed owner
  role pauses the integration ("Deze koppeling is gestopt: Anne is geen beheerder meer").
- **Private letters** (`Document.Visibility.RESTRICTED`) never go by a rule, whoever runs it.
  Only the member's own button sends one, after a second sentence: "Deze brief is privé. In
  Paperless ziet iedereen met toegang hem."
- Trashed letters, `processing` and `failed` letters, and own documents by rule (as rules do
  now) never go.
- **The autopilot.** `auto_confirm` confirms through `review.confirm_automatically`, which runs
  the `confirmed` trigger too. A `send_to` planned on that trigger for a letter with
  `confirmed_by_ai` is **skipped** (mijn keuze): with the autopilot on, nothing leaves the
  server unless a person looked at the letter, or a member runs the rule or presses the
  button. So the autopilot notice promises nothing new and `AUTOPILOT_NOTICE_VERSION` stays.
  Letting the autopilot send would need a raised notice version and its own owner decision.

## 6. Part 1: the open export (version 3)

Small, because version 2 is most of it.

- **Originals.** `originals/<document id>.<pdf|jpg|png>` per letter that has one, opened like a
  page (sealed, in memory, one at a time) and checked against `original_sha256`; `original`
  in the JSON becomes `{"path", "kind", "sha256", "size"}`. The estimate adds `original_size`.
- **A schema.** `brievie-export.schema.json` (JSON Schema 2020-12) in every ZIP, the same file
  in `docs/` (the builder adds it there), and a test that validates a written export against
  it. `version: 3`; every key of version 2 stays with its meaning.
- **A CSV index** `brievie-index.csv` (UTF-8 with BOM, `;` separated as Dutch Excel expects):
  id, kind, date, sender, title, type, labels (`|`), people (`|`), status, open tasks, first
  deadline, pdf path. A cell that starts with `=`, `+`, `-`, `@`, tab or CR gets a leading `'`
  (formula injection). Paperless's most-asked missing feature is a CSV export (112 votes).
- **Ids next to names.** `labels` stays a list of names; `label_refs` adds `{id, name}`;
  tasks get `id` and `assigned_to` (the person's display name, which the reader sees anyway).
  Top-level `labels` and `people` lists, so a reader can rebuild them.
- **LEESMIJ** names the schema, the CSV and the BSN sentence already there.

What "full" means, said honestly on the page: an admin's "Alles exporteren" holds every letter
the admin may read; private post of others is only in their own "Mijn archief exporteren".
Leaving Brievie means both, or the back-up. A copy of everything regardless of rights is the
back-up (restic), not the export. No API change: `createMyExport` builds version 3.

Paperless-friendly by accident: the `documents/<year>/` PDFs can be dropped in Paperless's
consume folder. Not promised (unverified), mentioned in SELFHOST only after a test.

## 7. Part 2: Paperless and the webhook

### 7.1 `Integration`

`Integration` (workspace model): `kind` (`paperless`, `webhook`), `name` (admin's word, e.g.
"Paperless thuis"; BSN-masked, never in audit), `address`, `consented_address`, `sealed_secret`,
`plain_http` (bool), `ca_pem` (optional), `owner` (member), `state` (`active`, `paused`,
`broken` with `failure_code`), `last_success_at`, `options` (JSON per kind, closed keys). At
most 10 per workspace. Admin only, web session only.

### 7.2 Paperless-ngx push

Read for this design from `docs/api.md` on paperless-ngx `main` (fetched 2026-12-09; a released
3.x may differ):

- Auth header `Authorization: Token <token>`; API version by `Accept: application/json;
  version=N`, current default 10, supported 9 and 10; responses carry `X-Api-Version` and
  `X-Version`.
- `POST /api/documents/post_document/`, multipart, field `document` plus optional `title`,
  `created` (a date), `correspondent`, `document_type`, `storage_path`, `tags` (repeated ids),
  `archive_serial_number`, `custom_fields`. Answers 200 with the consumption task's UUID;
  `GET /api/tasks/?task_id=<uuid>` later gives the document id (paginated from version 10).

What Brievie sends (B9): the **original** when the letter has one (vector text, signatures),
else the PDF from `apps.documents.pdf`; `title` "<afzender> – <datum>" (or an own document's
title); `created` the letter date; `correspondent` the sender; `document_type` the Brievie type
in Dutch; `tags` the letter's labels plus one tag "brievie" (option, renamable). Not sent: the
summary, the tasks, the OCR text (Paperless reads the file itself), persons (Paperless has no
addressee; B9 asks nothing more). Correspondent, type and tags are looked up by name and made
when missing. **Unverified:** the name filter syntax of the list endpoints, what the token's
user needs to create them, and how a duplicate file is answered; the CI proof (S 17) settles
all three before the UI is built, and the code maps each to a failure code
(`paperless_forbidden`, `paperless_duplicate`).

Two steps, two jobs: `deliver` posts and stores the task UUID (`state=sent`, `remote_id`);
`confirm_paperless(delivery_id)` polls the task (after 30 s, 2 min, 10 min) and stores the
Paperless document id, so the letter shows "In Paperless" with a link to
`<address>/documents/<id>/details`. A failed consumption sets `failed` with the code.

"Verbinding testen" (a button, not a save): one authenticated `GET /api/` call through the
guard, answering "Paperless antwoordt (versie 10)." or the failure in words. It needs the
consent first (the token leaves the server too).

### 7.3 The webhook

`POST <address>` with `Content-Type: application/json` and:

```json
{"version": 1, "event": "letter", "delivery": "<uuid>", "workspace": "<uuid>",
 "letter": "<uuid>", "link": "https://brievie.kantoor.lan:8443/w/<ws>/post/<letter>",
 "sent_at": "2026-12-09T10:15:00+01:00"}
```

Headers: `Brievie-Delivery: <uuid>` (the receiver dedupes on it; a retry has the same one),
`Brievie-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>`. The receiver
checks the time within 5 minutes. The link's base is the first of `BRIEVIE_PUBLIC_URLS`, else
`https://<BRIEVIE_HOSTNAME>:<BRIEVIE_HTTPS_PORT>`; it opens only for a signed-in member who may
read the letter. No sender, type, deadline, person or department: routing is done by the rule
that fires the webhook (one rule per department), so the payload needs none (B3). Success is
any 2xx. SELFHOST gets an n8n example (verify the signature, make a ticket with the link).

## 8. Part 4: rules afterwards, and the rule action that sends

### 8.1 A rule action `send_to`

The engine gains an action type `send_to` with `target_id` = an integration id (pure: the
engine only plans it). `definition.validate` accepts it only in an automatic rule (never
`propose`) and only for an active integration of the workspace. The executor turns a planned
`send_to` into an `OutboundDelivery` **only for the `confirmed` trigger and manual runs**; on
`processed` it is ignored, and on a confirm by the autopilot (`confirmed_by_ai`) it is
skipped (S 5.6), so nothing leaves before a person settled the letter (B4). Private letters are skipped (S 5.6). History: one event
`sent_to` (origin `rule`, `rule_name`) when the delivery is `sent`, not when it is queued.

This is how "send my whole archive to Paperless" works: a rule "Alles naar Paperless" with
match `any` over `source is scan`, `upload`, `mail` and `watch_folder` (every letter has one of
the four; `definition.validate` refuses an empty, always-true rule), action `send_to`, run once
with "Toepassen op alle brieven" (`runRule`) and drained by the throttle of S 5.5. It leaves
out what a rule never touches: own documents, private letters and letters the starting admin
may not read. Those go by the letter's own button, or stay.

### 8.2 Apply a rule to chosen letters

The rule editor already shows `testRule`'s matches (up to 50 of the newest 500). New: each
match has a tick (all ticked), and a button "Toepassen op 12 gekozen brieven". The existing
button "Toepassen op alle brieven" (`runRule`) stays. A new operation:

`POST /workspaces/{id}/rules/{rule_id}/run-on-documents` (`runRuleOnDocuments`, admin, session),
body `{"document_ids": [...]}` (1 to 500) → 202 `RuleRunStartedOut`. The service saves
nothing new: it queues `apply_rule_to_documents` (same priority -1, batches of 50, as the
starter, R7); each batch re-reads the rule, filters the ids through `LIVE`, letters only, not
`processing`, under the starter's context (so an id they may not see is simply not found), and
calls `executor.execute` with trigger `manual`. Audit `rule_run` gains the value key `count`.
Errors: 404 `rule_not_found`, 409 `rule_inactive`, 422 `too_many_documents`.

A tick list in the Archief (multi-select on any list) is not in v1 (S 22): the test result is
the place where an admin already looks at which letters a rule hits.

## 9. Part 3: mail intake, and server OCR for people without an iPhone

### 9.1 The mail account

New app **`apps.mail`**. `MailAccount` (workspace model, at most one per workspace in v1):
`imap_host`, `imap_port`, `smtp_host`, `smtp_port`, `username`, `sealed_password` (S 5.4, kind
`mail`), `intake_on`, `send_on`, `from_address` (for forwarding), `trusted_authserv_id` (S 9.3),
`plain` (bool, S 5.2), `state`/`failure_code`, `last_round_at`, plus the folder names
`Brievie/verwerkt` and `Brievie/geweigerd` (fixed, made by Brievie on first round). Consent as
S 5.3, with this notice:

> "Brievie logt in op **post@familie.nl** bij **imap.provider.nl** en haalt daar pdf's en foto's
> op. Brievie leest alleen mail van de afzenders die je hieronder toestaat. Verwerkte mail gaat
> naar de map Brievie/verwerkt, de rest naar Brievie/geweigerd. Brievie wist geen mail."

Sign-in is a password or an app password (B5). **Microsoft 365 and Outlook.com no longer accept
a password over IMAP** (OAuth2 only); Google accepts an app password for accounts with two-step
sign-in. Both statements are from memory, not checked for this design: the page links to the
provider's own instructions and "Verbinding testen" tells the truth for the account at hand.

### 9.2 Who may mail, and for whom

`MailSender` (workspace model): `address` (lower-cased, IDNA), `person` (nullable: a person or a
department), at most 100. The list does both jobs: only mail **from** these addresses is read,
and the address says **for whom** it is (Jan forwards from `jan@gmail.com`, so it is Jan's
post). The person is set as a preset addressee exactly as the scan folder does
(`organise`, `automatic`, no actor, history origin **`mail`**, undoable). No person: the letter
goes to "Zonder naam" like any other. Mapping by the receiving address (`post+finance@`, a
department's own address forwarded to the mailbox) is v2 (B13): it needs a recipient header
the provider writes itself (`Delivered-To`), which differs per provider and was not checked.

### 9.3 Checks on each message (the round)

Job `fetch_mail(workspace_id)` on queue `mail`, every 5 minutes (a periodic task enqueueing one
job per account; lock per workspace). Per round at most 20 messages and 25 MB each
(`RFC822.SIZE` read before `FETCH`); larger ones go to `geweigerd` (`too_large`).

1. **Sender.** The `From` must be on the list **and** authenticated: the topmost
   `Authentication-Results` header whose authserv-id equals `trusted_authserv_id` must say
   `dmarc=pass` with `header.from` equal to the From domain. `trusted_authserv_id` is set
   from a **test mail the admin sends** from a listed address: the page shows a one-time code,
   the admin mails it, and Brievie takes the authserv-id of the topmost header of the message
   that carries that code, shows it ("Je mailprovider noemt zich mx.provider.nl") and the admin
   confirms. Never from an arbitrary first message, which a stranger could have sent. A provider that writes no such
   header cannot be used in v1 (B6). Spoofed or unlisted: `geweigerd`, code `sender_unknown`.
2. **Parsing.** The raw message goes to the parser with a new op **`mail`** (stdlib `email` in
   the parser's child, no key, no socket; limits: depth 5, 50 parts, 1 MB headers, 10 s). It
   answers the attachments whose bytes sniff as PDF, JPEG or PNG (the claimed type is ignored),
   at most 10, and nothing else: no body text, no subject, no addresses. So the `courier` never
   decodes MIME itself. No usable attachment: `geweigerd`, `no_attachment`.
3. **Letters.** Each attachment through `create_document_from_file` (`source=mail`,
   `scanned_by=None`, `preset_addressee`, `client_id = uuid5(MAIL_NAMESPACE, workspace +
   message-id hash + part index + sha256)`), so a retry after a crash answers the same letter.
   The upload limits count (`check_upload_limits` per workspace); over them the message stays
   in the inbox for the next round.
4. **Filing.** `UID MOVE` to `Brievie/verwerkt` (or `COPY` plus flag `\Seen` when the server
   lacks `MOVE`; never `EXPUNGE` of anything Brievie did not copy). Brievie never deletes mail.

`MailMessage` rows (workspace model) record per message: account, `uidvalidity`, `uid`,
`message_id_sha256`, state (`imported`, `refused`, `waiting`), code, document ids, times. No
subject, no address, no name. Purged after 30 days, as `ScanFile`. Logs: codes, counts,
document ids.

The account page lists the last 50 refused messages as time plus code in words ("Afzender niet
toegestaan", "Geen pdf of foto in de mail"), never the sender: the mailbox itself shows who.

### 9.4 Server OCR as the default without an iPhone

Nothing new to build in the pipeline: every server path (browser upload, scan folder, mail)
already gives the original to `prepare`, which renders through the parser and OCRs with
Tesseract. What changes:

- The setup and the Inbox's empty state name the three ways in for someone without the app:
  "Geen iPhone? Sleep een pdf hierheen, laat je scanner in de scanmap opslaan, of stuur de brief
  door naar post@familie.nl." (each line only when that way is set up).
- `Document.source` `mail` shows as "Via mail" on the letter (the label exists).
- **Synology.** On a kernel without seccomp filters the parser refuses (O3), so mail intake
  works there no better than upload: messages stay in the inbox, the account page shows the
  parser sentence from E1, and nothing is moved to `geweigerd`. This design does not reopen
  O3. Mail intake should not be offered to Synology users until the parser fix of E1 exists
  (B8).
- OCR quality on real Dutch letters is not measured. Validation (S 20) asks 5–10 users for real
  letters before mail intake is promoted.

## 10. Forwarding a letter as an e-mail

A member who may read a letter chooses "Doorsturen per mail" on its page:

- **To:** a fixed recipient (`MailRecipient`: name and address, set by an admin, e.g.
  "Boekhouding – inbox@moneybird.nl") or, where the workspace allows it, a typed address (B7:
  allowed by default in Thuis, off in Zakelijk; switch `forward_free_address`).
- **Note:** optional, at most 500 characters, BSN-masked before it is stored or sent.
- **Mail:** from the workspace's `from_address` over its SMTP server (`send_on`); subject
  "Brief van {afzender} ({datum})" (or the own document's title); body the note and "Doorgestuurd
  met Brievie door {naam lid}."; one attachment, the original or the generated PDF. Over 20 MB:
  409 `too_large_for_mail`. Before sending the dialog says: "De brief gaat als bijlage naar
  inbox@moneybird.nl. Een BSN op de pagina's is dan te lezen voor wie de mail krijgt."
- Delivered as an `OutboundDelivery` of kind `mail` (retries, S 5.5). `recipient` stores the
  fixed recipient's id, or for a typed address the address itself sealed with the workspace key
  (needed for retries) and its domain in clear for the history line; both go with the row's
  30-day purge after `sent` or `gave_up`.
- History event `forwarded` on the letter ("Doorgestuurd naar Boekhouding" / "Doorgestuurd naar
  een adres bij gmail.com", actor the member). Audit `document_forwarded` (document id,
  `recipient`: `fixed` or `typed`). Limit: 20 forwards per member per hour, 100 per workspace.
- Web session only in v1; the app comes later with its own design.

## 11. Data model (summary)

| Table | App | Key fields | Notes |
|---|---|---|---|
| `integrations_integration` | integrations | kind, name, address, consented_address, sealed_secret, plain_http, ca_pem, owner_id, state, failure_code, options | admin only |
| `integrations_outboundconsentevent` | integrations | integration_id, kind, address, granted (bool), actor_id, notice_version | REVOKE UPDATE/DELETE |
| `integrations_outbounddelivery` | integrations | integration_id (null for mail), document_id, kind, state, attempts, next_attempt_at, failure_code, remote_id, started_by_id, recipient_id, sealed_recipient, recipient_domain | letter's policies; purge with the letter; 30 days after done |
| `mail_mailaccount` | mail | hosts, ports, username, sealed_password, intake_on, send_on, from_address, trusted_authserv_id, plain, state | consent via `OutboundConsentEvent` kind `mail` |
| `mail_mailsender` | mail | address, person_id | ≤100 |
| `mail_mailrecipient` | mail | name, address | ≤50 |
| `mail_mailmessage` | mail | account_id, uidvalidity, uid, message_id_sha256, state, code | 30 days |
| `workspaces_workspacesettings` | workspaces | + `forward_free_address` (default by kind) | audited as a setting |

New strings: `Document.Source` none (has `mail`); `DocumentEvent.Origin` + `mail`;
`DocumentEvent.Kind` + `sent_to`, `forwarded`; rule action + `send_to`; audit codes +
`integration_created`, `integration_changed` (value `setting`), `integration_deleted`,
`integration_consent_given`, `mail_account_changed`, `document_forwarded` (`recipient`),
`document_sent` (`integration_kind`), and `rule_run` + value `count`. Target kind +
`integration` (id only, not in `NAMED_TARGETS`).

## 12. API sketch (additive, `/api/v1`)

All admin endpoints `auth=session_auth`, closed on the public route, listed in
`test_access_gate.py`'s closed operations. The member endpoints: `sendDocument` and
`forwardDocument` are web session only and **closed on the public route** (they send a letter
away; as `uploadDocumentFile` and `downloadDocumentOriginal`); `listDocumentDeliveries` and
`listMailRecipients` are reads with the default auth and follow the public route's normal rules
(open to the app, to the web only with `BRIEVIE_PUBLIC_WEB` and a passed second step).

| Operation | Method, path | Who | Note |
|---|---|---|---|
| `listIntegrations` | GET `/workspaces/{id}/integrations` | admin | no secret; `has_secret: bool` |
| `previewIntegration` | POST `…/integrations/preview` | admin | the notice for an address; stores nothing |
| `createIntegration` | POST `…/integrations` | admin | needs `consent_address` = previewed address; webhook answers its secret once (`no-store`) |
| `updateIntegration` | PATCH `…/integrations/{iid}` | admin | address change needs consent again and a new secret |
| `renewWebhookSecret` | POST `…/integrations/{iid}/renew-secret` | admin | `no-store` |
| `testIntegration` | POST `…/integrations/{iid}/test` | admin | rate 10/hour |
| `deleteIntegration` | DELETE `…/integrations/{iid}` | admin | waiting deliveries `skipped` |
| `sendDocument` | POST `…/documents/{did}/send` `{integration_id, private_confirmed}` | member who reads it | session only; 409 `document_private_needs_confirm` |
| `listDocumentDeliveries` | GET `…/documents/{did}/deliveries` | readers | state, kind, when, integration name |
| `getMailAccount` / `updateMailAccount` / `testMailAccount` | GET/PUT/POST `…/mail-account` | admin | password write-only |
| `listMailSenders` / `setMailSenders` | GET/PUT `…/mail-account/senders` | admin | |
| `listMailRecipients` / `setMailRecipients` | GET/PUT `…/mail-recipients` | read: members; write: admin | |
| `listMailRefusals` | GET `…/mail-account/refusals` | admin | time + code |
| `forwardDocument` | POST `…/documents/{did}/forward` `{recipient_id \| address, note}` | member who reads it | session only |
| `runRuleOnDocuments` | POST `…/rules/{rid}/run-on-documents` | admin | S 8.2 |

`RuleActionSchema` gains `integration_id: UUID | None = None`. `DocumentSummaryOut` is not
changed; the letter page reads `listDocumentDeliveries`.

## 13. UI sketch

**Web, Instellingen → "Koppelingen"** (admins): a list ("Paperless thuis – werkt, laatst
gelukt 9 dec 10:15"), "Koppeling toevoegen" with two choices: *Paperless* ("Bewaar je brieven
ook in Paperless") and *Webhook* ("Laat een ander systeem weten dat er een brief is"). The form:
address, token (Paperless), the http tick with its warning, then the notice in a dialog
with "Ik ga akkoord" (S 5.3); after saving a webhook, its secret once with "Kopieer" and "Je ziet dit geheim maar één
keer."

**Instellingen → "Mail"** (admins): account fields, "Verbinding testen", the authserv-id
confirmation, the sender list with a person picker per line, fixed recipients, the refusals
list, and the switch "Leden mogen een eigen adres typen bij doorsturen".

**Letter page**: menu items "Naar Paperless" (one per active Paperless integration) and
"Doorsturen per mail"; a line "In Paperless · bekijken" or "Versturen mislukt: Paperless
weigert de sleutel" from the deliveries.

**Automatisering**: the action "Stuur naar …" (pick an integration) in automatic rules, and
the ticks plus "Toepassen op N gekozen brieven" under the test result.

**Archief / export**: no new screen; the export's LEESMIJ and the Mensen page name the CSV and
originals.

**iOS**: nothing in v1. The app shows `sent_to` and `forwarded` history lines as text (they
come as strings). Forwarding from the phone is a later design.

## 14. Security and privacy

What leaves, per kind:

| Way out | Leaves | Never | Who decides |
|---|---|---|---|
| Paperless | the file (BSN readable on images), sender, date, type, label names | summary, text, tasks, persons, private letters by rule | admin consents per address; member per letter or a rule on confirm |
| Webhook | ids, link, time | any content | admin per address; rule |
| Forward | the file, sender and date in the subject, the member's masked note | other letters | the member, per letter |
| IMAP | the mailbox password to the provider | — | admin |
| Export | everything the reader may read, unencrypted after download | others' private post | the member or admin |

Abuse cases and answers:

- *An admin points an integration at `127.0.0.1:8443`, the container's address, or
  `169.254.169.254`.* Refused by S 5.2 before any connection; code `refused_address`.
- *DNS rebinding after the check.* The connection uses the judged address.
- *A webhook receiver answers with a redirect or a huge body.* No redirect is followed; 64 KiB
  read, nothing shown.
- *A workspace admin in a later hosted variant scans the LAN with "Verbinding testen".* Answers
  only say "niet bereikbaar / weigert / werkt"; 10 tests per hour; a server setting
  `BRIEVIE_OUTBOUND_PRIVATE` (default `true`) lets a hoster refuse private ranges.
- *Someone mails a crafted PDF or a MIME bomb.* Only listed, DMARC-passing senders are parsed;
  parsing is in the parser (no key, no socket, limits); the file then takes the upload's path.
- *A stranger sends the first mail with a fake `Authentication-Results` header, hoping it
  sets the trusted id.* The id comes only from the admin's test mail with its one-time code,
  and only the topmost header counts (a provider that adds its own header puts it on top).
  A provider that adds none cannot be used (B6).
- *A listed sender's mailbox is taken over.* Their mails become letters for their own person;
  nothing is sent back, nothing is executed. Same risk as a scan folder share.
- *A member forwards the whole archive.* They can already download it; 20 per hour, every one in
  the letter's history and the audit log.
- *A stolen device token.* Forward and send are web session only in v1.
- *A rule sends private or department post to a shared Paperless.* Private: never by rule.
  Department post: only what the owner admin may read; the notice says everyone in Paperless
  sees it. An admin who wants department separation in Paperless needs Paperless's own
  permissions; Brievie cannot set them (`post_document` takes no owner).
- *The token leaks through a back-up.* Sealed with the workspace key, like the AI key.
- *Logs.* Codes, counts, ids; never an address of a mailbox, a recipient, a subject, a URL path
  or a response body. The integration's host is shown to admins in the web only.

Audit: every create, change, delete, consent, mail-account change, forward and member send
(rule sends are in the letter's history, not one audit row each).

## 15. Failure modes and codes

Delivery `failure_code` (shown in words): `refused_address`, `redirected`, `unreachable`,
`timeout`, `tls_failed`, `unauthorized`, `forbidden`, `server_error`, `rate_limited`,
`too_large`, `queue_full`, `no_longer_allowed`, `paperless_duplicate`, `paperless_forbidden`,
`paperless_consume_failed`, `smtp_refused`.

Mail `code`: `sender_unknown`, `no_attachment`, `too_large`, `parser_unavailable` (message left
in the inbox), `file_refused` (the attachment failed `check_file`), `sign_in_failed`,
`folder_failed`.

API errors (all `ApiError`, Dutch plus English): `integration_not_found`, `consent_required`,
`address_invalid`, `address_refused` ("Dit adres mag Brievie niet gebruiken."),
`integrations_max`, `integration_paused`, `document_private_needs_confirm`,
`too_large_for_mail`, `forward_address_not_allowed`, `mail_account_missing`,
`forward_limit` (429), `too_many_documents`, `rule_inactive`, `rule_not_found`.

## 16. Dependencies

No new Python or npm package. Used from the standard library: `imaplib`, `smtplib`, `email`
(only in the parser), `hmac`, `hashlib`, `ssl`, `ipaddress`, `socket`. `httpx` exists.
**`httpcore`** is already installed (httpx depends on it) but becomes a direct import for the
pinned transport: DECISIONS line and an explicit pin in `pyproject.toml`. CI-only images (S 17):
`ghcr.io/paperless-ngx/paperless-ngx` and Redis for the Paperless proof, a test mail server
(GreenMail or Dovecot plus Postfix, builder's choice) for the mail proof; each gets a DECISIONS
line with its pinned digest.

## 17. Tests and proofs

Unit (pytest, CI `backend-tests`):

- `judge_address` table: every refused range, IPv4-mapped/6to4/Teredo, numeric hosts, own
  interface addresses, private allowed, CGNAT allowed, http only with tick and private.
- Signature: a known vector; time window.
- Consent: `configure` is the only writer (grep test as for AI); `OutboundConsentEvent` UPDATE
  and DELETE refused as `brievie_app`; changed address needs consent and drops the secret.
- Secrets: never in any response schema (`test_openapi_contract` style scan for `token`,
  `password`, `secret` outputs), never in logs (caplog), AAD bound (open with another address
  fails).
- Deliveries: built at send time; private, trashed, unseen letter `skipped`; owner demoted →
  paused; retries only for healable codes; no transaction open during the call (a fake client
  that asserts `connection.in_atomic_block` is false).
- Rules: `send_to` only automatic; ignored on `processed`; private skipped;
  `runRuleOnDocuments` filters unseen ids (leak test as the starter).
- Mail: DMARC header parsing (topmost from the trusted id only; a forged lower header ignored);
  allow-list; idempotent `client_id`; refusal codes; no subject or address in rows or logs.
- Parser op `mail`: malformed MIME, depth, part count, header size, encoded words, a part that
  claims PDF but is HTML (dropped).
- Export v3: schema validation of a written ZIP; original sha checked; CSV formula escaping;
  version-2 keys present.
- Access gate, audit closed list, i18n catalogues for every new string, leak suite additions
  (`test_leak_deliveries`, `test_leak_mail`).

CI jobs (Docker, never on the owner's Mac):

- **`outbound-pin`**: proves the pinned-IP transport with TLS SNI against a local HTTPS server
  with a certificate for a name resolving elsewhere (Task 3 gate).
- **`paperless-proof`**: paperless-ngx plus Redis; push a letter, poll the task, read the
  document's title, correspondent, tags; push the same file again (duplicate answer); a wrong
  token (401); records the API facts S 7.2 marks unverified.
- **`mail-proof`**: test IMAP/SMTP server; a listed sender with a DMARC-pass header added by the
  test server's own authserv-id, an unlisted one, a forged header; the message lands in the
  right folder; a forward arrives with the attachment.
- **`one-stack`** gains: `courier` runs as uid 10008, in the right groups, and holds no scan gid.

## 18. Rollout

Migrations for the two new apps and the settings field; `deploy/brievie/ids` + uid 10008;
s6 service `courier` in the user bundle; `COMPOSE_REVISION` unchanged (no compose change).
Everything is off until an admin configures it; an install that never does sees one more idle
process. Strings in `nl` and `en`. SELFHOST gets "Koppelingen" and "Mail" sections (the
Synology caveat of S 9.4 in it). GLOSSARY lines (S 21).

## 19. Build order (each slice ships alone)

| # | Slice | Size | Depends |
|---|---|---|---|
| 1 | Export v3: originals, schema, CSV, ids | S | – |
| 2 | Rule on chosen letters (`runRuleOnDocuments`, ticks in the test result) | S | – |
| 3 | Outbound base: `courier`, `apps.common.outbound`, `outbound-pin` proof, consent and delivery tables (no UI) | M | – |
| 4 | Webhook integration + rule action `send_to` + Koppelingen page | M | 3 |
| 5 | Paperless integration + letter button + `paperless-proof` | M | 3, 4 for rules |
| 6 | Mail account (SMTP) + forwarding + fixed recipients | M | 3 |
| 7 | Mail intake (IMAP, parser op `mail`, senders, refusals) + `mail-proof` | L | 6 |
| 8 | Later, when asked: recipient mapping (`post+finance@`), OAuth2 for Microsoft, MijnOverheid notifications, Archief multi-select, iOS | – | – |

Slices 1 and 2 need no new process and can start now. Slice 7 should wait for the validation
of S 20 and for B8.

## 20. Validate before building (5–10 real users)

- **Mail intake:** do households really forward PDFs to one address, and from which providers
  (how many on Microsoft accounts, which B5 would exclude)? Does their provider write an
  `Authentication-Results` header with DMARC? Ten real letters each through Tesseract.
- **Paperless:** how many target users run Paperless at all, and do they want tags per label or
  one tag? (The research: Paperless users are not the main group.)
- **Webhook:** which ticket systems (TOPdesk, Zendesk, Freshdesk, n8n) do the first offices use,
  and is id plus link enough for them?
- **Forward:** which accounting inboxes (Moneybird, Jortt, e-Boekhouden) and do they accept a
  scanned PDF from an unknown sender?

## 21. Proposed DECISIONS and GLOSSARY lines (added by the builder of each slice)

DECISIONS: "2026-12: the in/out layer" with the rulings S 5.1 (courier), S 5.2 (guard), S 5.4
(AAD prefixes), S 5.6 (who a call runs as), S 7.3 (payload), S 9.3 (DMARC check), the httpcore
pin and the CI images.

GLOSSARY (code table): koppeling = integration (`Integration`); levering = delivery
(`OutboundDelivery`); mailaccount = mail account (`MailAccount`); toegestane afzender = mail
sender (`MailSender`); vaste ontvanger = mail recipient (`MailRecipient`); doorsturen = forward
(`forwardDocument`); versturen naar = send to (`send_to`). English in the interface:
Koppelingen = Connections; Doorsturen per mail = Forward by email; Naar Paperless = Send to
Paperless; Via mail = By email; Toegestane afzenders = Allowed senders.

## 22. What not to build

- An importer from Paperless or anything else (the research: "geen eigen importer van
  Paperless").
- Two-way sync with Paperless (who wins a title change?).
- Inbound SMTP or an MX record on a home server (IN S 4).
- A letter made from a mail's HTML body (a large parse surface for little value).
- A free workflow engine of webhooks (events per task, per status change); rules plus one event
  are enough until an office asks.
- Content in the webhook, also "just the sender".
- Redacting the BSN on page images; it needs word boxes for app scans that the server does not
  have. Said in every notice instead.
- Archief multi-select in v1.
- Per-member integrations (each member their own Paperless); the admin's consent is the model.

## 23. What could not be verified

- The Paperless API is read from the docs on `main`, not a released 3.x, and the name filters,
  rights to create tags/correspondents and the duplicate answer are unverified (CI proof).
- Microsoft and Google IMAP sign-in rules (from memory).
- Whether an httpcore network backend can pin the IP while keeping SNI in the pinned versions.
- The memory cost of a ninth process on a small NAS (estimate 70–90 MB, not measured).
- Tesseract on real letters; the parser on Synology (refuses, O3).
- The report "Brievie in een bestaande organisatie" itself (only its memory note was read).

## Besluiten voor Stijn

- **B1.** Uitgaand verkeer en mail ophalen in een eigen proces `courier` (eigen uid, geen
  scanmap). Advies: **ja**. Kost als het fout is: ongeveer 70–90 MB extra geheugen op een kleine
  NAS (niet gemeten); het alternatief (in `intake`) geeft dat proces netwerk naar door de
  beheerder getypte adressen naast de scanmap.
- **B2.** Paperless en doorsturen krijgen het bestand zelf, met het BSN leesbaar op de
  pagina's; de toestemmingstekst zegt dat. Advies: **ja**. Kost als het fout is: zonder dit
  geen bruikbare brug; met dit belandt een BSN bij Paperless of de ontvanger.
- **B3.** De webhook stuurt alleen id's en een link, geen afzender, soort of termijn; routeren
  doe je met een regel per afdeling. Advies: **ja**. Kost als het fout is: een ticketsysteem
  heeft een klik extra; later toevoegen kan, weghalen niet.
- **B4.** Een regel stuurt alleen als een mens de brief heeft bevestigd: niet bij binnenkomst,
  niet na een bevestiging door de autopilot, en nooit een privébrief. Advies: **ja**. Kost als
  het fout is: een ticket komt pas na het nakijken, niet bij aankomst; met de autopilot aan gaat
  er via een regel niets automatisch weg.
- **B5.** Mail ophalen in v1 alleen met wachtwoord of app-wachtwoord, zonder OAuth2. Advies:
  **ja**. Kost als het fout is: kantoren op Microsoft 365 (en Outlook.com) kunnen het niet
  gebruiken tot OAuth2 er is.
- **B6.** Mail telt alleen van toegestane afzenders met `dmarc=pass` van je eigen
  mailprovider. Advies: **ja**. Kost als het fout is: een provider zonder die kopregel werkt
  niet, en een afzender die vaak wisselt moet steeds op de lijst.
- **B7.** Doorsturen naar een zelf getypt adres: aan in Thuis, uit in Zakelijk (daar alleen
  vaste ontvangers). Advies: **ja**. Kost als het fout is: een kantoor moet eerst een vaste
  ontvanger maken.
- **B8.** Mail-inname niet aanbieden op Synology zolang de parser daar weigert (O3 blijft
  staan); eerst het parserontwerp van E1. Advies: **ja**. Kost als het fout is: Synology-
  gebruikers wachten langer op mail-inname.
- **B9.** Naar Paperless gaan bestand, titel, datum, afzender, soort en labels (plus het label
  "brievie"); geen samenvatting, taken of personen. Advies: **ja**. Kost als het fout is:
  wie in Paperless zoekt op "voor wie" vindt het niet.
- **B10.** Volgorde: export v3 en regel-op-selectie eerst (klein, nu te bouwen), mail-inname als
  laatste en pas na gesprekken met 5–10 gebruikers. Advies: **ja**. Kost als het fout is: de
  grootste wens (mail) komt het laatst.
- **B11.** De export bevat voortaan ook het originele bestand. Advies: **ja**. Kost als het fout
  is: een export van uploads wordt tot ongeveer anderhalf keer zo groot.
- **B12.** Zonder https alleen naar je eigen netwerk, met een vinkje en een waarschuwing.
  Advies: **ja**. Kost als het fout is: een Paperless zonder certificaat op het LAN vraagt dat
  vinkje; zonder vinkje zou het token onversleuteld over het netwerk gaan.
- **B13.** In v1 bepaalt het afzenderadres voor wie de brief is (Jan stuurt door van zijn eigen
  adres, dus is het Jans post); een eigen ontvangstadres per persoon of afdeling
  (`post+finance@`) komt in v2. Advies: **ja**. Kost als het fout is: een kantoor dat post per
  afdelingsadres binnenkrijgt, moet in v1 zelf de afdeling kiezen ("Zonder naam").
