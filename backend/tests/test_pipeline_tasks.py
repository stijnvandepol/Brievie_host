"""The AI's tasks: the instruction, the schema, the reading of the answer and the request
that leaves (`outgoing.prepare`) follow the tasks of the request (S 5 of the design of the
page AI and privacy). Pure: no database."""

import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import cast

import pytest

from apps.pipeline.choices import AI_TASKS, CONFIRM_TASKS, Choice, ExtractionRequest, aliased
from apps.pipeline.masking import (
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    Preset,
    TagMap,
    mask_text,
)
from apps.pipeline.models import PRIVACY_CATEGORIES
from apps.pipeline.outgoing import Letter, parse_answer, prepare
from apps.pipeline.providers import MAX_TEXT_CHARS, instructions, system_prompt, user_message
from apps.pipeline.schema import ExtractionPayload, json_schema
from apps.pipeline.settings_service import mask_policy

FIXTURES = Path(__file__).parent / "fixtures"
ALL = frozenset(AI_TASKS)
EVERY_CHOICE = [
    frozenset(chosen)
    for size in range(len(AI_TASKS) + 1)
    for chosen in combinations(AI_TASKS, size)
]
FIELDS = {
    "summary": {"samenvatting_b1"},
    "actions": {"acties"},
    "payment": {"factuur"},
    "persons": {"op_naam_van", "nieuwe_personen"},
}
REQUEST = ExtractionRequest(
    text="De brief",
    persons=(Choice("P1", uuid.uuid4(), "Jo Smit"),),
    labels=(Choice("L1", uuid.uuid4(), "Auto"),),
)
NO_TAGS = TagMap({}, "")
ONLY_DESCRIPTIONS = (
    'Alleen elke "omschrijving" schrijf je in het Engels; elke andere waarde en elke "bron" '
    "neem je over zoals ze in de brief staan."
)
SENDER = "Gemeente Utrecht"
# Every task has something to say, so a field that is dropped is really dropped.
ANSWER: dict[str, object] = {
    "afzender": {"naam": SENDER, "bron": SENDER, "zekerheid": 0.9},
    "documenttype": "factuur",
    "dagtekening": {"waarde": "2026-11-03", "bron": "3 november 2026", "zekerheid": 0.9},
    "samenvatting_b1": "Je moet betalen.",
    "acties": [
        {
            "type": "betalen",
            "omschrijving": "Betaal de factuur",
            "deadline": {"waarde": "2026-12-01", "bron": "1 december 2026", "zekerheid": 0.9},
        }
    ],
    "factuur": {
        "nummer": "F-1",
        "vervaldatum": "2026-12-01",
        "bedrag_incl": "10.00",
        "bron": "€ 10,00",
        "zekerheid": 0.9,
    },
    "nieuwe_personen": [{"naam": "Sam Bakker", "bron": "Sam Bakker", "zekerheid": 0.9}],
    "op_naam_van": [{"id": "P1", "bron": "Jo Smit", "zekerheid": 0.9}],
    "labels": [{"id": "L1", "zekerheid": 0.9}],
}
EMPTY: dict[str, Callable[[ExtractionPayload], bool]] = {
    "summary": lambda payload: payload.summary == "",
    "actions": lambda payload: payload.actions == [],
    "payment": lambda payload: payload.invoice is None,
    "persons": lambda payload: payload.addressees == [] and payload.new_persons == [],
}


def without(answer: dict[str, object], *names: str) -> dict[str, object]:
    return {name: value for name, value in answer.items() if name not in names}


def read(answer: dict[str, object], tasks: frozenset[str]) -> ExtractionPayload:
    parsed = parse_answer(json.dumps(answer), NO_TAGS, tasks)
    assert parsed is not None
    return parsed.payload


def test_a_request_asks_for_every_task_unless_told_otherwise() -> None:
    assert AI_TASKS == ("summary", "actions", "payment", "persons")
    assert frozenset({"actions", "payment", "persons"}) == CONFIRM_TASKS
    assert ExtractionRequest("x").tasks == ALL


@pytest.mark.parametrize("language", ["nl", "en"])
def test_with_every_task_the_instruction_is_the_one_of_0_10_1(language: str) -> None:
    fixture = FIXTURES / f"extraction_prompt_{language}.txt"
    # Bytes: reading as text would hide a changed line ending.
    assert system_prompt(language, ALL).encode() == fixture.read_bytes()
    assert system_prompt(language) == system_prompt(language, ALL)


