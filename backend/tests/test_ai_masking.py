"""`apps.pipeline.masking.mask_text`: what is masked, what is kept, and which tag it gets."""

import re
import uuid

import pytest

from apps.pipeline.masking import (
    Category,
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    PersonRole,
    Preset,
    guard_scan,
    mask_text,
    restore,
)
from tests.ai_masking_support import JAN, JAN_ID, KEES, LOTTE, PETRA, PETRA_ID

MASKED = MaskPolicy()
STRICT = MaskPolicy(Preset.STRICT)
NOBODY = KnownEntities()


def masked(text: str, known: KnownEntities = NOBODY, policy: MaskPolicy = MASKED) -> str:
    return mask_text(text, known, policy).text


# --- Layer 1: the dictionary -------------------------------------------------------------


def test_every_form_of_one_person_shares_one_tag() -> None:
    text = "Dhr. J. de Vries\nKerkstraat 1\n\nGeachte heer De Vries,\nmet groet aan Jan de Vries."
    result = mask_text(text, KnownEntities(persons=(JAN,)), MASKED)

    assert result.text == (
        "Dhr. [PERSOON_1]\n[ADRES_1]\n\nGeachte heer [PERSOON_1],\nmet groet aan [PERSOON_1]."
    )
    assert result.person_tags == {JAN_ID: "[PERSOON_1]"}


def test_a_name_is_found_in_capitals_and_across_a_line_break() -> None:
    assert masked("Aan:\nJAN DE\nVRIES", KnownEntities(persons=(JAN,))) == "Aan:\n[PERSOON_1]"


def test_initials_before_the_surname_are_masked_with_it() -> None:
    known = KnownEntities(persons=(JAN,))

    assert masked("t.a.v. J.P. de Vries", known) == "t.a.v. [PERSOON_1]"
    assert masked("de heer J. P. de Vries", known) == "de heer [PERSOON_1]"


def test_only_whole_words_count() -> None:
    known = KnownEntities(persons=(KnownPerson(KEES.person_id, "Piet Smit"),))
    text = "Pietje Smitse en Smitsen kwamen langs."

    assert masked(text, known) == text


def test_a_surname_word_counts_with_a_capital() -> None:
    known = KnownEntities(persons=(KEES,))

    assert masked("Dhr. Bakker belt.", known) == "Dhr. [PERSOON_1] belt."
    assert masked("Bakker belt morgen.", known) == "[PERSOON_1] belt morgen."
    assert masked("DE BAKKER BAKT.", known) == "DE [PERSOON_1] BAKT."
    assert masked("De bakker bakt.", known) == "De bakker bakt."  # a trade word


@pytest.mark.parametrize(
    "text",
    [
        "Er staat een groot bedrag open voor de dijk.",
        "Een jong gezin met een bakker als buurman, de visser en de berg op.",
    ],
)
def test_a_surname_that_is_an_ordinary_word_stays_in_lower_case(text: str) -> None:
    known = KnownEntities(
        persons=tuple(
            KnownPerson(uuid.uuid4(), name)
            for name in ("Jan de Groot", "Anna van Dijk", "Piet de Jong", "Kees Bakker",
                         "Els Visser", "Tom van den Berg")
        )
    )  # fmt: skip
    result = mask_text(text, known, MASKED)

    assert result.text == text
    assert guard_scan(text, known, MASKED).total == 0
    assert masked("Dhr. De Groot en mevr. GROOT, jan de groot.", known) == (
        "Dhr. [PERSOON_1] en mevr. [PERSOON_1], [PERSOON_1]."
    )


def test_a_given_name_counts_with_a_capital() -> None:
    known = KnownEntities(persons=(LOTTE,))

    assert masked("Beste Lotte, morgen is er gym.", known) == "Beste [PERSOON_1], morgen is er gym."
    assert masked("Lotte is ziek.", known) == "[PERSOON_1] is ziek."
    assert masked("Een lotte is geen naam.", known) == "Een lotte is geen naam."


def test_a_derived_form_gives_way_to_a_date() -> None:
    known = KnownEntities(persons=(JAN,))

    assert masked("Betaal voor 1 Jan 2027, Jan.", known) == "Betaal voor 1 Jan 2027, [PERSOON_1]."
    assert masked("Uiterlijk Jan 2027.", known) == "Uiterlijk Jan 2027."


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Bel Jan 0612345678", "Bel [PERSOON_1] [TEL_1]"),  # no year: a name and a phone
        ("Mei 3 komt langs.", "[PERSOON_2] 3 komt langs."),
        ("Op 1 Jan 2027 en 3 Mei.", "Op 1 Jan 2027 en 3 Mei."),
        ("Jan de Vries, 1 Jan 2027", "[PERSOON_1], 1 Jan 2027"),
    ],
)
def test_only_a_real_date_shape_hides_a_given_name(text: str, expected: str) -> None:
    mei = KnownPerson(PETRA_ID, "Mei Jansen")
    known = KnownEntities(persons=(JAN, mei))
    result = mask_text(text, known, MASKED)

    assert result.text.replace("[PERSOON_2]", "[PERSOON_1]") == expected.replace(
        "[PERSOON_2]", "[PERSOON_1]"
    )
    assert guard_scan(result.text, known, MASKED).total == 0


def test_every_word_the_guard_would_stop_is_masked() -> None:
    known = KnownEntities(persons=(JAN, KEES))
    text = "De Bakker bakt, in de vries ligt ijs, DE VRIES; Jan komt op 1 Jan 2027."

    result = mask_text(text, known, MASKED)

    assert result.text == (
        "De [PERSOON_1] bakt, in [PERSOON_2] ligt ijs, [PERSOON_2]; [PERSOON_2] komt op 1 Jan 2027."
    )
    assert guard_scan(result.text, known, MASKED).total == 0
    assert guard_scan(text, known, MASKED).names == 4


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Geachte heer bakker,", "Geachte heer [PERSOON_1],"),  # a title before it
        ("t.a.v. j. bakker", "t.a.v. j. [PERSOON_1]"),  # initials before it
        ("dhr. de vries belt", "dhr. [PERSOON_2] belt"),  # more than one word: any case
        ("jan bakker", "jan [PERSOON_1]"),  # a known given name before it
        ("de bakker bakt", "de bakker bakt"),  # no name context: a word
    ],
)
def test_a_lone_surname_word_in_lower_case_counts_after_name_context(
    text: str, expected: str
) -> None:
    known = KnownEntities(persons=(KEES, JAN))
    result = mask_text(text, known, MASKED)

    assert result.text.replace("[PERSOON_2]", "[PERSOON_1]") == expected.replace(
        "[PERSOON_2]", "[PERSOON_1]"
    )
    assert guard_scan(result.text, known, MASKED).total == 0


