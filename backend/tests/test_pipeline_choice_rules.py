"""A letter against the choices "Nooit naar AI": by person, sender, subject and scan folder.

A miss here sends a letter to a service that should have stayed home.
"""

import time
from collections.abc import Callable
from uuid import UUID, uuid4

import pytest

from apps.common import text as common_text
from apps.people.matching import PersonNames
from apps.pipeline.choice_rules import (
    Choices,
    LetterFacts,
    kept_by,
    named_persons,
    names_sender,
)
from apps.pipeline.initials import _Kind, _known, _tokens


def person(*names: str) -> PersonNames:
    return PersonNames(person_id=uuid4(), names=names)


JAN, EVA = person("Jan de Vries", "J.P. de Vries"), person("Eva de Vries")
ALONE, MEI, ROOS = person("Mohammed Bakker"), person("Mei"), person("Roos")


def facts(
    text: str = "",
    *,
    from_scan_folder: bool = False,
    addressee_ids: frozenset[UUID] = frozenset(),
    sender: str = "",
) -> LetterFacts:
    return LetterFacts(
        text=text, from_scan_folder=from_scan_folder, addressee_ids=addressee_ids, sender=sender
    )


FACTS = facts(
    "Vattenfall\nGeachte heer Bakker, uw afspraak in het ziekenhuis",
    from_scan_folder=True,
    addressee_ids=frozenset({ALONE.person_id}),
    sender="Vattenfall",
)


def explodes() -> frozenset[UUID]:
    raise AssertionError("the letter was searched for names without a person to look for")


def nobody() -> frozenset[UUID]:
    return frozenset()


def ids(*persons: PersonNames) -> frozenset[UUID]:
    return frozenset(p.person_id for p in persons)


# --- Persons ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "who"),
    [
        ("Geachte heer Bakker,", {ALONE}),
        ("BAKKER, M.", {ALONE}),
        ("Beste Mohammed,", {ALONE}),
        ("Betreft uw zoon Jan de Vries", {JAN}),
        ("t.a.v. J.P. de Vries", {JAN}),
        ("Geachte heer J. de Vries", {JAN}),
        ("DE VRIES, J.", {JAN}),
        ("Mevrouw E. de Vries", {EVA}),
        ("Familie de Vries", set()),
        ("Geachte heer De Vries", set()),
        ("Een bakker om de hoek", set()),
        ("Uiterlijk 12 mei 2027", set()),
        ("12 Mei 2027", set()),
        ("Beste Mei,", {MEI}),
        ("een roos in de tuin", set()),
        ("Beste Roos,", {ROOS}),
        # An initial that fits nobody, or only after the first one.
        ("Mevrouw K. de Vries", set()),
        ("De heer P.J. de Vries", set()),
        # A name of one word: every place it stands counts, not only the first.
        ("Uiterlijk 12 mei 2027.\nBeste Mei,", {MEI}),
        ("een roos in de tuin van ROOS", {ROOS}),
        # Initials on the line before, with a hard space, with an accent, or five of them.
        ("t.a.v. J.\nde Vries", {JAN}),
        ("t.a.v. J.\u00a0de Vries", {JAN}),
        ("Mevrouw \u00c9. de Vries", {EVA}),
        ("Mevrouw E\u0301. de Vries", {EVA}),
        ("De heer J.P.M.H.A. de Vries", {JAN}),
        # The line after a salutation is no initial after a comma.
        ("Geachte familie De Vries,\n\nJ. Smit belde u", set()),
        ("J. de Vries en E. de Vries", {JAN, EVA}),
        ("", set()),
    ],
)
def test_who_a_letter_names(text: str, who: set[PersonNames]) -> None:
    assert named_persons(text, [JAN, EVA, ALONE, MEI, ROOS]) == {p.person_id for p in who}


def test_an_initial_that_fits_two_counts_for_both() -> None:
    joke = person("Joke de Vries")
    assert named_persons("Geachte J. de Vries", [JAN, joke, EVA]) == ids(JAN, joke)


