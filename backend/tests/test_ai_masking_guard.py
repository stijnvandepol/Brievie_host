"""`guard_scan` (the last check before a request leaves) and the person and label lists
each preset sends."""

import itertools
import re
import uuid
from dataclasses import replace

import pytest

from apps.pipeline.choices import Choice, ExtractionRequest, choices_block
from apps.pipeline.masking import (
    Category,
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    Preset,
    guard_scan,
    mask_label_list,
    mask_people_list,
    mask_text,
)
from apps.pipeline.masking.lists import without_legal_form
from tests.ai_masking_support import JAN, JAN_ID, KEES, KEES_ID, PETRA, PETRA_ID

MASKED = MaskPolicy()
STRICT = MaskPolicy(Preset.STRICT)
KNOWN = KnownEntities(
    persons=(JAN, PETRA, KEES),
    customer_numbers=("5501234987",),
    sender_names=("Stroomlijn Energie",),
)
LETTER = (
    "Stroomlijn Energie\nDhr. J. de Vries\nLindelaan 4a\n1234 AB Utrecht\n\n"
    "Klantnummer 5501234987. Petra de Vries belt 06-12345678 of mailt p@example.nl.\n"
    "Betaal naar NL91 ABNA 0417 1643 00, BSN 111222333."
)


# --- guard_scan ----------------------------------------------------------------------------


@pytest.mark.parametrize("policy", [MASKED, STRICT])
def test_the_guard_passes_the_maskers_own_output(policy: MaskPolicy) -> None:
    result = mask_text(LETTER, KNOWN, policy)

    assert guard_scan(result.text, KNOWN, policy).total == 0


def test_the_guard_counts_a_planted_miss_per_category() -> None:
    result = mask_text(LETTER, KNOWN, MASKED)
    leaked = (
        result.text + "\nPS: Jan de Vries, 030-2345678, Kerkplein 2, 3511 LB, "
        "NL97 ABNA 0178 1332 03 en 5501234987. BSN 111222333."
    )

    counts = guard_scan(leaked, KNOWN, MASKED)

    # "Kerkplein 2" (a street in running text) and "3511 LB".
    assert counts.as_dict() == {"names": 1, "addresses": 2, "contact": 1, "numbers": 2, "bsn": 1}


def test_the_guard_ignores_the_tags() -> None:
    known = KnownEntities(persons=(KnownPerson(uuid.uuid4(), "Persoon"),))
    tags = "[PERSOON_1] [PERSOON_2] [TEL_1] [IBAN_1] [ADRES_1] [POSTCODE_1] [ONTVANGER] [BSN]"

    assert guard_scan(tags, known, STRICT).total == 0
    assert guard_scan("Persoon", known, STRICT).names == 1


def test_the_guard_reads_only_the_categories_that_are_on() -> None:
    policy = MaskPolicy(Preset.MASKED, frozenset({Category.CONTACT}))

    counts = guard_scan("Jan de Vries, 1234 AB, 06-12345678, NL91ABNA0417164300", KNOWN, policy)

    assert counts.as_dict() == {"names": 0, "addresses": 0, "contact": 1, "numbers": 0, "bsn": 0}


