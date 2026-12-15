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


@pytest.mark.parametrize(
    "text",
    [
        "Gemeente\nUw brief van 12 november 2026\nUw kenmerk 123",
        "Gemeente\nUw brief d.d. 12-11-2026",
        "Gemeente\nBrief van 12 november 2026",
        "Gemeente\nOntvangen op 12 november 2026",
        "Gemeente\nIngangsdatum 1 november 2026",
        "Gemeente\nUiterste betaaldatum 1 november 2026",
        "Gemeente\nEinddatum 1 november 2026",
        "Gemeente\nFactuurnummer 2026-11-15",
        "Gemeente\nOns kenmerk 2026-11-15",
        "Gemeente\nUw brief van\n12 november 2026\nUw kenmerk 123",
        "Gemeente\nOp maandag, 30 november 2026 belde u met ons.",
        "Gemeente\n\nGeachte heer,\nOp maandag, 30 november 2026 belde u met ons.",
        "Gemeente\nMaandag, 30 november 2026",
        "Gemeente\nDatum: 03-12-26",  # a two-digit year: no century is guessed
    ],
)
def test_a_date_of_something_else_gives_none(text: str) -> None:
    assert read_date(text) is None


def test_datum_alone_on_the_line_above_labels_the_date() -> None:
    # Letters laid out in columns come out of OCR as label and value on their own lines.
    text = "Gemeente\nUw brief van\n12 november 2026\nDatum\n3 december 2026\nGeachte heer,"

    assert read_date(text) == Found("2026-12-03", "Datum\n3 december 2026")
    assert read_date("Gemeente\nDagtekening:\n03-12-2026") == Found(
        "2026-12-03", "Dagtekening:\n03-12-2026"
    )


def test_a_letterhead_date_beats_a_date_in_the_running_text() -> None:
    text = "Gemeente\n3 december 2026\nGeachte heer,\nOp maandag, 30 november 2026 belde u."

    assert read_date(text) == Found("2026-12-03", "3 december 2026")


E2E_LETTER = """Loodgietersbedrijf De Pijp
Pijpstraat 12, 1011 AB Teststad

Aan: E2E Beheerder
Teststraat 1, 1234 AB Teststad

Teststad, 11 december 2026
Betreft: Offerte badkamer

Geachte heer,
"""


def test_a_place_and_date_below_the_address_block_is_read() -> None:
    # From the simulator test: the date line comes after the first blank line.
    assert read_date(E2E_LETTER) == Found("2026-12-11", "Teststad, 11 december 2026")


@pytest.mark.parametrize("place", ["Den Haag", "'s-Hertogenbosch", "Amsterdam"])
def test_a_place_and_date_on_its_own_line_counts_in_the_opening(place: str) -> None:
    address = "Gemeente\nPostbus 1\n\nDe heer P. Jansen\nDorpsstraat 1\n\n"
    text = f"{address}{place}, 3 dec. 2026  \nBetreft"

    assert read_date(text) == Found("2026-12-03", f"{place}, 3 dec. 2026")


@pytest.mark.parametrize(
    "line",
    [
        "Wij wonen in Teststad, 11 december 2026 zagen wij een lek.",
        "Teststad, 11 december 2026 zagen wij een lek.",  # more words after the date
        "Teststad, 14 december 2026",  # after today
        "Teststad, 11 december 2024",  # older than two years
        "Teststad, 11-12-26",  # a two-digit year
        "Maandag, 30 november 2026",  # a weekday is no place
        "Uw brief van Teststad, 30 november 2026",
    ],
)
def test_a_place_and_date_that_is_no_letter_date_is_refused(line: str) -> None:
    assert read_date(f"Firma\nPostbus 1\n\nAan: Jan\n\n{line}\nBetreft: iets") is None


def test_a_place_and_date_below_a_blocking_line_never_beats_a_labelled_date() -> None:
    text = "Firma\n\nBetaal uiterlijk:\nTeststad, 30 november 2026\n\nDatum: 1 december 2026\n"

    assert read_date(text) == Found("2026-12-01", "Datum: 1 december 2026")
    assert read_date("Firma\n\nBetaal uiterlijk:\nTeststad, 30 november 2026\n") is None