def test_two_persons_with_the_same_full_name_both_count() -> None:
    father, son = person("Jan de Vries"), person("Jan de Vries")
    assert named_persons("Betreft Jan de Vries", [father, son, EVA]) == ids(father, son)


def test_a_shared_full_name_of_one_word_counts_for_both() -> None:
    first, second = person("Roos"), person("Roos")
    assert named_persons("Beste Roos,", [first, second]) == ids(first, second)


def test_a_surname_only_one_person_has_counts_without_an_initial() -> None:
    assert named_persons("Geachte heer De Vries", [JAN, ALONE]) == ids(JAN)


def test_each_half_of_a_double_surname_counts_with_an_initial() -> None:
    anne = person("Anne van den Berg-Jansen")
    others = [person("Bas van den Berg"), person("Carla Jansen")]
    for text in ("Mevrouw A. van den Berg", "JANSEN, A.", "Mevrouw A. van den Berg-Jansen"):
        assert named_persons(text, [anne, *others]) == ids(anne), text


def test_an_initial_of_a_variant_fits_too() -> None:
    # Called Bas, baptised Sebastiaan: letters say "S. de Vries".
    bas = person("Bas de Vries", "S.J. de Vries")
    assert named_persons("De heer S. de Vries", [bas, EVA]) == ids(bas)
    assert named_persons("De heer B. de Vries", [bas, EVA]) == ids(bas)


def test_a_shared_surname_before_a_shared_first_name_is_a_full_name() -> None:
    other = person("Jan Bakker")
    assert named_persons("DE VRIES, JAN", [JAN, EVA, other]) == ids(JAN)


def test_a_first_name_two_persons_share_does_not_count_by_itself() -> None:
    assert named_persons("Beste Jan,", [JAN, person("Jan Bakker")]) == frozenset()


def test_a_first_name_that_is_the_whole_name_of_another_counts_for_that_one() -> None:
    assert named_persons("Beste Mei,", [MEI, person("Mei Bakker")]) == ids(MEI)


def test_a_name_counts_beyond_the_first_page() -> None:
    assert named_persons("x " * 20_000 + "\fJ. de Vries", [JAN, EVA]) == ids(JAN)


def test_nobody_known_is_nobody_named() -> None:
    assert named_persons("Geachte heer De Vries", []) == frozenset()


@pytest.mark.parametrize(
    "text", ["Bakker Dorpsstraat 1, 1234 AB Teststad", "Uw e-mailadres: m.bakker@example.nl"]
)
def test_a_name_inside_an_address_counts(text: str) -> None:
    assert named_persons(text, [JAN, EVA, ALONE]) == ids(ALONE)


def test_a_street_that_starts_like_a_name_does_not_count() -> None:
    assert named_persons("Bakkerstraat 12, 1234 AB Teststad", [JAN, EVA, ALONE]) == frozenset()


THEO, THOMAS = person("Theo de Vries"), person("Thomas de Vries")
INGRID = person("Ingrid de Vries")


