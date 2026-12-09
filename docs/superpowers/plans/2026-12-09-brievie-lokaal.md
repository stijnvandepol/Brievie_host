# Brievie Lokaal v1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The iPhone app gets a second mode, Lokaal: one person scans letters, keeps pages and recognised text on the phone, searches, labels, sets a reminder by hand, with no network request and no AI.

**Architecture:** Two new targets in `Brievie_ios/Packages/BrievieKit`: `BrievieLocal` (SwiftData archive, page files, search, BSN and letterhead ports) and `FeatureLocal` (screens). The scan screens are reused through a new `ScanDestination` seam; `AppModel` learns `.choosing` and `.localReady`. The server path is unchanged apart from those two seams. One host task adds the shared text vectors.

**Tech Stack:** Swift 6 (strict concurrency), SwiftUI, SwiftData, Vision/VisionKit, UserNotifications, Swift Testing; host Python 3.13 + pytest for the vectors. No new package dependency.

**Spec:** `docs/superpowers/specs/2026-12-09-brievie-lokaal-design.md` ("S 8.1" and so on). Its "Besluiten voor Stijn" must be answered first; this plan assumes the advised answers (B1-B4, B9 ja). Slices L6-L8 are outlined at the end, not tasked.

## Global Constraints

- Repos: tasks 1-7 in `Brievie_ios`, task 0 in `Brievie_host`. Work only in a clone under the scratchpad; never in `/Users/stijnvandepol/Documents/GitHub/Brievie_host`.
- iOS rules from `Brievie_ios/CLAUDE.md`: no `!`/`try!`/`as!` outside tests; SwiftLint `--strict`; views dumb; visible text only via the string catalogues, Dutch B1 je-vorm; `CalendarDate` for dates without time; `BrievieLocal` compiles on macOS 15.
- `BrievieLocal` and `FeatureLocal` never import `BrievieAPI` and never use `URLSession` (S 14).
- Archive root: `Application Support/Local/`; marker `archive.json` = `{"format": 1, "created_at": "<ISO 8601>"}`; pages `pages/<letter uuid>/<n>.jpg` (1-based).
- File protection `FileProtectionType.complete` on `Local/` and everything in it (iOS only, `#if os(iOS)`); not excluded from backup (B3).
- Limits = `UploadLimits.server`: 30 pages, 32 MiB of JPEG bytes, 20,000 Unicode code points of text per page.
- Trash retention 30 days. Letterhead: first 8 lines and at most 400 characters, up to the first empty line or salutation (`apps.rules.engine.letterhead`).
- Local reminders map to `WorkspaceTask` under the fixed workspace id `00000000-0000-4000-8000-00000000105a` (`LocalArchive.reminderWorkspaceID`).
- Logs: codes and counts only. Conventional commits ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push without being asked.
- New `DECISIONS.md` lines in `Brievie_ios`: SwiftData for the archive, no app-level key, the marker file, `ScanDestination`.

## Review Focus

1. **Unpair, revoke or the first-launch clear while a local archive exists**: the archive must be byte-identical afterwards. Test in Task 2.
2. **App killed in the middle of saving a 30-page scan**: no half letter in the list, no orphan page directory after the next start. Test in Task 4.
3. **Restore from a backup where the marker exists but the store does not** (or the reverse): a clear sentence, never a silent empty archive. Test in Task 2.
4. **A search term that is or contains a BSN, or only punctuation**: no crash, BSN removed, empty term shows the whole list. Test in Task 6.
5. **Store schema change in a later version**: opening a v1 store fixture must keep every letter. Fixture added in Task 3, its test in Task 3.

---

### Task 0 (host): shared text vectors

**Files:**
- Create: `backend/tests/fixtures/text_vectors_v1.json`
- Create: `backend/tests/test_text_vectors.py`

**Interfaces:**
- Produces: JSON `{"version": 1, "mask_bsns": [{"in": str, "out": str}], "letterhead": [{"in": str, "out": str}]}`, at least the BSN cases of `tests/test_common_privacy.py` and 6 letterhead cases (salutation, empty line, 8-line cap, 400-char cap, empty text, English "Dear").

