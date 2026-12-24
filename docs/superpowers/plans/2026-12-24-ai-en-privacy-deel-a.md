# AI and privacy, part A Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One page "AI en privacy" where an administrator sees and sets what the AI does, what goes along, which letters do not and what was sent; with tasks on or off, a pause, fewer persons under Volledig, and "verstuurd op" on each letter.

**Architecture:** The stored choice becomes one value, `SendState`, that every request and both previews use; `outgoing.prepare` is the only place that applies it. The instruction, the schema and the reading of the answer follow the tasks of the request itself, and so does the autopilot. The page is a new composition over the existing endpoints plus four new ones.

**Tech Stack:** Python 3.13, Django 6.1, Django Ninja, PostgreSQL 18, React 19, React Aria, TanStack Query, Lingui. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-23-ai-en-privacy-design.md` (approved by the owner on 24 December 2026), cited as "S 5". Part A only (S 8).

## Decisions made in this plan

The owner can correct these when reading the plan.

1. **Labels under Streng ask for a new notice (version 4).** S 5 lets labels be switched on after choosing Streng. Notice 3 says Streng never sends them, so this is the one place where part A can send more. Until an administrator agrees to version 4, label names stay back under Streng.
2. **The own network keeps the whole person list.** "Fewer persons" (S 5) holds for Volledig at a service on the internet. Switching tasks off does hold for the own network.
3. **A stored "labels off" now also holds for the own network.** Until now it was ignored there. The release notes say so.
4. **The migration switches labels off for Streng, except on the own network.** S 7 names only external workspaces. With AI off the same row would otherwise show "Streng, aangepast", which nobody chose.
5. **Switching AI off ends a pause.** Changing the service or model keeps it. Resuming asks for a short yes on the screen and needs no new agreement.
6. **A letter read during a pause says so** (`Document.ai_kept_reason = "paused"`). Part C puts its button there. In part A the page says plainly that these letters are not sent later by themselves.
7. **"Verstuurd op" shows only requests that left** (`sent`, `failed`). Why a letter was kept can name a label the reader may not see.
8. **The own network never asks for agreement.** The notice is about a service on the internet. Moving to such a service asks for consent to everything that is on.
9. **Choices save at once, per switch**, as the autopilot does now. The API takes only the changed switches, so an old page cannot switch another one back on.

## Global Constraints

- S 2: a recognised BSN never goes along; a private letter never goes to a service on the internet; when the last check finds something, nothing goes; sending more per letter needs agreement to the whole notice; sending less never asks; one builder (`outgoing.prepare`) makes the request and the preview.
- S 7: additive only; database defaults on new columns; `settings_service` is the only writer, one audit row per change; `decide_confirmation` stays pure and unchanged.
- "A field added to an existing API schema has a default (never newly required)"; "Nullable fields in API schemas are primitives only, and nullable inputs have a default"; the contract test forbids `anyOf`.
- Every non-2xx body: `{"code": "<snake_case>", "message": "<Dutch sentence>"}` through `ApiError`. New endpoints: `auth=session_auth`, camelCase `operation_id`, thin.
- `mypy --strict` and `ruff check` clean. No `Any`, no bare `except`. Code and comments in English; every visible string in Dutch (B1) and English.
- S 2, point 6: `tasks` lists what is on. A code that a later version adds is never put in it by a migration.
- No letter text, names or keys in logs, the send log or the audit log.
- With every task on, the instruction and the schema stay **byte-identical** to 0.10.1.
- **Never run docker, make test, pytest or pnpm on the owner's Mac.** Static checks, `lingui extract` and plain Python run locally (`scratchpad/check.sh`, `scratchpad/djenv.sh`). "CI" below means: push and read that job. For a pure function, call it with the test's own input from plain Python first; for the rest, push the test commit alone when the red state is not evident from the code.
- Work only in a clone in the scratchpad, on `feat/ai-privacy-page-a`. Never in the live install folder. One pull request for the whole part; no version bump in it.
- Commits end with `Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>`.

## Review Focus

1. **The AI leaves out a field that was asked** (`acties` missing). It must stay an unusable answer, never "no tasks", or the autopilot confirms a letter whose deadline nobody saw. Task 1.
2. **The AI returns something that was switched off.** It is dropped and stored nowhere. Task 1.
3. **A setting changes between two tries.** The second request follows the new choice, also when only a task changed. Task 3.
4. **Pause with a broken key, or pressed while a letter is read.** The letter does not fail; it is read without AI. Task 6.
5. **A letter the caller may not see, or one in the trash, in the per-letter list.** 404, as for a letter that does not exist. Task 7.

## File Map

| File | What | Task |
|---|---|---|
| `backend/apps/pipeline/choices.py` | `AI_TASKS`, `CONFIRM_TASKS`, `ExtractionRequest.tasks` | 1 |
| `backend/apps/pipeline/schema.py`, `providers.py` | schema and instruction per task | 1 |
| `backend/apps/pipeline/outgoing.py` | `parse_answer` and `prepare` with tasks | 1, 2 |
| `backend/apps/pipeline/masking/values.py`, `lists.py` | `named_persons_only`; labels follow only `label_names` | 2 |
| `backend/apps/pipeline/models.py`, migration `0011_ai_tasks_pause.py` | `tasks`, `paused`, log `shared`, index | 3 |
| `backend/apps/pipeline/settings_service.py` | state in force, notice 4, writers | 3, 4, 5, 6 |
| `backend/apps/pipeline/steps.py`, `preview.py` | one state for sending and previews | 3, 5, 6, 7 |
| `backend/apps/documents/models.py`, `schemas.py`, migration `0044` | `ai_kept_reason` | 6 |
| `backend/apps/pipeline/send_log.py` | `shared`, `letter_entries` | 7 |
| `backend/apps/pipeline/api.py`, `schemas.py` | four endpoints, added fields | 3 to 7 |
| `web/src/components/ai-*.tsx`, `web/src/routes/ai.tsx` | the page | 8, 9, 10 |
| `docs/PRIVACY.md`, `DECISIONS.md`, `GLOSSARY.md`, `CLAUDE.md`, `CHANGELOG.md` | text | 11 |

---

### Task 1: Ask only for the tasks that are on, and read the answer by them

**Files:**
- Modify: `backend/apps/pipeline/choices.py`, `schema.py`, `providers.py`, `outgoing.py`, `steps.py` (the `parse_answer` call)
- Test: create `backend/tests/test_pipeline_tasks.py`, `backend/tests/fixtures/extraction_prompt_nl.txt` and `extraction_prompt_en.txt`

**Interfaces:**
- Produces: `AI_TASKS: tuple[str, ...] = ("summary", "actions", "payment", "persons")`; `CONFIRM_TASKS: frozenset[str] = frozenset({"actions", "payment", "persons"})`; `ExtractionRequest.tasks: frozenset[str]` (default all); `system_prompt(summary_language: str = "nl", tasks: frozenset[str] = frozenset(AI_TASKS)) -> str`; `parse_answer(raw: str, tag_map: TagMap, tasks: frozenset[str]) -> Answer | None`.
- Labels are no code here: they stay `privacy_label_names`, and an empty label list already leaves `labels` out of the schema.

- [ ] **Step 1: Freeze today's instruction.** Write `system_prompt("nl")` and `system_prompt("en")` of the untouched code to the two fixtures. `extraction_schema.json` already holds the schema.

- [ ] **Step 2: Write the failing tests** (pure, no database)

```python
ALL = frozenset(AI_TASKS)
FIELDS = {
    "summary": {"samenvatting_b1"},
    "actions": {"acties"},
    "payment": {"factuur"},
    "persons": {"op_naam_van", "nieuwe_personen"},
}