@pytest.mark.parametrize(
    ("text", "who"),
    [
        # Lower case, with the dot that makes it an initial.
        ("j. de vries", {JAN}),
        ("de vries, j.p.", {JAN}),
        # The surname first, its particle last.
        ("VRIES, J. DE", {JAN}),
        ("Vries, J.P. de", {JAN}),
        ("vries, j. de", {JAN}),
        ("Vries, Eva de", {EVA}),
        ("VRIES, TH. DE", {THEO, THOMAS}),
        ("VRIES, J. BAKKER", set()),
        # Broken over two lines, or spaced out.
        ("J. de Vr-\nies", {JAN}),
        ("J. de Vr\nies", {JAN}),
        ("J. de\nVries", {JAN}),
        ("J. D E  V R I E S", {JAN}),
        # An initial of more than one letter.
        ("Th. de Vries", {THEO, THOMAS}),
        ("TH. DE VRIES", {THEO, THOMAS}),
        ("De Vries, Th.", {THEO, THOMAS}),
        ("Tho. de Vries", {THOMAS}),
        ("Chr. de Vries", set()),
        ("T. de Vries", {THEO, THOMAS}),
        # Beside the surname of a partner.
        ("Mevrouw E. Bakker-de Vries", {EVA}),
        ("Mevrouw E. van den Berg - de Vries", {EVA}),
        ("Mevrouw E. de Vries-Bakker", {EVA}),
        ("DE VRIES-BAKKER, E.", {EVA}),
        ("Familie Bakker-de Vries", set()),
        # An abbreviation or a title before the name is no initial, and hides none.
        ("t.a.v. de Vries", set()),
        ("T.a.v. de Vries", set()),
        ("T.a.v. J. de Vries", {JAN}),
        ("t.a.v. j. de vries", {JAN}),
        ("P.A. J. DE VRIES", {JAN}),
        ("Ing. de Vries", set()),
        ("Dr. J. de Vries", {JAN}),
        ("Familie de Vries", set()),
        ("Geachte heer De Vries", set()),
        ("Geachte heer De Vries,\nT. Smit belde u", set()),
    ],
)
def test_a_shared_surname_counts_with_a_fitting_initial(text: str, who: set[PersonNames]) -> None:
    # Two called Bakker, so that no surname here stands for one person.
    others = [person("Karel Bakker"), person("Lotte Bakker"), person("Nora Smit")]
    family = [JAN, EVA, THEO, THOMAS, INGRID]
    named = named_persons(text, [*family, *others])
    assert named & ids(*family) == {p.person_id for p in who}


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("De heer J. 't Hof", "Jan 't Hof"),
        ("HOF, J. VAN 'T", "Jan van 't Hof"),
        ("De heer IJ. Strauss", "IJsbrand Strau\u00df"),
        ("De heer J. Strau\u00df", "Jan Strau\u00df"),
        ("Mevrouw L. Ng", "Lan Ng"),
    ],
)
def test_a_less_common_surname_counts_with_an_initial(text: str, names: str) -> None:
    wanted, other = person(names), person("Karel " + names.split(" ", 1)[1])
    assert named_persons(text, [wanted, other]) == ids(wanted)


FAMILY = [JAN, EVA, THEO, THOMAS]