- [ ] **Step 1:** Write `test_every_vector_matches_python`: for each case `mask_bsns(case["in"]) == case["out"]` and `letterhead(case["in"]) == case["out"]`.
- [ ] **Step 2:** Run `uv run pytest tests/test_text_vectors.py` in CI (`backend-tests`; never locally). Expected: PASS.
- [ ] **Step 3:** Commit `test: shared text vectors for the iOS ports`.

### Task 1 (iOS): spike L0

**Files:**
- Create: `Packages/BrievieKit/Sources/BrievieLocal/Spike/` (deleted at the end of the task)
- Modify: `docs/DECISIONS.md` (iOS): the measured numbers

- [ ] **Step 1:** In a hosted simulator test and once on a device: create a SwiftData store under a directory with `.complete` protection, read `FileAttributeKey.protectionKey` of the store, `-wal` and `-shm`. Record whether they inherit.
- [ ] **Step 2:** Insert 10,000 synthetic letters of 3,000 characters; time a two-word `searchText` predicate. Record the median of 10 runs.
- [ ] **Step 3:** Check `sqlite3_compileoption_used("ENABLE_FTS5")` on the device.
- [ ] **Step 4:** Write the three results and the choice (predicate search if under 300 ms, otherwise FTS5 in Task 6) to DECISIONS; remove the spike code; commit `docs: Lokaal storage spike results`.

### Task 2 (iOS): the mode, the archive marker and AppModel

**Files:**
- Create: `Sources/BrievieCore/App/LocalArchivePresence.swift`, `Sources/BrievieLocal/LocalArchiveLocation.swift`, `Sources/FeatureLocal/ModeChoiceView.swift`, `Sources/FeatureLocal/LocalStrings.swift`, `Sources/FeatureLocal/Resources/Localizable.xcstrings`
- Modify: `Package.swift` (targets `BrievieLocal`, `FeatureLocal`, test targets), `project.yml` (app depends on both), `Sources/BrievieCore/App/AppModel.swift`, `App/RootView.swift`
- Test: `Tests/BrievieLocalTests/LocalArchiveLocationTests.swift`, `Tests/BrievieCoreTests/AppModelLocalTests.swift`, `Tests/BrievieLocalTests/NoNetworkTests.swift`

**Interfaces:**
- Produces (in `BrievieCore`, so `AppModel` needs no dependency on `BrievieLocal`): `public enum LocalArchiveHealth { case absent, ready, markerWithoutStore }`; `public protocol LocalArchivePresence: Sendable { func health() -> LocalArchiveHealth; func create(now: Date) throws; func removeAll() throws }`.
- Produces (in `BrievieLocal`): `struct LocalArchiveLocation: LocalArchivePresence { init(root: URL) }`.
- Produces: `AppModel.State.choosing`, `.localReady`; `AppModel(…, localArchive: (any LocalArchivePresence)?)`; `func chooseLocal() async`, `func chooseServer()`.

- [ ] **Step 1:** Tests: `firstLaunchWithoutPairingOrArchiveIsChoosing`; `archivePresentStartsLockedThenLocalReady`; `chooseLocalWritesTheMarkerAndOpens`; `unpairLeavesTheArchiveByteIdentical`, `revokeLeavesTheArchiveByteIdentical`, `firstLaunchClearLeavesTheArchiveByteIdentical` (hash every file under the temp root before and after); `markerWithoutStoreIsReported`; `localTargetsImportNoNetworking` (reads every `.swift` file under `Sources/BrievieLocal` and `Sources/FeatureLocal`: no `import BrievieAPI`, no `URLSession`, no `URLRequest`).
- [ ] **Step 2:** Run `make test`. Expected: FAIL (types missing).
- [ ] **Step 3:** Implement. `.choosing` replaces `.unpaired(notice: nil)` only when no archive and no pairing exist; `chooseServer()` goes to `.unpaired(notice: nil)`. Lock rules for `.localReady` are the existing ones. `ModeChoiceView` shows the texts of S 11.1 verbatim.
- [ ] **Step 4:** `make test`, `make lint`, `make generate && make check-project`. Expected: PASS.
- [ ] **Step 5:** Commit `feat(local): choose Lokaal or a server at first launch`.

### Task 3 (iOS): the SwiftData archive