@pytest.mark.parametrize("language", ["nl", "en"])
def test_with_every_task_the_instruction_is_the_one_of_0_10_1(language: str) -> None:
    fixture = FIXTURES / f"extraction_prompt_{language}.txt"
    assert system_prompt(language, ALL) == fixture.read_text(encoding="utf-8")

@pytest.mark.parametrize("on", [frozenset(c) for n in range(5) for c in combinations(AI_TASKS, n)])
def test_schema_and_instruction_hold_exactly_the_tasks_that_are_on(on: frozenset[str]) -> None:
    schema = json_schema(replace(REQUEST, tasks=on))  # REQUEST has a person and a label
    prompt = system_prompt("nl", on)
    for task, names in FIELDS.items():
        for name in names:
            assert (name in schema["properties"]) is (task in on)
            assert (name in schema["required"]) is (task in on)
            assert (f'"{name}"' in prompt) is (task in on)
    assert {"afzender", "documenttype", "dagtekening", "labels"} <= set(schema["required"])
    assert "default" not in json.dumps(schema)

@pytest.mark.parametrize("name", ["samenvatting_b1", "acties", "factuur"])
def test_an_answer_without_a_field_that_was_asked_is_unusable(name: str) -> None:
    assert parse_answer(json.dumps(without(ANSWER, name)), NO_TAGS, ALL) is None

@pytest.mark.parametrize("task", AI_TASKS)
def test_what_was_not_asked_is_dropped(task: str) -> None:
    payload = parse_answer(json.dumps(ANSWER), NO_TAGS, ALL - {task}).payload
    assert EMPTY[task](payload)  # "" / [] / None / no addressees and no new persons
    assert payload.sender.name == ANSWER["afzender"]["naam"]