@pytest.mark.parametrize(
    ("text", "who"),
    [
        # Two people before one surname, or behind it.
        ("J. en E. de Vries", {JAN, EVA}),
        ("Dhr. J. en mevr. E. de Vries", {JAN, EVA}),
        ("J./E. de Vries", {JAN, EVA}),
        ("J. e/o E. de Vries", {JAN, EVA}),
        ("J. en/of E. de Vries", {JAN, EVA}),
        ("J. & E. de Vries", {JAN, EVA}),
        ("J. + E. de Vries", {JAN, EVA}),
        ("J.P. EN E. DE VRIES", {JAN, EVA}),
        ("de Vries, J. en E.", {JAN, EVA}),
        ("DE VRIES, J. E/O E.", {JAN, EVA}),
        ("Vries, J. en E. de", {JAN, EVA}),
        ("De heer J. en mevrouw de Vries", {JAN}),
        ("J. Smit en E. de Vries", {EVA}),
        ("E. de Vries en J. Smit", {EVA}),
        # Capitals without a dot, and dots left out in another way.
        ("HR JP DE VRIES", {JAN}),
        ("Dhr. JP de Vries", {JAN}),
        ("JP. de Vries", {JAN}),
        # Other capitals than the variant "J.P." that Jan has.
        ("HR JB DE VRIES", {JAN}),
        ("Dhr. JB de Vries", {JAN}),
        ("JB. de Vries", {JAN}),
        ("TH DE VRIES", {THEO, THOMAS}),
        ("th. de vries", {THEO, THOMAS}),
        ("j de vries", {JAN}),
        ("DE VRIES,J.", {JAN}),
        # A short word in capitals before the initial does not hide it.
        ("ZIE J. DE VRIES", {JAN}),
        ("KLAS J DE VRIES", {JAN}),
        ("BLZ. J. DE VRIES", {JAN}),
        # Behind the surname without a comma.
        ("DE VRIES J.", {JAN}),
        ("DE VRIES J", {JAN}),
        ("de Vries J.P.", {JAN}),
        ("DE VRIES JP", {JAN}),
        ("Vries J. de", {JAN}),
        # Beside the name a partner was born with.
        ("Mevrouw E. Bakker\u2013de Vries", {EVA}),
        ("Mevrouw E. Bakker geb. de Vries", {EVA}),
        ("Mevrouw E. Bakker, geboren de Vries", {EVA}),
        # Titles, small words and other names are no initials.
        ("DHR DE VRIES", set()),
        ("HR DE VRIES", set()),
        ("MW DE VRIES", set()),
        ("FAM DE VRIES", set()),
        ("TAV DE VRIES", set()),
        ("SMIT EN DE VRIES", set()),
        ("Zoals u de Vries kent", set()),
        ("De Vries, u ontvangt", set()),
        ("de Vries e.a.", set()),
        ("1234 AB\nDe Vries", set()),
        ("Familie de Vries\nJ. Smit", set()),
        # A first name in capitals is that name, not its first letter.
        ("JAN DE VRIES", {JAN}),
        ("EVA DE VRIES", {EVA}),
    ],
)
def test_initials_as_letters_write_them(text: str, who: set[PersonNames]) -> None:
    others = [person("Karel Smit"), person("Lotte Smit"), person("Uwe de Vries")]
    others += [person("Eduard de Vries"), person("Anna de Vries")]
    named = named_persons(text, [*FAMILY, *others])
    # Eduard has an E as well: what counts here is Eva, unless her name is written out.
    assert named & ids(*FAMILY) == {p.person_id for p in who}
    if "EVA" in text or "JAN" in text or not who:
        assert named & ids(*others[2:]) == frozenset()


@pytest.mark.parametrize(
    ("text", "first", "second"),
    [
        ("M. El Amrani", "Mohammed El Amrani", "Fatima El Amrani"),
        ("AMRANI, M. EL", "Mohammed El Amrani", "Fatima El Amrani"),
        ("Mevrouw M. da Silva", "Maria da Silva", "Pedro da Silva"),
        ("A. Ben Said", "Ahmed Ben Said", "Leila Ben Said"),
        ("A. Garcia Lopez", "Ana Garcia Lopez", "Luis Garcia Lopez"),
        ("A. v.d. Berg", "Anna van den Berg", "Bas van den Berg"),
        ("A. v/d Berg", "Anna van der Berg", "Bas van der Berg"),
        ("A. vd Berg", "Anna van de Berg", "Bas van de Berg"),
        ("A. VD BERG", "Anna van den Berg", "Bas van der Berg"),
        ("A.v.d.Berg", "Anna van den Berg", "Bas van den Berg"),
        ("Berg, B. v.d.", "Bas van den Berg", "Anna van den Berg"),
        ("BERG, B. V.D.", "Bas van den Berg", "Anna van den Berg"),
        ("BERG B. VAN DER", "Bas van der Berg", "Anna van der Berg"),
        ("A. v. Dijk", "Anna van Dijk", "Bas van Dijk"),
    ],
)
def test_a_surname_of_more_words_counts_with_an_initial(text: str, first: str, second: str) -> None:
    wanted, other = person(first), person(second)
    assert named_persons(text, [wanted, other]) == ids(wanted)


@pytest.mark.parametrize(
    "text", ["Familie v.d. Berg", "Geachte heer V.d. Berg", "Familie El Amrani", "Fam. da Silva"]
)
def test_a_surname_of_more_words_does_not_count_by_itself(text: str) -> None:
    persons = [
        person(f"{first} {surname}")
        for surname in ("van den Berg", "El Amrani", "da Silva")
        for first in ("Anna", "Bas", "Vera", "Ella", "Dirk")
    ]
    assert named_persons(text, persons) == frozenset()