def test_a_one_word_name_counts_in_any_case() -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, "Rik"),))

    assert masked("rik en RIK", known) == "[PERSOON_1] en [PERSOON_1]"


ANNA = KnownPerson(KEES.person_id, "Anna Jansen", ("Anna Jansen-Bos",))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("DE HEER J DE VRIES\nKERKSTRAAT 12", "DE HEER [PERSOON_1]\n[ADRES_1]"),
        ("Dhr J de Vries", "Dhr [PERSOON_1]"),
        ("T.a.v. dhr. J de Vries", "T.a.v. dhr. [PERSOON_1]"),
        ("Geachte heer De Vries,", "Geachte heer [PERSOON_1],"),
        ("J.P.de Vries", "[PERSOON_1]"),
        ("De Vries\nKerkstraat 1", "[PERSOON_1]\n[ADRES_1]"),
    ],
)
def test_every_way_a_letter_writes_a_known_name_is_masked(text: str, expected: str) -> None:
    assert masked(text, KnownEntities(persons=(JAN,))) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("BAKKER, K.", "[PERSOON_1]"),
        ("Bakker, K.J. schrijft", "[PERSOON_1] schrijft"),
        ("Bakker, Kees", "[PERSOON_1]"),
        ("K BAKKER", "[PERSOON_1]"),
        ("Kees\nBakker", "[PERSOON_1]"),
        ("Kees, bel ons", "[PERSOON_1], bel ons"),
    ],
)
def test_a_surname_written_first_or_in_capitals_is_masked(text: str, expected: str) -> None:
    assert masked(text, KnownEntities(persons=(KEES,))) == expected


def test_the_surname_of_a_variant_counts_too() -> None:
    assert masked("A. Jansen-Bos belde", KnownEntities(persons=(ANNA,))) == "[PERSOON_1] belde"


def test_a_person_named_in_full_makes_the_short_forms_count_everywhere() -> None:
    text = "Aan de ouders van Lotte Hoekstra\n\nBeste ouders van Lotte, Hoekstra wint."

    assert masked(text, KnownEntities(persons=(LOTTE,))) == (
        "Aan de ouders van [PERSOON_1]\n\nBeste ouders van [PERSOON_1], [PERSOON_1] wint."
    )


@pytest.mark.parametrize("policy", [MASKED, STRICT])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("van hoekstra, lotte naar elders", "van [PERSOON_1], [PERSOON_1] naar elders"),
        ("van lotte, hoekstra naar elders", "van [PERSOON_1], [PERSOON_1] naar elders"),
        ("hoekstra lotte", "[PERSOON_1] [PERSOON_1]"),
        ("hoekstra/lotte", "[PERSOON_1]/[PERSOON_1]"),
        ("hoekstra (lotte)", "[PERSOON_1] ([PERSOON_1])"),
    ],
)
def test_a_given_name_beside_its_surname_is_masked_in_any_case(
    text: str, expected: str, policy: MaskPolicy
) -> None:
    known = KnownEntities(persons=(LOTTE,))
    result = mask_text(text, known, policy)

    # Under strict a child is a role: [KIND_1].
    assert result.text.replace("[KIND_1]", "[PERSOON_1]") == expected
    assert guard_scan(text, known, policy).names > 0
    assert guard_scan(result.text, known, policy).total == 0


@pytest.mark.parametrize("variant", ["", " ", "-", ".", "Lotte"])
def test_a_variant_without_a_surname_changes_nothing(variant: str) -> None:
    person = KnownPerson(JAN_ID, "Lotte Hoekstra", (variant,))
    known = KnownEntities(persons=(person,))

    assert masked("hoekstra, lotte", known) == "[PERSOON_1], [PERSOON_1]"
    assert guard_scan("[PERSOON_1], [PERSOON_1] - . niets", known, MASKED).total == 0


@pytest.mark.parametrize("policy", [MASKED, STRICT])
@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Jan van 't Hof", "De periode jan t/m dec telt mee."),
        ("Jan van \u2019t Hof", "Openingstijden jan. t/m mrt."),
        ("Mei 't Hart", "mei t/m sept"),
        ("'t Hart", "met hart t/m vrijdag"),
        ("Jan van 't Hof", "jan t.a.v. de"),
        ("Van der Meer", "aan de oever van het meer"),
        ("Van den Berg", "van de berg"),
        ("De Ng", "Jo de la Ng"),
    ],
)
def test_a_particle_is_no_half_of_a_name(name: str, text: str, policy: MaskPolicy) -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, name),))

    assert mask_text(text, known, policy).text == text
    assert guard_scan(text, known, policy).total == 0


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("\u00c9mile Bakker", "van bakker, E\u0301mile naar"),
        ("\u00c9mile Bakker", "van BAKKER, E\u0301MILE naar"),
        ("D'Arcy Bakker", "van bakker, D'Arcy naar"),
        ("Anna Maria Bakker", "van maria, bakker, anna naar"),
        ("Anna Maria Bakker", "van maria, bakker naar"),
        ("Anna Maria Bakker", "van bakker maria naar"),
    ],
)
def test_no_part_of_a_name_beside_another_is_left(name: str, text: str) -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, name),))
    result = masked(text, known)

    assert re.sub(r"\[PERSOON_1\]|[ ,]", "", result) == "vannaar"
    assert guard_scan(result, known, MASKED).total == 0


