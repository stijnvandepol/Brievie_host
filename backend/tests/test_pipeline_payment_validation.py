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