@pytest.mark.parametrize("on", EVERY_CHOICE)
def test_schema_and_instruction_hold_exactly_the_tasks_that_are_on(on: frozenset[str]) -> None:
    schema = json_schema(replace(REQUEST, tasks=on))
    properties = cast(dict[str, object], schema["properties"])
    required = cast(list[str], schema["required"])
    prompt = system_prompt("nl", on)

    for task, names in FIELDS.items():
        for name in names:
            assert (name in properties) is (task in on)
            assert (name in required) is (task in on)
            assert (f'"{name}"' in prompt) is (task in on)
    assert {"afzender", "documenttype", "dagtekening", "labels"} <= set(required)
    assert sorted(required) == sorted(properties)
    assert "default" not in json.dumps(schema)


@pytest.mark.parametrize("on", EVERY_CHOICE)
@pytest.mark.parametrize("language", ["nl", "en"])
def test_the_instruction_only_loses_the_lines_of_a_task_that_is_off(
    language: str, on: frozenset[str]
) -> None:
    lines = system_prompt(language, on).splitlines()
    whole = system_prompt(language, ALL).splitlines()
    # One line is changed, not dropped: there is no list of persons to stay within.
    labels_only = '- Kies bij "labels" nooit een label dat niet in de lijst staat.'
    # And in English one sentence moves from the summary's line to the actions' line.
    lines = [line.removesuffix(f" {ONLY_DESCRIPTIONS}") for line in lines]

    assert (labels_only in lines) is ("persons" not in on)
    assert [line for line in lines if line != labels_only] == [
        line for line in whole if line in lines
    ]
    lost = {"summary": 1, "actions": 1, "payment": 2, "persons": 2}
    assert len(whole) - len(lines) == sum(lost[task] for task in ALL - on)
    assert "{{" not in "\n".join(lines)


@pytest.mark.parametrize("labels", [True, False])
@pytest.mark.parametrize("persons", [True, False])
@pytest.mark.parametrize("on", EVERY_CHOICE)
@pytest.mark.parametrize("language", ["nl", "en"])
def test_the_instruction_asks_for_exactly_the_fields_of_the_schema(
    language: str, on: frozenset[str], persons: bool, labels: bool
) -> None:
    """A list that does not go along is in neither: no labels (switched off, or none may go)
    and no known person in the letter."""
    request = replace(
        REQUEST,
        tasks=on,
        summary_language=language,
        persons=REQUEST.persons if persons else (),
        labels=REQUEST.labels if labels else (),
    )
    properties = cast(dict[str, object], json_schema(request)["properties"])
    prompt = instructions(request)

    for name in ("samenvatting_b1", "acties", "factuur", "nieuwe_personen", "op_naam_van"):
        assert (f'"{name}"' in prompt) is (name in properties)
    assert ('"labels"' in prompt) is ("labels" in properties) is labels
    assert ('"Labels"' in prompt) is labels
    if persons and labels:
        assert prompt == system_prompt(language, on)
        return
    # Only the lines about the lists go or change; every other line stays as it is.
    about_lists = ('- "op_naam_van"', '- "labels"', '- Kies bij "')
    whole = system_prompt(language, on).splitlines()
    assert [line for line in prompt.splitlines() if not line.startswith(about_lists)] == [
        line for line in whole if not line.startswith(about_lists)
    ]
    within = [line for line in prompt.splitlines() if line.startswith('- Kies bij "')]
    if labels:
        assert within == ['- Kies bij "labels" nooit een label dat niet in de lijst staat.']
    elif "op_naam_van" in properties:
        assert within == ['- Kies bij "op_naam_van" nooit een naam die niet in de lijst staat.']
    else:
        assert within == []


@pytest.mark.parametrize("on", EVERY_CHOICE)
def test_english_without_a_summary_still_says_what_stays_as_in_the_letter(
    on: frozenset[str],
) -> None:
    moved = "actions" in on and "summary" not in on
    english = system_prompt("en", on).splitlines()

    assert [line.split(":")[0] for line in english if line.endswith(ONLY_DESCRIPTIONS)] == (
        ['- "acties"'] if moved else []
    )
    # Dutch, also as the fallback, has nothing to keep apart.
    assert ONLY_DESCRIPTIONS not in system_prompt("nl", on)
    assert system_prompt("de", on) == system_prompt("nl", on)