@pytest.mark.parametrize(
    ("name", "text", "gone"),
    [
        ("Al Bakker", "van bakker, al naar", "bakker"),
        ("Le Nguyen", "van nguyen, le naar", "nguyen"),
        ("Di Jansen", "van di / jansen naar", "jansen"),
        ("D. Verbeek", "van verbeek, d. naar", "verbeek"),
        ("Al Bakker", "van al, bakker naar", "al"),
    ],
)
def test_a_given_name_that_looks_like_a_particle_counts(name: str, text: str, gone: str) -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, name),))
    result = masked(text, known)

    assert re.search(rf"\b{gone}\b", result) is None
    assert guard_scan(text, known, MASKED).names > 0
    assert guard_scan(result, known, MASKED).total == 0


@pytest.mark.parametrize("policy", [MASKED, STRICT])
@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Jan Os", "Os, E-mail: x"),
        ("Jan Os", "in Os, A-weg 3"),
        ("Jan Os", "Gemeente Os, A'dam"),
        ("Ed Ng", "Ng, J-L. Bakker"),
        ("\u00c9lodie Ng", "Ng, E\u0301."),
        ("Marie Ng", "Ng, Marie\nBeste Marie (Ng),"),
        ("Marie Ng", "Ng, Marie. Zie ook Marie, Ng."),
    ],
)
def test_a_surname_of_two_letters_before_a_comma_is_masked(
    name: str, text: str, policy: MaskPolicy
) -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, name),))
    result = mask_text(text, known, policy).text

    assert re.search(r"\b(?:Os|Ng)\b", result) is None
    assert guard_scan(result, known, policy).total == 0


def test_the_s_of_the_next_word_is_no_plural() -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, "Wil \u015eahin"),))
    text = "dhr. S\u0327ahin\nS\u0327ahin, A-weg 3"

    assert "ahin" not in masked(text, known)
    assert "ahin" not in masked("Wil S\u0327ahins fiets", known)


def test_vander_after_the_given_name_does_not_stop_the_letter() -> None:
    known = KnownEntities(persons=(KnownPerson(JAN_ID, "Jan vander Meer"),))

    assert guard_scan(masked("in jan vander", known), known, MASKED).total == 0


def test_a_given_name_beside_another_persons_surname_stays_a_word() -> None:
    known = KnownEntities(persons=(KEES, LOTTE))

    assert masked("een bakker, lotte en hoekstra/kees", known).count("[PERSOON") == 0


def test_a_surname_of_two_persons_gets_a_tag_of_its_own() -> None:
    text = "Jan de Vries\nPetra de Vries\n\nGeachte familie De Vries,"
    result = mask_text(text, KnownEntities(persons=(JAN, PETRA)), MASKED)

    assert result.text == "[PERSOON_1]\n[PERSOON_2]\n\nGeachte familie [PERSOON_3],"
    assert result.person_tags == {JAN_ID: "[PERSOON_1]", PETRA_ID: "[PERSOON_2]"}
    assert result.tag_map.entry("[PERSOON_3]") is not None


def test_a_known_address_is_masked_in_parts() -> None:
    known = KnownEntities(addresses=("Kerkstraat 12, 1234 AB Utrecht",))
    text = "Wij komen naar Kerkstraat 12 in UTRECHT."

    assert masked(text, known) == "Wij komen naar [ADRES_1] in UTRECHT."


def test_a_known_number_is_found_however_it_is_spaced() -> None:
    known = KnownEntities(customer_numbers=("AB-5544332",), ibans=("NL91ABNA0417164300",))
    text = "Nummer AB 554 4332 en rekening nl91abna0417164300."

    assert masked(text, known) == "Nummer [NUMMER_1] en rekening [IBAN_1]."


# --- Layer 2: patterns ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value", "tag"),
    [
        ("Bel 06-12345678 vandaag.", "06-12345678", "[TEL_1]"),
        ("Bel 0612345678.", "0612345678", "[TEL_1]"),
        ("Tel. +31 (0)20 555 0100.", "+31 (0)20 555 0100", "[TEL_1]"),
        ("Tel. +31 6 1234 5678.", "+31 6 1234 5678", "[TEL_1]"),
        ("Bel 0031 30 2710000.", "0031 30 2710000", "[TEL_1]"),
        ("Tel. 030 - 271 00 00", "030 - 271 00 00", "[TEL_1]"),
        ("Gratis: 0800-0224.", "0800-0224", "[TEL_1]"),
        ("Bel 0900-1234567.", "0900-1234567", "[TEL_1]"),
        ("Tel: (06) 12345678", "(06) 12345678", "[TEL_1]"),
        ("Tel: (030) 123 45 67", "(030) 123 45 67", "[TEL_1]"),
        ("Tel: 06.12.34.56.78", "06.12.34.56.78", "[TEL_1]"),
        ("Tel: 06\u201312345678", "06\u201312345678", "[TEL_1]"),
        ("Tel: 06-12-34-56-78", "06-12-34-56-78", "[TEL_1]"),
        ("Tel: 030-1234567,06-12345678", "06-12345678", "[TEL_2]"),
        ("Mail jan.12-03-1980@example.nl.", "jan.12-03-1980@example.nl", "[EMAIL_1]"),
        ("Mail jan.devries@example.nl.", "jan.devries@example.nl", "[EMAIL_1]"),
        ("Mail jan.devries @ example.nl", "jan.devries @ example.nl", "[EMAIL_1]"),  # OCR
        ("Mail jan@ example.nl", "jan@ example.nl", "[EMAIL_1]"),
        ("Tel 06\t12345678", "06\t12345678", "[TEL_1]"),
        ("Tel 06\u202f12345678", "06\u202f12345678", "[TEL_1]"),
        ("Tel 06\u2009123 456 78", "06\u2009123 456 78", "[TEL_1]"),
        ("Tel 06-\n12345678", "06-\n12345678", "[TEL_1]"),
        ("Tel 06\n1234 5678", "06\n1234 5678", "[TEL_1]"),
        ("Kerkstraat 12\n3511 ab\n", "3511 ab", "[POSTCODE_1]"),  # after a street line
        ("Kerkstraat 12, 3511 ab", "3511 ab", "[POSTCODE_1]"),
        ("Ordercode WEBSHOP123456789", "WEBSHOP123456789", "[NUMMER_1]"),
        ("Postcode 1234 AB Utrecht", "1234 AB", "[POSTCODE_1]"),
        ("Postcode 1234AB Utrecht", "1234AB", "[POSTCODE_1]"),
        ("Postcode 3511 ab Utrecht", "3511 ab", "[POSTCODE_1]"),
        ("Postcode 3511  AB Utrecht", "3511  AB", "[POSTCODE_1]"),
        ("Woont in 3511 ab Utrecht", "3511 ab", "[POSTCODE_1]"),
        ("Kenteken GZ-123-B.", "GZ-123-B", "[KENTEKEN_1]"),
        ("Kenteken: 34-KLT-8", "34-KLT-8", "[KENTEKEN_1]"),
        ("Auto AB-12-34 staat fout.", "AB-12-34", "[KENTEKEN_1]"),
        ("IBAN NL91 ABNA 0417 1643 00.", "NL91 ABNA 0417 1643 00", "[IBAN_1]"),
        ("Zie NL91ABNA0417164300.", "NL91ABNA0417164300", "[IBAN_1]"),
        ("IBAN: NL91 ABNA\n0417 1643 00", "0417 1643 00", "[IBAN_1]"),
        ("Rekeningnummer NL91ABNA\n0417164300", "0417164300", "[IBAN_1]"),
        ("Over te maken op NL91ABNA0417164301", "NL91ABNA0417164301", "[IBAN_1]"),
        ("BE68 5390 0754 7034 graag", "BE68 5390 0754 7034", "[IBAN_1]"),
        ("Btw-nummer NL8123.45.678.B01", "NL8123.45.678.B01", "[NUMMER_1]"),
        ("Uw order 123456789 is verzonden.", "123456789", "[NUMMER_1]"),
        ("Factuur F-2026-118804 volgt.", "2026-118804", "[NUMMER_1]"),
        ("Btw NL123456789B01.", "NL123456789B01", "[NUMMER_1]"),
        ("Klantnummer: 55012349", "55012349", "[NUMMER_1]"),
        ("Polisnummer ZV-88123471", "ZV-88123471", "[NUMMER_1]"),
        ("Ons kenmerk IB/2025/7781-AX", "IB/2025/7781-AX", "[NUMMER_1]"),
        ("KvK 33123456", "33123456", "[NUMMER_1]"),
        ("Dossiernummer: 2026-DW-004471", "2026-DW-004471", "[NUMMER_1]"),
        ("Relatienummer: 40.55.123.9", "40.55.123.9", "[NUMMER_1]"),
        ("Betalingskenmerk 1234 5678 9012 3456", "1234 5678 9012 3456", "[NUMMER_1]"),
        ("EAN-code: 871685900012345678", "871685900012345678", "[NUMMER_1]"),
    ],
)
def test_a_pattern_is_masked(text: str, value: str, tag: str) -> None:
    result = masked(text)

    assert value not in result
    assert tag in result


