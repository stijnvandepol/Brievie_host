# AI and privacy, part B Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An administrator can keep letters from every AI by person, sender, subject and scan folder ("Nooit naar AI"), on the page "AI en privacy", without the settings or the log telling anybody about a letter they may not read.

**Architecture:** One new table, `AIExclusion`, holds the choices; a row means "Nooit", no row means "Naar AI". A pure module (`choice_rules.py`) says whether a letter's facts meet one of them, and `exclusions.exclusion` stays the only place that decides. It now returns two things: the code for the send log (which never names a choice) and the reason for the letter itself.

**Tech Stack:** Python 3.13, Django 6.1, Django Ninja, PostgreSQL 18, React 19, React Aria, TanStack Query, Lingui. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-23-ai-en-privacy-design.md` (approved on 24 December 2026), cited as "S 5". Part B only (S 8). Part A is in `main` (a155c6d7).

## Decisions made in this plan

The owner can correct these when reading the plan.

1. **"Nooit" holds for every AI, also on the own network**, as the flag on a letter and on a label do.
2. **A new workspace starts without exceptions.** S 5 wants health on "Eerst vragen" there; that choice arrives with part C, and part C sets it. "Nooit" as a default would leave those letters without AI and without a button. The label Zorg already stands on "Nooit naar AI" in a new home workspace.
3. **A surname or first name that several persons share does not count by itself** ("Familie de Vries", "Geachte heer De Vries" when only one of them stands on "Nooit"). Else one choice stops the post of the whole family. With an initial that fits the person it does count ("J. de Vries"), also when the initial fits somebody else too. A full name, a written variant, or a name only this person has counts anywhere in the letter. The page says so. Departments count like persons.
4. **A sender counts in the first 1,000 characters of the letter**, not only in its first block: many letters start with the reader's address. A letter that names the sender there for another reason stays home too.
5. **The scan folder is a row in the same table**, not a column of `AISettings` as S 7 says. One list, one writer, one audit code.
6. **The list of persons that goes along does not change.** On the own network the AI there still gets the name of a person on "Nooit" in the list of names; the letters that name them stay home. Leaving the name out would tell every member who stands on the list (`previewAiRequest` shows it) and make the AI pick a wrong namesake.
7. **The log shows an administrator no row about an exception for a letter they may not read.** Hiding the reason (S 6) is not enough: with one sender on "Nooit", a "niet verstuurd" row tells that this sender wrote. Such a letter then looks like one read during a pause. What stays: a "verstuurd" row of a letter they may not read tells that none of the choices held for it, and somebody who lays the audit log beside the send log can see that a letter has no row. PRIVACY says both.
8. **The letter names the kind, never the name:** "een persoon in deze brief staat op Nooit naar AI" (S 6). Whoever reads it may read the letter. A member can upload a letter of their own and learn from this line whether a name stands on the list; a missing summary would tell the same. PRIVACY says so.
9. **Letting letters go again asks for a short yes** (S 2, point 4) and no new notice. Nothing in part B sends more than notice 4 says, so the notice and its version stay as the lawyer reads them.
10. **Subjects are recognised in Dutch only.** The page says so.

## Global Constraints

- S 2: a private letter never goes to a service on the internet; a recognised BSN never goes along; sending less never asks; more letters asks for a short confirmation that says which.
- S 5: "Bestaande werkruimtes veranderen niet." The migration adds no rows.
- S 6: for person, sender, subject and scan folder the log says only "Niet verstuurd: keuze van de werkruimte". The real reason stands only on the letter. A private letter stays `excluded_private`.
- S 3: which persons and senders are on the list, only an administrator sees. A member reads only that there are exceptions.
- S 7: additive only, database defaults on new columns, RLS enabled and forced on the new table; subjects pure, versioned, linear time.
- No name of a person or sender in a log line, an audit row or an error message.
- "A field added to an existing API schema has a default (never newly required)"; "Nullable fields in API schemas are primitives only, and nullable inputs have a default"; the contract test forbids `anyOf`.
- No masking while a transaction is open or a row is locked (task 3).
- Every non-2xx body: `{"code": "<snake_case>", "message": "<Dutch sentence>"}` through `ApiError`. New endpoints: `auth=session_auth`, camelCase `operation_id`, thin.
- `mypy --strict` and `ruff check` clean. No `Any`, no bare `except`. Code and comments in English; every visible string in Dutch (B1) and English.
- Without a row in `AIExclusion` every request is byte-identical to part A.
- **Never run docker, make test, pytest or pnpm on the owner's Mac.** Static checks, `lingui extract` and plain Python run locally. "CI" below means: push and read that job.
- Work only in a clone in the scratchpad, on `feat/ai-privacy-page-b`. Never in the live install folder. One pull request; no version bump in it.
- Commits end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

1. **An administrator uses a choice to search letters they may not read** (one sender on "Nooit", then watch the log). Every answer is the one of a letter read during a pause. Task 4.
2. **"Mevrouw De Vries", "J. de Vries" and "DE VRIES, J."** for a person stored as "Jan de Vries". They count for Jan, also when Eva de Vries lives there too. Without an initial they count only when nobody else is called De Vries. Task 2.
3. **A word broken at the end of a line** ("zieken-\nhuis") or written in capitals or with accents. The subject is still found. Task 1.
4. **A choice made while a letter is being read.** The next try does not go; the letter is read without AI and does not fail. Task 3.
5. **A short sender ("ING", "NS") inside another word** ("vergunning", "ons"). It does not count. Task 2.

## File Map

| File | What | Task |
|---|---|---|
| `backend/apps/pipeline/subjects.py` | word lists and recognition, pure | 1 |
| `backend/apps/pipeline/choice_rules.py` | facts against choices, pure | 2 |
| `backend/apps/pipeline/models.py`, migration `0013_ai_exclusion.py` | `AIExclusion`, log outcome `excluded_choice` | 3 |
| `backend/apps/pipeline/exclusions.py`, `steps.py`, `preview.py` | the decision and the reason on the letter | 3 |
| `backend/apps/pipeline/send_log.py`, `api.py` | what an administrator may see of it | 4 |
| `backend/apps/pipeline/exclusion_settings.py` | the one writer and reader of the choices | 5 |
| `backend/apps/pipeline/api.py`, `schemas.py`, `apps/audit/codes.py`, `apps/people/services.py` | two endpoints, one flag, audit | 5 |
| `web/src/components/ai-exceptions.tsx`, `ai-kept-panel.tsx`, `ai-stand.tsx`, `never-to-ai.tsx`, `ai-send-log.tsx`, `ai-outgoing.tsx`, `web/src/routes/people-detail.tsx`, `audit-codes.ts` | block 3, the top line, the letter, the logs | 6 |
| `docs/PRIVACY.md`, `DECISIONS.md`, `GLOSSARY.md`, `CLAUDE.md`, `CHANGELOG.md` | text | 7 |

Order: 1 and 2 are independent. 3 needs both. 4 and 5 need 3. 6 needs 4 and 5.

---

### Task 1: Recognise three subjects, and measure how well

**Files:**
- Create: `backend/apps/pipeline/subjects.py`, `backend/tests/test_pipeline_subjects.py`, `backend/tests/fixtures/subject_letters_tune.json`, `subject_letters_check.json`

**Interfaces:**
- Produces: `SUBJECTS: tuple[str, ...] = ("health", "debt", "justice")`; `SUBJECTS_VERSION: int = 1`; `subject_words(subject: str) -> SubjectWords(alone, together)` (as shown to people: a stem ends in `…`, sorted; a word of `together` counts only beside another); `subjects_in(text: str) -> frozenset[str]`.

- [ ] **Step 1: Have the letters written by somebody who does not see the word lists.** A separate agent gets only the three subject names and this order: 72 invented Dutch letters as `{"text", "subjects"}`, each with at most one subject. Per subject 16, of which 4 name the subject only in passing words of the letter itself (an appointment with "de polikliniek", an instalment plan, a summons). 24 with no subject, 16 of them traps: an ordinary invoice that threatens with "incassokosten", a municipal decision that names the "rechtbank" for an appeal, a "betalingsregeling" offered by an energy company, a letter about "politiek", a health insurer's advertisement for a bike, a webshop reminder for one unpaid invoice, a car service, a payslip with "premie zorgverzekering", a municipal tax bill, a school letter about "gezond eten". Half of each group goes in the file to tune on, half in the file to check with. No real names, numbers or domains (`example.nl`). The orchestrator keeps the check file outside the clone and does not mention its content to the builder; it is added after step 4.

- [ ] **Step 2: Write the failing tests**

```python
CHECK = json.loads((FIXTURES / "subject_letters_check.json").read_text(encoding="utf-8"))

