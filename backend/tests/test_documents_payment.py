"""Payment details, the checks that need no database (spec "From letter to done" S 8)."""

import time
from decimal import Decimal

import pytest

from apps.common.payment_ids import reference_check_digit_valid
from apps.documents.payment import (
    EPC_MAX_BYTES,
    EpcValueError,
    collected_by_direct_debit,
    epc_payload,
    group_iban,
    iban_valid,
    ibans_in,
    names_pay_instruction,
    normalise_iban,
    normalise_reference,
    pays_to,
    reference_valid,
    several_ibans,
)

# Published example IBANs; the first is valid with a wrong last digit in the second.
NL = "NL91ABNA0417164300"


@pytest.mark.parametrize(
    "iban",
    [
        NL,
        "NL86INGB0002445588",
        "DE89370400440532013000",
        "BE68539007547034",
        "GB29NWBK60161331926819",
    ],
)
def test_valid_sepa_ibans(iban: str) -> None:
    assert iban_valid(iban)


@pytest.mark.parametrize(
    "iban",
    [
        "NL91ABNA0417164301",  # wrong check
        "NL91ABNA041716430",  # too short for NL
        "US64SVBKUS6S3300958879",  # not SEPA
        "nl91abna0417164300",  # not normalised
        "",
        "NL91 ABNA 0417 1643 00",  # not normalised
    ],
)
def test_invalid_ibans(iban: str) -> None:
    assert not iban_valid(iban)


def test_normalise_takes_spaces_and_hyphens_out() -> None:
    assert normalise_iban("nl91 abna 0417 1643 00") == NL
    assert normalise_iban("NL91-ABNA-0417-1643-00") == NL
    assert normalise_iban("NL91\u00a0ABNA\u00a00417\u00a01643\u00a000") == NL
    assert group_iban(NL) == "NL91 ABNA 0417 1643 00"


# Examples from the Belastingdienst's "Specificatie Betalingskenmerk bepaling" v1.5: each
# betalingskenmerk there passes the check digit (docs/DECISIONS.md).
BELASTINGDIENST = [
    "2036000016301110",
    "0036000011302270",
    "1036000015303240",
    "1036000010304121",
    "6253586368001230",
    "4036000017000001",
    "6036000017300003",
    "9036000017520034",
    "3036000018730001",
    "1036000017830001",
    "5036000018830001",
    "8036000017630001",
    "7036000019730001",
    "1036000018530001",
    "4036000012330001",
    "6036000012430001",
    "8036000012530001",
    "1036000012630001",
    "3036000012830001",
]


@pytest.mark.parametrize("digits", BELASTINGDIENST)
def test_the_published_references_pass_the_check_digit(digits: str) -> None:
    assert reference_check_digit_valid(digits)
    assert reference_valid(digits)


def test_a_changed_digit_fails() -> None:
    assert not reference_check_digit_valid("1036000012630002")
    assert not reference_check_digit_valid("2036000012630001")
    assert not reference_valid("1036000012630002")
    assert not reference_check_digit_valid("103600001263000")


def test_normalise_reference() -> None:
    assert normalise_reference(" 1036 0000 1263 0001 ") == "1036000012630001"
    assert normalise_reference("1036.0000.1263.0001") == "1036000012630001"
    assert normalise_reference("1036-0000-1263-0001") == "1036000012630001"
    assert normalise_reference("Factuur  2026-0042") == "Factuur 2026-0042"
    assert normalise_reference("12345") == "12345"


def test_free_references_up_to_35_characters() -> None:
    assert reference_valid("Factuur 2026-0042")
    assert reference_valid("12345")
    assert reference_valid("x" * 35)
    assert not reference_valid("x" * 36)
    assert not reference_valid("")
    assert not reference_valid("regel\neen")