```

- [ ] **Step 3: Test the real request body per provider.** In `test_pipeline_providers.py` and `test_pipeline_anthropic.py`, through the existing `MockTransport`, once per task: `test_the_body_leaves_out_a_task_that_is_off`. The instruction and the schema in the captured JSON body hold none of `FIELDS[task]`.

- [ ] **Step 4: See them fail.** Call the functions from plain Python with these inputs. Expected: `TypeError` for the new arguments.

- [ ] **Step 5: Implement.**
  - `ExtractionPayload`: `summary` default `""`, `actions` default empty list, `invoice` default `None`.
  - `json_schema(request)`: drop the properties of tasks that are off, and every `default` at every level.
  - `system_prompt`: keep `extract_nl.txt` as one file. Lines that start with these belong to a task: `- "samenvatting_b1"` (summary), `- "acties"` (actions), `- "factuur"` and `- In "factuur"` (payment), `- "op_naam_van"` and `- "nieuwe_personen"` (persons). With persons off the line `- Kies bij "op_naam_van" en "labels"` becomes `- Kies bij "labels" nooit een label dat niet in de lijst staat.` The cache key includes the tasks.
  - `parse_answer`: after validation every asked field must be in `model_fields_set`, else `None`. `op_naam_van`, `nieuwe_personen` and `labels` may still be missing, as now. Then empty the fields that were not asked.
  - `steps._ask` passes `outgoing.request.tasks`; both providers pass `request.tasks` to `system_prompt`.

- [ ] **Step 6: Verify.** The plain Python calls give the asserted values. CI `backend-tests` is green, `test_pipeline_validation.py` and `test_pipeline_summary_language.py` included.
- [ ] **Step 7: Commit** `feat(pipeline): ask the AI only for the tasks that are on`

---

### Task 2: One builder applies tasks, labels and persons

**Files:**
- Modify: `backend/apps/pipeline/outgoing.py`, `masking/values.py`, `masking/lists.py`, and every `prepare` call (`steps.py`, `preview.py`, `tests/test_pipeline_outgoing_private_senders.py`)
- Test: `backend/tests/test_pipeline_tasks.py`, `backend/tests/test_pipeline_privacy_presets.py`

**Interfaces:**
- Consumes: Task 1.
- Produces: `prepare(letter: Letter, preset: str, policy: MaskPolicy, tasks: frozenset[str]) -> Outgoing` (`tasks` has no default, so no caller forgets it); `Outgoing.tasks: frozenset[str]`; `MaskPolicy.named_persons_only: bool = False`; `mask_label_list` looks at `policy.label_names` only.

- [ ] **Step 1: Write the failing tests**

```python
def test_full_sends_only_the_persons_the_letter_names() -> None:
    out = prepare(letter("Geachte Jo Smit, ...", persons=[JO, SAM]), "full", FULL, ALL)
    assert [c.name for c in out.request.persons] == ["Jo Smit"]
    assert "Sam Bakker" not in user_message(out.request)
    assert "Geachte Jo Smit" in out.request.text  # the text itself stays whole

def test_the_own_network_gets_every_person() -> None:
    out = prepare(letter("Geachte Jo Smit, ...", persons=[JO, SAM]), "full", MaskPolicy.bsn_only(), ALL)
    assert [c.name for c in out.request.persons] == ["Jo Smit", "Sam Bakker"]

@pytest.mark.parametrize(("preset", "policy"), EVERY_PRESET)
def test_with_persons_off_no_list_goes_along(preset: str, policy: MaskPolicy) -> None:
    out = prepare(letter("Geachte Jo Smit, ...", persons=[JO]), preset, policy, ALL - {"persons"})
    assert out.request.persons == ()
    assert "Personen (op naam van)" not in user_message(out.request)
    assert out.request.tasks == ALL - {"persons"}

def test_a_name_variant_counts_as_named() -> None: ...   # "J. Smit" in the letter keeps Jo in the list

def test_strict_sends_labels_only_when_they_are_on() -> None: ...  # label_names True: the list; False: ()
```

- [ ] **Step 2: Implement.** Persons under `named_persons_only`: the keys of `person_tags` of `mask_text(text, known, MaskPolicy(Preset.MASKED, frozenset({Category.NAMES})))`, so Volledig recognises exactly whom Gemaskeerd recognises. `mask_policy` gives `label_names=False` for `strict` until Task 4 brings the notice for it, so no commit in between sends labels under Streng. (`person_tags` is empty when names are not masked, so the result at hand cannot be used.) The guard's check for unknown persons keeps reading the unfiltered `letter.request.persons`.
- [ ] **Step 3: Verify** in plain Python, then CI: `test_ai_masking_guard.py`, `test_ai_masking_fixture.py` and `test_pipeline_outgoing_private_senders.py` stay green.
- [ ] **Step 4: Commit** `feat(pipeline): one builder applies tasks, labels and named persons`

---

### Task 3: Store the tasks and use one state for sending and previews

**Files:**
- Modify: `backend/apps/pipeline/models.py`, `settings_service.py`, `steps.py`, `preview.py`, `schemas.py`, `api.py`
- Create: `backend/apps/pipeline/migrations/0011_ai_tasks_pause.py`
- Test: create `backend/tests/test_pipeline_ai_choices.py`; modify `test_pipeline_ai_privacy_api.py`

**Interfaces:**
- Consumes: Task 2.
- Produces:
  - `AISettings.tasks` (JSON list, default all four), `AISettings.paused` (False), `AIRequestLog.shared` (JSON list, default `[]`), index `(workspace, document_id, -created_at)` named `pipeline_airequest_letter`.
  - `Privacy.tasks: frozenset[str]`, `Privacy.label_names_in_force: bool`, `SendState.tasks: frozenset[str]`, `SendState.shared: tuple[str, ...]`.
  - `applied(row: AISettings | None) -> Applied(preset, policy, tasks, shared)`: used by `send_state` **and** `preview.letter_preview`.
  - `configure_tasks(*, workspace_id: UUID, changes: Mapping[str, bool], acknowledged: bool, actor: Actor) -> Privacy`, with `labels` as fifth key.
  - `deviations(found: Privacy) -> tuple[str, ...]`: codes `addresses_shown`, `contact_shown`, `numbers_shown`, `label_names_off`, `label_names_on`, `summary_off`, `actions_off`, `payment_off`, `persons_off`.
  - `getAiChoices` (any member) and `updateAiChoices` (admin) on `/ai/choices`.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_every_existing_workspace_keeps_every_task` | after the migration: `tasks == list(AI_TASKS)`, `paused is False`, also for a raw INSERT |