def test_a_person_known_by_an_initial_counts_for_a_name_that_starts_with_it() -> None:
    short = person("J. de Vries")
    for text in ("Betreft uw zoon Jan de Vries", "DE VRIES, JAN", "JAN DE VRIES", "Vries, Jan de"):
        assert named_persons(text, [short, EVA]) == ids(short), text
    for text in ("Geachte heer De Vries", "Familie de Vries", "Eva de Vries"):
        assert short.person_id not in named_persons(text, [short, EVA]), text
    # Jan has an initial among his variants, but is known by his name.
    assert named_persons("Joost de Vries", [JAN, EVA]) == frozenset()


def test_two_capitals_are_a_first_name_and_initials_at_once() -> None:
    anton, bert = person("Anton de Vries"), person("Bert de Vries")
    # Ad Smit is no De Vries: his name says nothing about "AD DE VRIES".
    for others in ([], [person("Ad Smit")]):
        assert named_persons("HR AD DE VRIES", [anton, bert, *others]) == ids(anton)
    erik = person("Erik de Vries")
    assert named_persons("HR ED DE VRIES", [erik, bert, person("Ed Smit")]) == ids(erik)
    ad, dirk = person("Ad de Vries"), person("Anton Dirk de Vries")
    assert named_persons("HR AD DE VRIES", [ad, dirk, bert]) == ids(ad, dirk)


def test_a_longer_first_name_in_capitals_is_looked_for_in_the_family_only() -> None:
    # Nobody called De Vries is a Tom, so "TOM" may be T.O.M.
    theo = person("Theo de Vries")
    named = named_persons("TOM DE VRIES", [theo, EVA, person("Tom Smit")])
    assert named & ids(theo, EVA) == ids(theo)
    tom = person("Tom de Vries")
    assert named_persons("TOM DE VRIES", [theo, EVA, tom]) == ids(tom)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("HR AB DE VRIES", True),
        ("DHR. AB DE VRIES", True),
        ("DE VRIES, HR AB", True),
        ("1234 AB DE VRIES", False),
        ("HR DE VRIES", False),
        ("HR EN MW DE VRIES", False),
    ],
)
def test_a_small_word_after_a_title_is_a_pair_of_initials(text: str, found: bool) -> None:
    anton, bert = person("Anton de Vries"), person("Bert de Vries")
    assert (named_persons(text, [anton, bert]) == ids(anton)) is found


def test_jr_after_a_title_is_a_pair_of_initials() -> None:
    assert named_persons("HR JR DE VRIES", [JAN, EVA]) == ids(JAN)
    assert named_persons("DE VRIES JR", [JAN, EVA]) == frozenset()


@pytest.mark.parametrize("mark", ["'", "\u2019", "\u2018"])
@pytest.mark.parametrize(
    "text",
    [
        "Mevrouw S. 't Hof-Smit",
        "S. van 't Hof-Smit",
        "Smit-'t Hof, S.",
        "Smit-van 't Hof, S.",
        "S. Smit-'t Hof",
        "'t Hof-Smit, S.",
        "S. VAN 'T HOF-SMIT",
        "S. van 't Hof geb. Smit",
        "S. van t Hof-Smit",
        "Smit-van t Hof, S.",
    ],
)
def test_the_particle_t_in_the_other_half_is_no_initial(text: str, mark: str) -> None:
    sanne, theo = person("Sanne Smit"), person("Theo Smit")
    assert named_persons(text.replace("'", mark), [sanne, theo]) == ids(sanne)


@pytest.mark.parametrize(
    ("text", "first", "second"),
    [
        ("Vries de, J.", "Jan de Vries", "Eva de Vries"),
        ("Vries, de, J.", "Jan de Vries", "Eva de Vries"),
        ("VRIES, DE, JAN", "Jan de Vries", "Eva de Vries"),
        ("Berg, van den, A.", "Anna van den Berg", "Bas van den Berg"),
        ("Berg v.d., A.", "Anna van den Berg", "Bas van den Berg"),
        ("Hof, van 't, S.", "Sanne van 't Hof", "Theo van 't Hof"),
    ],
)
def test_the_particle_between_surname_and_initial(text: str, first: str, second: str) -> None:
    wanted, other = person(first), person(second)
    assert named_persons(text, [wanted, other]) == ids(wanted)