def test_ibans_in_the_text() -> None:
    text = "Maak over op NL91 ABNA 0417 1643 00 t.n.v. X. Uw rekening NL86INGB0002445588."
    assert ibans_in(text) == [NL, "NL86INGB0002445588"]
    assert several_ibans(text)
    assert ibans_in(f"{NL} en nog eens {NL}") == [NL]
    assert not several_ibans(f"{NL} en nog eens {NL}")
    # Inside a word or a longer number it is no IBAN; a wrong check is none either.
    assert ibans_in("X" + NL) == []
    assert ibans_in(NL + "1") == []
    assert ibans_in("NL91ABNA0417164301") == []
    assert ibans_in("nl91abna0417164300") == [NL]


@pytest.mark.parametrize(
    "text",
    [
        "Het bedrag wordt automatisch afgeschreven van uw rekening.",
        "Wij innen dit via automatische incasso.",
        "Het bedrag wordt geïncasseerd op 1 december.",
        "Betaling via SEPA-incasso.",
    ],
)
def test_direct_debit(text: str) -> None:
    assert collected_by_direct_debit(text)


@pytest.mark.parametrize(
    "text",
    [
        "Betaal vóór 1 december op NL91 ABNA 0417 1643 00.",
        "Betaalt u niet, dan dragen wij de vordering over aan een incassobureau.",
        "De incassokosten zijn € 40.",
    ],
)
def test_no_direct_debit(text: str) -> None:
    assert not collected_by_direct_debit(text)


def test_a_pay_instruction_next_to_an_iban() -> None:
    assert names_pay_instruction("Maak het bedrag over op NL91 ABNA 0417 1643 00")
    assert names_pay_instruction("NL91 ABNA 0417 1643 00 t.n.v. Gemeente Utrecht")
    assert not names_pay_instruction("NL91 ABNA 0417 1643 00")


def test_epc_payload_bytes() -> None:
    payload = epc_payload(
        name="Gemeente Utrecht",
        iban="NL91 ABNA 0417 1643 00",
        amount=Decimal("123.4"),
        remittance="1036 0000 1263 0001",
    )
    assert payload.encode("utf-8") == (
        b"BCD\n002\n1\nSCT\n\nGemeente Utrecht\nNL91ABNA0417164300\nEUR123.40\n\n\n"
        b"1036 0000 1263 0001"
    )


def test_epc_payload_without_amount_or_reference_ends_at_the_last_filled_line() -> None:
    payload = epc_payload(name="Ab", iban=NL, amount=None, remittance="")
    assert payload == "BCD\n002\n1\nSCT\n\nAb\nNL91ABNA0417164300"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": "Ab", "iban": "NL91ABNA0417164301", "amount": None, "remittance": ""},
        {"name": "", "iban": NL, "amount": None, "remittance": ""},
        {"name": "A" * 71, "iban": NL, "amount": None, "remittance": ""},
        {"name": "Ab", "iban": NL, "amount": Decimal("0"), "remittance": ""},
        {"name": "Ab", "iban": NL, "amount": Decimal("1000000000"), "remittance": ""},
        {"name": "Ab", "iban": NL, "amount": None, "remittance": "x" * 141},
        {"name": "A\nB", "iban": NL, "amount": None, "remittance": ""},
    ],
)
def test_epc_payload_refuses_what_the_standard_does_not_take(kwargs: dict[str, object]) -> None:
    with pytest.raises(EpcValueError):
        epc_payload(**kwargs)  # type: ignore[arg-type]


def test_epc_payload_is_at_most_331_bytes() -> None:
    longest_plain = epc_payload(
        name="A" * 70, iban="MT84MALT011000012345MTLCAST001S", amount=Decimal("999999999.99"),
        remittance="r" * 140,
    )  # fmt: skip
    assert len(longest_plain.encode("utf-8")) <= EPC_MAX_BYTES
    # Accented letters take two bytes in UTF-8: too long as a whole.
    with pytest.raises(EpcValueError):
        epc_payload(name="É" * 70, iban=NL, amount=None, remittance="é" * 140)