def test_the_guard_always_reads_the_bsn() -> None:
    assert guard_scan("BSN 111222333", KNOWN, MaskPolicy.bsn_only()).bsn == 1


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Jan de Vr-\nies", "names"),  # a name split over two lines
        ("D E   V R I E S", "names"),  # spaced out
        ("JAN.DE.VRIES", "names"),
        ("Petra", "names"),  # a known given name with a capital
        ("IBAN NL91 ABNA\n0417 1643 00", "numbers"),
        ("DE89 3704 0044 0532 0130 01", "numbers"),  # an IBAN shape whose check fails
        ("Volgnummer 9988776655", "numbers"),  # nine digits or more
        ("Ref. 2026 4471 893", "numbers"),
        ("Auto GZ-123-B", "numbers"),
        ("Bel 0 6 1 2 3 4 5 6 7 8", "contact"),
        ("Bel (06) 12345678", "contact"),
        ("Bel 3 mei 0612345678", "contact"),  # a date before it hides no digit of it
        ("Bel 3 mei 2026 0612345678", "contact"),
        ("Bedrag € 25,00 rekening 123456789", "numbers"),  # an amount, then a number
        ("Bedrag 1250 euro 987654321", "numbers"),
        ("12-03-2026 778899001", "numbers"),  # a date, then a reference
        ("Op 12-03-2026 kenmerk 2026 4471 893", "numbers"),
        ("mail x@y", "contact"),
        ("post 3511ab Utrecht", "addresses"),
        ("3511  AB", "addresses"),
        ("postcode 3511 nl", "addresses"),  # lower case after "postcode"
        ("Postbus 12\n3511 ab", "addresses"),  # four digits and two letters
        ("Tel 06\t12345678", "contact"),
        ("Tel 06\u202f12345678", "contact"),
        ("Tel 06-\n12345678", "contact"),  # one line break, ten digits from 0
        ("Tel 06\n1234 5678", "contact"),
        ("mail p.smit @ gmail.com", "contact"),
        ("mail jan@ gmail.com", "contact"),
        ("Ordercode WEBSHOP123456789", "numbers"),
    ],
)
def test_the_guard_reads_the_outgoing_text_with_its_own_looser_rules(
    text: str, category: str
) -> None:
    counts = guard_scan(text, KNOWN, MASKED).as_dict()

    assert counts[category] == 1
    assert sum(counts.values()) == 1


@pytest.mark.parametrize(
    "text",
    [
        "Betaal € 1.250.000,00 voor 12-03-2026 of 1250 euro op 2026-03-12.",
        "Het is 1500 km ver, IN 2026 EN 2027, en 2026 af te ronden.",
        "Een kenmerk van acht cijfers: 12345678.",
        "Het is SA-12 of 4567 SA.",
        "Bakkerij De Vriesland, petra in kleine letters.",
        "Betaal voor 1 Jan 2027 of uiterlijk Jan 2027.",  # a month in a date shape
        "Neem 1000 mg paracetamol.",  # four digits and a lower-case word or unit
        "Sinds 2024 je abonnement, tot 2026 bv, 1200 vs 1300.",
        "Een perceel van 1000 ha, in 2026 ma-vr open, 1000 mg Paracetamol.",
        "1.\n2.\n3.\n4.\n5.\n6.\n7.\n8.\n9.\n10.",  # a list is no number
        "Klant 12345\n67890 regels",  # a line break joins only a phone number
        "de bakker bakt, een groot bedrag.",  # a lone name word in lower case
        "mail @ 5 euro",
    ],
)
def test_the_guard_lets_ordinary_text_pass(text: str) -> None:
    assert guard_scan(text, KNOWN, MASKED).total == 0


@pytest.mark.parametrize(
    "text",
    [
        "De Bakker bakt.",  # a surname word counts with a capital
        "IN DE VRIES",
        "in de vries",  # the surname of more than one word in any case
        "dhr. bakker",  # a lone word after a title, initials or a given name
        "t.a.v. j. bakker",
        "petra bakker",
        "jan de vries",  # a whole name in any case
        "Op 12-03-2026 Petra",  # a date never hides a known name
        "Jan, bel ons.",
        "Jan 0612",  # no year: a name
        "Bel Jan 3",
    ],
)
def test_the_guard_is_looser_than_the_masker_on_names(text: str) -> None:
    assert guard_scan(text, KNOWN, MASKED).names == 1


def test_the_guard_reads_a_phone_number_that_is_no_date() -> None:
    assert guard_scan("Bel 06-13-45-67-89", KNOWN, MASKED).contact == 1
    assert guard_scan("Bel 31-12-2026 14:30", KNOWN, MASKED).total == 0


def test_a_name_broken_off_at_a_line_end_is_read_by_both() -> None:
    text = "Aan Jan de Vr-\nies, Lindelaan 4a"
    result = mask_text(text, KNOWN, MASKED)

    assert guard_scan(text, KNOWN, MASKED).names == 1
    assert "Vr-\nies" not in result.text
    assert guard_scan(result.text, KNOWN, MASKED).total == 0


def test_a_known_sender_counts_only_under_strict() -> None:
    assert guard_scan("Stroomlijn Energie", KNOWN, STRICT).names == 1
    assert guard_scan("Stroomlijn Energie", KNOWN, MASKED).names == 0