def test_a_title_behind_the_surname_is_no_particle() -> None:
    vries = [person("Jan de Vries"), person("Eva de Vries")]
    assert named_persons("Piet Vries, de heer J. Smit", vries) == frozenset()


def test_no_name_stands_in_a_repr_of_what_was_read() -> None:
    read = _tokens("Sanne", 0, 5)
    assert read[0].text == "Sanne"
    known = _known(person("Sanne Smit", "Q. Smit"))
    shown = repr(read) + repr(read[0].as_name(_Kind.NAME)) + repr(known)
    assert "sanne" not in shown.casefold()
    assert "'q'" not in shown


@pytest.mark.parametrize(
    ("text", "first"),
    [
        # A letter without a dot before the initial does not hide it.
        ("bijlage a j. de vries", "Jan"),
        ("KLAS A J. DE VRIES", "Jan"),
        # A small word or a particle with a dot, or as the first name itself.
        ("Uw. de Vries", "Uwe"),
        ("DE VRIES, DI.", "Dirk"),
        ("De Vries, Ab", "Ab"),
        ("DE VRIES, AL", "Al"),
    ],
)
def test_a_first_name_that_looks_like_a_small_word_counts(text: str, first: str) -> None:
    wanted = person(f"{first} de Vries")
    assert named_persons(text, [wanted, person("Eva de Vries")]) == ids(wanted)


@pytest.mark.parametrize(
    "marks",
    ["\u2018\u2019", "\u201a\u2019", "''", '""', "\u201c\u201d", "\u201e\u201d", "()", "[]"],
)
@pytest.mark.parametrize(
    ("name", "first", "both"),
    [
        ("J. de Vries", "Jan de Vries", False),
        ("J.P. de Vries", "Jan de Vries", False),
        ("Joh. de Vries", "Johan de Vries", False),
        ("JP DE VRIES", "Jan de Vries", False),
        ("de Vries, J.", "Jan de Vries", False),
        ("Vries, J. de", "Jan de Vries", False),
        ("J. en E. de Vries", "Jan de Vries", True),
        ("de Vries, J. en E.", "Jan de Vries", True),
        ("J. 't Hof", "Jan 't Hof", False),
        ("J. Smit-'t Hof", "Jan 't Hof", False),
        ("J. van 't Hof-Smit", "Jan Smit", False),
    ],
)
def test_a_name_between_quotes_or_brackets_counts(
    name: str, first: str, both: bool, marks: str
) -> None:
    surname = first.split(" ", 1)[1]
    wanted, eva, theo = person(first), person(f"Eva {surname}"), person(f"Theo {surname}")
    who = ids(wanted, eva) if both else ids(wanted)
    for text in (f"{marks[0]}{name}{marks[1]}", f"ten name van {marks[0]}{name}{marks[1]}."):
        assert named_persons(text, [wanted, eva, theo]) == who, text


@pytest.mark.parametrize("marks", ["\u2018\u2019", "''", '""', "()"])
@pytest.mark.parametrize("name", ["T. de Vries", "t. de vries", "T DE VRIES", "T.J. de Vries"])
def test_a_quoted_t_is_an_initial_and_no_particle(name: str, marks: str) -> None:
    text = f"ten name van {marks[0]}{name}{marks[1]}"
    assert THEO.person_id in named_persons(text, [JAN, EVA, THEO])


def test_an_abbreviation_in_capitals_does_not_hide_the_initial() -> None:
    assert JAN.person_id in named_persons("T.A.V. J. DE VRIES", [JAN, EVA, THEO])