@pytest.mark.parametrize(
    "text",
    [
        "Op 01-02-2026 om 10:15 uur.",
        "IN 2026 EN 2027 STIJGT DE PREMIE.",  # a year and a word in capitals
        "Er staat 1500 EUR op.",
        "Het is SA-12 of 4567 SA.",  # SA, SD and SS are no postcode letters
        "Bezwaar binnen 6 weken, polisnummer volgt.",
        "Het is 1500 km ver en 2026 af te ronden.",  # no postcode in lower case here
        "Neem 1000 mg Paracetamol.",  # a unit, also before a capital
        "Sinds 2024 je abonnement, 1200 vs 1300, perceel van 1000 ha.",
        "Klantnummer:\nTotaal te betalen 1250 euro",  # the value is an amount
        "Ons kenmerk volgt. Betaal 1250 euro voor 1 maart.",  # not past the sentence
        "Uw kenmerken en referenties: zie 12 Januaristraat.",
        "Datum 12-03-1980 en klantnummer 12-03-1980.",  # a date only after a birth word
        "Afspraak 05-03-2026 14:30 uur.",  # a date and a time are no phone number
        "Betaal voor 06-12-2026. 14 dagen later volgt een aanmaning.",
    ],
)
def test_no_pattern_where_there_is_none(text: str) -> None:
    assert masked(text) == text


def test_no_phone_number_is_read_inside_a_longer_number() -> None:
    assert masked("Volgnummer 0612345678901234 is lang.") == "Volgnummer [NUMMER_1] is lang."
    # Nine digits are no phone number, but long enough to be masked as a number.
    assert masked("Bel 06-1234567 (te kort).") == "Bel [NUMMER_1] (te kort)."


def test_a_date_that_cannot_exist_protects_nothing() -> None:
    assert masked("Kenmerk 35-13-2026") == "Kenmerk [NUMMER_1]"
    assert masked("Kenmerk 15-03-2026") == "Kenmerk 15-03-2026"


def test_a_valid_iban_before_a_currency_word_is_masked() -> None:
    assert masked("NL91ABNA0417164300 EUR 25,00") == "[IBAN_1] EUR 25,00"
    assert masked("NL91 ABNA 0417 1643 00 EUR") == "[IBAN_1] EUR"


def test_a_date_of_birth_is_masked_under_names() -> None:
    text = "Geboortedatum: 12-03-1980, Emma geb. 4 mei 2015, geboren op 01.02.1990."

    result = mask_text(text, NOBODY, MASKED)

    assert result.text == (
        "Geboortedatum: [GEBOORTEDATUM_1], Emma geb. [GEBOORTEDATUM_2], "
        "geboren op [GEBOORTEDATUM_3]."
    )
    assert result.counts.names == 3
    off = MaskPolicy(Preset.MASKED, frozenset({Category.NUMBERS}))
    assert masked(text, policy=off) == text
    assert restore("Geboren [GEBOORTEDATUM_2].", result.tag_map) == "Geboren 4 mei 2015."


def test_dates_and_amounts_are_never_masked() -> None:
    text = (
        "Uw kenmerk 15-03-2026 en bedrag € 1.234,56; datum 2026-03-15; op 5 maart 2026;\n"
        "nog 12,50 of 12,- te betalen; Klantnummer EUR 1500; polisnummer 2026"
    )

    result = mask_text(text, NOBODY, MASKED)

    assert result.text == text
    assert result.counts.total == 0