| `test_a_task_switched_off_changes_the_real_request` | per task, external and local: run `run_pipeline` with a recording provider and read its request; the field is not asked |
| `test_labels_off_holds_on_the_own_network_too` | the recorded request has no labels |
| `test_a_task_changed_between_two_tries_counts_for_the_second` | the first answer is unusable and `persons` goes off during it: the second request has no person list |
| `test_a_broken_task_list_asks_nothing_extra` | stored `"kapot"`, `[1]` or `["unknown"]`: tasks in force are empty |
| `test_the_preview_is_what_leaves_for_every_task` | preview and recorded request equal, per task switched off, external and local |
| `test_switching_off_never_asks` | each of the five without `acknowledged`: 200 and one audit row |
| `test_persons_or_labels_on_asks` | with an external service: 409 `ai_privacy_ack_required`; with `acknowledged` 200 and one `notice_agreed` row whose `shared` holds `persons` or `label_names` |
| `test_the_own_network_never_asks` | local or off: persons and labels on give 200 without `acknowledged`; switching to an external service later asks for consent to the whole notice, which names both |
| `test_summary_actions_and_payment_on_never_ask` | 200 without `acknowledged` |
| `test_persons_as_codes_are_not_called_readable` | `SendState.shared` holds `persons` under full, not under masked or strict |
| `test_only_the_switches_sent_change` | `{"summary": false}` leaves a `payment` that another admin just switched off |
| `test_a_member_reads_the_choices_and_changes_nothing` | GET 200, PUT 403, a device token 401 on both |

- [ ] **Step 2: Implement.**
  - Migration `0011`: `AddField` with database defaults, as `0010`.
  - Reading `tasks`: a list of strings, unknown codes skipped; anything else counts as empty.
  - `applied`: external gives the preset in force, its policy (`named_persons_only=True` for `full`) and the tasks; local gives `full`, `bsn_only()` with the stored `label_names`, and the tasks.
  - `send_state` and `letter_preview` both call `applied`. `_ask` compares `(preset, policy, tasks)` before it reuses a request.
  - `sample_preview` uses the stored tasks.
  - `shared_items` gets the tasks: `persons` when that task is on, under every preset (this set is what agreement is asked for). `SendState.shared` is what goes along **readable**: the same set, but `persons` only when names are not masked.
  - Move the agreement step (version, `AIConsentEvent`, audit) out of `configure_privacy` into one helper that `configure_tasks` uses too.
  - Audit: tasks as `workspace_setting_changed` with `setting` `ai_task_summary`, `ai_task_actions`, `ai_task_payment` or `ai_task_persons`; labels as now (`ai_privacy_changed`).
  - `AiChoicesOut`: `summary`, `actions`, `payment`, `labels`, `persons`, `paused` (bool), `differs` (list of the codes). `AiChoicesIn`: the first five as `bool | None = None`, and `acknowledged: bool = False`.
- [ ] **Step 3: Verify** with `check.sh`, then CI `backend-tests`, the contract and the migration jobs.
- [ ] **Step 4: Commit** `feat(pipeline): choose what the AI does per workspace`

---

### Task 4: Labels follow the stand, with notice version 4

This task holds decisions 1 and 4 and can be left out as a whole: labels then stay off under Streng, and Task 10 locks that switch there.

**Files:**
- Modify: `backend/apps/pipeline/settings_service.py`, `api.py`, `management/commands/configure_ai.py`
- Create: `backend/apps/pipeline/migrations/0012_strict_label_names.py`
- Test: `backend/tests/test_pipeline_ai_privacy_api.py`, `test_pipeline_privacy_presets.py`, `test_pipeline_configure_ai.py`

