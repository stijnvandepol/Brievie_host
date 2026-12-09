# Brievie Lokaal: one person, only the iPhone app, no server

Status: design, 2026-12-09. Owner's wording (D B9, now answered with reading **a**):
"voor Brievie alleen in de app bedoel ik één user, enkel inscannen, zonder AI etc., maar
gewoon alles lokaal binnen de app, zonder serververbinding."

This design adds a second way to use the iPhone app: **Lokaal**. One person scans letters,
keeps them, finds them again, puts labels on them and sets a reminder date by hand. Everything
stays on the phone. The app makes no network connection in this mode and calls no AI service.
Later the person can move the whole archive to a Brievie server.

Read with: `docs/SPEC.md` sections 11, 12, 14, 18, 19; the identity and NAS design (draft PR
#116, `2026-12-09-identiteit-nas-installatie-design.md`, B9, reading a: "XL"); the export and
intake design (draft PR #115, `2026-12-09-export-integratie-inname-design.md`, section 6, the
open export version 3). Neither of those two files is on `feat/one-container` yet, so they are
cited by PR, not linked. The iOS code was read in `Brievie_ios` at `82b9a9a`.

## 1. Intent and why

- **Try Brievie without a server.** Today the app does nothing until it is paired. A person who
  wants to know whether Brievie helps must first install Docker on a NAS. Lokaal lets them scan
  their first letter within a minute of installing the app.
- **Never a server, on purpose.** Some people want a private archive of their own post and
  nothing more: no household, no NAS, no account, no AI. For them the phone is enough.
- **A cheap, honest door into the paid and the server product.** The same archive moves to a
  server when the person wants sharing, the web, AI or a second reader.
- **The research supports a small form.** Lees Simpel (free, 38,000 users) already explains
  letters with AI; generic scan apps cost about EUR 24 a year (research report "Wat Paperless
  mist voor Brievie", household notes). Lokaal does not compete on explanation. It competes on
  "my post, findable, with a reminder, and nobody else has it".

Why this is now an L and not the XL of D B9: D priced reading a as "the pipeline, rules,
terms and tasks a second time in Swift". The owner's own words remove most of that: no AI,
one user, scan-and-keep. What remains is a local store, a search, labels, a hand-set date and
an export. Section 6 lists exactly what is ported and what is not.

## 2. Goals, non-goals, anti-goals

**Goals**

- G1. First launch asks one question: on this iPhone only, or with a Brievie server.
- G2. Lokaal v1: scan, pages and recognised text kept on the phone, a list, a reader, search,
  labels, a reminder date set by hand with a local notification, a trash, Face ID lock.
- G3. Every byte stays on the phone unless the person exports or moves it. Lokaal makes no
  network request until the person starts the move to a server (proved by a test, section 14).
- G4. A full export to Files in the open export format (version 3 of PR #115), so the person
  owns their data and can read it without Brievie.
- G5. A one-way move to a server later, letter by letter, with ids, dates, labels and tasks,
  where the phone keeps each letter until the server has confirmed it.

**Non-goals (this round)**

- Sync between devices, iCloud sync, an iPad sharing the same archive.
- More than one person, people (`Person`), addressees, private letters, meekijkers.
- AI of any kind: no cloud service, no own key, no Apple on-device model (section 6.3).
- Rules (the engine), name matching, duplicates, the Inbox states, "Mijn taken".
- Server to phone (taking an export from a server into Lokaal).
- A share extension or PDF import in v1 (later slice L9).
- Android.

**Anti-goals** (failure even if it runs)

- Any network request from Lokaal mode before the person starts the move, including
  analytics, crash reporting or a "check for updates" call.
- A letter that is lost because the app was updated, a migration failed, or the person moved
  to a server and something went wrong halfway.
- Unpairing, a server revocation or the first-launch clear removing a local archive.
- A local letter that can never move to a server because it breaks a server limit.
- Text from a letter on the lock screen, in Spotlight, in a log line or in a crash report.

## 3. Constraints

From host `CLAUDE.md` (the ones that reach this design):

- API under `/api/v1`, additive only; typed schemas, camelCase `operation_id`; every non-2xx
  an `ApiError` with a Dutch sentence; nullable fields primitives only with defaults; no
  `anyOf`. Thin endpoints, one service function in `transaction.atomic`.
- Text is BSN-masked with `apps.common.privacy` before it is stored, logged or sent to AI;
  files are sealed before they touch disk. The import endpoint (section 9) obeys both.
- No document content, tokens or BSNs in logs. No new dependency without a DECISIONS line.
- Every workspace table is a `WorkspaceModel` with RLS. The import adds no table.

From `Brievie_ios/CLAUDE.md`:

- Swift 6, strict concurrency; no `!`; SwiftLint strict; views dumb, logic in `@Observable`
  models testable without a screen; strings only through the string catalogues (Dutch B1).
- `BrievieCore` compiles for macOS (`make test` is `swift test` on macOS). The new local
  package must too.
- A deadline is a `CalendarDate`, never a `Date`.
- No new dependency without a line in `Brievie_ios/docs/DECISIONS.md`.

SPEC lines this design **changes** (one owner decision, B1): SPEC 11 "Houd de app daarom dun:
de logica zit op de server"; SPEC 11 "geen documenten in de iCloud-back-up" (it stays true for
server mode, not for Lokaal, see B3); SPEC 10 "Alles draait standaard op de server van de
gebruiker"; `Brievie_ios/CLAUDE.md` "Native SwiftUI app that pairs with a self-hosted Brievie
server". The amendment text is in section 18.

## 4. What exists (read in the code)

**iOS (`Brievie_ios` at `82b9a9a`, package `Packages/BrievieKit`)**

- `BrievieScan`: `DocumentScannerView` (VisionKit), `PhotoImportView`, `PageProcessor`
  (turns a page upright), `VisionTextRecognizer` (Apple Vision, accurate, Dutch, one
  recognition at a time), `PageImageEncoder` (JPEG, long edge 2400 px, quality 0.7). **Fully
  reusable**: no server in it.
- `FeatureDocuments/ScanFlowModel` takes `any UploadQueue` (`BrievieCore/Upload/UploadQueue.swift`)
  and calls only `enqueue(pages:workspaceID:document:)` when saving. The scan screens are
  therefore reusable if the local archive can stand where the queue stands (section 7.3).
- `BrievieCore/App/AppModel`: states `.unpaired(notice:)`, `.locked`, `.ready(ServerConnection)`;
  Face ID through `DeviceAuthenticator`/`LocalAuthenticator`; the no-passcode warning; the
  first-launch clear (`hasLaunchedBefore` in `UserDefaults`); `finishForgetting` for unpair and
  revoke. `PrivacyCoverWindow` (app target) covers the app switcher snapshot.
- `BrievieCore/Reminders`: `ReminderPlanner` (pure; two notices per task at 09:00, 64 limit,
  catch-ups), `UserNotificationsReminderCenter`, `ReminderSettings`. The planner takes
  `ReminderTask(workspaceID:task: WorkspaceTask)`. **Reusable** with a local task mapped to
  `WorkspaceTask` and a fixed local "workspace" id.
- `BrievieCore/Documents/DocumentServer` (about 40 methods: persons, suggestions, duplicates,
  assignment, private, "Mijn taken"...) behind the concrete `WorkspaceDocuments`, whose
  `perform` walks the pairing's URLs with a token and trust. **Not reused** for Lokaal: a local
  conformer would have to fake a multi-user server (that is the XL path). Section 7.1.
- `Upload/UploadQueueStore`: one directory per scan, `item.json` + `body.multipart`, excluded
  from backup, `completeUntilFirstUserAuthentication`. `UploadLimits.server`: 30 pages, 32 MiB,
  20,000 code points of text per page. The background upload (`BackgroundUploadTransport`,
  `UploadPolicy` retries, 429 waits) is **reusable for the move** (section 9).
- Storage today: no SwiftData anywhere (iOS DECISIONS "Upload queue": files instead of
  SwiftData, "reconsider for the document cache"). Secrets in the Keychain,
  `afterFirstUnlockThisDeviceOnly`. `PrivacyInfo.xcprivacy`: no tracking, no collected data,
  only `UserDefaults` `CA92.1`.
- CI (`.github/workflows/ci.yml`): `macos-26`, Xcode 26.6 pinned: `make lint`, `make coverage`
  (all `BrievieKit` tests on macOS), `make check-project`, a simulator build, and the Keychain
  tests hosted in the app on the simulator (`make test-keychain`). No UI tests run in CI.
- Parity pattern: `Tests/Fixtures/pairing_proof_v1.json` is a byte copy of the host's
  `backend/tests/fixtures/pairing_proof_v1.json`, its SHA-256 pinned in a test.

**Host (`feat/one-container`, `3bc2da2`)**

- `apps.common.privacy`: `find_bsns`, `mask_bsns`, `holds_bsn` (elfproef, separators, label
  windows, UUIDs skipped); about 150 lines, linear-time regexes.
- `apps.pipeline.validation`: `dates_in`, `amounts_in` (Dutch dates and amounts) and
  `apps.pipeline.autopilot`: `mentions_term`, `term_phrase` (term words, "binnen 14 dagen").
  Pure functions.
- `apps.documents.intake.create_document_from_upload` stores the letter and calls
  `defer_processing`: the pipeline (AI when the workspace has it on) runs on every upload; a
  repeat with other pages answers 409 `document_conflict` (`existing_or_conflict`).
- `apps.tasks.letter_state` derives a letter's status (`handled` among them); it is never
  stored. `apps.documents.organise` is the only writer of a document's labels.
  `apps.documents.reminders` makes an own document's `expiry` task with deadline `expires_on`.
- `apps.rules.engine` (358 lines) + `apps.common.text` (167): pure, no Django.
- `apps.documents.export`: export version 2 (`EXPORT_VERSION = 2`): PDF per document under
  `documents/<year>/`, pages under `pagina's/<id>/`, `brievie-export.json` (id, kind, title,
  status, source, sender, document_type, letter_date, expires_on, retain_until, summary,
  summary_by_ai, ocr_text, created_at, people, labels by name, tasks, history, pdf, original),
  `LEESMIJ.txt`. PR #115 section 6 makes it version 3 (originals, a JSON Schema, a CSV index,
  `label_refs`, task ids).
- `createDocument` (`apps/documents/api.py`) → `intake.create_document_from_upload`: multipart
  `metadata` (`UploadMetadataIn`: `client_id`, pages, optional `kind`, `title`,
  `document_type`, `document_date`, `label_ids`, `expires_on`, `remind_days`, `retain_until`,
  `private`) plus one JPEG per page; idempotent on `client_id`; queues processing (AI when on),
  so a letter ends in the Inbox as "Controleren"; 60 uploads per member per 10 minutes.
- `rules/nl/*.yaml` named in SPEC 10: **not found** in the repository. Nothing is ported from it.

## 5. The product in one page

- First launch: "Hoe wil je Brievie gebruiken?" with two cards (section 11.1). Lokaal starts at
  once: no account, no server, no question about AI.
- The Lokaal app has two tabs: **Brieven** (list, search, labels as a filter) and
  **Instellingen** (labels, meldingen, kopie maken, overstappen, about). The big scan button
  sits on Brieven.
- A letter has: pages, the recognised text, a title (proposed from the first line of the letter,
  editable), optionally a sender and a date by hand, labels, at most a few reminders
  ("Herinner me op ..."), a status "Afgehandeld" yes/no, and a note.
- Lokaal does not tell what a letter means and does not decide anything. From slice L7 it may
  point at dates, amounts and term words it finds in the text, as tappable hints; the person
  chooses.

## 6. "Zonder AI": what runs on the phone

### 6.1 Allowed: Apple's on-device text recognition

Apple Vision (`VisionTextRecognizer`) is OCR that runs on the phone; the image does not leave
it. It is not an AI service in the sense of SPEC 10 or `AISettings`: no data leaves, no model
interprets the letter, the output is the letter's own text. It is already how every scan is
read today. **Mijn keuze**: allowed, and the app says so in plain words ("Brievie leest de
tekst op je iPhone. Er gaat niets naar internet.").

### 6.2 Possible without a model (rules on the recognised text)

| What | How | Ported from | Slice |
|---|---|---|---|
| BSN masking | regex + elfproef | `apps.common.privacy.find_bsns`, `mask_bsns` | L2 (v1) |
| Title proposal | first non-empty line of the letterhead | `apps.rules.engine.letterhead` (8 lines, 400 chars) | L2 (v1) |
| Dates in the letter | regex, Dutch month names | `apps.pipeline.validation.dates_in` | L7 |
| Amounts | regex, Dutch decimal comma | `validation.amounts_in` | L7 |
| "Noemt een termijn" | term words, "binnen 14 dagen" | `autopilot.mentions_term`, `term_phrase` | L7 |
| IBAN | mod-97 check | new (SPEC 10 step 6 names it; no host function found) | L7 |

How hints show (L7): under the text, "Gevonden in deze brief" with chips: "12 januari 2027",
"EUR 84,50", "NL91 ABNA 0417 1643 00" (copy), and a line "Deze brief noemt een termijn:
'binnen zes weken na de dagtekening'". A date chip opens "Herinner me op ..." with the date
filled in; the reminder records `deadline_source = in_document` and the quote. Nothing is set
without a tap. Relative terms are not computed (the server does not compute them either,
SPEC 10 "Grenzen, eerlijk").

### 6.3 Left out

- A plain-language explanation, a summary, a document type guess, a sender guess beyond the
  first line, task proposals: these need a model. Left out.
- **Apple's on-device model (Foundation Models, iOS 26)**: technically no data leaves the
  phone, but the owner said "zonder AI"; it needs recent hardware and Dutch support was not
  verified. Not now; a later owner decision.
- The rules engine. A port is cheap in code (engine plus `apps.common.text`, about 525 lines of
  pure Python, a Swift port M with shared vectors), but a rule needs a rule builder on the
  phone, and one person with a few hundred letters puts labels on by hand. Not built. The
  engine stays pure on the host, so a port stays possible.
- Name matching, persons, duplicates (a person scanning twice sees both in the list), the AI
  autopilot, the Dutch rules YAML (not in the repository).

## 7. iOS architecture

### 7.1 Two modes, one app, separate code paths

**Mijn keuze**: Lokaal gets its own two targets in `Packages/BrievieKit`, and does not pretend
to be a server.

- `BrievieLocal` (new library, depends on `BrievieScan` and `BrievieCore` for `CalendarDate`,
  `UploadLimits` and the reminder planner): the archive store, models, search, the text
  ports, the export writer. No networking code: it never calls `URLSession` or `BrievieAPI`.
  Compiles on macOS; tested by `make test`.
- The move (section 9) lives on the server side of the app: a `LocalMove` type in
  `BrievieCore` reads the archive through a small protocol and writes upload items. It is the
  only code that connects anything from Lokaal to a network, and it runs only after pairing.
- `FeatureLocal` (new library, depends on `BrievieLocal`, `BrievieUI`, `FeatureDocuments` for
  the scan screens and the page viewer): the Lokaal screens and their `@Observable` models.
- `FeatureDocuments`, `DocumentServer`, `WorkspaceDocuments`, pairing and uploads are not
  changed for Lokaal except three seams: `ScanFlowModel` gets a smaller protocol (7.3),
  `AppModel` learns the mode (7.2), and `DeadlineReminders` takes tasks from the archive
  beside the workspaces (8.4).

Why not a `LocalDocumentServer: DocumentServer`: 40 methods of server semantics (Inbox states,
suggestions, persons, assignment, privacy, duplicates) would be faked, every new server
feature would need a local answer, and the screens would show server words that mean nothing
on one phone. Separate screens cost more screens (M) but nothing on the server path.

Reused as is: `BrievieScan` (all), `ScanFlowView`/`ScanFlowModel`, `ZoomablePageImage`,
`PageImageView`, the label colour keys, `AppLock`/`LocalAuthenticator`, `PrivacyCoverWindow`,
`ReminderPlanner`, `UserNotificationsReminderCenter`, `CalendarDate`, `UploadLimits`,
`BackgroundUploadTransport` and `UploadPolicy` (the move).

### 7.2 The mode and the app state

- The truth for "this phone has a local archive" is the archive itself: the file
  `Application Support/Local/archive.json` (`{"format": 1, "created_at": ...}`), written when
  the person picks Lokaal. No new `UserDefaults` key. It travels with the data in a backup, so
  mode and data never disagree.
- `AppModel` lives in `BrievieCore`, which `BrievieLocal` depends on, so `AppModel` sees the
  archive only through a protocol in `BrievieCore`: `LocalArchivePresence` (`health()`,
  `create(now:)`, `removeAll()`). `BrievieLocal`'s `LocalArchiveLocation` conforms; the app
  target wires them. No dependency cycle.
- `AppModel.State` gains `.choosing` (no pairing and no archive: show the choice) and
  `.localReady`. `.locked` stays one state for both modes; unlocking opens `.localReady` when
  the archive exists and no pairing is stored, `.ready(connection)` otherwise.
- Pairing while a local archive exists is only possible through "Overstappen naar een server"
  (section 9). One mode at a time, except during the move.
- **The local archive is outside every forget path**: the first-launch clear (Keychain only),
  `finishForgetting`, unpair (`UploadQueue.removeAll`) and revoke never touch
  `Application Support/Local/`. Tested (section 14).
- Leaving Lokaal without moving: Instellingen, "Alles van deze iPhone wissen", typed
  confirmation "wissen", then back to `.choosing`. This is the only path that deletes the
  archive besides the trash.

### 7.3 Scanning into the archive

Extract from `UploadQueue` a protocol `ScanDestination` with only
`save(pages: [ScannedPage], document: OwnDocumentUpload?) async throws(ScanSaveError) -> UUID`.
`UploadCoordinator` conforms through a small adapter (workspace id bound), `LocalArchive`
conforms directly. `ScanFlowModel` takes `any ScanDestination`. No change in what the server
path does. The local save enforces `UploadLimits.server` (30 pages, 32 MiB of images,
20,000 code points of text per page) so every local letter can later be uploaded.

## 8. Local data

### 8.1 Store

**Mijn keuze: SwiftData** for the records (SPEC 18 already names it for local storage; part of
the SDK, so no dependency; compiles on macOS 15 for `swift test` with an in-memory store), page
images as files beside it. Schema versioned from day one (`VersionedSchema` +
`SchemaMigrationPlan`), every migration with a test that opens a stored fixture of the old
version.

```
LocalLetter   id UUID (stable, becomes the server's client_id), kind letter|document,
              title, sender, documentType (codes of the server's lists, may be ""),
              letterDate CalendarDate?, note, text (BSN-masked, pages joined by "\f"),
              searchText (folded: lower case, no diacritics, BSN removed),
              pageCount, createdAt, updatedAt, handledAt?, trashedAt?,
              expiresOn CalendarDate?, remindDays, retainUntil CalendarDate?,
              labels [LocalLabel],
              reminders [LocalReminder], movedAt? (server confirmed, section 9)
LocalPage     letter, index (1-based), file name, text (masked), width, height
LocalLabel    id UUID, name (unique, case-insensitive), colour key, createdAt
LocalReminder id UUID, letter, type (server task type codes, default "other"),
              description, deadline CalendarDate?, deadlineSource manual|in_document,
              deadlineQuote, status open|done, completedAt?
```

Page files: `Application Support/Local/pages/<letter id>/<n>.jpg`, the same JPEG the server
would receive. Written to a temporary name and renamed; a letter record is saved only after
all its pages are on disk; an orphan directory is removed at start (the upload queue's
pattern).

Search: a SwiftData predicate on `searchText` (every word of the term must occur; terms
folded and BSN-stripped like the host's search rule). For one person this is a scan over a
few MB. **Not verified**: speed with 10,000 letters on an iPhone. Task L0 measures it; above
300 ms the store gets a `LocalSearchIndex` on the system SQLite FTS5 (no package; FTS5
availability in iOS's SQLite **not verified**), behind the same protocol.

### 8.2 Protection on the device

- **Data Protection class `complete`** on `Application Support/Local/` and every file in it,
  including the SwiftData store and its `-wal`/`-shm` files. The files are unreadable while
  the phone is locked. Lokaal has no background work (no uploads, reminders are planned while
  the app is open), so nothing needs them while locked. **Not verified**: that SwiftData's
  store files inherit `complete` from the directory; L0 checks it in a hosted test and, if not,
  sets the attribute after every store open.
- **No app-level encryption key (mijn keuze).** Secrets in this app live in the Keychain as
  `afterFirstUnlockThisDeviceOnly`, which does not travel in a backup. An archive sealed with
  such a key would be unreadable after restoring a backup onto a new phone: the backup would be
  useless. A key that does travel (iCloud Keychain) protects nothing that Data Protection does
  not already protect on the device. So: iOS Data Protection (keys bound to the passcode) plus
  the app lock.
- **App lock always on in Lokaal** (Face ID, passcode fallback, the existing no-passcode
  warning). The privacy cover hides the app switcher snapshot. No text in notifications
  (section 8.4).
- **Not indexed anywhere**: no Spotlight (`CSSearchableItem`), no Siri suggestions, no
  `NSUserActivity` with letter content, no Quick Look previews outside the app, no widget in v1.
- **No logs with content**: `os.Logger` lines carry codes and counts only, as on the server.

### 8.3 BSN on the phone

**Mijn keuze: the phone masks too.** Text is masked with a Swift port of `mask_bsns` before it
is stored, before it is searched for and before it is exported. Why, when the page image still
shows the number: the text is what leaves the app (export to Files, copy, the move to a
server), what gets into a search index and what a future feature would send somewhere. Masking
at the one place text is stored keeps the rule "text is masked" true everywhere, and the
export's `ocr_text` then means the same as the server's. The page images are not masked
(neither are the server's). The port is proved against the host's test vectors (section 14).

### 8.4 Reminders

A reminder is a `LocalReminder` with a date. The existing planner makes the notices (default
three days before and on the day at 09:00, the setting "Eerste melding" shared with server
mode). Notification text is the server mode's neutral text ("Een termijn loopt over 3 dagen
af."); "Toon de afzender in meldingen" works the same. A tap opens the letter after unlock.
"Geldig tot" on an own document makes a reminder of type `expiry` whose deadline is the end
date itself (as the host's `apps.documents.reminders`: deadline `expires_on`), with its first
notice `remindDays` before it instead of the "Eerste melding" setting. The
64-notification limit and the honest footer stay. Calendar (EventKit) is not in v1.

### 8.5 Trash

As on the server: "Naar prullenbak" keeps the letter for 30 days (`TRASH_RETENTION` in
`apps.documents.trash`), out of list and search; "Terugzetten"; "Prullenbak legen" and
"Definitief verwijderen" ask once, naming the count, and remove records and page files. The
purge runs when the app opens. A trashed letter is not exported and not moved.

### 8.6 Backup and "phone lost"

The honest story, shown on the choice card and in Instellingen:

- The letters are on this iPhone. If the iPhone's own backup (iCloud or a computer) is on,
  they are in that backup and come back with a restored phone (B3).
- "Maak een kopie" writes the whole archive to Files (section 10). Brievie reminds the person
  once a month when the last copy is older than 30 days or there is none:
  "Je laatste kopie is van 12 september. Maak een nieuwe kopie, zodat je brieven niet weg
  zijn als je telefoon kwijtraakt."
- Phone lost without backup or copy: the letters are gone. Nobody, not Brievie, has them. The
  choice card says this in one sentence before the first scan.

## 9. Moving to a server (the upgrade path)

**Shape**: one way, phone to server, letter by letter over the existing background upload,
into a new additive endpoint. The phone keeps a letter until the server confirms it.

### 9.1 Why not the existing `createDocument`

Replaying through `createDocument` would queue processing: every letter would run the AI when
the workspace has it on (with external AI, a surprise transfer of hundreds of letters), land
in the Inbox as "Controleren", and drop labels by name, reminders, the handled state and the
original dates. And 60 uploads per 10 minutes makes 500 letters take 85 minutes of 429s.

### 9.2 Host: `importDocument`

`POST /api/v1/workspaces/{workspace_id}/documents/import`, `operation_id="importDocument"`,
device token or session, member role or higher. Multipart like `createDocument`: `metadata`
(JSON, schema `ImportMetadataIn`) and one `page` JPEG per page.

```
ImportMetadataIn
  client_id: UUID                 # the local letter id; repeat = 200 with the same document
  pages: list[PageMetaIn]          # as createDocument (text per page)
  kind: str = "letter"             # letter | document
  title: str = ""                  (max 400)
  sender: str = ""                 (max 200)
  document_type: str = ""          # must be a known code or ""
  letter_date: date | None = None
  note: str = ""                   (max 5000; stored as summary, summary_by_ai false)
  label_names: list[str] = []      (max 30; matched case-insensitively, created when missing)
  tasks: list[ImportTaskIn] = []   (max 20)
  expires_on: date | None = None; remind_days: int = 30; retain_until: date | None = None
  created_at: datetime             # when it was scanned on the phone; must not be in the future
  private: bool = True
ImportTaskIn: type str, description str, deadline date | None = None,
              deadline_source str = "manual", deadline_quote str = "",
              status str = "open", completed_at datetime | None = None
```

Service `apps.intake.imports.import_document` (one `transaction.atomic`): reuse
`create_document_from_upload`'s checks (pages, sizes, JPEG headers, idempotency on
`client_id`), mask text, seal pages, then create the document **reviewed** (`status done`,
source `scan`), labels through `apps.documents.organise` (the only writer of a document's
labels; a missing label is created through `apps.labels.services` with the importer's rights,
and `createLabel` already allows a member), tasks through `apps.tasks.services` (so
`letter_sync` runs; a letter "Afgehandeld" on the phone arrives with every task done, and its
status is then derived as `handled` by `apps.tasks.letter_state`, never stored), private
through the visibility service when `private`, and one history event `imported` with origin
`import` and the phone's `created_at` as a value. No AI, no autopilot, no rules. Duplicate
detection runs as on arrival (it is the system's step). Its own limit: 600 imports per member
per hour (`too_many_imports`, 429 with Retry-After). Exact rules for private without an
addressee to be checked against `apps.documents.visibility` by the builder (not verified
here).

Errors (all `ApiError`): 403 `forbidden` (viewer), 404 `workspace_not_found`,
409 `document_conflict` / `document_trashed` (the existing answers of
`intake.existing_or_conflict` for a repeat with other pages, reused), 413/422 as `createDocument`,
422 `validation_error` (unknown type, future date, too many labels), 429 `too_many_imports`.

New GLOSSARY lines: "overstappen (Lokaal naar server)" = import (`importDocument`);
"Lokaal" = local mode (`BrievieLocal`).

### 9.3 iOS: "Overstappen naar een server"

1. Instellingen, "Overstappen naar een server": explains what moves (all letters except the
   trash, labels, reminders) and that the phone keeps everything until the server has it.
2. Pair as usual (QR). Pick the workspace. Choose "Wie mag deze brieven zien?": "Alleen ik"
   (default, `private: true`) or "Iedereen in <werkruimte>" (B5).
3. The move writes one upload item per letter into the existing queue (body built from the
   archive, `client_id` = local id) and the background session sends them; `UploadPolicy`
   handles retries and 429. Progress: "312 van 480 brieven staan op de server."
4. A 200 or 201 marks the letter `movedAt`. Only when every letter is moved does the app offer
   "Brieven van deze iPhone verwijderen" (asks once). Then the archive is removed and the app
   is in server mode. Until then the app stays in a move state: the local list stays
   readable, scanning goes to the server.
5. A letter the server refuses (422) is listed with its reason and stays local; the person can
   retry, change it, or leave it.
6. A revocation or "Ontkoppelen" during the move empties the upload queue and clears the
   reminders, as today, but never touches the archive. Letters without `movedAt` are planned
   again from the archive after pairing anew; the reminders are rebuilt from the archive.

What maps: local id → `client_id` (the server makes its own id); dates as dates; labels by
name; reminders → tasks; "Afgehandeld" → every task done (a handled letter without tasks has
nothing that marks it on the server: it arrives as a reviewed letter without tasks); the note →
summary; `retainUntil` → `retain_until`. What does not: nothing
else exists locally. Server to phone is not built; the formats are the same, so it stays
possible.

## 10. Export to Files (the open format)

"Maak een kopie" writes a folder (not a ZIP: iOS has no public ZIP writer and a folder needs
no dependency; `fileExporter` with a directory `FileWrapper`). Layout and JSON are the open
export of PR #115 section 6, version 3, so a reader of a server export reads this too:

```
Brievie-kopie-2026-12-09/
  brievie-export.json      version 3, "origin": "app_local"
  brievie-index.csv        PR #115's columns, ';', BOM, formula cells prefixed with '
  documents/<year>/<date> <title>.pdf   PDFKit from the page JPEGs (no text layer in v1)
  pagina's/<id>/<n>.jpg
  LEESMIJ.txt              Dutch, says the text is BSN-masked and how to read the folder
```

Fields not known on the phone are present and empty (`people: []`, `history: []`,
`summary_by_ai: false`, `status: "done"`, `source: "scan"`). The JSON Schema file of PR #115
validates it (shared vector, section 14). **Dependency**: PR #115 slice 1 (version 3 and its
schema) must be merged first; until then L6 writes version 2 keys plus `label_refs`, and moves
to 3 when the schema exists. Reading a copy back into Lokaal is not built in v1.

## 11. UI sketch

### 11.1 First launch

"Hoe wil je Brievie gebruiken?"

- **Alleen op deze iPhone.** "Je brieven blijven op deze telefoon. Geen server, geen account,
  geen AI. Jij kiest zelf labels en een datum om aan herinnerd te worden. Is je telefoon weg
  en heb je geen back-up of kopie? Dan zijn je brieven ook weg."
- **Met een Brievie-server.** "Voor thuis of kantoor, ook met meer mensen. Je koppelt de app
  met een QR-code van je server."
- Under both: "Later overstappen naar een server kan. Je brieven gaan dan mee."

### 11.2 Lokaal screens

- **Brieven**: list (title, sender or "Onbekende afzender", date, labels, "Herinnering 14 jan"
  or "Afgehandeld"), search field ("Zoek in je brieven"), label filter chips, scan button
  ("Brief scannen"), "Document toevoegen" for own documents (the existing form).
- **Brief**: pages (zoomable), "Tekst" (the recognised text, selectable), fields (titel,
  afzender, datum), labels, "Herinner me op ..." (date picker, optional description),
  "Afgehandeld", "Notitie", "Naar prullenbak". From L7: "Gevonden in deze brief".
- **Instellingen**: Labels (add, rename, colour, delete with a count), Meldingen (the existing
  section), "Maak een kopie" (with the date of the last), "Overstappen naar een server",
  "Prullenbak", "Alles van deze iPhone wissen", "Over Brievie Lokaal" (what stays where).
- No "Bezig", no Inbox, no people, no "Mijn taken", no AI marks.

Accessibility: VoiceOver labels and largest Dynamic Type before a screen is done (iOS rule).

### 11.3 Web

Nothing for Lokaal. For the move: the history line "Overgezet van iPhone (Lokaal) op
<datum>" (Dutch + English via gettext) and the existing letter views.

## 12. Security and privacy

**Threat model (device only)**

| Threat | Answer |
|---|---|
| Lost or stolen phone, locked | Data Protection `complete`: files unreadable without the passcode |
| Phone taken while unlocked | App lock on every return from background (existing `AppModel`) |
| Shoulder surfing, app switcher | Privacy cover window; no letter text in notifications |
| Backups (iCloud, computer) | B3; with iCloud Advanced Data Protection end-to-end, otherwise Apple holds the keys; said honestly |
| Export lands in iCloud Drive or a mail | The person's choice; the export screen says "Deze kopie is niet versleuteld. Bewaar hem op een plek die alleen jij kunt openen." |
| Other apps | Sandbox; no App Group sharing of the archive; no share extension in v1 |
| Clipboard | Copy only on a tap; IBAN copy marks the item local-only and expiring (`UIPasteboard` options) |
| A malicious PDF or image | v1 takes only camera and photo library through ImageIO thumbnails (existing); PDF import later uses PDFKit rendering only |
| Brievie itself | Lokaal makes no network request until the move starts; test in section 14 |

Privacy label: Apple's definition says data "processed only on device is not 'collected'"
(developer.apple.com, App Privacy Details). Lokaal keeps "Data Not Collected". The move sends
data to the person's own server, not to us: also not collected by the developer (same as
server mode today). The privacy manifest needs new required-reason entries only if the code
uses them: file timestamps for the purge, disk space before an export (the builder picks the
reason codes from Apple's list; not verified here).

What is logged: codes and counts. Never text, titles, labels or search terms.

## 13. Failure modes

| Situation | What the person sees |
|---|---|
| Disk full while saving a scan | "Er is niet genoeg ruimte op je iPhone om deze scan te bewaren." Nothing half-saved |
| Store cannot open (protected data not available) | The lock screen; retry on unlock (existing pattern) |
| Store migration fails | "Brievie kan je brieven nu niet openen. Er is niets verwijderd." The store file is kept untouched and a copy is set aside; never recreated empty |
| Archive marker present, store missing (restored without data) | "Je brieven staan niet op deze iPhone." with "Opnieuw beginnen" (asks) |
| Text recognition fails on a page | The page is kept; text empty; "Op deze pagina is geen tekst gevonden." |
| Over the server limits | 31st page: "Een brief kan hoogstens 30 pagina's hebben." |
| Export fails halfway | The folder is removed; "De kopie is niet gelukt. Probeer het opnieuw." |
| Move: server refuses a letter | Listed with the Dutch sentence from the server; stays local |
| Move: server unreachable | The queue waits (existing policy); the archive stays complete |
| Notifications refused | Existing text and "Open Instellingen" |

## 14. Test strategy

**On macOS in `make test` (CI job `ci`)**

- Text ports against **shared vectors**: host adds `backend/tests/fixtures/text_vectors_v1.json`
  (BSN cases from `test_common_privacy`, letterhead, and later dates, amounts, term words,
  IBAN), read by a host test against the Python functions; iOS keeps a byte copy in
  `Tests/Fixtures/` with its SHA-256 pinned (the `pairing_proof_v1.json` pattern). A change on
  either side fails a test.
- `LocalArchive` on an in-memory SwiftData store and a temporary directory: save, limits,
  orphan cleanup, trash and purge (clock injected), labels unique, search folding and BSN
  stripping, reminders to `ReminderTask` mapping.
- Schema migrations: each version opens a fixture store of the previous version.
- `AppModel`: `.choosing` on first launch; archive present → locked → `.localReady`;
  unpair, revoke and the first-launch clear leave `Application Support/Local/` byte-identical.
- **No network in Lokaal**: `FeatureLocal` and `BrievieLocal` import neither `BrievieAPI` nor
  `URLSession` (a test reads the target's sources; SwiftLint custom rule as a second line), and
  a test runs the Lokaal models with a `URLProtocol` that fails every request.
- Export: write to a temp folder, validate `brievie-export.json` against the JSON Schema copy
  (when PR #115's schema exists), CSV escaping, page bytes equal the stored files.
- Move planner: idempotent items, `movedAt` only on 200/201, nothing deleted before all moved.

**Hosted on the simulator (extend `make test-keychain` into `make test-hosted`)**

- Protection class of the archive directory, the store, `-wal`, `-shm` and page files is
  `complete`; nothing in `Local/` has `isExcludedFromBackup` (or has, per B3).

**Host CI (`backend-tests`)**

- `importDocument`: idempotency, reviewed status, labels by name, tasks with `letter_sync`,
  private, BSN masked, no AI job queued even with AI on, duplicate check runs, history
  `imported`, contract test (no `anyOf`, nullable primitives with defaults), 429.

**By hand on a device (not provable in CI)**: scanner, Face ID, a notification going off,
restore from an iCloud backup onto a second phone, export opened on a Mac, VoiceOver and the
largest text. Listed in iOS DECISIONS "Open items" until done.

## 15. Rollout

- The App Store build ships Lokaal behind nothing: the first-launch choice is the switch.
  Existing installs (paired) never see the choice; an unpaired existing install sees it on
  next launch.
- TestFlight first with Lokaal v1 (L0-L5), then the App Store with the export (L6). App
  Review: today the reviewer needs a demo server; Lokaal lets the reviewer use the app without
  one. That likely makes review easier (not verified with Apple; guideline 2.1 still asks for
  a way to review server mode).
- The move (L8) ships when the host's `importDocument` is in a released server version; the
  app checks `getHealth` `server_version` and says "Werk je server bij naar 0.x om over te
  stappen." for an older one.

## 16. Build order (each slice ships alone)

| Slice | What | Size |
|---|---|---|
| L0 | Spike on a device and in CI: SwiftData store with `complete` protection, search over 10,000 synthetic letters, folder export via `fileExporter`, FTS5 presence | S |
| L1 | `BrievieLocal` skeleton, archive marker, `AppModel` `.choosing`/`.localReady`, the choice screen, isolation tests | M |
| L2 | `ScanDestination` seam, scan into the archive, BSN and letterhead ports with shared vectors | M |
| L3 | List, reader, title/sender/date by hand, labels, trash | M |
| L4 | Search | S |
| L5 | Reminders by hand, "Afgehandeld", "Geldig tot" | S |
| **= Lokaal v1 (TestFlight)** | scan, pages, text, search, labels, reminder by hand | **L in total** |
| L6 | Export to Files (version 3 after PR #115 slice 1), monthly nudge | M |
| L7 | Hints without a model: dates, amounts, term words, IBAN (ports with vectors) | M |
| L8 | Move: host `importDocument` (M) + iOS flow on the upload transport (M) | L |
| L9 | PDF and image import from Files and the share sheet | M |

The plan file covers L0-L5 in tasks and L6-L8 as outlines.

## 17. Validate before building (5-10 real people)

Before L1, show the choice screen and a clickable mock of the Brieven list to 5-10 people from
the household target group (no NAS owners only):

1. Would you scan your post into an app that keeps it only on your phone? What do you do when
   the phone breaks?
2. Is a reminder you set yourself enough, without the app reading the deadline?
3. Would you later want your partner or a helper to see it (then Lokaal is a trial, not an end)?
4. Free, one-off, or a subscription for Lokaal?

Proceed with L1-L5 if at least half would use it as is. Measure on TestFlight: time from
install to first saved scan (target under 2 minutes), letters per person after 30 days.

## 18. Proposed amendments (applied by the builder of L1 after B1)

- SPEC 11, `Brievie_ios` paragraph: "Houd de app dun: de logica zit op de server. Uitzondering:
  de stand Lokaal (één persoon, alles op het toestel, zonder server en zonder AI; ontwerp
  `docs/superpowers/specs/2026-12-09-brievie-lokaal-design.md`)."
- SPEC 11 Beveiliging: "geen documenten in de iCloud-back-up" gets "(met een server; in Lokaal
  zie B3 van het ontwerp)".
- SPEC 10 first line: "Met een server draait alles standaard op de server van de gebruiker;
  in Lokaal alleen tekstherkenning op het toestel."
- `Brievie_ios/CLAUDE.md` first line: "... that pairs with a self-hosted Brievie server, or
  keeps one person's letters on the phone (Lokaal)", and the rule "Lokaal makes no network
  request until the person starts the move; `BrievieLocal` and `FeatureLocal` never import
  `BrievieAPI`; the move (`LocalMove`) lives in `BrievieCore`."
- DECISIONS (host): `importDocument`; (iOS): SwiftData for the archive, no app-level key,
  folder export, the marker file.

## 19. What not to build

Sync or iCloud Drive storage of the archive; a second user, sharing, links; AI in the cloud or
on the device; the rules engine and a rule builder on the phone; duplicates; server to phone;
an encrypted export with a password (a new crypto format to support forever; later if asked);
Android; a Mac or iPad Lokaal; a widget with letter content; Spotlight indexing; an in-app
purchase.

## 20. What could not be verified

SwiftData search speed at 10,000 letters on an iPhone; FTS5 in iOS's system SQLite; whether
SwiftData's store files inherit the directory's protection class; Apple's App Review stance on
a two-mode app (expected easier, not asked); Foundation Models' Dutch support; the exact
visibility rules for an imported private letter without an addressee; whether a PDFKit PDF of
JPEG pages opens in Paperless's consume folder. Each is a task with a proof or stays out of
any promise.

## Besluiten voor Stijn

Antwoord per regel met ja of nee. "Mijn keuze" in de tekst is al besloten, tenzij je hier iets
anders zegt.

- **B1. Brievie Lokaal bouwen als tweede stand van de iPhone-app, met eigen schermen naast de
  serverstand (niet als nep-server).** Dit verandert "de app is dun" in SPEC 11 en de eerste
  regel van de iOS-`CLAUDE.md` (sectie 18). Advies: **ja**. Kosten als het fout is: v1 is L
  aan werk; de serverstand verandert alleen op drie naden.
- **B2. Lokaal v1 = scannen, pagina's, tekst, zoeken, labels, herinnering met de hand,
  prullenbak, Face ID; zonder export naar TestFlight, met export (L6) pas in de App Store.**
  Advies: **ja**. Kosten als het fout is: testers zonder kopie kunnen brieven kwijtraken; ze
  weten dat (keuzescherm).
- **B3. De brieven gaan mee in de gewone iPhone-back-up (iCloud of computer), met uitleg; geen
  eigen versleutelingssleutel.** Met "nee" worden ze uitgesloten van de back-up en is "Maak een
  kopie" de enige redding. Advies: **ja**. Kosten als het fout is: zonder Geavanceerde
  gegevensbescherming kan Apple de back-up lezen; met "nee" is een kapotte telefoon zonder
  kopie het einde van het archief.
- **B4. BSN's ook op de telefoon maskeren in de opgeslagen tekst, het zoeken en de export
  (de pagina's zelf niet).** Advies: **ja**. Kosten als het fout is: weinig; je kunt niet op
  een BSN zoeken.
- **B5. Bij overstappen naar een server staan de brieven standaard als privé ("Alleen ik"),
  met de keuze "Iedereen in de werkruimte".** Advies: **ja**. Kosten als het fout is: met "nee"
  ziet het hele huishouden in één klap iemands hele archief.
- **B6. Een nieuw, additief endpoint `importDocument` op de server (geen AI, brieven komen
  gecontroleerd binnen) in plaats van de gewone upload.** Advies: **ja**. Kosten als het fout
  is: ±M werk op de host; met de gewone upload gaan honderden brieven door de AI en de Inbox.
- **B7. Lokaal is gratis, zonder koopknop (zoals nu, SPEC 21 beslissing 4).** Advies: **ja**.
  Kosten als het fout is: geen omzet uit Lokaal; betalen kan later via de server of Connect.
- **B8. Geen AI in Lokaal, ook niet Apple's model op het toestel; tekstherkenning van Apple wel.**
  Advies: **ja**. Kosten als het fout is: geen uitleg in gewone taal in Lokaal; Lees Simpel
  doet dat gratis.
- **B9. Eerst 5 tot 10 mensen het keuzescherm en een klikbare lijst laten zien (sectie 17)
  vóór L1; L0 (de proef) mag meteen.** Advies: **ja**. Kosten als het fout is: twee weken
  later beginnen.

De vijf vragen van D-B9, met mijn antwoord:

1. Telefoon kwijt: de brieven staan op de telefoon, in de iPhone-back-up (B3) en in je eigen
   kopie (L6). Nooit bij ons.
2. Voor wie: beide. Wie wil proberen, stapt later over (L8); wie nooit een server wil, blijft.
3. AI: niet; alles blijft op het toestel (B8).
4. Overstappen: ja, met brieven, labels en herinneringen (L8). Meekijken alleen na overstappen.
5. Wie betaalt: niemand; Lokaal kost ons geen opslag of AI (B7).