def test_a_name_after_the_comma_of_another_counts_too() -> None:
    # "de Vries, J." and the next name in a row read the same. Accepted: it keeps more home.
    assert named_persons("Eva de Vries, J. Jansen", [JAN, EVA]) == ids(JAN, EVA)


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Beste roos,", True),
        ("dhr. roos", True),
        ("Geachte mevrouw roos,", True),
        ("Beste klant, een roos in de tuin", False),
        ("een roos", False),
        ("roos", False),
    ],
)
def test_a_name_of_one_word_in_lower_case_needs_a_salutation(text: str, found: bool) -> None:
    for roos in (ROOS, person("Roos Bakker", "Roos")):
        assert (named_persons(text, [roos, JAN]) == ids(roos)) is found


@pytest.mark.parametrize(
    "date",
    ["12-Mei-2027", "12-mei-2027", "mei 2027", "Mei 2027", "12/Mei/2027", "12-Mei", "MEI-2027"],
)
def test_the_month_of_a_date_is_nobody(date: str) -> None:
    # Typed as a whole name, and as the first name of somebody.
    for mei in (MEI, person("Mei Bakker")):
        assert named_persons(f"Datum: {date}", [mei, JAN]) == frozenset()
        assert named_persons(f"Datum: {date}\nBeste Mei,", [mei, JAN]) == ids(mei)


# --- Senders ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "sender", "found"),
    [
        ("Vattenfall\nPostbus 1", "Vattenfall N.V.", True),
        ("J. Jansen\nDorpsstraat 1\n\nVattenfall Klantenservice", "Vattenfall", True),
        ("x " * 600 + "Vattenfall", "Vattenfall", False),
        ("ING Bank\nPostbus 1", "ING", True),
        ("J. Jansen\nDorpsstraat 1\n1234 AB Teststad\n\nING", "ING", True),
        ("Vergunning van de gemeente", "ING", False),
        ("ons kenmerk", "NS", False),
        ("ing. J. Jansen", "ING", False),
        ("Belastingdienstverlening Jansen", "Belastingdienst", False),
        ("VATTENFALL\nPostbus 1", "vattenfall", True),
        # A short name typed in lower case: as typed, or in capitals as most letterheads.
        ("KPN\nPostbus 1", "kpn", True),
        ("NS Reizigers", "ns", True),
        ("Kpn\nPostbus 1", "kpn", False),
        ("Beste reiziger, dit is ns ingediend", "NS", False),
        # Short without its legal form: as typed.
        ("ING Bank\nPostbus 1", "ING N.V.", True),
        ("ing. J. Jansen", "ING N.V.", False),
        # The last whole word that fits in the first 1,000 characters, and one that is cut.
        ("x" * 989 + " Vattenfall", "Vattenfall", True),
        ("x" * 990 + " Vattenfall", "Vattenfall", False),
        ("x" * 989 + " Vattenfalls", "Vattenfall", False),
        ("Vattenfall", "", False),
        ("", "Vattenfall", False),
    ],
)
def test_a_sender_counts_at_the_top_of_the_letter(text: str, sender: str, found: bool) -> None:
    assert names_sender(text, sender) is found


@pytest.mark.parametrize(
    ("confirmed", "choice", "reason"),
    [
        ("Vattenfall", "Vattenfall N.V.", "sender"),
        ("Vattenfall Klantenservice", "Vattenfall", "sender"),
        ("ing", "ING", "sender"),  # the whole name of the sender: no word it can be mixed up with
        ("Vergunning BV", "ING", ""),
        ("Eneco", "Vattenfall", ""),
        ("", "Vattenfall", ""),
    ],
)
def test_a_confirmed_sender_counts_wherever_it_stands(
    confirmed: str, choice: str, reason: str
) -> None:
    letter = facts("x " * 600 + "Vattenfall", sender=confirmed)
    assert kept_by(letter, Choices(senders=("Gemeente Teststad", choice)), explodes) == reason