@pytest.mark.parametrize("subject", SUBJECTS)
def test_most_letters_of_a_subject_are_found(subject: str) -> None:
    about = [letter for letter in CHECK if subject in letter["subjects"]]
    found = [letter for letter in about if subject in subjects_in(letter["text"])]
    assert len(about) == 8 and len(found) >= 7

def test_other_letters_are_mostly_left_alone() -> None:
    others = [letter for letter in CHECK if not letter["subjects"]]
    assert len(others) == 12
    assert sum(1 for letter in others if subjects_in(letter["text"])) <= 1

@pytest.mark.parametrize(("text", "found"), [
    ("Uw afspraak op de polikliniek", {"health"}),
    ("UW AFSPRAAK IN HET ZIEKEN-\nHUIS", {"health"}),
    ("Aan de patie\u0308nt", {"health"}),
    ("De gerechtsdeurwaarder komt langs", {"debt"}),
    ("U moet voor de politierechter verschijnen", {"justice"}),
    ("Schuldhulpverlening en uw psychiater", {"health", "debt"}),
    ("Na de vervaldatum rekenen wij incassokosten", set()),
    ("U kunt in beroep bij de rechtbank", set()),
    ("Een cursus politiek voor beginners", set()),
    ("Wij wensen u een gezond nieuwjaar", set()),
    ("Dit kost u niets; het is onze schuld", set()),
    ("", set()),
])
def test_words_are_found_as_they_are_written(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found

def test_a_very_long_text_stays_cheap() -> None:
    assert _seconds("ziek- \n" * 200_000) < 4 * _seconds("ziek- \n" * 100_000)
```

- [ ] **Step 3: See them fail** from plain Python. Expected: `ModuleNotFoundError`.

- [ ] **Step 4: Implement.** Three kinds of entries: a whole word (`cak`), a stem that starts a word (`psychiat`), a phrase (`betekening van het vonnis`). An entry can be weak: it counts only beside another entry of the same subject. Normalise with `apps.common.text.normalise`; join a word broken by a hyphen and a line break, and look at both forms. Split into words once and use set and prefix lookups; a phrase through `find_phrase`. No regex with nested repetition.
  - health: start with the words of the label preset Zorg (`apps/labels/presets.py`), without `zorgverzekering`: it stands on every payslip. Add GGD, diagnose, medicatie, behandelplan, revalidatie, thuiszorg, Wlz, Wmo and the names of specialisms.
  - debt: incassobureau, deurwaarder, schuldhulp, schuldsanering, Wsnp, bewindvoerder, beslaglegging, dwangbevel. Weak: incasso, betalingsregeling, betalingsachterstand.
  - justice: politie (whole word), politierechter, Openbaar Ministerie, officier van justitie, dagvaarding, strafbeschikking, proces-verbaal, reclassering, CJIB, slachtofferhulp. Weak: rechtbank, Halt.
  - Tune on the tune file only. The orchestrator then runs the check file once. Below the bar: the separate agent writes a new check file, the old one joins the tune file, and the builder gets one more round. Still below: put the measured numbers in the test as its floor, and tell the owner before the page offers that subject.

- [ ] **Step 5: Verify** from plain Python, then CI `backend-tests`. Put the two measured numbers (found, wrongly kept) in the report: task 7 writes them in PRIVACY.
- [ ] **Step 6: Commit** `feat(pipeline): recognise letters about health, debts and justice`

---

### Task 2: Judge a letter against the choices

**Files:**
- Create: `backend/apps/pipeline/choice_rules.py`, `backend/tests/test_pipeline_choice_rules.py`

**Interfaces:**
- Consumes: `subjects_in` (task 1); `mask_text`, `KnownEntities`, `MaskPolicy` (`apps.pipeline.masking`); `match_addressees`; from `masking.dictionary`: `surname_of`, `surname_halves`, `initials_start`, `surname_first_end`, `is_month_beside_digits`; `lists.without_legal_form`.
- Produces (pure, no database):

```python
@dataclass(frozen=True)
class Choices:
    person_ids: frozenset[UUID] = frozenset()
    senders: tuple[str, ...] = field(default=(), repr=False)
    subjects: frozenset[str] = frozenset()
    scan_folder: bool = False

@dataclass(frozen=True)
class LetterFacts:
    text: str = field(repr=False)
    from_scan_folder: bool
    addressee_ids: frozenset[UUID]
    sender: str = field(default="", repr=False)  # only once a person confirmed it

def kept_by(facts: LetterFacts, choices: Choices, named: Callable[[], frozenset[UUID]]) -> str
def named_persons(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]
def names_sender(text: str, sender: str) -> bool
```

`kept_by` gives `""` or the first that holds, in this order: `person`, `sender`, `subject_health`, `subject_debt`, `subject_justice`, `scan_folder`. `named` gives `named_persons` of the letter and is called only when a person stands among the choices. `persons` is everybody, archived ones included: the others are needed to know which names are shared.

- [ ] **Step 1: Write the failing tests**

```python
JAN, EVA = person("Jan de Vries", "J.P. de Vries"), person("Eva de Vries")
ALONE, MEI, ROOS = person("Mohammed Bakker"), person("Mei"), person("Roos")

@pytest.mark.parametrize(("text", "who"), [
    ("Geachte heer Bakker,", {ALONE}), ("BAKKER, M.", {ALONE}), ("Beste Mohammed,", {ALONE}),
    ("Betreft uw zoon Jan de Vries", {JAN}), ("t.a.v. J.P. de Vries", {JAN}),
    ("Geachte heer J. de Vries", {JAN}), ("DE VRIES, J.", {JAN}), ("Mevrouw E. de Vries", {EVA}),
    ("Familie de Vries", set()), ("Geachte heer De Vries", set()),
    ("Een bakker om de hoek", set()), ("Uiterlijk 12 mei 2027", set()), ("12 Mei 2027", set()),
    ("Beste Mei,", {MEI}), ("een roos in de tuin", set()), ("Beste Roos,", {ROOS}),
])
def test_who_a_letter_names(text: str, who: set[PersonNames]) -> None:
    assert named_persons(text, [JAN, EVA, ALONE, MEI, ROOS]) == {p.person_id for p in who}

def test_an_initial_that_fits_two_counts_for_both() -> None: ...  # Jan and Joke, "J. de Vries"
def test_two_persons_with_the_same_full_name_both_count() -> None: ...
def test_a_person_linked_to_the_letter_counts_without_a_name() -> None: ...

@pytest.mark.parametrize(("text", "sender", "found"), [
    ("Vattenfall\nPostbus 1", "Vattenfall N.V.", True),
    ("J. Jansen\nDorpsstraat 1\n\nVattenfall Klantenservice", "Vattenfall", True),
    ("x " * 600 + "Vattenfall", "Vattenfall", False),
    ("ING Bank\nPostbus 1", "ING", True),
    ("J. Jansen\nDorpsstraat 1\n1234 AB Teststad\n\nING", "ING", True),
    ("Vergunning van de gemeente", "ING", False), ("ons kenmerk", "NS", False),
    ("ing. J. Jansen", "ING", False),
    ("Belastingdienstverlening Jansen", "Belastingdienst", False),
])
def test_a_sender_counts_at_the_top_of_the_letter(text: str, sender: str, found: bool) -> None:
    assert names_sender(text, sender) is found

def test_a_confirmed_sender_counts_wherever_it_stands() -> None: ...
def test_the_first_reason_in_the_fixed_order_is_given() -> None: ...  # all four hold -> "person"
def test_no_choices_look_at_nothing() -> None:
    assert kept_by(FACTS, Choices(), explodes) == ""
```

- [ ] **Step 2: See them fail** from plain Python.
- [ ] **Step 3: Implement.** `named_persons` is the union of three:
  - `match_addressees`: a full name or variant, whoever shares it. A name of one word counts only with a capital and not as the month of a date.
  - the keys of `person_tags` of `mask_text(text, known, MaskPolicy())`: a name only one person can have. The masker gives a shared surname no person, also not with an initial, so:
  - a surname (each half of a double one) with initials before it or after a comma, whose first initial is that of the person's first name.

  Use the whole text, not the part cut to size. `names_sender`: the first 1,000 characters, whole words, without a legal form, in any case. A name of three characters or fewer counts only written exactly as the administrator typed it.
- [ ] **Step 4: Verify** from plain Python; CI `backend-tests`.
- [ ] **Step 5: Commit** `feat(pipeline): judge a letter against the choices of the workspace`

---

### Task 3: Store the choices and keep the letters home

**Files:**
- Modify: `backend/apps/pipeline/models.py`, `exclusions.py`, `steps.py`, `preview.py`
- Create: `backend/apps/pipeline/migrations/0013_ai_exclusion.py`, `backend/tests/test_pipeline_ai_exclusions.py`
- Test: extend `test_pipeline_exclusions.py` (its typed wrappers and the comparison with an `Outcome` follow the new `Kept`), `test_pipeline_last_check.py`, `test_pipeline_ai_pause.py`

**Interfaces:**
- Consumes: `kept_by`, `Choices`, `LetterFacts`.
- Produces: `AIExclusion(WorkspaceModel)` with `kind` (`person`, `sender`, `subject`, `source`), `person` (FK, null, CASCADE, in `same_workspace_fields`), `sender` (max 200), `sender_key` (max 200, `lists.without_legal_form`), `code` (max 20: a subject, or `watch_folder`), `rule` (`never`; `ask` comes with part C). `Outcome.EXCLUDED_CHOICE = "excluded_choice"`. `exclusions.Kept(logged: Outcome, reason: str)`; `exclusion(document, *, outside, names: NameReader) -> Kept | None`; `exclusions.stored_choices(workspace_id) -> Choices`; `NameReader.named(text, persons) -> frozenset[UUID]`, which remembers its last answer.

- [ ] **Step 1: Write the failing tests**, on the real request body of the fake provider

```python
@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize(("choice", "letter", "reason"), [
    ({"kind": "person", "person": "Jan de Vries"}, "Geachte heer J. de Vries,", "person"),
    ({"kind": "sender", "sender": "Vattenfall"}, "Vattenfall\nPostbus 1", "sender"),
    ({"kind": "subject", "code": "health"}, "Uw afspraak op de polikliniek", "subject_health"),
    ({"kind": "source", "code": "watch_folder"}, "Beste lezer", "scan_folder"),
])
def test_a_letter_on_nooit_goes_to_no_service(...) -> None:
    ...
    assert provider.requests == []
    assert (letter.status, letter.ai_kept_reason) == ("needs_review", reason)
    assert log.outcome == "excluded_choice"
    assert reason not in json.dumps(model_to_dict(log), default=str)
```

  And, each with its own test:
  - A letter none of the choices touches gives the byte-identical request of a workspace without rows.
  - A private letter and an external service: `excluded_private` and `ai_kept_reason == ""`, whatever choice holds.
  - A private letter on the own network that a choice keeps: the log says `excluded_private`, the letter itself says the real reason.
  - A flag or a label wins over a choice: the known outcome and `ai_kept_reason == ""` (the label may be one the reader may not see).
  - A choice made between two tries: no second request; one row, `failed`; the letter is read without AI; `ai_kept_reason == ""`, because its text did leave.
  - A pause and a choice both hold: no log row and `ai_kept_reason == ""`, as part A does for a flag. Also after a failed first try.
  - The person list for another letter is the same with and without the choice, under every preset and on the own network.
  - No masking under the lock: `mask_text`, patched to fail inside a transaction, still lets a letter of an unchanged workspace through. A person renamed in between is judged by the new name.
  - The autopilot does nothing with such a letter.
  - The letter preview gives the reason, or without one the outcome (`reason or logged`), so `sends` is false for every kept letter; and no text.
  - `kind` with the wrong target, two rows for one target, and a person of another workspace are refused by the database or `save`.
  - As `brievie_app` in workspace B, the rows of workspace A do not exist.
- [ ] **Step 2: Implement.** Order in `exclusion`: private, letter flag, label, what the rules settle, then `kept_by`. A letter that is private, or that a rule makes private, is always logged `EXCLUDED_PRIVATE`; its `reason` is that of the choice only when the choice is what kept it. `_ask` passes the `Kept` on, and `_last_check` empties its `reason` once a try has left; `_kept_reason` writes what it is given and never works out a choice again. `run_pipeline` makes one `NameReader`: when a person stands among the choices it reads text and persons in a short transaction without a lock, and judges them after it. Under the lock the same text and persons cost nothing; only when they changed the letter is judged there. Constraints: one row per target per workspace, and a check that each kind has exactly its own field. `enable_rls("pipeline_aiexclusion")`.
- [ ] **Step 3: Verify.** CI `backend-tests` and `migrations`; every existing exclusion test green with the same outcomes.
- [ ] **Step 4: Commit** `feat(pipeline): keep letters from the AI by person, sender, subject and scan folder`

---

### Task 4: The log tells nothing about a letter somebody may not read

**Files:**
- Modify: `backend/apps/pipeline/send_log.py`, `api.py`, `schemas.py`
- Create: `backend/tests/test_leak_ai_exclusions.py`; add `send_log.entries` to `SEAM_READS` in `test_visibility_seams.py`

**Interfaces:**
- Changes: `send_log.entries(membership: Membership, *, before, before_id, limit)`. Rows are left out when the letter is not in `visible_documents(membership)` and the row is `excluded_choice`, or `excluded_private` with host `local`.

- [ ] **Step 1: Write the failing tests** in a business workspace where the administrator does not see everybody's post

```python
def test_a_choice_cannot_search_letters_the_admin_may_not_read() -> None:
    # The same hidden letter: kept by a choice, and read during a pause that ended again.
    kept = answers_after(choice=sender("Bureau Schuldhulp"), paused=False, letter=hidden_letter)
    paused = answers_after(choice=sender("Bureau Schuldhulp"), paused=True, letter=hidden_letter)
    assert kept == paused  # request log, choices, audit log, dashboard counts

def test_the_admin_sees_the_row_of_a_letter_they_may_read() -> None: ...
def test_a_page_is_full_when_rows_were_left_out() -> None: ...  # 60 hidden, 50 shown -> 50 rows
def test_a_private_letter_and_an_external_service_stays_as_it_was() -> None: ...
def test_a_purged_letter_leaves_no_such_row() -> None: ...
```

- [ ] **Step 2: Implement** the filter in the query (`Exists`), before the limit. Nothing changes in what is stored.
- [ ] **Step 3: Verify.** CI `backend-tests` and `Visibility performance`.
- [ ] **Step 4: Commit** `fix(pipeline): the send log leaves out exceptions for letters the reader may not see`

---

### Task 5: Set and read the choices

**Files:**
- Create: `backend/apps/pipeline/exclusion_settings.py`, `backend/tests/test_pipeline_ai_exclusions_api.py`
- Modify: `backend/apps/pipeline/api.py`, `schemas.py`, `backend/apps/audit/codes.py`, `backend/apps/people/services.py` (`delete_person`), `backend/tests/test_audit_record.py` (the closed list), `docs/api/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces:**
- `exclusion_settings` is the only writer of `AIExclusion`: `set_exclusion(*, workspace_id, target: Target, never: bool, confirmed: bool, actor: Actor) -> None` with `Target(kind, person_id=None, sender="", code="")`; `listed(membership) -> Listed`; `any_set(workspace_id) -> bool`; `MAX_SENDERS = 200`.
- `GET …/ai/exclusions` (`listAiExclusions`), administrators only, `no-store`: `{persons: [{id, name}], senders: [str], subjects: [{code, never, words: [str], together: [str]}], scan_folder: bool, known_senders: [str]}`. `known_senders` are `steps.known_senders` of the caller, at most 200, without those on the list.
- `PUT …/ai/exclusions` (`setAiExclusion`), administrators only, `60/10m`: `{kind, person_id: UUID | null = null, sender: str = "", code: str = "", never: bool, confirmed: bool = false}`; answers the list.
- `AiChoicesOut.exceptions: bool = False`, for every member.
- `AuditCode.AI_EXCLUSION_CHANGED` with values `kind`, `code` (a subject or `watch_folder` only) and `on`.

- [ ] **Step 1: Write the failing tests**
  - Off without `confirmed`: 409 `ai_exclusion_confirm_needed`, "Nieuwe brieven die hierdoor thuisbleven, gaan dan weer naar de AI.", and nothing changed. On never asks. Setting what is already so changes nothing and writes no audit row.
  - One audit row per change. The row of a person or sender holds neither name nor id: `{"kind": "sender", "on": true}`.
  - 422 `ai_exclusion_invalid` for a target that does not fit its kind, an unknown code, a sender shorter than 2 or longer than 200 characters, one of only punctuation, one that holds a BSN. The message repeats nothing that was sent.
  - 409 `ai_exclusions_full` for sender 201. "Vattenfall" and "Vattenfall N.V." are one sender.
  - 404 `person_not_found` for a person of another workspace.
  - A member: 403 on both, and `exceptions` true in `getAiChoices`. A device token: 401. No answer a member can get names a person, sender or subject of the list.
  - `known_senders` holds no sender of a letter the administrator may not read, nor of a private one.
  - Deleting a person who stands on "Nooit" removes the row with an audit row; archiving keeps it, and letters that name them stay home.
  - Two administrators set the same target at once: one row, no 500.
- [ ] **Step 2: Implement.** Thin endpoints. Lock the workspace's `AISettings` row for each write (`settings_service._locked_row`, made public), so a write and a stand change follow each other. For a person: first the person, then `AISettings`, the order `delete_person` gets too; test both at once. `people.services` imports `exclusion_settings` inside the function, or the imports go in a circle. Run `make openapi` in CI or through the existing helper, then `gen:api`.
- [ ] **Step 3: Verify.** CI `backend-tests`, contract tests included.
- [ ] **Step 4: Commit** `feat(pipeline): administrators choose which letters no AI reads`

---

### Task 6: Block 3 of the page, the letter and the log

**Files:**
- Create: `web/src/components/ai-exceptions.tsx`, `ai-exceptions.test.tsx`
- Modify: `web/src/components/ai-kept-panel.tsx`, `never-to-ai.tsx`, `ai-send-log.tsx`, `ai-outgoing.tsx`, `web/src/components/ai-stand.tsx`, `web/src/routes/people-detail.tsx` (the delete dialog), the web list of audit codes (`audit-codes.ts`), `web/src/api/queries.ts`, both catalogues

**Interfaces:**
- Consumes: `listAiExclusions`, `setAiExclusion`, `AiChoicesOut.exceptions`, `ai_kept_reason`, `excluded_choice`.
- Produces: `AiExceptions({ workspaceId })` for administrators.

- [ ] **Step 1: Write the failing tests**
  - Below the three fixed lines of part A, an administrator gets four rows: **Onderwerpen**, **Personen**, **Afzenders**, **Scanmap**.
  - A subject and the scan folder are a switch "Nooit naar AI" that saves at once when it goes on. Off opens a dialog: "Nieuwe brieven over gezondheid gaan dan weer naar {dienst}. Doorgaan?" With AI off it says "zodra AI aan staat". Cancel puts the switch back; focus returns to it. Removing a name asks the same: "Nieuwe brieven waarin Jan de Vries staat, gaan dan weer naar {dienst}." and "Nieuwe brieven van Vattenfall gaan dan weer naar {dienst}."
  - Under the subjects: "Brievie zoekt naar woorden en mist soms een brief. Dit werkt alleen bij Nederlandse brieven." with "Bekijk de woorden", folded; it says which words count only beside another. While debts or justice are off: "Wil je deze brieven ook thuishouden? Er staan vaak termijnen in. Die zoek je dan zelf op."
  - Persons and senders: a list with a remove button per name ("Haal Vattenfall van de lijst"), and one field with suggestions to add. The person field offers only existing persons; the sender field also takes free text. After adding, focus stays in the field and a status line says what was added.
  - Persons: "Telt als de naam in de brief staat. Hebben meer mensen hier dezelfde achternaam? Dan telt die alleen met een voorletter erbij. Een AI op je eigen netwerk krijgt nog wel de lijst met namen." Senders: "Telt als de naam bovenaan de brief staat."
  - Above the four: "Dit geldt voor nieuwe brieven, ook bij een AI op je eigen netwerk. Wat al verstuurd is, haal je niet terug."
  - The summary line: "Privébrieven gaan niet naar internet. Nooit naar AI: gezondheid, 2 personen, 1 afzender, label Zorg".
  - The top line of the page: an administrator reads "4 uitzonderingen: die brieven gaan niet naar de AI.", a member "Er zijn uitzonderingen." Without exceptions neither.
  - A member sees no names, subjects or rows: only "Een beheerder heeft uitzonderingen ingesteld. Op de brief zelf staat het als dat zo is.", and nothing at all without exceptions.
  - The letter: "Gelezen zonder AI:" with, per reason, "een persoon in deze brief staat op Nooit naar AI", "deze afzender staat op Nooit naar AI", "deze brief gaat over gezondheid", "… over schulden", "… over politie of justitie", "deze brief komt uit de scanmap". An unknown code shows no line. A failed letter shows none.
  - "Wat ziet de AI?" gives the same reasons in the present tense, without text.
  - The log: "Niet verstuurd: keuze van de werkruimte", and under the log: "Mag je een brief niet zien? Dan staat hier niet dat hij door een uitzondering thuisbleef." On the own network a private letter keeps its neutral line.
  - Deleting a person who stands on the list: the dialog adds "Deze persoon staat op Nooit naar AI. Die keuze verdwijnt ook."
- [ ] **Step 2: Implement.** Use the switch of part A (`AiToggle`), `ConfirmDialog` and a `ComboBox` of React Aria: the first in this app, styled like the `Select` of `label-picker.tsx`. A press sends only its own target and never a list from the cache. After every save invalidate `["workspaces", workspaceId, "ai"]`. A lost answer reads the list again before it shows a state.
- [ ] **Step 3: Verify** with the static checks; CI job `web`.
- [ ] **Step 4: Commit** `feat(web): choose which letters no AI reads`

---

### Task 7: Documents and the proof on a real server

**Files:**
- Modify: `docs/PRIVACY.md`, `docs/DECISIONS.md`, `docs/GLOSSARY.md`, `CLAUDE.md`, `CHANGELOG.md`

- [ ] **Step 1: Text.** PRIVACY: the four choices, what counts, the measured numbers of task 1 with their size and that the letters were invented, what the log leaves out and what an administrator can still work out (decision 7), what a member can (decision 8), and that the own network still gets the list of names. DECISIONS: the ten decisions above. GLOSSARY: Uitzondering / Exception, Onderwerp / Subject, Scanmap / Scan folder. CLAUDE.md: `exclusion_settings` as the only writer; `exclusion` returns `Kept`, whose `reason` never goes to a log; names are read before the lock (`NameReader`); `send_log.entries` takes the reader; `listAiExclusions` and `setAiExclusion` are session-only. CHANGELOG under the next version.
- [ ] **Step 2: Drive the built image** on a throw-away server (own project name, port above 18000, disposable volumes, a fake AI service), upgraded from a build of `main` before part B:
  - After the upgrade a letter's request is the same as before, and the list is empty.
  - Per kind: on, a letter, read what the fake service received (nothing); off with the dialog, a letter (one request). Once with `external`, once with `local`, the scan folder with a real file in the folder.
  - An administrator without sight of a colleague's post: put that sender on the list, let the letter arrive, and compare every AI answer and the page with the same letter during a pause.
  - A member's view: search all AI answers for a name on the list.
  - The page and a letter in Dutch and English, at 1280 and 375 pixels, by keyboard alone, axe without findings.
- [ ] **Step 3: Review.** One independent review of the whole branch and one security review (what leaves the server, and what the page, log, preview and errors tell), by reviewers who did not build it. Fix, and check each fix.
- [ ] **Step 4: Commit** `docs: letters no AI reads, by person, sender, subject and scan folder`

## Coverage of the spec

| Spec, part B | Task |
|---|---|
| S 3 one list with persons, senders, subjects, scan folder; member sees only that there are exceptions | 5, 6 |
| S 5 subjects with readable word lists; "Brievie mist soms een brief" | 1, 6 |
| S 5 persons and senders: when they count | 2, 3 |
| S 5 existing workspaces do not change | 3, 7 |
| S 2 point 4, a short yes for more letters | 5, 6 |
| S 6 the log gives no reason; the letter does | 3, 4, 6 |
| S 7 `AIExclusion`, `excluded_choice`, `exclusion` as the one decision, reason and log apart | 3 |
| S 10 measured on invented letters | 1, 7 |

Not in part B: "Eerst vragen", "Bij elke brief eerst vragen", the release button and the default for a new workspace (C); own words (D); retention, export and the message to members (E). The page shows nothing that points at them.