# --- The person and label lists ------------------------------------------------------------

PERSONS = (
    Choice("P1", JAN_ID, "Jan de Vries", ("J. de Vries",)),
    Choice("P2", KEES_ID, "Kees Bakker"),
    Choice("P3", PETRA_ID, "Petra de Vries"),
)
LABELS = (
    Choice("L1", uuid.uuid4(), "Zorg"),
    Choice("L2", uuid.uuid4(), "Jan de Vries"),
    Choice("L3", uuid.uuid4(), "Auto GZ-123-B"),
    Choice("L4", uuid.uuid4(), "Belastingdienst"),
)


def test_masked_sends_tags_for_persons_in_the_letter_and_leaves_out_the_rest() -> None:
    result = mask_text(LETTER, KNOWN, MASKED)

    assert mask_people_list(PERSONS, result, MASKED) == (
        Choice("P1", JAN_ID, "[PERSOON_1]"),
        Choice("P3", PETRA_ID, "[PERSOON_2]"),
    )


def test_strict_sends_roles_and_no_names() -> None:
    result = mask_text(LETTER, KNOWN, STRICT)

    assert mask_people_list(PERSONS, result, STRICT) == (
        Choice("P1", JAN_ID, "[ONTVANGER]"),
        Choice("P3", PETRA_ID, "[PARTNER_1]"),
    )


@pytest.mark.parametrize("preset", [Preset.MASKED, Preset.STRICT])
def test_with_names_not_masked_the_person_list_goes_as_it_is(preset: Preset) -> None:
    policy = MaskPolicy(preset, frozenset({Category.CONTACT}))
    result = mask_text(LETTER, KNOWN, policy)

    assert mask_people_list(PERSONS, result, policy) == PERSONS


def _labels_sent(
    labels: tuple[Choice, ...],
    policy: MaskPolicy,
    letter: str = LETTER,
    known: KnownEntities = KNOWN,
) -> tuple[Choice, ...]:
    return mask_label_list(labels, known, policy, mask_text(letter, known, policy))


def _names_sent(
    names: list[str], letter: str, known: KnownEntities, policy: MaskPolicy
) -> set[str]:
    labels = tuple(Choice(f"L{n}", uuid.uuid4(), name) for n, name in enumerate(names))
    return {label.name for label in _labels_sent(labels, policy, letter, known)}


@pytest.mark.parametrize("policy", [MASKED, STRICT])
def test_with_label_names_off_no_labels_go(policy: MaskPolicy) -> None:
    assert _labels_sent(LABELS, replace(policy, label_names=False)) == ()


@pytest.mark.parametrize("policy", [MASKED, STRICT])
def test_a_label_the_guard_would_stop_is_left_out(policy: MaskPolicy) -> None:
    assert _labels_sent(LABELS, policy) == (LABELS[0], LABELS[3])


def test_strict_also_leaves_out_a_label_with_a_known_sender() -> None:
    labels = (
        Choice("L1", uuid.uuid4(), "Stroomlijn Energie"),
        Choice("L2", uuid.uuid4(), "Zorg"),
    )

    assert _labels_sent(labels, STRICT) == (labels[1],)
    assert _labels_sent(labels, MASKED) == labels


def test_strict_also_leaves_out_a_label_with_a_name_after_a_title() -> None:
    """The guard does not know such a name; Streng promises it stays back."""
    labels = (
        Choice("L1", uuid.uuid4(), "Mevrouw Hendriks"),
        Choice("L2", uuid.uuid4(), "Post van dhr. Oosterling"),
        Choice("L3", uuid.uuid4(), "Zorg"),
        Choice("L4", uuid.uuid4(), "Huis en tuin"),
    )

    assert guard_scan("Mevrouw Hendriks", KNOWN, STRICT).total == 0
    assert _labels_sent(labels, STRICT) == labels[2:]
    assert _labels_sent(labels, MASKED) == labels


GENERIC = ["Gemeente", "Verzekering", "Auto", "Stichting", "Energie", "De Van", "Zorg 2026"]