def test_the_letter_is_normalised_once_for_every_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    """The letter's row is locked meanwhile, and normalising its text is the slow part."""
    real = common_text._normalise_with_map
    letters: list[str] = []

    def counted(value: str) -> tuple[str, list[int]]:
        if value.startswith("Geachte"):
            letters.append(value)
        return real(value)

    monkeypatch.setattr(common_text, "_normalise_with_map", counted)
    senders = (*(f"Bedrijf {number}" for number in range(200)), "Vattenfall")

    letter = facts("Geachte lezer, Vattenfall schrijft u. " * 30)

    assert kept_by(letter, Choices(senders=senders), explodes) == "sender"
    assert len(letters) == 1


# --- All together -------------------------------------------------------------------------


def test_a_person_linked_to_the_letter_counts_without_a_name() -> None:
    letter = facts("Geachte bewoner,", addressee_ids=ids(EVA))
    assert kept_by(letter, Choices(person_ids=ids(EVA)), nobody) == "person"
    assert kept_by(letter, Choices(person_ids=ids(JAN)), nobody) == ""


def test_a_person_named_in_the_letter_counts_without_a_link() -> None:
    letter = facts("Geachte heer J. de Vries", addressee_ids=ids(EVA))
    assert kept_by(letter, Choices(person_ids=ids(JAN)), lambda: ids(JAN)) == "person"
    assert kept_by(letter, Choices(person_ids=ids(JAN)), lambda: ids(ROOS)) == ""


def test_the_first_reason_in_the_fixed_order_is_given() -> None:
    letter = facts(
        "Vattenfall\nHet ziekenhuis, de gerechtsdeurwaarder en de politierechter",
        from_scan_folder=True,
        addressee_ids=ids(ALONE),
    )
    every = frozenset({"health", "debt", "justice"})
    person_ids, senders = ids(ALONE), ("Vattenfall",)
    in_order = [
        ("person", Choices(person_ids, senders, every, scan_folder=True)),
        ("sender", Choices(senders=senders, subjects=every, scan_folder=True)),
        ("subject_health", Choices(subjects=every, scan_folder=True)),
        ("subject_debt", Choices(subjects=every - {"health"}, scan_folder=True)),
        ("subject_justice", Choices(subjects=frozenset({"justice"}), scan_folder=True)),
        ("scan_folder", Choices(scan_folder=True)),
    ]
    for reason, choices in in_order:
        assert kept_by(letter, choices, nobody) == reason


@pytest.mark.parametrize(
    "choices",
    [
        Choices(person_ids=ids(ROOS)),
        Choices(senders=("Eneco",)),
        Choices(subjects=frozenset({"debt", "justice"})),
    ],
)
def test_a_choice_that_does_not_hold_keeps_nothing(choices: Choices) -> None:
    assert kept_by(FACTS, choices, nobody) == ""


def test_the_scan_folder_counts_only_for_a_letter_from_it() -> None:
    assert kept_by(facts("Vattenfall"), Choices(scan_folder=True), explodes) == ""


def test_no_choices_look_at_nothing() -> None:
    assert kept_by(FACTS, Choices(), explodes) == ""


def test_no_name_or_text_stands_in_a_repr() -> None:
    shown = repr(FACTS) + repr(Choices(senders=("Vattenfall",)))
    assert "Vattenfall" not in shown
    assert "Bakker" not in shown


def _seconds(run: Callable[[], object]) -> float:
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        run()
        best = min(best, time.perf_counter() - start)
    return best


@pytest.mark.parametrize(
    "unit",
    [
        "J. de Vries ",
        "de Vries, ",
        "J.",
        "j.",
        "Mei ",
        "12-Mei-",
        "r o o s R o o s ",
        "d e v r i e ",
        "Bakker-",
        "Vries, J. ",
        "J. en ",
        "J. de Vries en ",
        "de Vries J. en E. ",
        "v.d. ",
    ],
)
def test_no_unit_makes_a_long_letter_slow(unit: str) -> None:
    # Four times the text: about 4 when linear, about 16 when not.
    persons = [JAN, EVA, ALONE, MEI, ROOS]
    short, long = unit * 1_000, unit * 4_000
    assert _seconds(lambda: named_persons(long, persons)) < 8 * _seconds(
        lambda: named_persons(short, persons)
    )