def test_an_iban_close_after_its_word_is_masked_even_when_the_check_fails() -> None:
    assert masked("Rekeningnummer: NL91 ABNA 0417 1643 01") == "Rekeningnummer: [IBAN_1]"
    # An IBAN shape is masked anywhere, also when its check fails.
    assert masked("Zie NL91 ABNA 0417 1643 01") == "Zie [IBAN_1]"
    assert masked("Zie DE89 3704 0044 0532 0130 01") == "Zie [IBAN_1]"


def test_a_header_row_names_the_values_on_the_line_below() -> None:
    text = "Datum      Klantnummer     Uw kenmerk\n12-03-2026 778899001       ABC/2026/0042"

    assert masked(text) == (
        "Datum      Klantnummer     Uw kenmerk\n12-03-2026 [NUMMER_1]       [NUMMER_2]"
    )


def test_the_street_line_next_to_a_postcode_is_masked() -> None:
    text = "Mevrouw X\nLindelaan 4a\n1234 AB  Utrecht\n\nBetreft: levering Merelstraat 4, 3572 AN"

    assert masked(text) == (
        "Mevrouw X\n[ADRES_1]\n[POSTCODE_1]  Utrecht\n\nBetreft: levering [ADRES_2], [POSTCODE_2]"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Kerkstraat 12 III\n3511 AB Utrecht", "[ADRES_1]\n[POSTCODE_1] Utrecht"),
        ("Kerkstraat 12-3hg\n1012 AB Amsterdam", "[ADRES_1]\n[POSTCODE_1] Amsterdam"),
        ("Lange Nieuwstraat 112bis\n3512 PN UTRECHT", "[ADRES_1]\n[POSTCODE_1] UTRECHT"),
        ("J. Smit, Kerkstraat 12, 3511 AB Utrecht", "J. Smit, [ADRES_1], [POSTCODE_1] Utrecht"),
        (
            "Uw adres: Dorpsstraat 112bis, 3512 PN UTRECHT.",
            "Uw adres: [ADRES_1], [POSTCODE_1] UTRECHT.",
        ),
    ],
)
def test_a_street_line_with_its_addition_is_masked(text: str, expected: str) -> None:
    assert masked(text) == expected


def test_a_known_address_takes_the_addition_the_letter_prints() -> None:
    known = KnownEntities(addresses=("Kerkstraat 12, 1234 AB Utrecht",))

    assert masked("Kerkstraat 12 III", known) == "[ADRES_1]"
    assert masked("Kerkstraat 12-3hg", known) == "[ADRES_1]"


def test_the_same_value_gets_the_same_tag_and_another_value_the_next() -> None:
    text = (
        "Betaal naar NL91 ABNA 0417 1643 00, ook wel NL91ABNA0417164300, niet naar "
        "NL97 ABNA 0178 1332 03. Bel 06-12345678 of +31 6 1234 5678."
    )

    assert masked(text) == (
        "Betaal naar [IBAN_1], ook wel [IBAN_1], niet naar [IBAN_2]. Bel [TEL_1] of [TEL_1]."
    )


def test_the_original_forms_are_kept_per_tag() -> None:
    result = mask_text("Bel 06-12345678 of +31 6 1234 5678.", NOBODY, MASKED)
    entry = result.tag_map.entry("[TEL_1]")

    assert entry is not None
    assert entry.primary == "06-12345678"
    assert entry.surfaces == ("06-12345678", "+31 6 1234 5678")


# --- The BSN, categories and policies ----------------------------------------------------


def test_the_bsn_is_masked_under_every_policy() -> None:
    text = "BSN 111222333, IBAN NL91 ABNA 0417 1643 00, Jan de Vries"
    result = mask_text(text, KnownEntities(persons=(JAN,)), MaskPolicy.bsn_only())

    assert result.text == "BSN [BSN], IBAN NL91 ABNA 0417 1643 00, Jan de Vries"
    assert result.counts.bsn == 1
    assert result.counts.total == 1


def test_an_old_vat_id_whose_digits_are_a_bsn_is_masked_whole() -> None:
    result = mask_text("Btw-nummer NL300400500B01", NOBODY, MASKED)

    assert result.text == "Btw-nummer [NUMMER_1]"
    assert result.counts.bsn == 1


def test_a_category_that_is_off_is_left_alone() -> None:
    text = "Jan de Vries, 06-12345678, Lindelaan 4\n1234 AB Utrecht, NL91 ABNA 0417 1643 00"
    policy = MaskPolicy(Preset.MASKED, frozenset({Category.NAMES}))

    assert masked(text, KnownEntities(persons=(JAN,)), policy) == (
        "[PERSOON_1], 06-12345678, Lindelaan 4\n1234 AB Utrecht, NL91 ABNA 0417 1643 00"
    )


def test_the_counts_say_how_many_places_per_category() -> None:
    text = (
        "Jan de Vries, J. de Vries\nLindelaan 4\n1234 AB Utrecht\n06-12345678, a@example.nl\n"
        "NL91 ABNA 0417 1643 00, klantnummer 778899001, BSN 111222333"
    )

    counts = mask_text(text, KnownEntities(persons=(JAN,)), MASKED).counts

    assert counts.as_dict() == {"names": 2, "addresses": 2, "contact": 2, "numbers": 2, "bsn": 1}
    assert counts.total == 9


def test_text_that_looks_like_our_tag_comes_back_as_written() -> None:
    result = mask_text("Zie [PERSOON_1] en [BSN].", NOBODY, MASKED)

    assert result.text == "Zie [TEKST_1] en [BSN]."
    assert restore("Er staat [TEKST_1].", result.tag_map) == "Er staat [PERSOON_1]."


def test_masking_is_deterministic() -> None:
    text = "Dhr. J. de Vries, 06-12345678, Petra de Vries, NL91ABNA0417164300"
    known = KnownEntities(persons=(PETRA, JAN))

    assert masked(text, known) == masked(text, known)
    assert masked(text, known) == "Dhr. [PERSOON_1], [TEL_1], [PERSOON_2], [IBAN_1]"


def test_nothing_of_the_letter_shows_in_a_repr() -> None:
    result = mask_text("Jan de Vries, NL91ABNA0417164300", KnownEntities(persons=(JAN,)), MASKED)

    for shown in (repr(result), str(result), repr(result.tag_map)):
        assert "Vries" not in shown
        assert "NL91" not in shown
        assert "PERSOON" not in shown
    assert repr(result.tag_map) == "TagMap(2 tags)"