def test_a_letterhead_date_comes_before_a_place_and_date_further_down() -> None:
    text = "Firma\n2 december 2026\n\nAan: Jan\n\nTeststad, 11 december 2026\n"

    assert read_date(text) == Found("2026-12-02", "2 december 2026")


def test_febr_and_a_no_break_space_are_read() -> None:
    nbsp = chr(0xA0)
    assert read_date("Gemeente\nDatum 3 febr. 2026") == Found("2026-02-03", "Datum 3 febr. 2026")
    text = f"Gemeente\nDatum:{nbsp}3{nbsp}december{nbsp}2026"
    assert read_date(text) == Found("2026-12-03", text.split("\n")[1])


def test_a_decomposed_voor_still_blocks() -> None:
    decomposed = "vo" + chr(0x301) + "o" + chr(0x301) + "r"

    assert read_date(f"Gemeente\nBetaal {decomposed} 3 december 2026") is None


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


def test_a_one_letter_or_masked_known_name_matches_nothing() -> None:
    assert sender("X\nPostbus 7", ["X"]) is None
    assert sender("[BSN]\nPostbus 8", ["[BSN]"]) is None


def test_two_unrelated_known_senders_give_none() -> None:
    # Not "the longest wins": the workspace's own name in the address block is no sender.
    text = "Ziggo\nPostbus 9\nBakkerij De Vries\nDorpsstraat 1"

    assert sender(text, ["Bakkerij De Vries", "Ziggo"]) is None


def test_the_workspace_and_its_persons_are_never_the_sender() -> None:
    text = "Ziggo\nPostbus 9\nBakkerij De Vries\nT.a.v. Piet Jansen"
    known = ["Bakkerij De Vries", "Jansen", "Ziggo"]

    found = sender(text, known, exclude=["Bakkerij De Vries", "Piet Jansen", "P. Jansen"])

    assert found == Found(value="Ziggo", quote="Ziggo")
    assert sender("Bakkerij De Vries\nDorpsstraat 1", known, exclude=["Bakkerij de vries"]) is None


@pytest.mark.parametrize("name", ["ING", "KPN", "NS"])
def test_a_short_sender_counts_written_exactly_near_the_top(name: str) -> None:
    assert sender(f"{name}\nPostbus 1800\nAmsterdam", [name]) == Found(name, name)
    assert sender(f"Logo\nBrief van {name} Nederland\nPostbus 1", [name]) == Found(name, name)


@pytest.mark.parametrize(
    "text",
    [
        "Gemeente Utrecht\nT.a.v. ing. P. de Vries\nDorpsstraat 1",  # the title "ing."
        "Gemeente Utrecht\nPostbus 16200\nDe heer ING\n",  # the address block
        "Gemeente Utrecht\nING 3511 AB Utrecht",  # a postcode line
        "Gemeente Utrecht\nPostbus 16200\n3500 CE Utrecht\nING",  # below the first lines
        "Gemeente Utrecht\nIng Bank\n",  # not written exactly so
    ],
)
def test_a_short_sender_elsewhere_is_not_proposed(text: str) -> None:
    assert sender(text, ["ING"]) is None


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
        "\n\nTeststad, 3 december 2026 " * 30_000,
        "\nA" + ", 3 december 2026" * 40_000,
    ],
)
def test_a_long_hostile_text_is_read_quickly(hostile: str) -> None:
    started = time.monotonic()

    read_date(hostile)
    sender(hostile, ["a" * 50, "Amsterdam Amsterdam", "1 1 1"] * 100)

    # Linear time: a backtracking regex would take minutes; the margin is for a busy runner.
    assert time.monotonic() - started < 5.0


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
        "unicodedata",
        "collections.abc",
        "dataclasses",
        "datetime",
        "decimal",
        "apps.common.text",
        "apps.rules.engine",
    }
