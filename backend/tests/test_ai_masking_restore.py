"""`restore` and `restore_payload`: the AI's answer back in the letter's own words, and
never a guess."""

import pytest

from apps.common.payment_ids import iban_valid, normalise_iban
from apps.pipeline.masking import (
    EMPTY_TAG_MAP,
    JsonValue,
    KnownEntities,
    MaskPolicy,
    Preset,
    mask_text,
    restore,
    restore_payload,
)
from tests.ai_masking_support import JAN, PETRA

LETTER = """Stroomlijn Energie B.V.
Postbus 4410
3502 HK Utrecht

Dhr. J. de Vries
Lindelaan 4a
1234 AB Utrecht

Klantnummer: 5501234987
Datum: 4 maart 2026

Geachte heer De Vries,

U betaalt € 134,60 uiterlijk 18 maart 2026 naar NL91 ABNA 0417 1643 00 t.n.v.
Stroomlijn Energie onder vermelding van klantnummer 5501234987.
Vragen? Bel 030-2345678 of mail service@stroomlijn.example.nl.
"""
KNOWN = KnownEntities(persons=(JAN,))


def _quote_in_text(quote: str, text: str) -> bool:
    """As `apps.pipeline.validation.quote_in_text` compares (that module needs Django)."""
    needle = " ".join(quote.split()).casefold()
    return bool(needle) and needle in " ".join(text.split()).casefold()


def _fake_answer(masked: str) -> dict[str, JsonValue]:
    """What a model returns when it copies its quotes from the masked letter."""
    assert "Dhr. [PERSOON_1]" in masked
    assert "Geachte heer [PERSOON_1]" in masked
    return {
        "afzender": {"naam": "Stroomlijn Energie B.V.", "bron": "Stroomlijn Energie B.V.",
                     "zekerheid": 0.95},
        "samenvatting_b1": "Je betaalt € 134,60 aan Stroomlijn Energie. Dit is voor [PERSOON_1].",
        "acties": [
            {"type": "betalen", "omschrijving": "Betaal naar [IBAN_1].",
             "deadline": {"waarde": "2026-03-18", "bron": "uiterlijk 18 maart 2026",
                          "zekerheid": 0.9}},
        ],
        "factuur": {
            "nummer": None,
            "bedrag_incl": "134.60",
            "iban": {"waarde": "[IBAN_1]", "bron": "naar [IBAN_1] t.n.v."},
            "betalingskenmerk": {"waarde": "[NUMMER_1]",
                                 "bron": "onder vermelding van klantnummer [NUMMER_1]"},
        },
        "op_naam_van": [
            {"id": "P1", "bron": "Dhr. [PERSOON_1]", "zekerheid": 0.9},
            {"id": "P1", "bron": "Geachte heer [PERSOON_1],", "zekerheid": 0.8},
        ],
        "contact": {"bron": "Bel [TEL_1] of mail [EMAIL_1]."},
        "adres": "[ADRES_2] [POSTCODE_2] Utrecht",
    }  # fmt: skip


def _at(value: JsonValue, *path: str | int) -> JsonValue:
    for step in path:
        if isinstance(step, int):
            assert isinstance(value, list)
            value = value[step]
        else:
            assert isinstance(value, dict)
            value = value[step]
    return value


def test_a_fake_answer_comes_back_in_the_letters_own_words() -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())

    restored = restore_payload(_fake_answer(result.text), result.tag_map)

    assert restored.dropped == ()
    answer = restored.value
    quotes = [
        _at(answer, "op_naam_van", 0, "bron"),
        _at(answer, "op_naam_van", 1, "bron"),
        _at(answer, "factuur", "iban", "bron"),
        _at(answer, "factuur", "betalingskenmerk", "bron"),
        _at(answer, "contact", "bron"),
        _at(answer, "adres"),
    ]
    for quote in quotes:
        assert isinstance(quote, str)
        assert _quote_in_text(quote, LETTER), quote
    # One tag, two forms in the letter: each quote gets the form it was copied from.
    assert _at(answer, "op_naam_van", 0, "bron") == "Dhr. J. de Vries"
    assert _at(answer, "op_naam_van", 1, "bron") == "Geachte heer De Vries,"
    # Not a quote: the display name.
    assert _at(answer, "samenvatting_b1") == (
        "Je betaalt € 134,60 aan Stroomlijn Energie. Dit is voor Jan de Vries."
    )
    assert _at(answer, "factuur", "iban", "waarde") == "NL91 ABNA 0417 1643 00"


def test_a_restored_iban_is_the_printed_one_and_passes_its_check() -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())

    restored = restore("[IBAN_1]", result.tag_map)

    assert restored == "NL91 ABNA 0417 1643 00"
    assert restored is not None
    assert iban_valid(normalise_iban(restored))