# --- strict --------------------------------------------------------------------------------


def test_strict_tells_roles_instead_of_names() -> None:
    other = KnownPerson(KEES.person_id, "Kees Bakker")
    known = KnownEntities(persons=(JAN, PETRA, LOTTE, other))
    text = "Jan de Vries en Petra de Vries, moeder van Lotte Hoekstra; buurman Kees Bakker."

    result = mask_text(text, known, STRICT)

    assert result.text == "[ONTVANGER] en [PARTNER_1], moeder van [KIND_1]; buurman [PERSOON_1]."
    assert result.person_tags[JAN_ID] == "[ONTVANGER]"
    assert restore("Voor [ONTVANGER].", result.tag_map) == "Voor Jan de Vries."


def test_a_role_is_only_told_under_strict() -> None:
    text = "Jan de Vries en Petra de Vries"

    assert masked(text, KnownEntities(persons=(JAN, PETRA))) == "[PERSOON_1] en [PERSOON_2]"


def test_strict_masks_a_known_sender_and_masked_keeps_it() -> None:
    known = KnownEntities(sender_names=("Stroomlijn Energie", "Netbeheer Voorbeeld"))
    text = "Stroomlijn Energie B.V.\nNamens Netbeheer Voorbeeld en Stroomlijn Energie."

    assert masked(text, known, STRICT) == ("[AFZENDER] B.V.\nNamens [AFZENDER_2] en [AFZENDER].")
    assert masked(text, known) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("mevrouw K. Smit-Bakker belde", "mevrouw [PERSOON_1] belde"),
        ("t.a.v. de heer P. Jansen", "t.a.v. de heer [PERSOON_1]"),
        ("Dhr. Van der Berg komt", "Dhr. [PERSOON_1] komt"),
        ("Geachte heer, mevrouw,", "Geachte heer, mevrouw,"),
        ("de heer\nJansen", "de heer\nJansen"),
        ("Geachte heer Jansen,", "Geachte heer [PERSOON_1],"),
        ("Geachte mevrouw \u00d6zt\u00fcrk,", "Geachte mevrouw [PERSOON_1],"),
        ("DHR. P. SMIT", "DHR. [PERSOON_1]"),
        ("Dhr. dr. P. Smit", "Dhr. dr. [PERSOON_1]"),
        ("Mr. P. Smit, advocaat", "Mr. [PERSOON_1], advocaat"),
        ("Beste Fatima,", "Beste [PERSOON_1],"),
        ("t.a.v. Ilse van den Berg-Ter Horst", "t.a.v. [PERSOON_1]"),
        ("mevrouw El Idrissi", "mevrouw [PERSOON_1]"),
        ("de heer O'Neill", "de heer [PERSOON_1]"),
        ("Neem contact op met mr. dr. K. Willems.", "Neem contact op met mr. dr. [PERSOON_1]."),
        ("Beste klant, Hierbij uw factuur.", "Beste klant, Hierbij uw factuur."),
    ],
)
def test_strict_masks_a_name_after_a_title(text: str, expected: str) -> None:
    assert masked(text, policy=STRICT) == expected
    assert masked(text) == text


def test_strict_with_names_off_masks_no_names() -> None:
    policy = MaskPolicy(Preset.STRICT, frozenset({Category.CONTACT}))
    known = KnownEntities(persons=(JAN,), sender_names=("Stroomlijn Energie",))
    text = "Stroomlijn Energie aan Jan de Vries, dhr. P. Smit: 06-12345678"

    assert masked(text, known, policy) == (
        "Stroomlijn Energie aan Jan de Vries, dhr. P. Smit: [TEL_1]"
    )


def test_a_person_role_is_the_callers_choice() -> None:
    nobody_known_as = KnownPerson(JAN_ID, "Jan de Vries", role=None)
    as_child = KnownPerson(JAN_ID, "Jan de Vries", role=PersonRole.CHILD)

    assert masked("Jan de Vries", KnownEntities(persons=(nobody_known_as,)), STRICT) == (
        "[PERSOON_1]"
    )
    assert masked("Jan de Vries", KnownEntities(persons=(as_child,)), STRICT) == "[KIND_1]"


# --- The container retest (21-12): salutations, OCR, tables --------------------------------

SANNE = KnownPerson(PETRA_ID, "Sanne Verbeek", ("S. Verbeek",))
DAAN = KnownPerson(JAN_ID, "Daan Hoekstra", ("D.J. Hoekstra",))


@pytest.mark.parametrize(
    ("text", "gone"),
    [
        ("Beste Daan en sanne,", "sanne"),  # a known given name anywhere in the greeting
        ("Lieve Sanne en daan,", "daan"),
        ("Hoi sanne & daan!", "daan"),
        ("Lijsterbeslaan l7\n357l KB Utrecht", "l7"),  # OCR: l for 1 beside a digit
        ("Lijsterbeslaan l7\n357l KB Utrecht", "357l"),
        ("Mijn nieuwe nummer is O6-87654321.", "87654321"),  # O for 0
        ("Rekening: NL97 ABNA O178 1332 O3", "1332"),
        ("Geboortedatum   : 12-08-1984", "1984"),  # a date of birth in a table
        ("| Geb. datum | 12-08-1984 |", "1984"),
        ("geboren 3 mei 1980 in Utrecht", "1980"),
        ("l i j s t e r b e s l a a n  1 7", "l a a n"),  # letters spaced out by OCR
        ("3 5 7 1  K B  U T R E C H T", "K B"),
    ],
)
def test_a_retest_leak_is_masked(text: str, gone: str) -> None:
    known = KnownEntities(persons=(SANNE, DAAN))
    result = mask_text(text, known, MASKED)

    assert gone not in result.text
    assert guard_scan(result.text, known, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # No greeting: a given name in lower case is a word.
        ("Het rapport is klaar en daan komt.", "Het rapport is klaar en daan komt."),
        # A sender's postbox stays as written (see DECISIONS); its postcode is masked.
        (
            "Pensioenfonds | Postbus 1110 | 6400 BC Heerlen",
            "Pensioenfonds | Postbus 1110 | [POSTCODE_1] Heerlen",
        ),
        ("Geboren in 1980, betaal voor 12-08-2026.", "Geboren in 1980, betaal voor 12-08-2026."),
    ],
)
def test_no_retest_rule_where_it_does_not_apply(text: str, expected: str) -> None:
    assert masked(text, KnownEntities(persons=(SANNE, DAAN))) == expected