**Interfaces:**
- Consumes: Task 3.
- Produces: `default_label_names(preset: str) -> bool` (False for `strict`); `choose_label_names(before: Privacy, preset: str, given: bool | None) -> bool`, used by `configure_privacy`, `sends_more` and the command.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_the_migration_switches_labels_off_under_strict_only` | strict and external, strict and off: False; strict and local, masked, full: unchanged |
| `test_another_preset_sets_labels_to_its_default` | without `label_names`: masked to strict gives False, strict to masked gives True and asks; the same preset keeps what is stored; a given value always wins |
| `test_labels_under_strict_wait_for_notice_4` | stored on under notice 3: `notice_outdated`, no labels in the request, categories stay as agreed |
| `test_the_notice_says_it` | the notice names the switch for persons, that Volledig sends only persons Brievie recognises in the letter, and that labels can be switched on under Streng |
| `test_the_command_asks_about_what_it_will_store` | `configure_ai --privacy masked` from strict shows and stores the label default |

- [ ] **Step 2: Implement.**
  - Migration, per workspace under `workspace_context(..., actor=SYSTEM)` (as `0007`; forced RLS binds the owner too): `UPDATE pipeline_aisettings SET privacy_label_names = false WHERE workspace_id = %s AND privacy_preset = 'strict' AND mode <> 'local'`.
  - `mask_policy` passes the stored label choice for `strict` too, and `shared_items` counts `label_names` under `strict`.
  - `EXTERNAL_NOTICE_VERSION = 4`, `STRICT_LABELS_FROM_NOTICE = 4`. Outdated categories and outdated labels are two checks; `notice_outdated` is either one. `Choice.sentence()` names labels on under Streng and persons off.
- [ ] **Step 3: Verify** with `check.sh`, then CI `backend-tests` and the migration jobs.
- [ ] **Step 4: Commit** `feat(pipeline): labels follow the stand, with a new notice`

---

### Task 5: The autopilot confirms only what the AI read in full

**Files:**
- Modify: `backend/apps/pipeline/steps.py`, `settings_service.py`, `api.py`, `schemas.py`
- Test: `backend/tests/test_autopilot_confirm.py`, `backend/tests/test_pipeline_autopilot_settings.py`

**Interfaces:**
- Consumes: `CONFIRM_TASKS`, `_Answer.request.tasks`, `configure_tasks`.
- Produces: `AiAutopilotOut.confirm_needs: list[str]` (default empty: the tasks that are off and that "zelf bevestigen" needs); `AutopilotError("needs_tasks")` as 409 `ai_autopilot_needs_tasks`.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_a_task_that_is_off_ends_confirming_itself` | for `actions`, `payment`, `persons`: `auto_confirm` goes off with its own audit row; `auto_organise` stays |
| `test_summary_and_labels_leave_confirming_alone` | `auto_confirm` stays on |
| `test_confirming_cannot_go_on_without_its_tasks` | 409 `ai_autopilot_needs_tasks`, also with `acknowledged`; switching off still works |
| `test_a_letter_asked_without_a_task_is_never_confirmed` | the request was made without `payment`, and the task and the autopilot are both on again when the answer is stored: the letter is `needs_review` |
| `test_a_row_changed_behind_our_back_does_not_confirm` | `auto_confirm` true and `tasks` without `actions` in the table: `autopilot_in_force(...).confirm` is False |
| `test_without_a_summary_a_letter_is_still_confirmed` | confirmed with an empty summary |

- [ ] **Step 2: Implement.** In `run_pipeline`, before `_confirm_guarded`: confirm only when `CONFIRM_TASKS <= answer.request.tasks`. `decide_confirmation` does not change. The refusal says: "Zet eerst taken en termijnen, betaalgegevens en personen herkennen aan. Zonder die drie kan Brievie een brief niet zelf bevestigen."
- [ ] **Step 3: Verify** in CI. `test_autopilot_decision.py` stays green without an edit.
- [ ] **Step 4: Commit** `feat(pipeline): no automatic confirm without tasks, payment and persons`

---

### Task 6: Pause

**Files:**
- Modify: `backend/apps/pipeline/settings_service.py`, `steps.py`, `preview.py`, `api.py`, `schemas.py`, `backend/apps/documents/models.py`, `backend/apps/documents/schemas.py`
- Create: `backend/apps/documents/migrations/0044_document_ai_kept_reason.py`
- Test: create `backend/tests/test_pipeline_ai_pause.py`

