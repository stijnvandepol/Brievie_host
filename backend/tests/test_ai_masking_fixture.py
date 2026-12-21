"""The quality check of the AI privacy design: recall per category on synthetic letters,
dates and amounts untouched, the guard silent on the masker's output, the speed bound,
and the package's purity."""

import ast
import re
import time
import uuid
from pathlib import Path

import pytest

from apps.common.payment_ids import iban_spans
from apps.common.privacy import passes_elfproef
from apps.pipeline.masking import (
    ALL_CATEGORIES,
    Category,
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    Preset,
    guard_scan,
    mask_text,
    restore,
)
from tests.ai_masking_support import LETTERS, Letter

MASKED = MaskPolicy()
STRICT = MaskPolicy(Preset.STRICT)
IDS = [letter.id for letter in LETTERS]
PACKAGE = Path(__file__).resolve().parent.parent / "apps" / "pipeline" / "masking"


def _gone(value: str, masked: str) -> bool:
    return value not in masked


# --- The fixture itself --------------------------------------------------------------------


def test_the_fixture_covers_the_letters_the_design_names() -> None:
    kinds = {letter.kind for letter in LETTERS}

    assert len(LETTERS) >= 15
    assert len(set(IDS)) == len(IDS)
    for kind in (
        "energie", "gemeente aanslag", "Belastingdienst", "zorgverzekeraar", "ziekenhuis",
        "bank", "deurwaarder", "school", "werkgever", "verhuurder", "CJIB boete", "telecom",
        "verzekering", "notaris", "huisarts",
    ):  # fmt: skip
        assert kind in kinds
    assert sum(letter.ocr_noise for letter in LETTERS) >= 3


def test_the_fixture_holds_only_fake_contact_data() -> None:
    for letter in LETTERS:
        for domain in re.findall(r"@([A-Za-z0-9.-]+[A-Za-z])", letter.text):
            assert domain.endswith("example.nl"), (letter.id, domain)


def test_no_planted_number_is_a_bsn_by_accident() -> None:
    for letter in LETTERS:
        bsns = set(letter.planted.get("bsn", []))
        for value in letter.planted["numbers"]:
            for digits in re.findall(r"(?<!\d)\d{9}(?!\d)", value):
                assert not passes_elfproef(digits) or digits in bsns, (letter.id, value)


def test_every_planted_iban_that_looks_valid_is_valid() -> None:
    for letter in LETTERS:
        found = {iban for _, _, iban in iban_spans(letter.text)}
        for value in letter.planted["numbers"]:
            squeezed = value.replace(" ", "")
            if re.fullmatch(r"NL\d{2}[A-Z]{4}\d{10}", squeezed) and letter.id != "bank_ocr":
                assert squeezed in found, (letter.id, value)


# --- Recall --------------------------------------------------------------------------------


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_every_planted_value_is_masked(letter: Letter, policy: MaskPolicy) -> None:
    result = mask_text(letter.text, letter.known, policy)

    for category, values in letter.planted.items():
        for value in values:
            assert _gone(value, result.text), (category, value)


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("category", sorted(Category))
def test_one_category_on_masks_that_category(letter: Letter, category: Category) -> None:
    policy = MaskPolicy(Preset.MASKED, frozenset({category}))

    result = mask_text(letter.text, letter.known, policy)

    for value in letter.planted[category.value]:
        assert _gone(value, result.text), value


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_strict_masks_more_than_masked(letter: Letter) -> None:
    masked = mask_text(letter.text, letter.known, MASKED).text
    strict = mask_text(letter.text, letter.known, STRICT).text

    for value in letter.strict_only:
        assert value in masked
        assert _gone(value, strict)


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_the_counts_follow_the_planted_values(letter: Letter) -> None:
    counts = mask_text(letter.text, letter.known, MASKED).counts

    for category in Category:
        if letter.planted[category.value]:
            assert getattr(counts, category.value) > 0, category
    assert counts.bsn == len(letter.planted.get("bsn", []))


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_only_the_bsn_is_masked_under_bsn_only(letter: Letter) -> None:
    result = mask_text(letter.text, letter.known, MaskPolicy.bsn_only())

    assert result.counts.total == result.counts.bsn
    assert len(result.tag_map) == 0