@pytest.mark.parametrize(
    "text",
    [
        "NL91 " * 25_000,
        "NL91" * 25_000,
        "NL91 ABNA " * 12_000,
        "1036 0000 " * 12_000,
        "automatisch " * 10_000,
        "incasso " * 15_000,
        "1" * 100_000,
    ],
)
def test_reading_is_linear_on_100_000_characters(text: str) -> None:
    assert len(text) >= 100_000
    started = time.monotonic()
    ibans_in(text)
    several_ibans(text)
    collected_by_direct_debit(text)
    names_pay_instruction(text)
    assert time.monotonic() - started < 1.0


@pytest.mark.parametrize(
    ("quote", "iban", "expected"),
    [
        ("Maak het bedrag over op NL91 ABNA 0417 1643 00", NL, True),
        ("NL91 ABNA 0417 1643 00 t.n.v. Belastingdienst", NL, True),
        # No instruction at all.
        ("Rekening NL91 ABNA 0417 1643 00", NL, False),
        # The instruction is about the other account next to it.
        (
            "Betaal naar NL91 ABNA 0417 1643 00, niet NL86 INGB 0002 4455 88",
            "NL86INGB0002445588",
            False,
        ),
        # The instruction is too far away.
        ("NL86 INGB 0002 4455 88 " + "x" * 70 + " betaal", "NL86INGB0002445588", False),
        # Two accounts in one window: the instruction counts for the one it stands nearest to.
        ("Betaal aan NL91 ABNA 0417 1643 00 of NL86 INGB 0002 4455 88", NL, True),
        (
            "Betaal aan NL91 ABNA 0417 1643 00 of NL86 INGB 0002 4455 88",
            "NL86INGB0002445588",
            False,
        ),
        ("NL91 ABNA 0417 1643 00 of NL86 INGB 0002 4455 88 betaal", NL, False),
        ("NL91 ABNA 0417 1643 00 of NL86 INGB 0002 4455 88 betaal", "NL86INGB0002445588", True),
        # A tie proposes neither.
        ("NL91 ABNA 0417 1643 00 betaal NL86 INGB 0002 4455 88", NL, False),
        ("NL91 ABNA 0417 1643 00 betaal NL86 INGB 0002 4455 88", "NL86INGB0002445588", False),
        # Nearly a tie (within the margin) proposes neither.
        ("NL91 ABNA 0417 1643 00 betaal     NL86 INGB 0002 4455 88", NL, False),
        ("NL91 ABNA 0417 1643 00 betaal     NL86 INGB 0002 4455 88", "NL86INGB0002445588", False),
        # Combining characters (NFC shortens the text): in NFC the second account is 10
        # characters from the word, a near tie, so neither is proposed. On the raw string
        # it would be 18 away and the first account would win.
        (
            "NL91 ABNA 0417 1643 00 betaal " + "e\u0301" * 8 + " NL86 INGB 0002 4455 88",
            NL,
            False,
        ),
        (
            "NL91 ABNA 0417 1643 00 betaal " + "e\u0301" * 8 + " NL86 INGB 0002 4455 88",
            "NL86INGB0002445588",
            False,
        ),
        # An account just outside the other one's window still counts as a rival.
        (
            "NL91 ABNA 0417 1643 00   betaal" + " " * 54 + "NL86 INGB 0002 4455 88",
            NL,
            True,
        ),
        (
            "NL91 ABNA 0417 1643 00   betaal" + " " * 54 + "NL86 INGB 0002 4455 88",
            "NL86INGB0002445588",
            False,
        ),
        # The account is not in the quote.
        ("Maak het bedrag over op NL91 ABNA 0417 1643 00", "NL86INGB0002445588", False),
    ],
)
def test_pays_to_looks_only_beside_the_account(quote: str, iban: str, expected: bool) -> None:
    assert pays_to(quote, iban) is expected


def test_pays_to_is_linear_on_long_input() -> None:
    text = "betaal NL91 ABNA 0417 1643 00 NL86 INGB 0002 4455 88 " * 2_000
    assert len(text) > 100_000
    started = time.perf_counter()
    assert pays_to(text, "NL86INGB0002445588") is False
    assert time.perf_counter() - started < 2.0
