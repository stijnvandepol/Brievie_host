"""Plain reading without AI: a letter's sender and date from its text. No database."""

import ast
import time
from datetime import date
from pathlib import Path

import pytest

from apps.people.matching import PRESELECT_FROM
from apps.pipeline import plain_reading
from apps.pipeline.autopilot import AUTO_APPLY_FROM
from apps.pipeline.plain_reading import Found, letter_date, sender

TODAY = date(2026, 12, 13)


def read_date(text: str) -> Found | None:
    return letter_date(text, today=TODAY)


@pytest.mark.parametrize(
    ("line", "quote"),
    [
        ("3 december 2026", "3 december 2026"),
        ("3 dec. 2026", "3 dec. 2026"),
        ("3 dec 2026", "3 dec 2026"),
        ("03-12-2026", "03-12-2026"),
        ("3-12-2026", "3-12-2026"),
        ("03/12/2026", "03/12/2026"),
        ("2026-12-03", "2026-12-03"),
        ("Datum 3 december 2026", "Datum 3 december 2026"),
        ("Datum: 03-12-2026", "Datum: 03-12-2026"),
        ("DATUM : 3 DECEMBER 2026", "DATUM : 3 DECEMBER 2026"),
        ("Dagtekening 3 december 2026", "Dagtekening 3 december 2026"),
        ("Amsterdam, 3 december 2026", "Amsterdam, 3 december 2026"),
        ("Den Haag, 3 dec. 2026", "Den Haag, 3 dec. 2026"),
        ("'s-Hertogenbosch, 03-12-2026", "'s-Hertogenbosch, 03-12-2026"),
    ],
)
def test_every_dutch_form_in_the_letterhead_is_read(line: str, quote: str) -> None:
    found = read_date(f"Gemeente Utrecht\nPostbus 16200\n{line}\nUw kenmerk 123")

    assert found == Found(value="2026-12-03", quote=quote)


def test_a_labelled_date_beats_an_earlier_date_in_the_letterhead() -> None:
    text = "Gemeente\nFactuurdatum 01-12-2026\nDatum 2 december 2026\n"

    assert read_date(text) == Found("2026-12-02", "Datum 2 december 2026")


def test_a_labelled_date_after_the_letterhead_still_counts() -> None:
    # The letterhead stops at the first blank line; the label is read in the opening.
    text = "Gemeente\n\nUw aanvraag\nDatum: 01-12-2026\n\nGeachte heer,"

    assert read_date(text) == Found("2026-12-01", "Datum: 01-12-2026")


def test_a_labelled_date_far_into_the_letter_does_not_count() -> None:
    text = "Gemeente\n\nGeachte heer,\n" + "Een zin. " * 400 + "\nDatum: 01-12-2026\n"

    assert read_date(text) is None


def test_an_unlabelled_date_outside_the_letterhead_does_not_count() -> None:
    assert read_date("Gemeente\nGeachte heer,\nOp 3 december 2026 kwam uw brief.") is None


@pytest.mark.parametrize(
    "line",
    [
        "Betaal vóór 3 december 2026",
        "U moet betalen voor 03-12-2026",
        "Uiterlijk 3 december 2026",
        "vóór 3 december 2026",
        "Geboortedatum: 03-12-2000",
        "Geboortedatum 3 december 2025",
        "Vervaldatum 03-12-2026",
        "Periode 1 november 2026 t/m 30 november 2026",
        "1 november 2026 t/m 30 november 2026",
        "1 november 2026 - 30 november 2026",
        "Geldig tot 3 december 2026",
    ],
)
def test_a_date_that_points_elsewhere_is_refused(line: str) -> None:
    assert read_date(f"Gemeente\n{line}\nUw kenmerk 123") is None


def test_a_blocked_date_is_passed_over_for_the_letter_date() -> None:
    text = "Gemeente\nDatum 2 december 2026\nBetaal vóór 30 december 2026"

    assert read_date(text) == Found("2026-12-02", "Datum 2 december 2026")