@pytest.mark.parametrize(
    ("letter", "known", "names"),
    [
        # A name nobody knows, masked in the letter after a title.
        (
            "Geachte mevrouw Hendriks,",
            KnownEntities(),
            ["Hendriks", "Dossier Hendriks", "HENDRIKS", "Zaak hendriks/2026"],
        ),
        ("Aan dhr. P. van der Bergh-Müller", KnownEntities(), ["Bergh", "Dossier Muller"]),
        ("Beste Fatima El Amrani,", KnownEntities(), ["Fatima", "Zaak Amrani"]),
        ("Beste Jo,", KnownEntities(), ["Dossier Jo"]),
        # A known person whom the letter names by the surname only: the given name too.
        (
            "Geachte heer Oosterling,",
            KnownEntities(persons=(KnownPerson(uuid.UUID(int=7), "Bram Oosterling"),)),
            ["Bram", "Dossier Oosterling"],
        ),
        # A known sender, with or without its legal form, also one of private letters.
        (
            "Uw contract",
            KnownEntities(
                sender_names=("Vattenfall N.V.", "Gemeente Utrecht", "Stichting Rond Huis")
            ),
            ["Vattenfall", "Vattenfall N.V.", "Vattenfall NV", "Facturen vattenfall",
             "Gemeente Utrecht", "Rond Huis"],
        ),
        ("Uw dossier", KnownEntities(uncounted_senders=("Schuldhulp Rond B.V.",)),
         ["Schuldhulp Rond"]),
        # Any other value the letter masks.
        (
            "Kerkstraat 12, 3571 KB Utrecht. NL91 ABNA 0417 1643 00. Klantnummer 5501234987.",
            KnownEntities(),
            ["Huis Kerkstraat 12", "3571KB", "NL91ABNA0417164300", "Klant 5501234987"],
        ),
    ],
)  # fmt: skip
def test_strict_leaves_out_a_label_with_what_is_a_code_in_this_letter(
    letter: str, known: KnownEntities, names: list[str]
) -> None:
    assert _names_sent([*names, *GENERIC], letter, known, STRICT) == set(GENERIC)


@pytest.mark.parametrize(
    ("spelling", "word"),
    [
        ("Familie de Vries", "familie"),
        ("Fam. de Vries", "fam"),
        ("Gezin de Vries", "gezin"),
        ("Mevrouw de Vries", "mevrouw"),
    ],
)
def test_a_title_or_household_word_in_a_spelling_is_no_name(spelling: str, word: str) -> None:
    """With a capital and as the first word of a spelling it still stays back: the masker and
    the guard take it for a given name (under Gemaskeerd too)."""
    person = KnownPerson(uuid.UUID(int=8), "Jan de Vries", (spelling,))
    known = KnownEntities(persons=(person,))
    held_back = ["Vries", "Dossier vries", "Dossier jan", spelling]

    sent = _names_sent([word, f"Post {word}", *held_back], "Geachte heer de Vries,", known, STRICT)

    assert sent == {word, f"Post {word}"}


def test_a_title_word_that_is_the_surname_stays_back() -> None:
    known = KnownEntities(persons=(KnownPerson(uuid.UUID(int=9), "Jan de Heer"),))

    assert _names_sent(["Dossier heer", "Zorg"], "Beste Jan,", known, STRICT) == {"Zorg"}


@pytest.mark.parametrize("known", [False, True])
def test_a_surname_that_starts_with_a_title_word_keeps_that_word(known: bool) -> None:
    """ "Heer-Jansen" is one name: "heer" is no title there. After a space or a stop it is."""
    persons = (KnownPerson(uuid.UUID(int=10), "Heer-Jansen", ("Fam. Heer-Jansen",)),)
    entities = KnownEntities(persons=persons if known else ())
    labels = ["Dossier heer", "Zaak jansen", "Post fam", "Zorg"]

    sent = _names_sent(labels, "Geachte mevrouw Heer-Jansen,", entities, STRICT)

    assert sent == {"Post fam", "Zorg"}


def test_a_label_with_a_name_from_another_letter_stays() -> None:
    names = ["Hendriks", "Hendriksen"]

    assert _names_sent(names, "Beste klant,", KnownEntities(), STRICT) == set(names)
    # Whole words only; and under Gemaskeerd the letter itself shows the name.
    letter = "Geachte mevrouw Hendriks,"
    assert _names_sent(names, letter, KnownEntities(), STRICT) == {"Hendriksen"}
    assert _names_sent(names, letter, KnownEntities(), MASKED) == set(names)


