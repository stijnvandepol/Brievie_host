"""The AI's payment details are proposed only when the letter holds them and their checks
hold ("From letter to done" S 8.1)."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from apps.pipeline.schema import ExtractionPayload
from apps.pipeline.validation import validate
from tests.test_pipeline_validation import TODAY, invoice, payload

TEXT = (
    "Gemeente Utrecht\nDatum 3 november 2026\n"
    "U moet € 1.234,56 betalen vóór 1 december 2026.\n"
    "Maak het bedrag over op NL91 ABNA 0417 1643 00 t.n.v. Gemeente Utrecht\n"
    "onder vermelding van betalingskenmerk 1036 0000 1263 0001."
)
IBAN = {
    "waarde": "NL91ABNA0417164300",
    "bron": "Maak het bedrag over op NL91 ABNA 0417 1643 00",
}
PAYEE = {"waarde": "Gemeente Utrecht", "bron": "t.n.v. Gemeente Utrecht"}
REFERENCE = {"waarde": "1036000012630001", "bron": "betalingskenmerk 1036 0000 1263 0001"}


def _found(text: str = TEXT, **details: object) -> dict[str, tuple[str, str, Decimal]]:
    data = invoice(**{"iban": IBAN, "begunstigde": PAYEE, "betalingskenmerk": REFERENCE})
    data.update(details)
    values = validate(payload(factuur=data), text, today=TODAY)
    return {
        v.field: (v.value, v.quote, v.confidence) for v in values if v.field.startswith("invoice_")
    }


def test_details_the_letter_holds_are_proposed() -> None:
    found = _found()
    assert found["invoice_iban"] == ("NL91ABNA0417164300", IBAN["bron"], Decimal("0.900"))
    assert found["invoice_payee"] == ("Gemeente Utrecht", PAYEE["bron"], Decimal("0.900"))
    assert found["invoice_payment_reference"][0] == "1036000012630001"


def test_an_answer_of_before_the_details_still_parses() -> None:
    values = validate(payload(factuur=invoice()), TEXT, today=TODAY)
    assert not {v.field for v in values} & {
        "invoice_iban",
        "invoice_payee",
        "invoice_payment_reference",
    }


def test_empty_values_propose_nothing() -> None:
    empty = {"waarde": "", "bron": ""}
    found = _found(iban=empty, begunstigde=empty, betalingskenmerk=empty)
    assert set(found) == {"invoice_amount_incl"}


@pytest.mark.parametrize(
    "iban",
    [
        # A wrong check digit.
        {"waarde": "NL91ABNA0417164301", "bron": "over op NL91 ABNA 0417 1643 00"},
        # A quote that is not in the letter.
        {"waarde": "NL91ABNA0417164300", "bron": "over op NL91ABNA0417164300 graag"},
        # A quote that does not hold the value.
        {"waarde": "NL86INGB0002445588", "bron": "over op NL91 ABNA 0417 1643 00"},
    ],
)
def test_an_iban_that_fails_a_check_is_dropped(iban: dict[str, str]) -> None:
    assert "invoice_iban" not in _found(iban=iban)


def test_with_two_accounts_only_the_one_to_pay_to() -> None:
    text = TEXT + "\nUw rekeningnummer: NL86 INGB 0002 4455 88."
    assert "invoice_iban" in _found(text=text)
    # The member's own account, without words that say to pay to it.
    own = {"waarde": "NL86INGB0002445588", "bron": "Uw rekeningnummer: NL86 INGB 0002 4455 88"}
    assert "invoice_iban" not in _found(text=text, iban=own)
    bare = {"waarde": "NL91ABNA0417164300", "bron": "NL91 ABNA 0417 1643 00"}
    assert "invoice_iban" not in _found(text=text, iban=bare)


def test_a_direct_debit_letter_proposes_no_details() -> None:
    text = TEXT + "\nHet bedrag wordt automatisch afgeschreven van uw rekening."
    assert set(_found(text=text)) == {"invoice_amount_incl"}


def test_a_reference_with_a_wrong_check_digit_is_dropped() -> None:
    text = TEXT.replace("1263 0001", "1263 0002")
    bad = {"waarde": "1036000012630002", "bron": "betalingskenmerk 1036 0000 1263 0002"}
    assert "invoice_payment_reference" not in _found(text=text, betalingskenmerk=bad)


def test_a_free_reference_is_kept_as_read() -> None:
    text = TEXT + "\nOmschrijving: Factuur 2026-0042"
    free = {"waarde": "Factuur 2026-0042", "bron": "Omschrijving: Factuur 2026-0042"}
    assert _found(text=text, betalingskenmerk=free)["invoice_payment_reference"][0] == (
        "Factuur 2026-0042"
    )


def test_a_value_the_bsn_mask_would_change_is_dropped() -> None:
    text = TEXT + "\nKenmerk 111222333"
    masked = {"waarde": "111222333", "bron": "Kenmerk 111222333"}
    assert "invoice_payment_reference" not in _found(text=text, betalingskenmerk=masked)


def test_a_payee_not_in_its_quote_is_dropped() -> None:
    other = {"waarde": "Belastingdienst", "bron": "t.n.v. Gemeente Utrecht"}
    assert "invoice_payee" not in _found(begunstigde=other)


def test_the_payload_refuses_unknown_payment_fields() -> None:
    with pytest.raises(ValidationError):
        ExtractionPayload.model_validate(
            {
                **payload().model_dump(by_alias=True),
                "factuur": invoice(iban={"waarde": "x", "bron": "y", "extra": 1}),
            }
        )


TWO_ACCOUNTS = (
    "Gemeente Utrecht\nDatum 3 november 2026\nU moet € 1.234,56 betalen vóór 1 december 2026.\n"
    "Betaal naar NL91 ABNA 0417 1643 00. Uw rekeningnummer: NL86 INGB 0002 4455 88.\n"
    "Uw rekeningnummer NL86 INGB 0002 4455 88 gebruiken wij alleen voor terugbetalingen aan u."
    " Lees de toelichting op de achterkant. Betaal het bedrag vóór 1 december 2026."
)


def test_one_quote_with_the_own_account_and_the_payee_proposes_neither() -> None:
    # The pay word is near, but so is the other account: which one is meant is not clear.
    both = "Betaal naar NL91 ABNA 0417 1643 00. Uw rekeningnummer: NL86 INGB 0002 4455 88"
    for iban in ("NL86INGB0002445588", "NL91ABNA0417164300"):
        found = _found(text=TWO_ACCOUNTS, iban={"waarde": iban, "bron": both})
        assert "invoice_iban" not in found, iban
    # The payee's account alone, with its instruction, is proposed.
    alone = {"waarde": "NL91ABNA0417164300", "bron": "Betaal naar NL91 ABNA 0417 1643 00"}
    assert "invoice_iban" in _found(text=TWO_ACCOUNTS, iban=alone)


def test_a_pay_word_far_from_the_account_does_not_count() -> None:
    # An injected (or distant) sentence with a pay word does not make the own account
    # the one to pay to.
    far = {
        "waarde": "NL86INGB0002445588",
        "bron": "Uw rekeningnummer NL86 INGB 0002 4455 88 gebruiken wij alleen voor "
        "terugbetalingen aan u. Lees de toelichting op de achterkant. Betaal het bedrag",
    }
    assert "invoice_iban" not in _found(text=TWO_ACCOUNTS, iban=far)


def test_a_quote_longer_than_a_passage_is_refused() -> None:
    long_text = TEXT + "\n" + "Dit is een lange toelichting zonder rekeningnummer. " * 6
    quote = TEXT[TEXT.index("Maak het bedrag") :] + "\n" + long_text[len(TEXT) + 1 :]
    assert len(quote) > 200
    found = _found(text=long_text, iban={"waarde": "NL91ABNA0417164300", "bron": quote})
    assert "invoice_iban" not in found


def test_a_reference_pieced_together_from_unrelated_numbers_is_refused() -> None:
    # 1036 0000 1263 0001 has a valid check digit, but this letter prints it nowhere: the
    # digits of two numbers in the quote glued together are no betalingskenmerk.
    text = TEXT.replace(
        "betalingskenmerk 1036 0000 1263 0001.", "klantnummer 10360000, factuur 12630001."
    )
    pieced = {"waarde": "1036000012630001", "bron": "klantnummer 10360000, factuur 12630001"}
    assert "invoice_payment_reference" not in _found(text=text, betalingskenmerk=pieced)


def test_a_short_numeric_reference_must_stand_alone() -> None:
    text = TEXT + "\nOmschrijving: 2026004217"
    glued = {"waarde": "2026004", "bron": "Omschrijving: 2026004217"}
    assert "invoice_payment_reference" not in _found(text=text, betalingskenmerk=glued)
    whole = {"waarde": "2026004217", "bron": "Omschrijving: 2026004217"}
    assert "invoice_payment_reference" in _found(text=text, betalingskenmerk=whole)