**Files:**
- Create: `Sources/BrievieLocal/Schema/LocalSchemaV1.swift` (`LocalLetter`, `LocalPage`, `LocalLabel`, `LocalReminder` exactly as S 8.1), `Sources/BrievieLocal/LocalArchive.swift`, `Sources/BrievieLocal/LocalArchiveError.swift`
- Test: `Tests/BrievieLocalTests/LocalArchiveTests.swift`, `Tests/BrievieLocalTests/Fixtures/store-v1/` (a store written by this task's test helper, committed)

**Interfaces:**
- Produces: `@ModelActor actor LocalArchive` with `static let reminderWorkspaceID: UUID`; `func letters(labelID: UUID?) -> [LocalLetterSummary]`; `func letter(_ id: UUID) -> LocalLetterDetail?`; `func update(_ id: UUID, change: LocalLetterChange) throws(LocalArchiveError)`; labels: `labels()`, `createLabel(name:colour:)`, `renameLabel`, `deleteLabel`, `setLabels(_:on:)`; Sendable value types `LocalLetterSummary`, `LocalLetterDetail`, `LocalLetterChange`.
- `LocalArchiveError`: `.notFound`, `.nameTaken`, `.tooManyPages`, `.tooLarge`, `.diskFull`, `.storeUnavailable`, `.failed`.

- [ ] **Step 1:** Tests on an in-memory container and a temp directory: label names unique case-insensitively (`"Zorg"` then `"zorg"` → `.nameTaken`); deleting a label removes it from letters; `update` changes `updatedAt`; `theV1FixtureOpensWithEveryLetter`.
- [ ] **Step 2:** `make test` → FAIL. **Step 3:** implement; protection per Task 1's result. **Step 4:** `make test` → PASS.
- [ ] **Step 5:** Commit `feat(local): the archive store`.

### Task 4 (iOS): scanning into the archive, BSN and letterhead ports

**Files:**
- Create: `Sources/BrievieCore/Upload/ScanDestination.swift`, `Sources/BrievieLocal/Text/BSNMask.swift`, `Sources/BrievieLocal/Text/Letterhead.swift`, `Sources/BrievieLocal/LocalArchive+Save.swift`
- Modify: `Sources/FeatureDocuments/ScanFlowModel.swift` (takes `any ScanDestination`), `App/AppEnvironment.swift` (adapter for the upload coordinator)
- Test: `Tests/BrievieLocalTests/TextVectorTests.swift`, `Tests/BrievieLocalTests/LocalSaveTests.swift`, `Tests/BrievieLocalTests/Fixtures/text_vectors_v1.json` (byte copy of the host file)

**Interfaces:**
- Produces: `public enum ScanSaveError: Error, Equatable, Sendable { case noPages, tooManyPages, tooLarge, diskFull, failed }` (the upload adapter maps `UploadQueueError` onto it); `protocol ScanDestination: Sendable { func save(pages: [ScannedPage], document: OwnDocumentUpload?) async throws(ScanSaveError) -> UUID }`; `enum BSNMask { static func mask(_ text: String) -> String }`; `enum Letterhead { static func of(_ text: String) -> String; static func title(from text: String) -> String }`.
- Consumes: `UploadLimits.server`, `ScannedPage` (`BrievieScan`).

- [ ] **Step 1:** Tests: `theFixtureIsTheHostsFile` (pinned SHA-256); every `mask_bsns` and `letterhead` vector; `saveWritesPagesBeforeTheRecord`; `aKilledSaveLeavesNoLetterAndNoOrphanAfterRestart` (inject a writer that throws after page 2, then reopen); `thirtyOnePagesIsTooManyPages`; `storedTextIsMasked`; the existing `ScanFlowModel` tests still pass through the adapter.
- [ ] **Step 2:** `make test` → FAIL. **Step 3:** implement; regexes with bounded quantifiers only (linear time, as the host). **Step 4:** `make test` → PASS.
- [ ] **Step 5:** Commit `feat(local): scan letters into the archive`.

### Task 5 (iOS): list, reader, labels, trash

**Files:**
- Create: `Sources/FeatureLocal/LocalLettersModel.swift`, `LocalLettersView.swift`, `LocalLetterModel.swift`, `LocalLetterView.swift`, `LocalLabelsView.swift`, `LocalTrashView.swift`, `LocalSettingsView.swift`; `Sources/BrievieLocal/LocalArchive+Trash.swift`
- Test: `Tests/FeatureLocalTests/LocalLettersModelTests.swift`, `Tests/BrievieLocalTests/LocalTrashTests.swift`

**Interfaces:**
- Produces: `LocalArchive.trash(_:)`, `restore(_:)`, `trashed()`, `purge(now: Date) -> Int` (removes letters trashed 30 days or more before `now`, records and page directories), `emptyTrash() -> Int`, `wipeEverything()`.

- [ ] **Step 1:** Tests: trashed letters leave `letters` and search; `purgeAfterThirtyDaysExactly` (29 days 23 h stays, 30 days goes); purge removes the page directory; the list model shows "Onbekende afzender" for an empty sender; "Alles van deze iPhone wissen" needs the typed word `wissen`.
- [ ] **Step 2-4:** FAIL, implement (strings in `LocalStrings`, texts of S 11.2), PASS; VoiceOver labels on every row and control.
- [ ] **Step 5:** Commit `feat(local): letters, labels and trash`.

### Task 6 (iOS): search

**Files:**
- Create: `Sources/BrievieLocal/LocalSearch.swift`
- Test: `Tests/BrievieLocalTests/LocalSearchTests.swift`

**Interfaces:**
- Produces: `enum SearchFolding { static func fold(_ text: String) -> String }` (lower case, diacritics removed, BSN and the words "bsn"/"burgerservicenummer" and the literal `[BSN]` removed); `LocalArchive.search(_ term: String, labelID: UUID?) -> [LocalLetterSummary]`.

- [ ] **Step 1:** Tests: `"Belastingdienst aanslag"` finds a letter with both words in any order; `"ç"`/`"c"` fold equal; a BSN in the term is removed; a term of only punctuation returns all letters; a trashed letter is never found; the term never reaches a log (inject a logger and assert it is empty).
- [ ] **Step 2-4:** FAIL, implement (predicate or FTS5 per Task 1), PASS.
- [ ] **Step 5:** Commit `feat(local): search`.

### Task 7 (iOS): reminders by hand, handled, "Geldig tot"

**Files:**
- Create: `Sources/BrievieLocal/LocalArchive+Reminders.swift`, `Sources/FeatureLocal/ReminderSheet.swift`
- Modify: `Sources/BrievieCore/Reminders/DeadlineReminders.swift` (accept tasks from a local source beside the workspaces)
- Test: `Tests/BrievieLocalTests/LocalRemindersTests.swift`

**Interfaces:**
- Produces: `LocalArchive.addReminder(to:deadline:description:)`, `completeReminder(_:)`, `reopenReminder(_:)`, `setHandled(_:_:)`, `reminderTasks() -> [ReminderTask]` (open reminders with a deadline, plus one `expiry` task per own document with deadline `expiresOn`, workspace id `reminderWorkspaceID`); the first notice of an `expiry` task is `remindDays` before its deadline.

- [ ] **Step 1:** Tests: an open reminder becomes one `ReminderTask`; a done one none; a trashed letter's none; `expiresOn` 2027-03-01 with 30 days gives an `expiry` task with deadline 2027-03-01 and a first notice on 2027-01-30 at 09:00; notification text has no title or description (existing neutral text).
- [ ] **Step 2-4:** FAIL, implement, PASS. Run `make test-keychain` (hosted) for the protection-class test of Task 3 too.
- [ ] **Step 5:** Commit `feat(local): reminders by hand`. Update `docs/DECISIONS.md` "Open items" with the device checks of S 14.

## Later slices (outline, own plans)

- **L6 Export** (`BrievieLocal/Export/`): folder writer per S 10; PDFKit PDFs; CSV per PR #115; schema validation against the copied `brievie-export.schema.json` once PR #115 slice 1 is merged; monthly nudge.
- **L7 Hints**: port `dates_in`, `amounts_in`, `mentions_term`, `term_phrase`, IBAN mod-97; extend `text_vectors_v1.json` to v2.
- **L8 Move**: host `importDocument` (S 9.2, `apps/intake/imports.py`, contract fixtures, DECISIONS and GLOSSARY lines); iOS `LocalMove` in `BrievieCore` on `BackgroundUploadTransport` (S 9.3), the only Lokaal code that touches a network; a revoke during the move rebuilds queue items and reminders from the archive.

## Order and coordination

Task 0 first (host PR), then 1 → 2 → 3 → 4; 5, 6 and 7 may run in any order after 4. Each task is one PR into `Brievie_ios` `main`, CI green (`ci` job), reviewed before the next starts.