@pytest.mark.parametrize(
    ("name", "bare"),
    [
        ("Vattenfall N.V.", "vattenfall"),
        ("Stroomlijn Energie BV", "stroomlijn energie"),
        ("Jansen & Zn. V.O.F.", "jansen & zn."),
        ("Zorg, B. V.", "zorg"),
        ("Stichting Rond Huis", "rond huis"),
        # One word after "Stichting" may be any word.
        ("Stichting Zorg", "stichting zorg"),
        ("Gemeente Utrecht", "gemeente utrecht"),
        ("B.V.", "b.v."),
    ],
)
def test_a_sender_without_its_legal_form(name: str, bare: str) -> None:
    assert without_legal_form(name) == bare


def test_a_label_with_a_given_name_or_a_split_number_is_left_out() -> None:
    labels = (
        Choice("L1", uuid.uuid4(), "Post Petra"),
        Choice("L2", uuid.uuid4(), "Zaken Bakker"),
        Choice("L3", uuid.uuid4(), "Rekening NL91 ABNA 0417 1643 00"),
        Choice("L4", uuid.uuid4(), "Klant 5501 234 987"),
        Choice("L5", uuid.uuid4(), "Bakkerij"),
    )

    assert _labels_sent(labels, MASKED) == (labels[4],)


@pytest.mark.parametrize("policy", [MASKED, STRICT])
def test_everything_that_leaves_passes_the_guard(policy: MaskPolicy) -> None:
    result = mask_text(LETTER, KNOWN, policy)
    request = ExtractionRequest(
        text=result.text,
        persons=mask_people_list(PERSONS, result, policy),
        labels=mask_label_list(LABELS, KNOWN, policy, result),
    )
    outgoing = f"{request.text}\n\n{choices_block(request)}"

    assert guard_scan(outgoing, KNOWN, policy).total == 0
    assert "Vries" not in outgoing
    assert "06-12345678" not in outgoing


def test_the_masker_and_the_guard_skip_the_same_postcode_words() -> None:
    # Two lists on purpose (no shared decision); the masker must mask every pair the guard
    # would flag, so they may not drift apart.
    from apps.pipeline.masking import guard, shapes

    assert guard._NOT_POSTCODE == shapes.NOT_POSTCODE


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Lijsterbeslaan l7", "addresses"),  # OCR: the guard reads l beside a digit as 1
        ("357l KB Utrecht", "addresses"),
        ("l i j s t e r b e s l a a n  1 7", "addresses"),  # letters spaced out
        ("3 5 7 1  K B  U T R E C H T", "addresses"),
        ("Lieve Petra en jan,", "names"),  # a known given name in the greeting line
    ],
)
def test_the_guard_reads_ocr_and_greetings(text: str, category: str) -> None:
    assert guard_scan(text, KNOWN, MASKED).as_dict()[category] >= 1


def test_a_lower_case_name_list_after_a_given_name_is_masked() -> None:
    # "sanne," is a known given name with its comma: the surname after it is masked, and
    # the guard (which reads the whole name across the comma) finds nothing more.
    known = KnownEntities(persons=(KnownPerson(PETRA_ID, "Sanne Verbeek"),))
    text = "Betreft: verhuizing van sanne, verbeek naar een nieuw adres."

    result = mask_text(text, known, MASKED).text

    assert "verbeek" not in result
    assert guard_scan(result, known, MASKED).total == 0


# --- Pre-release review of 21-12: ordinary letters the guard stopped -----------------------

DAY_AFTER_A_STREET_WORD = (
    "Kerstmarkt 14 december op het plein",
    "De jaarmarkt 14 september gaat door.",
    "Bloemenmarkt 3 mei 2027 van 10 tot 16 uur",
    "Kom naar de Vrijmarkt 27 april!",
    "Het arrest van het gerechtshof 12 maart 2026",
    "Uitspraak Gerechtshof 3 juni",
    "Het sportveld 3 juni open",
    "Op het fietspad 3 maart viel u",
    "Ijsbaan 1 december open",
    "Vondelpark 21 juni concert",
)