def test_a_person_list_is_not_asked_about_with_persons_off() -> None:
    schema = json_schema(replace(REQUEST, tasks=ALL - {"persons"}))

    assert REQUEST.persons
    assert "P1" not in json.dumps(schema)
    assert "L1" in json.dumps(schema)


def test_with_every_task_the_whole_answer_is_read() -> None:
    payload = read(ANSWER, ALL)

    assert not any(is_empty(payload) for is_empty in EMPTY.values())


@pytest.mark.parametrize("name", ["samenvatting_b1", "acties", "factuur"])
def test_an_answer_without_a_field_that_was_asked_is_unusable(name: str) -> None:
    assert parse_answer(json.dumps(without(ANSWER, name)), NO_TAGS, ALL) is None


@pytest.mark.parametrize(
    ("task", "name"),
    [("summary", "samenvatting_b1"), ("actions", "acties"), ("payment", "factuur")],
)
def test_an_answer_without_a_field_that_was_not_asked_is_read(task: str, name: str) -> None:
    assert EMPTY[task](read(without(ANSWER, name), ALL - {task}))


def test_an_answer_may_say_that_there_is_nothing() -> None:
    payload = read({**ANSWER, "samenvatting_b1": "", "acties": [], "factuur": None}, ALL)

    assert (payload.summary, payload.actions, payload.invoice) == ("", [], None)


def test_the_lists_to_choose_from_may_still_be_missing() -> None:
    payload = read(without(ANSWER, "op_naam_van", "nieuwe_personen", "labels"), ALL)

    assert (payload.addressees, payload.new_persons, payload.labels) == ([], [], [])


@pytest.mark.parametrize("task", AI_TASKS)
def test_what_was_not_asked_is_dropped(task: str) -> None:
    payload = read(ANSWER, ALL - {task})

    assert EMPTY[task](payload)
    assert not any(is_empty(payload) for other, is_empty in EMPTY.items() if other != task)
    assert payload.sender.name == SENDER
    assert [pick.id for pick in payload.labels] == ["L1"]


@pytest.mark.parametrize(
    ("task", "malformed"),
    [
        ("summary", {"samenvatting_b1": None}),
        ("actions", {"acties": None}),
        ("actions", {"acties": [{"type": "betalen"}]}),
        ("payment", {"factuur": {"nummer": "F-1"}}),
        ("persons", {"op_naam_van": None}),
        ("persons", {"nieuwe_personen": ["Sam Bakker"]}),
    ],
)
def test_a_malformed_value_nobody_asked_for_does_not_spoil_the_answer(
    task: str, malformed: dict[str, object]
) -> None:
    answer = {**ANSWER, **malformed}

    payload = read(answer, ALL - {task})

    assert EMPTY[task](payload)
    assert payload.sender.name == SENDER
    # The same value is still refused when it was asked.
    assert parse_answer(json.dumps(answer), NO_TAGS, ALL) is None


@pytest.mark.parametrize("raw", ["[]", "null", '"tekst"', "1"])
def test_an_answer_that_is_no_object_is_unusable_whatever_is_off(raw: str) -> None:
    assert parse_answer(raw, NO_TAGS, frozenset()) is None


def test_an_unknown_tag_in_what_was_not_asked_still_counts() -> None:
    answer = {**ANSWER, "samenvatting_b1": "Een brief voor [PERSOON_9]."}

    parsed = parse_answer(json.dumps(answer), NO_TAGS, ALL - {"summary"})

    assert parsed is not None
    assert (parsed.payload.summary, parsed.dropped) == ("", 1)


# --- the request that leaves ----------------------------------------------------------------

JO = KnownPerson(uuid.UUID(int=101), "Jo Smit")
SAM = KnownPerson(uuid.UUID(int=102), "Sam Bakker")
LABELS = ((uuid.UUID(int=201), "Auto"), (uuid.UUID(int=202), "Post Smit"))
FULL = mask_policy("full", PRIVACY_CATEGORIES)
STRICT = MaskPolicy(Preset.STRICT)
OWN_NETWORK = MaskPolicy.bsn_only()
EVERY_PRESET = [
    ("full", FULL),
    ("full", OWN_NETWORK),
    ("masked", MaskPolicy()),
    ("strict", STRICT),
]
PRESET_IDS = ["full", "own_network", "masked", "strict"]


