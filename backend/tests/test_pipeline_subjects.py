"""Letters about health, debts and justice are recognised by their words.

The two measuring tests hold for every file in `LETTER_FILES`: invented Dutch letters,
written by somebody who did not see the word lists. The lists were tuned on the first
file only; a file to check with counts as a measurement because nobody tuned on it.
"""

import json
import time
from pathlib import Path
from typing import TypedDict

import pytest

from apps.pipeline.subjects import SUBJECTS, subject_words, subjects_in

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LETTER_FILES = ("subject_letters_tune.json",)


class Letter(TypedDict):
    text: str
    subjects: list[str]


def _letters(name: str) -> list[Letter]:
    letters: list[Letter] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return letters


@pytest.mark.parametrize("name", LETTER_FILES)
@pytest.mark.parametrize("subject", SUBJECTS)
def test_most_letters_of_a_subject_are_found(name: str, subject: str) -> None:
    about = [letter for letter in _letters(name) if subject in letter["subjects"]]
    found = [letter for letter in about if subject in subjects_in(letter["text"])]
    assert len(about) >= 16
    # At least 7 in 8.
    assert 8 * len(found) >= 7 * len(about)


@pytest.mark.parametrize("name", LETTER_FILES)
def test_other_letters_are_mostly_left_alone(name: str) -> None:
    others = [letter for letter in _letters(name) if not letter["subjects"]]
    kept = [letter for letter in others if subjects_in(letter["text"])]
    assert len(others) >= 24
    # At most 1 in 12.
    assert 12 * len(kept) <= len(others)


@pytest.mark.parametrize(
    ("text", "found"),
    [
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
    ],
)
def test_words_are_found_as_they_are_written(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        # Broken at the end of a line: joined, and also as two words.
        ("Bericht van de GGZ-\ninstelling", {"health"}),
        ("Het proces-\r\n  verbaal is klaar", {"justice"}),
        ("De offi-\ncier van justitie", {"justice"}),
        ("De officier van\njustitie", {"justice"}),
        ("Uw psychi\u00ad\nater", {"health"}),
        # A hyphen inside a line joins nothing.
        ("De zieken- huisraad", set()),
        # A phrase needs its words side by side, and whole.
        ("Een openbaar gebouw van het ministerie", set()),
        ("De officier van dienst", set()),
        # The mask token is no text and stands between words.
        ("Het Openbaar [BSN] Ministerie", set()),
        ("Uw huis[BSN]arts", set()),
    ],
)
def test_line_breaks_hyphens_and_the_mask(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("U kunt een betalingsregeling aanvragen", set()),
        ("De betalingsregeling is er, de betalingsregeling loopt", set()),
        ("De betalingsregeling voor uw betalingsachterstand", {"debt"}),
        ("Het vonnis van de rechtbank", {"justice"}),
        # Weak words of two subjects do not help each other.
        ("Een betalingsregeling en de rechtbank", set()),
    ],
)
def test_a_weak_word_counts_beside_another_of_its_subject(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Betaal per automatische incasso of vraag een betalingsregeling", set()),
        ("Anders schakelen wij een incassobureau in", set()),
        ("Wij zijn het incassobureau van uw verhuurder", {"debt"}),
        ("Centraal Justitieel Incassobureau", {"justice"}),
        ("De in beslag genomen auto staat klaar", {"justice"}),
        ("Zoek een huisarts en een apotheek in uw buurt", set()),
        ("Beroep bij de rechtbank, daarna hoger beroep bij het gerechtshof", set()),
        ("Het feest is afgestemd met politie en brandweer", set()),
        ("De politie en brandweer waren er; de politie belt u", {"justice"}),
    ],
)
def test_everyday_phrases_do_not_count(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found


@pytest.mark.parametrize("subject", SUBJECTS)
def test_the_words_shown_do_what_they_are_shown_for(subject: str) -> None:
    words = subject_words(subject)
    listed = words.alone + words.together
    assert len(set(listed)) == len(listed)
    for word in words.alone:
        assert subjects_in(word.removesuffix("…")) == {subject}, word
    for word in words.together:
        assert subjects_in(word.removesuffix("…")) == set(), word


def test_the_words_shown_are_readable() -> None:
    health = subject_words("health")
    assert {"CAK", "patiënt", "psychiat…"} <= set(health.alone)
    assert "huisarts…" in health.together
    assert "incasso" in subject_words("debt").together
    # In the order of a dictionary: capitals and accents do not matter.
    justice = subject_words("justice").alone
    assert justice.index("CJIB") < justice.index("dagvaarding…") < justice.index("politie")


def _seconds(text: str) -> float:
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        subjects_in(text)
        best = min(best, time.perf_counter() - start)
    return best


def test_a_very_long_text_stays_cheap() -> None:
    assert _seconds("ziek- \n" * 200_000) < 4 * _seconds("ziek- \n" * 100_000)


@pytest.mark.parametrize("unit", ["-\n\n", "ziek", "een incassobureau ", "[BSN]"])
def test_no_unit_makes_a_long_text_slow(unit: str) -> None:
    assert _seconds(unit * 60_000) < 4 * _seconds(unit * 30_000)