def test_dates_amounts_and_numbers_of_the_answer_pass_unchanged() -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())
    payload: JsonValue = {"bedrag": "134.60", "zekerheid": 0.9, "leeg": None, "ok": True,
                          "n": 3, "lijst": ["2026-03-18", 1.5]}  # fmt: skip

    assert restore_payload(payload, result.tag_map).value == payload


def test_keys_are_never_restored() -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())

    restored = restore_payload({"[PERSOON_1]": "[PERSOON_1]"}, result.tag_map)

    # A tag on its own is restored to a form the letter prints.
    assert restored.value == {"[PERSOON_1]": "J. de Vries"}


@pytest.mark.parametrize(
    "value",
    [
        "Betaal naar [IBAN_7].",  # well formed, but not in this request
        "Voor [ONTVANGER].",  # a role that was not handed out
        "Voor [PERSOON 1].",
        "Voor [persoon_1].",
        "Voor PERSOON_1.",
        "Voor [PERSOON_1",
        "Voor [ Iban_1].",
        "Voor [KENTEKEN_01].",
        "Voor [iban].",
        "Voor [PERSOON\u200b_1].",
        "Voor [\u200bPERSOON_1].",
    ],
)
def test_an_unknown_or_malformed_tag_makes_the_string_invalid(value: str) -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())

    assert restore(value, result.tag_map) is None


@pytest.mark.parametrize(
    "value",
    [
        "Het adres, de ontvanger, het kind, de partner en nummer 2 blijven gewone woorden.",
        "Een BSN staat er als [BSN] in.",
        "Zie [bijlage 2] en [A].",
        "[Kinderbijslag] aanvragen en het [Adresboek] bijwerken.",
        "Stuur een e-mail naar de afzender.",
    ],
)
def test_ordinary_text_passes_unchanged(value: str) -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())

    assert restore(value, result.tag_map) == value
    assert restore(value, EMPTY_TAG_MAP) == value


def test_an_invalid_string_is_dropped_and_its_path_named() -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())
    payload: JsonValue = {
        "samenvatting_b1": "Betaal [IBAN_1].",
        "documenttype": "Brief van [PERSOON_9]",
        "acties": [{"omschrijving": "Bel [TEL_9]."}, {"omschrijving": "Klaar."}],
        "nieuwe_personen": [{"naam": "PERSOON_3", "bron": "x"}],
        "labels": ["[TEL_9]", "L1"],
    }

    restored = restore_payload(payload, result.tag_map)

    assert restored.dropped == (
        "documenttype",
        "acties[0].omschrijving",
        "nieuwe_personen[0].naam",
        "labels[0]",
    )
    # A list item without its words goes; a scalar elsewhere becomes the schema's "".
    assert restored.value == {
        "samenvatting_b1": "Betaal NL91 ABNA 0417 1643 00.",
        "documenttype": "",
        "acties": [{"omschrijving": "Klaar."}],
        "nieuwe_personen": [],
        "labels": ["L1"],
    }


def test_an_iban_that_cannot_be_restored_drops_the_whole_iban_proposal() -> None:
    result = mask_text(LETTER, KNOWN, MaskPolicy())
    payload: JsonValue = {
        "factuur": {
            "nummer": "F-1",
            "iban": {"waarde": "[IBAN_7]", "bron": "Betaal naar [IBAN_1]."},
            "begunstigde": {"waarde": "Stroomlijn", "bron": "t.n.v. Stroomlijn"},
        }
    }

    restored = restore_payload(payload, result.tag_map)

    assert restored.dropped == ("factuur.iban.waarde",)
    # Both halves empty: validation proposes no IBAN. Empty never means direct debit:
    # that is read from the letter itself.
    assert restored.value == {
        "factuur": {
            "nummer": "F-1",
            "iban": {"waarde": "", "bron": ""},
            "begunstigde": {"waarde": "Stroomlijn", "bron": "t.n.v. Stroomlijn"},
        }
    }


def test_a_top_level_string_has_the_root_path() -> None:
    restored = restore_payload("[TEL_1]", EMPTY_TAG_MAP)

    assert restored.value == ""
    assert restored.dropped == ("$",)


def test_strict_roles_and_sender_come_back() -> None:
    known = KnownEntities(persons=(JAN, PETRA), sender_names=("Stroomlijn Energie",))
    result = mask_text(LETTER + "\nPetra de Vries\n", known, MaskPolicy(Preset.STRICT))

    assert "[AFZENDER]" in result.text
    assert restore("[AFZENDER] schrijft aan [ONTVANGER] en [PARTNER_1].", result.tag_map) == (
        "Stroomlijn Energie schrijft aan Jan de Vries en Petra de Vries."
    )


def test_a_literal_tag_of_the_letter_is_not_read_as_ours() -> None:
    result = mask_text("Code [IBAN_1] en NL91ABNA0417164300", KnownEntities(), MaskPolicy())

    assert result.text == "Code [TEKST_1] en [IBAN_1]"
    assert restore("[TEKST_1] en [IBAN_1]", result.tag_map) == "[IBAN_1] en NL91ABNA0417164300"