@pytest.mark.parametrize("text", DAY_AFTER_A_STREET_WORD)
def test_a_street_word_with_a_day_is_masked_as_an_address(text: str) -> None:
    """The guard reads a street and a number; a house number may not leave, so the masker
    masks the street with the number and only the month stays (over-masking a date beats
    a blocked letter, and a leaked address even more)."""
    assert guard_scan(text, KNOWN, MASKED).addresses >= 1
    masked = mask_text(text, KNOWN, MASKED).text

    day_and_month = re.search(r"([0-9]{1,2}) ([a-z]{3,9})", text)
    assert day_and_month is not None
    assert f"[ADRES_1] {day_and_month.group(2)}" in masked
    assert guard_scan(masked, KNOWN, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A real address before a month name: the house number never leaves.
        ("Dorpsstraat 14 december verhuisd", "[ADRES_1] december verhuisd"),
        ("Kerkstraat 14 Jan de Vries", "[ADRES_1] [PERSOON_1]"),
        ("Kerkstraat 14\n3511 AB", "[ADRES_1]\n[POSTCODE_1]"),
        ("Kerkstraat 14a december", "[ADRES_1] december"),
        ("op Kerkstraat 14, december", "op [ADRES_1], december"),
    ],
)
def test_a_street_with_a_house_number_still_counts(text: str, expected: str) -> None:
    assert guard_scan(text, KNOWN, MASKED).addresses >= 1
    masked = mask_text(text, KNOWN, MASKED).text

    assert masked == expected
    assert guard_scan(masked, KNOWN, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # F4: a whole numeric date after a street word is no house number: the word goes,
        # the date stays.
        (
            "Betaal via de betaalweg 12-08-2026 uiterlijk.",
            "Betaal via de [ADRES_1] 12-08-2026 uiterlijk.",
        ),
        ("Zitting Gerechtshof 12-03-2026 om 10 uur", "[ADRES_1] 12-03-2026 om 10 uur"),
        ("Betaal vóór Gerechtshof 12-03-2026", "Betaal vóór [ADRES_1] 12-03-2026"),
        # A street after a known address part keeps its number masked.
        ("3511 AB Utrecht Kerkweg 12", "[ADRES_1] [ADRES_2]"),
    ],
)
def test_an_ordinary_letter_with_a_street_word_is_masked_and_passes(
    text: str, expected: str
) -> None:
    known = KnownEntities(addresses=("Kerkstraat 12, 3511 AB Utrecht",))
    assert guard_scan(text, known, MASKED).total >= 1

    result = mask_text(text, known, MASKED).text

    assert result == expected
    assert guard_scan(result, known, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "categories"),
    [
        # F4: an IBAN that OCR's reading turns into a phone number for the guard.
        ("nl91abna0417164300", {Category.CONTACT}),
        ("nl12abcd0123456789", {Category.CONTACT, Category.NAMES}),
        # F4: no letter prefix across a line break, so the number is not lost to the name.
        ("Ed Ng\n06 12 34 56 78", {Category.NAMES, Category.NUMBERS}),
    ],
)
def test_numbers_the_guard_reads_are_masked_under_every_choice(
    text: str, categories: set[Category]
) -> None:
    known = KnownEntities(persons=(KnownPerson(KEES_ID, "Ed Ng"),))
    for preset in (Preset.MASKED, Preset.STRICT):
        policy = MaskPolicy(preset, frozenset(categories))
        assert guard_scan(text, known, policy).total >= 1
        result = mask_text(text, known, policy).text
        assert guard_scan(result, known, policy).total == 0
        assert not re.search(r"[0-9]{2}", re.sub(r"\[[A-Z_]+_[0-9]+\]", "", result))


SEPARATED_NUMBERS = (
    "Seizoen 2026-2027 (12 lessen)",
    "Periode 2025\N{EN DASH}2026 (1234)",
    "Nr. 12345 (6789)",
    "Ref 2026-01 (123456)",
    "Termijn 2025\N{EN DASH}2026 (12 maanden), totaal 123",
    "Tel. (030) 123 45 67",
)
_SUBSETS = [
    frozenset(categories)
    for size in range(1, len(Category) + 1)
    for categories in itertools.combinations(Category, size)
]