def letter(
    text: str, persons: Sequence[KnownPerson], known: Sequence[KnownPerson] | None = None
) -> Letter:
    """A letter of a workspace with `persons` to choose from; `known`: whom the masker
    knows, when that differs."""
    people, labels = aliased([(p.person_id, p.display_name, p.variants) for p in persons], LABELS)
    dictionary = KnownEntities(persons=tuple(persons if known is None else known))
    return Letter(ExtractionRequest(text, people, labels), dictionary)


def test_full_sends_only_the_persons_the_letter_names() -> None:
    out = prepare(letter("Geachte Jo Smit, ...", persons=[JO, SAM]), "full", FULL, ALL)

    assert [c.name for c in out.request.persons] == ["Jo Smit"]
    assert "Sam Bakker" not in user_message(out.request)
    assert "Geachte Jo Smit" in out.request.text  # the text itself stays whole
    assert (out.masked_counts(), out.blocked) == ({"bsn": 0}, False)


def test_the_own_network_gets_every_person() -> None:
    out = prepare(letter("Geachte Jo Smit, ...", persons=[JO, SAM]), "full", OWN_NETWORK, ALL)

    assert [c.name for c in out.request.persons] == ["Jo Smit", "Sam Bakker"]


def test_only_full_sends_no_more_than_the_named_persons() -> None:
    assert mask_policy("full", PRIVACY_CATEGORIES).named_persons_only
    assert not MaskPolicy.bsn_only().named_persons_only
    # For the rest they are the same: only the BSN is masked, the labels as chosen.
    assert replace(FULL, named_persons_only=False) == MaskPolicy.bsn_only()
    assert not mask_policy("full", PRIVACY_CATEGORIES, label_names=False).label_names


def test_a_person_who_is_left_out_leaves_the_aliases_as_they_were() -> None:
    out = prepare(letter("Geachte Sam Bakker, ...", persons=[JO, SAM]), "full", FULL, ALL)

    assert [(c.alias, c.target_id) for c in out.request.persons] == [("P2", SAM.person_id)]


@pytest.mark.parametrize(
    "text", ["Beste J. Smit, ...", "T.a.v. mevrouw Smit", "Beste Jo,", "SMIT, J.", "Jo Sm-\nit"]
)
def test_a_name_variant_counts_as_named(text: str) -> None:
    out = prepare(letter(text, persons=[JO, SAM]), "full", FULL, ALL)

    assert [c.name for c in out.request.persons] == ["Jo Smit"]


JAN = KnownPerson(uuid.UUID(int=111), "Jan de Vries")
JOHANNA = KnownPerson(uuid.UUID(int=112), "Johanna de Vries")


def offered(text: str, persons: Sequence[KnownPerson], policy: MaskPolicy = FULL) -> list[str]:
    """The ids of `persons` that go along with `text`, as display names."""
    names = {person.person_id: person.display_name for person in persons}
    preset = "full" if policy is FULL else "masked"
    out = prepare(letter(text, persons), preset, policy, ALL)
    return [names[choice.target_id] for choice in out.request.persons]


@pytest.mark.parametrize(
    "text",
    [
        "Geachte Jo Smit, ...",
        "Beste J. Smit en Sam,",
        "Aan de bewoners",
        "De smit belt om 8 uur",
        "Mail jo.smit@example.nl",
    ],
)
def test_full_recognises_whom_masked_recognises(text: str) -> None:
    assert offered(text, [JO, SAM]) == offered(text, [JO, SAM], MaskPolicy())


@pytest.mark.parametrize(
    "text",
    ["Geachte heer J. de Vries", "familie De Vries", "Mevrouw De Vries", "Beste J de Vries,"],
)
def test_everyone_who_shares_the_name_goes_along(text: str) -> None:
    assert offered(text, [JAN, JOHANNA, SAM]) == ["Jan de Vries", "Johanna de Vries"]
    # Masked, the shared name has a code of its own, so neither is in the list.
    assert offered(text, [JAN, JOHANNA, SAM], MaskPolicy()) == []


def test_everyone_with_the_same_stored_variant_goes_along() -> None:
    persons = [replace(JO, variants=("Oma",)), replace(SAM, variants=("Oma",)), JAN]

    assert offered("Lieve oma, ...", persons) == ["Jo Smit", "Sam Bakker"]


