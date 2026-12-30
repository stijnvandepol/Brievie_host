"""The words of a term without a date, for a task that needs one (spec S 6 item 7, S 12,
plan Task 2). Pure: no database is touched."""

import json
import time
from pathlib import Path

import pytest

from apps.pipeline.autopilot import (
    _TERM_PATTERNS,
    TERM_PHRASE_MAX,
    _readings,
    mentions_term,
    term_phrase,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "U kunt binnen zes weken na dagtekening bezwaar maken.",
            "binnen zes weken na dagtekening bezwaar maken",
        ),
        ("Betaal uiterlijk 14 dagen na ontvangst.", "uiterlijk 14 dagen na ontvangst"),
        ("Betalen vóór: 01-12-2026. Daarna volgt een herinnering.", "vóór: 01-12-2026"),
        (
            "Zie   de\nbijlage. U heeft tot 1 december om te reageren!",
            "tot 1 december om te reageren",
        ),
        ("Betaal voor eind december.", "voor eind december"),
        ("Reageer binnen 48 uur.", "binnen 48 uur"),
        ("Geen datum hier.", ""),
        # Not the minutes of a clock time.
        ("Wij bellen om 10.00 uur na het overleg. Reageer uiterlijk vrijdag.", "uiterlijk vrijdag"),
        ("Wij bellen om 10.00 uur na het overleg.", ""),
        ("Conditie:14 dagen netto.", "14 dagen netto"),
        # A weak term only when there is no other.
        (
            "U krijgt over twee weken bericht. Stuur het formulier terug vóór 1 december.",
            "vóór 1 december",
        ),
        ("U krijgt over twee weken bericht.", "over twee weken bericht"),
        ("Betaal bin-\nnen 14 dagen.", "binnen 14 dagen"),
        ("Let op-\nbinnen 14 dagen reageren.", "binnen 14 dagen reageren"),
        # Term words that say little come last.
        (
            "Wij geven u 14 dagen. Bel van maandag t/m vrijdag.",
            "geven u 14 dagen",
        ),
        (
            "Het termijnbedrag wijzigt. U krijgt over twee weken bericht.",
            "over twee weken bericht",
        ),
        ("Bel van maandag t/m vrijdag.", "t/m vrijdag"),
        ("Bel over twee weken, dus t/m 1 december.", "t/m 1 december"),
        # They stop the autopilot, but hold no date to fill in.
        ("Stuur het per omgaande terug.", ""),
        ("Bel voor een afspraak.", ""),
        ("", ""),
    ],
)
def test_term_phrase(text: str, expected: str) -> None:
    assert term_phrase(text) == expected


def test_term_phrase_is_at_most_200_characters() -> None:
    text = "Maak binnen zes weken " + "bezwaar " * 100 + "."
    phrase = term_phrase(text)
    assert phrase.startswith("binnen zes weken")
    assert len(phrase) <= TERM_PHRASE_MAX
    assert phrase.endswith("bezwaar")  # cut on a word boundary


def test_term_phrase_masks_a_bsn() -> None:
    phrase = term_phrase("Reageer binnen 6 weken, BSN 111222333, op deze brief.")
    assert "111222333" not in phrase
    assert "[BSN]" in phrase


@pytest.mark.parametrize(
    "text",
    [
        "binnen 14 kalenderdagen",
        "30 dagen netto",
        "vóór 1 december",
        "within 14 days",
        "voor meer informatie",
        "binnenkort",
        "voor 1.500 euro",
        "tot slot",
        "per omgaande",
        "uw afspraak",
        "over twee weken",
    ],
)
def test_a_term_phrase_is_there_when_a_term_pattern_matches(text: str) -> None:
    # "Per omgaande" and "uw afspraak" are a term for the autopilot, without a date to fill in.
    _agrees(text)


def test_a_term_phrase_agrees_on_the_fixture_letters() -> None:
    trial: dict[str, str] = json.loads((FIXTURES / "trial_letters.json").read_text())
    for number, text in trial.items():
        if not number.startswith("_"):
            _agrees(text)
    for name in ("subject_letters_tune.json", "subject_letters_check.json"):
        letters: list[dict[str, str]] = json.loads((FIXTURES / name).read_text())
        for letter in letters:
            _agrees(letter["text"])


def _agrees(text: str) -> None:
    named = any(p.search(reading) for reading in _readings(text) for p in _TERM_PATTERNS)
    assert bool(term_phrase(text)) == named, text
    assert mentions_term(text) or not named, text


def _seconds(text: str) -> float:
    start = time.perf_counter()
    term_phrase(text)
    return time.perf_counter() - start


def test_term_phrase_linear_time() -> None:
    """1 MB of text that almost matches costs about four times 256 KB, not sixteen; and
    never much more than `mentions_term` itself on the same text."""
    for unit in ("1.", "binnen ", "14 (", "a "):
        small = unit * (256_000 // len(unit))
        large = unit * (1_024_000 // len(unit))
        assert _seconds(large) < 8 * max(_seconds(small), 0.01), unit
        start = time.perf_counter()
        mentions_term(large)
        base = time.perf_counter() - start
        assert _seconds(large) < 3 * base + 0.2, unit