@pytest.mark.parametrize("preset", [Preset.MASKED, Preset.STRICT])
@pytest.mark.parametrize("categories", _SUBSETS, ids=lambda s: "+".join(sorted(c.value for c in s)))
@pytest.mark.parametrize("text", SEPARATED_NUMBERS)
def test_the_masker_reads_digit_groups_as_the_guard_does(
    text: str, categories: frozenset[Category], preset: Preset
) -> None:
    policy = MaskPolicy(preset, categories)

    assert guard_scan(mask_text(text, KNOWN, policy).text, KNOWN, policy).total == 0


def test_a_phone_number_in_brackets_is_a_number_when_contact_is_off() -> None:
    policy = MaskPolicy(Preset.MASKED, frozenset({Category.NAMES, Category.NUMBERS}))

    masked = mask_text("Tel. (030) 123 45 67", KNOWN, policy).text

    assert "123 45 67" not in masked
    assert guard_scan(masked, KNOWN, policy).total == 0


@pytest.mark.parametrize(
    "text",
    [
        "Seizoen 2026-2027 (0612345678)",
        "Seizoen 2026-2027 12345",
        "Schooljaar 2026-2027 123456789",
        "Kenmerk 2026-2027-123456",
        "(030) 2026-2027",
    ],
)
def test_digits_beside_two_years_in_a_row_still_count(text: str) -> None:
    """Two years in a row are no exception: digits beside them make a long number."""
    assert guard_scan(text, KNOWN, MASKED).total >= 1
    assert guard_scan(mask_text(text, KNOWN, MASKED).text, KNOWN, MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected", "with_own_address"),
    [
        # Four digits after a month that are no credible year are no year: the postcode is
        # masked whole (re-review of PR 192, item 1). With the workspace's own address the
        # dictionary may take the city too.
        ("Datum 14 december 3511 AB", "Datum 14 december [POSTCODE_1]", None),
        ("14 december 3511AB Utrecht", "14 december [POSTCODE_1] Utrecht", None),
        ("1 mei 3511 ab Utrecht", "1 mei [POSTCODE_1] Utrecht", "1 mei [ADRES_1]"),
        ("per 1 januari 9999 ZZ", "per 1 januari [POSTCODE_1]", None),
        # A credible year before two capitals is still a postcode, masked whole: the year
        # goes with it.
        ("14 december 2026 AB", "14 december [POSTCODE_1]", None),
        ("12-08-2026 AB", "12-08-[POSTCODE_1]", None),
    ],
)
def test_a_postcode_after_a_date_is_masked_whole(
    text: str, expected: str, with_own_address: str | None
) -> None:
    own = KnownEntities(addresses=("Kerkstraat 12, 3511 AB Utrecht",))
    for known, wanted in ((KnownEntities(), expected), (own, with_own_address or expected)):
        for policy in (MASKED, STRICT):
            assert guard_scan(text, known, policy).addresses >= 1

            result = mask_text(text, known, policy).text

            assert result == wanted
            assert guard_scan(result, known, policy).total == 0


@pytest.mark.parametrize(
    "text",
    [
        "Datum 14 december 3511 [POSTCODE_1]",
        "14 december 3511[POSTCODE_1] Utrecht",
        "per 1 januari 9999 [POSTCODE_1]",
    ],
)
def test_the_guard_reads_postcode_digits_before_a_postcode_tag(text: str) -> None:
    assert guard_scan(text, KnownEntities(), MASKED).addresses >= 1


def test_the_year_of_a_date_before_the_letters_of_a_postcode_passes() -> None:
    assert guard_scan("12-08-2026 [POSTCODE_1]", KnownEntities(), MASKED).total == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A street read from the letters of a postcode left its digits (re-review of PR 192).
        ("3511 AB Kerstmarkt 14 december", "[POSTCODE_1] [ADRES_1] december"),
        ("3511 AB Utrecht Kerkweg 12", "[POSTCODE_1] Utrecht [ADRES_1]"),
        ("2584 CD Kerkweg 12", "[POSTCODE_1] [ADRES_1]"),
    ],
)
def test_a_street_never_takes_the_letters_of_a_postcode(text: str, expected: str) -> None:
    known = KnownEntities()
    assert guard_scan(text, known, MASKED).addresses >= 1

    result = mask_text(text, known, MASKED).text

    assert result == expected
    assert guard_scan(result, known, MASKED).total == 0