def test_a_surname_that_is_also_a_word_of_another_surname_offers_both() -> None:
    kees = KnownPerson(uuid.UUID(int=113), "Kees Groot")
    jan = KnownPerson(uuid.UUID(int=114), "Jan de Groot")

    assert offered("Geachte heer Groot,", [kees, jan, SAM]) == ["Jan de Groot", "Kees Groot"]


def test_a_whole_name_offers_only_that_person() -> None:
    assert offered("Geachte heer Jan de Vries,", [JAN, JOHANNA, SAM]) == ["Jan de Vries"]


def test_a_street_named_as_a_person_does_not_offer_that_person() -> None:
    anne = KnownPerson(uuid.UUID(int=115), "Anne Kerkstraat")

    assert offered("Kerkstraat 12\n1234 AB Utrecht", [anne, SAM]) == []
    assert offered("Geachte mevrouw Kerkstraat,", [anne, SAM]) == ["Anne Kerkstraat"]


@pytest.mark.parametrize("break_", ["", "\f"])
def test_a_person_named_only_after_the_cut_does_not_go_along(break_: str) -> None:
    text = "Geachte Jo Smit,\n" + "tekst " * (MAX_TEXT_CHARS // 6) + break_ + "Beste Sam Bakker,"

    out = prepare(letter(text, [JO, SAM]), "full", FULL, ALL)

    assert [choice.name for choice in out.request.persons] == ["Jo Smit"]
    assert "Sam Bakker" not in user_message(out.request)


def test_who_is_named_is_not_in_the_repr_of_a_result() -> None:
    result = mask_text("familie De Vries", KnownEntities(persons=(JAN, JOHANNA)), MaskPolicy())

    assert result.named_persons == {JAN.person_id, JOHANNA.person_id}
    assert dict(result.person_tags) == {}
    assert "named_persons" not in repr(result)


@pytest.mark.parametrize(("preset", "policy"), EVERY_PRESET, ids=PRESET_IDS)
def test_with_persons_off_no_list_goes_along(preset: str, policy: MaskPolicy) -> None:
    out = prepare(letter("Geachte Jo Smit, ...", persons=[JO]), preset, policy, ALL - {"persons"})

    assert out.request.persons == ()
    assert "Personen (op naam van)" not in user_message(out.request)
    assert out.request.tasks == ALL - {"persons"}
    assert out.tasks == ALL - {"persons"}


@pytest.mark.parametrize(("preset", "policy"), EVERY_PRESET, ids=PRESET_IDS)
@pytest.mark.parametrize("task", ["summary", "actions", "payment"])
def test_another_task_off_changes_only_what_is_asked(
    preset: str, policy: MaskPolicy, task: str
) -> None:
    whole = prepare(letter("Geachte Jo Smit, ...", persons=[JO]), preset, policy, ALL)
    less = prepare(letter("Geachte Jo Smit, ...", persons=[JO]), preset, policy, ALL - {task})

    assert whole.request.persons
    assert less.request == replace(whole.request, tasks=ALL - {task})


@pytest.mark.parametrize("tasks", [ALL, ALL - {"persons"}])
def test_a_person_the_masker_does_not_know_stops_the_letter_also_with_persons_off(
    tasks: frozenset[str],
) -> None:
    out = prepare(
        letter("Geachte Jo Smit, ...", persons=[JO], known=[]), "masked", MaskPolicy(), tasks
    )

    assert out.blocked
    assert out.found_counts()["names"] == 1


def test_strict_sends_labels_only_when_they_are_on() -> None:
    on = prepare(letter("Beste Jo Smit,", persons=[JO]), "strict", STRICT, ALL)
    off = prepare(
        letter("Beste Jo Smit,", persons=[JO]), "strict", replace(STRICT, label_names=False), ALL
    )

    # Not "Post Smit": it holds a name.
    assert [c.name for c in on.request.labels] == ["Auto"]
    assert not on.blocked
    assert off.request.labels == ()
    assert "Labels:" not in user_message(off.request)


@pytest.mark.parametrize("label_names", [True, False])
def test_the_switch_for_labels_holds_under_strict_too(label_names: bool) -> None:
    policy = mask_policy("strict", PRIVACY_CATEGORIES, label_names=label_names)

    assert (policy.strict, policy.label_names) == (True, label_names)
    out = prepare(letter("Beste Jo Smit,", persons=[JO]), "strict", policy, ALL)
    assert [c.name for c in out.request.labels] == (["Auto"] if label_names else [])