# --- Pre-release review of 21-12: short names, double surnames, dates of birth ------------

JO = KnownPerson(uuid.UUID(int=101), "Jo Jansen")
MEI = KnownPerson(uuid.UUID(int=102), "Mei Li")
AD = KnownPerson(uuid.UUID(int=103), "Ad Bos")
ED = KnownPerson(uuid.UUID(int=104), "Ed Ng")
SHORT_NAMES = KnownEntities(persons=(JO, MEI, AD, ED))
ANNE_MARIE = KnownEntities(
    persons=(KnownPerson(uuid.UUID(int=105), "Anne-Marie van den Berg-Jansen"),)
)


@pytest.mark.parametrize("policy", [MASKED, STRICT])
@pytest.mark.parametrize(
    ("known", "text", "expected"),
    [
        # A name of two letters after a salutation, a title or initials.
        (SHORT_NAMES, "Beste Jo,", "Beste [PERSOON_1],"),
        (SHORT_NAMES, "Beste Ad,", "Beste [PERSOON_1],"),
        (SHORT_NAMES, "Geachte mevrouw Li,", "Geachte mevrouw [PERSOON_1],"),
        (SHORT_NAMES, "Geachte heer Ng,", "Geachte heer [PERSOON_1],"),
        (SHORT_NAMES, "dhr. E. Ng", "dhr. [PERSOON_1]"),
        (SHORT_NAMES, "Beste Jo en Ad,", "Beste [PERSOON_1] en [PERSOON_2],"),
        # Each half of a double surname.
        (ANNE_MARIE, "mevrouw A.M. van den Berg", "mevrouw [PERSOON_1]"),
        (ANNE_MARIE, "mevrouw Jansen", "mevrouw [PERSOON_1]"),
        (ANNE_MARIE, "Geachte mevrouw Van den Berg-Jansen,", "Geachte mevrouw [PERSOON_1],"),
    ],
)
def test_a_short_name_and_half_a_double_surname_are_masked(
    known: KnownEntities, text: str, expected: str, policy: MaskPolicy
) -> None:
    assert guard_scan(text, known, policy).names >= 1
    result = mask_text(text, known, policy)

    assert result.text == expected
    assert guard_scan(result.text, known, policy).total == 0


@pytest.mark.parametrize(
    "text",
    [
        "Ad hoc vergadering op dinsdag.",
        "Ma 12 januari is de winkel dicht.",
        "Jo is een naam.",
        "Li-ion batterij vervangen.",
        "U kunt ons bellen op ma t/m vr.",
        "Beste jo,",
        "Beste Jos,",
    ],
)
def test_two_letters_without_a_capital_after_name_context_stay(text: str) -> None:
    assert masked(text, SHORT_NAMES) == text
    assert guard_scan(text, SHORT_NAMES, MASKED).total == 0


def test_strict_masks_a_titled_name_whole_around_a_known_surname_word() -> None:
    """ "Berg" is a known surname word; the titled name around it goes whole, never as
    "Van der [PERSOON_1]"."""
    assert masked("Dhr. Van der Berg komt", ANNE_MARIE, STRICT) == "Dhr. [PERSOON_1] komt"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Geboortedatum:\n12-08-1984", "Geboortedatum:\n[GEBOORTEDATUM_1]"),
        ("Geboortedatum kind: 12-08-2015", "Geboortedatum kind: [GEBOORTEDATUM_1]"),
        ("Geboren te Utrecht op 12-08-1984", "Geboren te Utrecht op [GEBOORTEDATUM_1]"),
        ("Datum van geboorte: 12-08-1984", "Datum van geboorte: [GEBOORTEDATUM_1]"),
        ("d.d. geboorte 12-08-1984", "d.d. geboorte [GEBOORTEDATUM_1]"),
        ("geboortedatum 12081984", "geboortedatum [GEBOORTEDATUM_1]"),
    ],
)
def test_every_form_of_a_date_of_birth_is_masked_and_the_guard_reads_it(
    text: str, expected: str
) -> None:
    assert guard_scan(text, NOBODY, MASKED).names == 1  # the guard's own rule
    result = mask_text(text, NOBODY, MASKED)

    assert result.text == expected
    assert guard_scan(result.text, NOBODY, MASKED).total == 0


@pytest.mark.parametrize(
    "text",
    [
        # A deadline in the next sentence, after a comma, or after "geboorte" alone.
        "Uw kind is geboren. Betaal vóór 12-08-2026.",
        "Na de geboorte moet u binnen 3 dagen aangifte doen, uiterlijk 12-08-2026.",
        "Geboortezorg: uw afspraak is op 12 maart 2026 om 10 uur.",
        "Gefeliciteerd met de geboorte van uw dochter op 3 mei 2026.",
    ],
)
def test_a_date_that_is_no_date_of_birth_stays(text: str) -> None:
    assert masked(text) == text
    assert guard_scan(text, NOBODY, MASKED).total == 0


# --- Review of PR 192: the masker reads as far as the guard (F1), names both missed (F2) --

SANNE = KnownPerson(uuid.UUID(int=106), "Sanne Bakker")
FAMILY = KnownEntities(persons=(JO, MEI, ED, SANNE, *ANNE_MARIE.persons))