# --- Dates and amounts, the guard, the way back ------------------------------------------


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_dates_and_amounts_survive(letter: Letter, policy: MaskPolicy) -> None:
    result = mask_text(letter.text, letter.known, policy)

    for value in letter.must_survive:
        assert value in result.text, value


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_the_guard_passes_the_masked_letter(letter: Letter, policy: MaskPolicy) -> None:
    result = mask_text(letter.text, letter.known, policy)

    assert guard_scan(result.text, letter.known, policy).total == 0


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_the_guard_stops_the_unmasked_letter(letter: Letter) -> None:
    assert guard_scan(letter.text, letter.known, MASKED).total > 0


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_each_tag_restores_to_a_form_the_letter_prints(letter: Letter) -> None:
    result = mask_text(letter.text, letter.known, STRICT)
    source = " ".join(result.tag_map.source.split()).casefold()

    for tag in result.tag_map.tags():
        restored = restore(tag, result.tag_map)
        assert restored is not None
        assert " ".join(restored.split()).casefold() in source, tag
    assert restore(result.text, result.tag_map) is not None


# --- Speed: linear, no catastrophic pattern ------------------------------------------------

# Generous: CI runs with coverage on shared runners. A quadratic pattern on 30,000
# characters takes minutes, not seconds.
_BOUND_SECONDS = 10.0
_KNOWN_MANY = KnownEntities(
    persons=tuple(
        KnownPerson(
            uuid.UUID(int=index + 1),
            f"Persoon{index} van Achternaam{index}",
            (f"P. Achternaam{index}",),
        )
        for index in range(50)
    ),
    customer_numbers=tuple(str(10_000_000 + index) for index in range(50)),
    ibans=("NL91ABNA0417164300",),
)
_UNITS = {
    "digits": "0612345678 ",
    "zeros": "0",
    "at_signs": "a.a.a@",
    "brackets": "[",
    "half_tags": "[PERSOON_",
    "groups": "1234 ",
    "iban_starts": "NL91 ",
    "titles": "dhr. ",
    "keywords": "kenmerk ",
    "account_words": "rekeningnummer ",
    "initials": "J.",
    "postcodes": "1234 AB\n",
}


def _sized(unit: str, size: int) -> str:
    return (unit * (size // len(unit) + 1))[:size]


def _seconds(text: str, policy: MaskPolicy) -> float:
    start = time.perf_counter()
    result = mask_text(text, _KNOWN_MANY, policy)
    guard_scan(result.text, _KNOWN_MANY, policy)
    return time.perf_counter() - start


def test_a_long_letter_is_masked_in_linear_time() -> None:
    letters = "\n\f".join(letter.text for letter in LETTERS)
    text = _sized(letters, 30_000)

    once = _seconds(text, STRICT)
    twice = _seconds(_sized(letters, 60_000), STRICT)

    assert once < _BOUND_SECONDS
    assert twice < max(4 * once, 1.0)


@pytest.mark.parametrize("unit", list(_UNITS.values()), ids=list(_UNITS))
def test_no_input_makes_the_masker_slow(unit: str) -> None:
    assert _seconds(_sized(unit, 30_000), STRICT) < _BOUND_SECONDS


# --- Purity ----------------------------------------------------------------------------------

_STDLIB = {"bisect", "collections", "dataclasses", "enum", "itertools", "re", "types", "uuid"}
_PURE_APPS = {
    "apps.common.payment_ids",
    "apps.common.privacy",
    "apps.common.text",
    "apps.pipeline.choices",
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_the_masking_package_is_pure() -> None:
    files = sorted(PACKAGE.glob("*.py"))
    assert files

    for path in files:
        for module in _imports(path):
            allowed = (
                module.split(".")[0] in _STDLIB
                or module in _PURE_APPS
                or module.startswith("apps.pipeline.masking")
            )
            assert allowed, (path.name, module)


def test_the_categories_are_the_designs_four() -> None:
    assert {category.value for category in ALL_CATEGORIES} == {
        "names", "addresses", "contact", "numbers",
    }  # fmt: skip