**Interfaces:**
- Produces: `is_paused(workspace_id: UUID) -> bool` (stored and AI not off); `set_paused(*, workspace_id: UUID, paused: bool, actor: Actor) -> None`; `pauseAi` (`PUT /ai/pause`, body `{"paused": bool}`, answers `AiChoicesOut`); `AiStatusOut.paused: bool = False`; preview reason `PAUSED = "paused"`; `Document.ai_kept_reason: str` (max 20, default `""`) and the same field on `DocumentOut`.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_a_paused_workspace_sends_nothing` | external and local: the recording provider got no request; the letter is `needs_review` with plain proposals; no send log row; `ai_kept_reason == "paused"` |
| `test_a_pause_with_a_broken_key_does_not_fail_the_letter` | the real `provider_for` with a key that no longer opens: `needs_review`, not `failed` |
| `test_a_pause_during_the_first_try_stops_the_second` | one request, one `failed` row, the letter read without AI |
| `test_after_the_pause_the_next_letter_goes_and_the_old_one_does_not` | the new letter is sent and its reason is `""`; the old one has no new request |
| `test_the_choice_survives_a_pause` | key, consent, preset, tasks and autopilot switches equal before and after |
| `test_switching_ai_off_ends_the_pause` | `paused` False; another model at the same address keeps it |
| `test_a_pause_needs_ai` | with AI off: 409 `ai_pause_needs_ai`; `paused: false` always answers 200 |
| `test_who_may_pause` | member 403, device token 401, admin 200 with one audit row `setting` `ai_paused`; the same value again writes none |
| `test_the_preview_says_paused` | `sends` False, `kept` `paused`, no text |
| `test_status_tells_every_member_and_an_invitee` | `paused` True in `getAiStatus` and in the invitation |

- [ ] **Step 2: Implement.** `provider_for` returns `None` for a paused row before it opens the key; `send_state` returns `None` too, since tests and callers pass their own provider. Both writes of the result set `ai_kept_reason`: `"paused"` when no AI answer came and the workspace is paused, else `""`. Database default `''`.
- [ ] **Step 3: Verify** in CI, the leak tests and the contract test included.
- [ ] **Step 4: Commit** `feat(pipeline): pause the AI and keep every choice`

---

### Task 7: What was sent, per letter

**Files:**
- Modify: `backend/apps/pipeline/send_log.py`, `steps.py`, `api.py`, `schemas.py`
- Test: `backend/tests/test_pipeline_send_log.py`; create `backend/tests/test_leak_ai_requests.py`

**Interfaces:**
- Consumes: `SendState.shared`, `AIRequestLog.shared`.
- Produces: `send_log.record(..., shared: Iterable[str] = ())`; `letter_entries(membership: Membership, document_id: UUID) -> list[AIRequestLog]` (at most 20, newest first); `listDocumentAiRequests` (`GET /documents/{document_id}/ai-requests`, throttle 60/10m, `no-store`); `AiLetterRequestOut`: `created_at`, `host`, `model`, `preset`, `outcome`, `masked_counts`, `shared`. `AiRequestLogEntryOut.shared: list[str]` with an empty default.

- [ ] **Step 1: Write the failing tests**

| Test | Asserts |
|---|---|
| `test_a_row_says_what_went_readable` | masked without numbers: `["label_names", "numbers", "sender"]`, no `persons`, since they went as codes; full: `persons` too; local: `[]` |
| `test_shared_holds_known_codes_only` | another string raises `ValueError` and writes no row |
| `test_a_reader_sees_every_request_that_left` | `failed` and `sent` of one letter, newest first; no row of another letter |
| `test_a_kept_letter_tells_no_reason` | for `excluded_private`, `excluded_flag`, `excluded_label` and `blocked_by_guard`: `[]` |
| `test_who_cannot_read_the_letter_gets_404` | a member without sight, a letter in the trash, another workspace, an unknown id: the same `document_not_found` |
| `test_a_device_token_gets_401` | 401 |

- [ ] **Step 2: Implement.** `letter_entries` starts with `documents.services.get_document` and then filters the outcome on `sent` and `failed`. The counts are the stored ones, which already leave out senders known only from private letters. The model may be shown: `ProposalOut.model` already is.
- [ ] **Step 3: Verify** in CI. The append-only tests stay green.
- [ ] **Step 4: Commit** `feat(pipeline): show per letter what went to the AI`

---

### Task 8: Status line and letter page

**Files:**
- Modify: `web/src/api/queries.ts`, `web/src/test-server.ts`, `web/src/components/ai-status-line.tsx`, `ai-outgoing.tsx`, `never-to-ai.tsx`, `audit-codes.ts`, `external-ai-notice.tsx`
- Create: `web/src/components/ai-letter-requests.tsx` with its test

**Interfaces:**
- Consumes: the endpoints of Tasks 3, 6 and 7 (`make openapi` and `gen:api` first).
- Produces: `aiChoicesQuery(workspaceId)` with key `["workspaces", workspaceId, "ai", "choices"]`; `<AiLetterRequests workspaceId documentId />`.

- [ ] **Step 1: Write the failing tests** (Vitest, by role)
  - The status line says, for a paused workspace: "AI staat op pauze. Er gaat niets naar de AI; Brievie leest nieuwe brieven zonder AI."
  - The letter page lists: "Verstuurd op 23 december 2026 om 14:02 naar api.mistral.ai, Gemaskeerd. 6 gegevens waren een code." A failed row says: "Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn." The own network says: "Gelezen op 23 december 2026 om 14:02 door de AI op je eigen netwerk."
  - No rows: "In de laatste 180 dagen is deze brief niet naar een AI gestuurd." Never "nooit".
  - `ai_kept_reason` `paused`: "Gelezen zonder AI: de AI stond op pauze."
  - "Wat ziet de AI?" with `kept` `paused`: "De AI staat op pauze. Er gaat niets weg."
  - The audit log names each `ai_task_*` and `ai_paused`, with aan or uit.
  - The labels page under Streng with labels on does not claim that label names stay back.
- [ ] **Step 2: Implement.** The list sits in a closed `<details>` that asks the server only when it opens (as `document-access.tsx`). Add default handlers for the new endpoints to `test-server.ts`.
- [ ] **Step 3: Verify** with `check.sh`; CI job `web`.
- [ ] **Step 4: Commit** `feat(web): show per letter what went to the AI, and the pause`

---

### Task 9: The frame of the page: stand, pause and service

**Files:**
- Create: `web/src/components/ai-section.tsx`, `ai-stand.tsx`, `ai-service-form.tsx`, `ai-agreement.tsx`, with tests
- Modify: `web/src/routes/ai.tsx` (composition only), `web/src/routes/ai.test.tsx`, `web/src/styles.css`

**Interfaces:**
- Produces: `<AiSection title summary defaultOpen?>` (native `<details>`, an `<h2>` in the `<summary>`); `<AiStand workspaceId admin />`; `<AiServiceForm …>` (`AiForm`, moved); `useAgreedSave(save: (acknowledged: boolean) => Promise<void>)`, which runs the save and on 409 `ai_privacy_ack_required` shows the notice, what is added and a sample of the new choice, and saves again after the yes. `PrivacyForm`, `FullDialog` and `MoreDialog` go into it.

The stand follows this table; each row is one test:

| Workspace | The sentence on top | Pause | Stand to choose | "Waar" |
|---|---|---|---|---|
| Off | AI staat uit. Er gaat niets naar een AI. | none | none; "Kies eerst bij Waar wie je brieven leest" | open |
| External | Gemaskeerd, naar Mistral (Frankrijk). | Pauze | Uit, Streng, Gemaskeerd, Volledig | closed |
| External, something differs | Gemaskeerd, aangepast, naar … and a line "Anders dan standaard: …" from `differs` | Pauze | the same | closed |
| External, no consent | AI is ingesteld, maar niemand gaf akkoord. | none | the same | open |
| External, notice outdated | what is in force, and "Nieuwe uitleg lezen" | Pauze | the same | closed |
| Own network | AI op je eigen netwerk leest de hele tekst. | Pauze | Uit only | closed |
| Cloud model stored | the existing warning | none | Uit only | open |
| Paused | Gepauzeerd: er gaat niets naar de AI. Je dienst, akkoord en keuzes blijven bewaard. | Hervatten | visible, can be changed | closed |

- [ ] **Step 1: Write the failing tests:** the table, and
  - Pauze saves at once. The text beside it: "Brieven die nu binnenkomen, leest Brievie zonder AI. De AI leest ze later niet vanzelf alsnog. Een brief die op dit moment gelezen wordt, kan nog weggaan."
  - Hervatten asks first: "Nieuwe brieven gaan weer naar {dienst}."
  - Uit asks first, and says that the key and the agreement are removed and that Pauze keeps them.
  - Streng saves without a question. Volledig shows the whole notice before anything is saved. Cancel puts the choice back, and focus returns to the button or radio.
  - A member sees the sentence and no radio, button or form.
- [ ] **Step 2: Implement.** The title becomes "AI en privacy", also on the settings page and the setup summary; the address `/ai` stays. The form in "Waar" offers the own network and a service on the internet; "Uit" moved to the stand. After every save: invalidate `["workspaces", workspaceId, "ai"]` and the status query.
- [ ] **Step 3: Verify** with `check.sh`; CI job `web`.
- [ ] **Step 4: Commit** `feat(web): one page for AI and privacy, with a pause`

---

### Task 10: The four blocks and what is always on

**Files:**
- Create: `web/src/components/ai-tasks-panel.tsx`, `ai-shares-panel.tsx`, `ai-kept-panel.tsx`, `ai-always.tsx`, with tests
- Modify: `web/src/routes/ai.tsx`, `ai-send-log.tsx`, `autopilot-panel.tsx`
- Remove: `web/src/components/ai-privacy-panel.tsx`, once every case of its test has a new home

- [ ] **Step 1: Write the failing tests**
  - **1. Wat doet de AI?** Five switches: Samenvatting, Taken en termijnen, Betaalgegevens, Labels voorstellen, Personen herkennen. "Afzender, soort en datum" is a line without a switch: "Hoort bij het lezen". The hints say what changes:
    - Samenvatting: "Uit? De AI maakt geen samenvatting. Er gaat evenveel tekst mee."
    - Taken: "Uit? Dan maakt de AI geen taken en bevestigt Brievie geen brieven zelf."
    - Betaalgegevens: "Uit? Dan komt er geen betaalblok. Een samenvatting of taak kan een bedrag nog noemen. Brievie bevestigt dan geen brieven zelf."
    - Labels: "Uit? Dan gaan de namen van je labels niet mee. Je regels blijven werken."
    - Personen: "Uit? Dan gaat er geen personenlijst mee. Brievie herkent bekende namen zelf. Brievie bevestigt dan geen brieven zelf."
  - Labels or persons on opens the notice (409); the other three save at once. A failed save puts the switch back and says why.
  - The two autopilot switches stand in this block. "Brieven zelf bevestigen" is disabled with the reason while `confirm_needs` is not empty, and shows off right after a task goes off.
  - **2. Wat gaat mee?** The category switches (names and BSN fixed on) and the sample letter. Under Volledig: "De hele tekst gaat mee. Alleen een BSN dat Brievie herkent, wordt een code." On the own network the block says that nothing goes to the internet.
  - **3. Welke brieven niet?** Private letters (with a lock), letters on "Niet naar AI", and the labels on "Nooit naar AI" by name with a link to the labels page; for an administrator also the label suggestion. No row for persons, senders or subjects: those come with part B.
  - **4. Wat is er verstuurd?** The send log, for administrators. A member reads: "Op de pagina van een brief zie je wat er van die brief is verstuurd."
  - **Dit staat altijd aan** lists all six points of S 2 in plain words, with a lock, and does not name release yet (part C). Point 5: "Wat je bij 'Wat ziet de AI?' leest, is precies wat er weggaat." Point 6: "Een nieuwe AI-functie staat uit tot een beheerder hem aanzet."
  - Every summary line names the state, for example "Samenvatting, taken en termijnen, labels".
  - A member sees the same blocks without a single switch, button or input.
- [ ] **Step 2: Implement.** A switch sends only itself to `updateAiChoices`. Name the kinds in the log's column by `shared` only where it is not empty; the export and retention of the log are part E.
- [ ] **Step 3: Verify** with `check.sh`; CI job `web`. Before the old panel goes, list each of its tests with the new test that covers it in the commit body.
- [ ] **Step 4: Commit** `feat(web): what the AI does, what goes along, which letters not and what was sent`

---

### Task 11: Documents and the proof in a real browser

**Files:**
- Modify: `docs/PRIVACY.md`, `docs/DECISIONS.md`, `docs/GLOSSARY.md`, `CLAUDE.md`, `CHANGELOG.md`

- [ ] **Step 1: Text.**
  - PRIVACY: the preset table (Volledig: only recognised persons; Streng: labels only when switched on), the tasks, the pause, what the own network gets, the per-letter list, the page's new name.
  - DECISIONS: the nine decisions above, and that a missing asked field is an unusable answer.
  - GLOSSARY: Pauze / Pause, Hervatten / Resume, Aangepast / Customised, Taken en termijnen / Tasks and deadlines, Betaalgegevens / Payment details, Personen herkennen / Recognise persons.
  - CLAUDE.md: `configure_tasks` and `set_paused` as writers, and that `configure_tasks` switches `auto_confirm` off; `outgoing.prepare` as the one place that applies the tasks; `updateAiChoices` and `pauseAi` as session-only.
  - CHANGELOG, under the next version: tasks, pause, per letter, fewer persons under Volledig, and that a stored "labels off" now holds on the own network.
- [ ] **Step 2: Drive the built image** on a throw-away server (own project name, port above 18000, disposable volumes, the fake AI service of `scratchpad/qa198`). With an upgrade from 0.10.1 as the start:
  - Nothing asks for a new agreement, and a letter's request is the same as before the upgrade.
  - Each task off: read the request the fake service received.
  - Pause, a letter, resume, a letter.
  - Streng with labels on: agreement, then labels in the request.
  - The page and the letter page in Dutch and English, at 1280 and 375 pixels, by keyboard alone, axe without findings (by hand; CI has no axe check).
  - A member's view: search the answers of all AI endpoints for what only an administrator may see (the model in `getAiStatus`, the full address).
- [ ] **Step 3: Review.** One independent review of the whole branch, and one security review of what leaves the server, by reviewers who did not build it. Fix, and check each fix.
- [ ] **Step 4: Commit** `docs: tasks, pause and the page AI and privacy`

## Coverage of the spec

| Spec, part A | Task |
|---|---|
| S 3 stand, Aangepast, Waar, four blocks, fixed list, member view | 3, 9, 10 |
| S 5 tasks and their effect on "zelf bevestigen" | 1, 3, 5, 10 |
| S 5 pause | 6, 9 |
| S 5 labels by stand; persons under Volledig | 2, 4 |
| S 6 per letter "verstuurd op"; every row says what went readable | 7, 8 |
| S 2 the six fixed points | 3, 10 |
| S 7 one state, additive columns, notice version per part | 3, 4 |
| S 8 a test on the real outgoing request per choice; preview equals request; phone, keyboard, axe, both languages | 1, 3, 11 |

Not in part A: exclusions (B), "Eerst vragen" and release (C), own words (D), retention, export and the message to members (E). The page shows nothing that points at them.