@pytest.mark.parametrize("policy", [MASKED, STRICT])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # F1: what the guard read and the masker did not.
        ("Ok. Hoi Jo,", "Ok. Hoi [PERSOON_1],"),
        ("Tekst, hoi Jo", "Tekst, hoi [PERSOON_1]"),
        (
            "Gemeente Utrecht Lieve Mei en Jo, Li",
            "Gemeente Utrecht Lieve [PERSOON_1] en [PERSOON_2], [PERSOON_1]",
        ),
        # Re-review of PR 192, item 3: a salutation mid-line (a greeting word with a
        # capital), and a name alone on the line after a closing.
        (
            "j.de.vries@example.nl Beste Sanne, Ed en Jo,",
            "[EMAIL_1] Beste [PERSOON_1], [PERSOON_2] en [PERSOON_3],",
        ),
        ("Met vriendelijke groet,\nJo", "Met vriendelijke groet,\n[PERSOON_1]"),
        ("Met vriendelijke groet,\n\nJo\n", "Met vriendelijke groet,\n\n[PERSOON_1]\n"),
        ("Hartelijke groeten\nEd", "Hartelijke groeten\n[PERSOON_1]"),
        # F2: what both missed.
        ("Beste Sanne, Ed en Jo,", "Beste [PERSOON_1], [PERSOON_2] en [PERSOON_3],"),
        ("Dank. Beste Mei en Jo,", "Dank. Beste [PERSOON_1] en [PERSOON_2],"),
        ("Beste klant, Ad en Jo zijn er.", "Beste klant, Ad en [PERSOON_1] zijn er."),
        ("Aan: Jo", "Aan: [PERSOON_1]"),
        ("Ng, E.", "[PERSOON_1]"),
        ("Li, M.", "[PERSOON_1]"),
        ("Li, Mei", "[PERSOON_1]"),
        ("De heer E Ng", "De heer [PERSOON_1]"),
        ("Beste Marie,", "Beste [PERSOON_1],"),
        ("Beste Anne,", "Beste [PERSOON_1],"),
    ],
)
def test_a_name_the_guard_reads_is_masked(text: str, expected: str, policy: MaskPolicy) -> None:
    assert guard_scan(text, FAMILY, policy).names >= 1
    result = mask_text(text, FAMILY, policy)

    assert result.text == expected
    assert guard_scan(result.text, FAMILY, policy).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # F1: a line break anywhere, a long word, letters beyond Latin.
        ("geb\n12-08-1984", "geb\n[GEBOORTEDATUM_1]"),
        ("Geboren te Utrecht\nop 12-08-1984", "Geboren te Utrecht\nop [GEBOORTEDATUM_1]"),
        ("Geboren\nte Utrecht op 12-08-1984", "Geboren\nte Utrecht op [GEBOORTEDATUM_1]"),
        ("geboren\nop 3 mei 1980", "geboren\nop [GEBOORTEDATUM_1]"),
        (
            "geboren te Kinderziekenhuisafdelingenzorg 12-08-1984",
            "geboren te Kinderziekenhuisafdelingenzorg [GEBOORTEDATUM_1]",
        ),
        ("Geboren te \u1f08\u03b8\u03ae\u03bd\u03b1 op 12-08-1984", None),
        # F2: four or five words, an apostrophe or a slash, spaced separators, a blank line.
        ("Geboren te Den Haag op 12-08-1984", "Geboren te Den Haag op [GEBOORTEDATUM_1]"),
        (
            "Geboren te 's-Hertogenbosch op 12-08-1984",
            "Geboren te 's-Hertogenbosch op [GEBOORTEDATUM_1]",
        ),
        (
            "Geboren te Alphen a/d Rijn op 12-08-1984",
            "Geboren te Alphen a/d Rijn op [GEBOORTEDATUM_1]",
        ),
        ("geboortedatum 12 - 08 - 1984", "geboortedatum [GEBOORTEDATUM_1]"),
        ("Geboortedatum:\n\n12-08-1984", "Geboortedatum:\n\n[GEBOORTEDATUM_1]"),
    ],
)
def test_a_date_of_birth_the_guard_reads_is_masked(text: str, expected: str | None) -> None:
    assert guard_scan(text, NOBODY, MASKED).names == 1
    result = mask_text(text, NOBODY, MASKED)

    assert "12-08-1984" not in result.text
    assert "3 mei 1980" not in result.text
    assert expected is None or result.text == expected
    assert guard_scan(result.text, NOBODY, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A capitalised half of a known surname is masked wherever it stands, also where it
        # is a word that opens a sentence: the accepted cost. A sentence-start exception
        # would let "Jansen heeft gebeld." through; do not add one, nor a list of words.
        ("Berg uw fiets op.", "[PERSOON_1] uw fiets op."),
        ("Jansen heeft gebeld.", "[PERSOON_1] heeft gebeld."),
        ("Fijn. Jansen belt terug.", "Fijn. [PERSOON_1] belt terug."),
    ],
)
def test_half_a_double_surname_opening_a_sentence_is_masked(text: str, expected: str) -> None:
    assert guard_scan(text, ANNE_MARIE, MASKED).names >= 1
    assert masked(text, ANNE_MARIE) == expected
    assert guard_scan(expected, ANNE_MARIE, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Wij spraken Berg gisteren.", "Wij spraken [PERSOON_1] gisteren."),
        ("mevrouw Berg", "mevrouw [PERSOON_1]"),
        ("Beste Jansen,", "Beste [PERSOON_1],"),
    ],
)
def test_half_a_double_surname_with_name_context_or_inside_a_sentence_is_masked(
    text: str, expected: str
) -> None:
    assert guard_scan(text, ANNE_MARIE, MASKED).names >= 1
    assert masked(text, ANNE_MARIE) == expected
    assert guard_scan(expected, ANNE_MARIE, MASKED).total == 0


@pytest.mark.parametrize("policy", [MASKED, STRICT])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A half of a double name in lower case in a salutation line: both layers read it.
        ("beste marie,", "beste [PERSOON_1],"),
        ("geachte mevrouw jansen", "geachte mevrouw [PERSOON_1]"),
        ("Beste anne en berg,", "Beste [PERSOON_1] en [PERSOON_1],"),
        ("Lieve Marie en jansen,", "Lieve [PERSOON_1] en [PERSOON_1],"),
        ("hoi anne-marie", "hoi [PERSOON_1]"),
    ],
)
def test_a_lower_case_half_in_a_greeting_is_masked(
    text: str, expected: str, policy: MaskPolicy
) -> None:
    assert guard_scan(text, ANNE_MARIE, policy).names >= 1
    result = mask_text(text, ANNE_MARIE, policy)

    assert result.text == expected
    assert guard_scan(result.text, ANNE_MARIE, policy).total == 0
