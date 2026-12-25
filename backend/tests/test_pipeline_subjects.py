"""Letters about health, debts and justice are recognised by their words.

Both files hold invented Dutch letters, written by somebody who did not see the word lists.
The lists were tuned on the first file only, so what they reach there says little. The second
was read once, after the tuning (25 December 2026), and gave the numbers below, which PRIVACY
repeats. They are the measurement: whoever changes the lists after reading these letters may
not raise the numbers in PRIVACY without letters nobody has seen.
"""

import json
import time
from pathlib import Path
from typing import TypedDict

import pytest

from apps.common.text import normalise
from apps.pipeline.subjects import SUBJECTS, subject_words, subjects_in

FIXTURES = Path(__file__).resolve().parent / "fixtures"
TUNE, CHECK = "subject_letters_tune.json", "subject_letters_check.json"
# Per file: how many of the 16 letters of a subject are found at least, and how many of the 24
# others are kept at most. Two thirds of those others are traps that share words with a subject.
FOUND = {
    TUNE: {"health": 14, "debt": 14, "justice": 14},
    CHECK: {"health": 15, "debt": 15, "justice": 12},
}
KEPT = {TUNE: 2, CHECK: 6}
# Per file: how many of its 48 letters about a subject are said to be about another one too.
ALSO_ANOTHER = {TUNE: 6, CHECK: 5}


class Letter(TypedDict):
    text: str
    subjects: list[str]


def _letters(name: str) -> list[Letter]:
    letters: list[Letter] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return letters


@pytest.mark.parametrize("name", [TUNE, CHECK])
@pytest.mark.parametrize("subject", SUBJECTS)
def test_most_letters_of_a_subject_are_found(name: str, subject: str) -> None:
    about = [letter for letter in _letters(name) if subject in letter["subjects"]]
    found = [letter for letter in about if subject in subjects_in(letter["text"])]
    assert len(about) == 16
    assert len(found) >= FOUND[name][subject]


@pytest.mark.parametrize("name", [TUNE, CHECK])
def test_other_letters_are_mostly_left_alone(name: str) -> None:
    others = [letter for letter in _letters(name) if not letter["subjects"]]
    kept = [letter for letter in others if subjects_in(letter["text"])]
    assert len(others) == 24
    assert len(kept) <= KEPT[name]


@pytest.mark.parametrize("name", [TUNE, CHECK])
def test_few_letters_get_a_subject_they_are_not_about(name: str) -> None:
    about = [letter for letter in _letters(name) if letter["subjects"]]
    wrong = [letter for letter in about if subjects_in(letter["text"]) - set(letter["subjects"])]
    assert len(about) == 48
    assert len(wrong) <= ALSO_ANOTHER[name]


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
        # A word broken at the end of a line is one word, not two.
        ("Beleid over ziek-\nteverzuim", set()),
        ("Uw ziek-\nteverzuim en de bedrijfs-\nbus van het UWV", {"health"}),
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
        ("Automatische incasso automatische incasso, of een betalingsregeling", set()),
        ("Wij zijn het incassobureau van uw verhuurder", {"debt"}),
        ("De in beslag genomen auto staat klaar", {"justice"}),
        ("Zoek een huisarts en een apotheek in uw buurt", set()),
        ("Beroep bij de rechtbank, daarna hoger beroep bij het gerechtshof", set()),
    ],
)
def test_everyday_phrases_do_not_count(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Wij hebben uw schuld overgedragen aan een incassobureau.", {"debt"}),
        ("Het feest is afgestemd met politie en brandweer", {"justice"}),
        # The name of the fines office holds a word of debts.
        ("Centraal Justitieel Incassobureau", {"debt", "justice"}),
        ("Een politieagent belt bij u aan", {"justice"}),
        ("De bank legt beslag op uw loon", {"debt"}),
        ("Uw gehandicaptenparkeerkaart is klaar", {"health"}),
    ],
)
def test_a_word_that_counts_alone_always_counts(text: str, found: set[str]) -> None:
    assert subjects_in(text) == found


@pytest.mark.parametrize(
    "text",
    [
        "De wondere wereld van de operatie Zeeleeuw",
        "Begin het jaar met een schone lei",
        "De verbouwing legt veel beslag op uw tijd",
        "Naast de ingang ligt een gehandicaptenparkeerplaats",
        "Door de afsluiting van de kabel heeft u geen signaal",
    ],
)
def test_ordinary_words_that_look_like_a_subject(text: str) -> None:
    assert subjects_in(text) == set()


@pytest.mark.parametrize("subject", SUBJECTS)
def test_the_words_shown_do_what_they_are_shown_for(subject: str) -> None:
    words = subject_words(subject)
    listed = words.alone + words.together + words.ignored
    assert len(set(listed)) == len(listed)
    for word in words.alone:
        assert subject in subjects_in(word.removesuffix("…")), word
    for word in words.together:
        assert subjects_in(word.removesuffix("…")) == set(), word
    for phrase in words.ignored:
        assert subject not in subjects_in(phrase), phrase
        # It is taken out of the text, so it may not hold a word that is shown as enough.
        for word in words.alone:
            start = f" {normalise(word.removesuffix('…'))}"
            assert start not in f" {normalise(phrase)} ", (phrase, word)


def test_the_words_shown_are_readable() -> None:
    health = subject_words("health")
    assert {"CAK", "patiënt", "psychiat…"} <= set(health.alone)
    assert "huisarts…" in health.together
    assert "incasso" in subject_words("debt").together
    assert "automatische incasso" in subject_words("debt").ignored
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


@pytest.mark.parametrize(
    "unit", ["ziek- \n", "-\n\n", "\n", "ziek", "automatische incasso ", "[BSN]"]
)
def test_a_very_long_text_stays_cheap(unit: str) -> None:
    # Four times the text: four times the work when linear, sixteen times when quadratic.
    assert _seconds(unit * 40_000) < 8 * _seconds(unit * 10_000)