@pytest.mark.parametrize(
    "line",
    [
        "Datum 14 december 2026",  # after today
        "Datum 3 december 2027",
        "Datum 12 december 2024",  # older than two years
        "Datum 31-02-2026",  # no such day
        "Datum 3-13-2026",
    ],
)
def test_an_impossible_or_implausible_date_is_refused(line: str) -> None:
    assert read_date(f"Gemeente\n{line}") is None


def test_today_and_exactly_two_years_ago_are_allowed() -> None:
    assert read_date("Gemeente\nDatum 13-12-2026") == Found("2026-12-13", "Datum 13-12-2026")
    assert read_date("Gemeente\nDatum 13-12-2024") == Found("2024-12-13", "Datum 13-12-2024")


def test_a_letter_without_a_date_gives_none() -> None:
    assert read_date("Gemeente\nPostbus 16200\nUw kenmerk 123") is None
    assert read_date("") is None


KNOWN = ["Belastingdienst", "Belastingdienst Toeslagen", "Ziggo", "KPN", "kpn"]


def test_a_known_sender_in_the_letterhead_is_proposed() -> None:
    found = sender("ZIGGO B.V.\nPostbus 1\nDatum 3 december 2026", KNOWN)

    assert found == Found(value="Ziggo", quote="ZIGGO")


def test_the_longest_known_sender_wins() -> None:
    found = sender("Belastingdienst Toeslagen\nPostbus 2", KNOWN)

    assert found == Found(value="Belastingdienst Toeslagen", quote="Belastingdienst Toeslagen")


def test_a_tie_gives_none() -> None:
    assert sender("ABC Bank\nXYZ Bank\nPostbus 3", ["ABC Bank", "XYZ Bank"]) is None


def test_two_spellings_of_one_name_are_no_tie() -> None:
    assert sender("KPN\nPostbus 4", KNOWN) == Found(value="KPN", quote="KPN")


def test_a_sender_only_matches_whole_words() -> None:
    assert sender("Belastingdienstverlening BV\nPostbus 5", ["Belastingdienst"]) is None
    assert sender("Kpnweg 4\nUtrecht", ["KPN"]) is None


def test_a_sender_outside_the_letterhead_is_not_proposed() -> None:
    text = "Gemeente Utrecht\nGeachte heer,\nUw abonnement bij Ziggo loopt af."

    assert sender(text, KNOWN) is None


def test_an_unknown_letterhead_gives_no_sender() -> None:
    assert sender("Waterschap Rivierenland\nPostbus 6", KNOWN) is None
    assert sender("Waterschap Rivierenland", []) is None


def test_a_short_or_masked_known_name_matches_nothing() -> None:
    assert sender("NS\nPostbus 7", ["NS"]) is None
    assert sender("[BSN]\nPostbus 8", ["[BSN]"]) is None


@pytest.mark.parametrize(
    "hostile",
    [
        "1 " * 300_000,
        "12-12-" * 100_000,
        "3 december " * 60_000,
        "Datum " * 100_000 + "3 december 2026",
        "3 dec 2026 t/m " * 40_000,
        "a" * 600_000,
        "Amsterdam" + " Amsterdam" * 60_000 + ", 3 december 2026",
    ],
)
def test_a_long_hostile_text_is_read_quickly(hostile: str) -> None:
    started = time.monotonic()

    read_date(hostile)
    sender(hostile, ["a" * 50, "Amsterdam Amsterdam", "1 1 1"] * 100)

    assert time.monotonic() - started < 1.0


def test_the_confidence_is_below_every_automatic_threshold() -> None:
    assert 0 < plain_reading.CONFIDENCE < AUTO_APPLY_FROM
    assert plain_reading.CONFIDENCE < PRESELECT_FROM


def test_plain_reading_stays_pure() -> None:
    source = Path(plain_reading.__file__).read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert imported <= {
        "re",
        "collections.abc",
        "dataclasses",
        "datetime",
        "decimal",
        "apps.common.text",
        "apps.rules.engine",
    }
