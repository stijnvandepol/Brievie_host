"""The AI's tasks: the instruction, the schema and the reading of the answer follow the
tasks of the request (S 5 of the design of the page AI and privacy). Pure: no database."""

import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from itertools import combinations
from pathlib import Path
from typing import cast

import pytest

from apps.pipeline.choices import AI_TASKS, CONFIRM_TASKS, Choice, ExtractionRequest
from apps.pipeline.masking import TagMap
from apps.pipeline.outgoing import parse_answer
from apps.pipeline.providers import system_prompt
from apps.pipeline.schema import ExtractionPayload, json_schema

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
