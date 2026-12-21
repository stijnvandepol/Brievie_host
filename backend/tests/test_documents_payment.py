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
        # Statements that the amount will be collected (0.9.9, browser test B8).
        "U betaalt via automatische incasso.",
        "Het bedrag van € 87,60 wordt rond 28 januari automatisch afgeschreven van uw rekening.",
        "De termijnen worden maandelijks via automatische incasso van uw\nrekening afgeschreven.",
        "Betaal vóór 31 januari. U kunt ook kiezen voor termijnen. Het bedrag wordt "
        "automatisch afgeschreven.",
        # Review of PR #179: a denial in another clause is no denial of the debit.
        "Dit bedrag wordt automatisch geïncasseerd, u hoeft dus niet zelf te betalen.",
        "Het bedrag wordt automatisch van uw rekening afgeschreven.",
        "Wij schrijven het bedrag rond 28 januari af.",
        "Wij schrijven het bedrag automatisch af van uw rekening.",
        "Het bedrag van € 87,60 wordt op of rond 28-01-2027 van uw rekening afgeschreven.",
        "U heeft ons gemachtigd. Wij schrijven het bedrag rond 28 januari af.",
        "Betaalwijze: automatische incasso",
        # The dot in an amount ends no sentence.
        "Het bedrag van € 1.250,00 wordt op 28 januari automatisch afgeschreven.",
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
        # An offer of a direct debit is no statement that it happens (browser test B8): the
        # payment block stays, since hiding it wrongly can cost a reminder.
        "Maak het bedrag vóór 31 januari over op NL91 ABNA 0417 1643 00. U kunt ook kiezen "
        "voor automatische incasso in tien termijnen.",
        "Wilt u voortaan betalen via automatische incasso? Vul dan het machtigingsformulier in.",
        "Machtig ons voor automatische incasso via mijn.gemeente.nl.",
        "Betaal gemakkelijk met automatische incasso: machtig ons op onze website.",
        "Automatische incasso is ook mogelijk.",
        "Liever automatische incasso? Meld u aan op de website.",
        "U kunt het bedrag ook laten afschrijven via automatische\nincasso.",
        "Als u ons een machtiging geeft, wordt het bedrag automatisch afgeschreven.",
        "Dit bedrag wordt niet automatisch afgeschreven.",
        "U heeft geen automatische incasso afgesloten.",
        # Review of PR #179: a question, an amount with a dot, an imperative, a heading, and
        # a condition in an earlier sentence all keep the payment block.
        "Betaalt u al via automatische incasso? Dan hoeft u niets te doen.",
        "U kunt het bedrag van € 1.250,00 ook via automatische incasso betalen.",
        "U kunt het bedrag van € 1.250,00 ook in termijnen via automatische incasso betalen.",
        "Een machtiging voor automatische incasso afgeven? Ga naar mijn.gemeente.nl.",
        "Betaal gemakkelijk via automatische incasso.",
        "Automatische incasso: ga naar www.gemeente.nl/incasso.",
        "Heeft u geen machtiging afgegeven, maak dan het bedrag over vóór 31 januari. Anders "
        "wordt het bedrag automatisch afgeschreven.",
        # In doubt the block stays: "wanneer" may open a condition.
        "U betaalt via automatische incasso; wanneer het bedrag wordt afgeschreven ziet u "
        "hieronder.",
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
        "automatische incasso " * 5_000,
        "u kunt automatisch afgeschreven " * 4_000,
        "\n \n" * 34_000,
        "1" * 100_000,
        "schrijven het bedrag " * 6_000,
        "incasso, " * 12_000,
        "? " * 50_000,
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
        # Two accounts close together: neither is proposed, whichever the word is nearer to.
        ("Betaal aan NL91 ABNA 0417 1643 00 of NL86 INGB 0002 4455 88", NL, False),
        (
            "Betaal aan NL91 ABNA 0417 1643 00 of NL86 INGB 0002 4455 88",
            "NL86INGB0002445588",
            False,
        ),
        # The other account is outside the account's own window but within the word's.
        (
            "NL91 ABNA 0417 1643 00   betaal" + " " * 54 + "NL86 INGB 0002 4455 88",
            NL,
            False,
        ),
        (
            "NL91 ABNA 0417 1643 00   betaal" + " " * 54 + "NL86 INGB 0002 4455 88",
            "NL86INGB0002445588",
            False,
        ),
        # Combining characters (NFC shortens the text) do not move the other account out of
        # reach: on the raw string it would be 80 characters away, in NFC it is 40.
        (
            "NL91 ABNA 0417 1643 00 betaal " + "e\u0301" * 40 + " NL86 INGB 0002 4455 88",
            NL,
            False,
        ),
        # The window's edge (60 characters after the account) cuts a longer word that starts
        # with a pay word: "betaling" ends exactly at the edge, but the word goes on.
        ("NL91 ABNA 0417 1643 00" + " " * 52 + "betalingsachterstand", NL, False),
        ("NL91 ABNA 0417 1643 00" + " " * 52 + "betaling", NL, True),
        ("NL91 ABNA 0417 1643 00" + " " * 50 + "betaling", NL, True),
        # The window's start cuts a longer word that ends with a pay word ("xbetaal").
        ("x" + "betaal" + " " * 54 + "NL91 ABNA 0417 1643 00", NL, False),
        ("x " + "betaal" + " " * 53 + "NL91 ABNA 0417 1643 00", NL, True),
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
    assert pays_to(text, NL) is False
    assert time.perf_counter() - started < 2.0
