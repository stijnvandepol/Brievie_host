"""The quality check of the AI privacy design: recall per category on synthetic letters,
dates and amounts untouched, the guard silent on the masker's output, the speed bound,
and the package's purity."""

import ast
import json
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import pytest

from apps.common.payment_ids import iban_spans
from apps.common.privacy import passes_elfproef
from apps.pipeline.masking import (
    ALL_CATEGORIES,
    Category,
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    Preset,
    guard_scan,
    mask_text,
    restore,
)
from tests.ai_masking_support import LETTERS, Letter

MASKED = MaskPolicy()
STRICT = MaskPolicy(Preset.STRICT)
IDS = [letter.id for letter in LETTERS]
PACKAGE = Path(__file__).resolve().parent.parent / "apps" / "pipeline" / "masking"


_TOKEN = re.compile(r"[0-9A-Za-z\u00c0-\u024f]+")
# Words too common to tell anything when they survive alone.
_PARTICLES = frozenset({"van", "de", "der", "den", "het", "ter", "ten", "te"})


def _tokens(text: str) -> set[str]:
    return {token.casefold() for token in _TOKEN.findall(text)}


def _fragments_left(values: list[str], original: str, masked: str) -> list[tuple[str, str]]:
    """Every piece of a planted value that survives masking: each letter-and-digit token
    of two characters or more ("Jansen" of "A. Jansen-Bos", "0417" of a split IBAN) that
    is in the masked text, unless the letter also prints that token outside the planted
    values (the sender's "Stroomlijn" beside "service@stroomlijn.example.nl")."""
    background = original
    for value in sorted(values, key=len, reverse=True):
        background = background.replace(value, " ")
    elsewhere = _tokens(background)
    present = _tokens(masked)
    return [
        (value, token)
        for value in values
        for token in _TOKEN.findall(value)
        if len(token) >= 2
        and token.casefold() not in _PARTICLES
        and token.casefold() in present
        and token.casefold() not in elsewhere
    ]


# --- The fixture itself --------------------------------------------------------------------


def test_the_fixture_covers_the_letters_the_design_names() -> None:
    kinds = {letter.kind for letter in LETTERS}

    assert len(LETTERS) >= 15
    assert len(set(IDS)) == len(IDS)
    for kind in (
        "energie", "gemeente aanslag", "Belastingdienst", "zorgverzekeraar", "ziekenhuis",
        "bank", "deurwaarder", "school", "werkgever", "verhuurder", "CJIB boete", "telecom",
        "verzekering", "notaris", "huisarts",
    ):  # fmt: skip
        assert kind in kinds
    assert sum(letter.ocr_noise for letter in LETTERS) >= 3


def test_the_fixture_holds_only_fake_contact_data() -> None:
    for letter in LETTERS:
        for domain in re.findall(r"@([A-Za-z0-9.-]+[A-Za-z])", letter.text):
            assert domain.endswith("example.nl"), (letter.id, domain)


def test_no_planted_number_is_a_bsn_by_accident() -> None:
    for letter in LETTERS:
        bsns = set(letter.planted.get("bsn", []))
        for value in letter.planted["numbers"]:
            for digits in re.findall(r"(?<!\d)\d{9}(?!\d)", value):
                assert not passes_elfproef(digits) or digits in bsns, (letter.id, value)


def test_every_planted_iban_that_looks_valid_is_valid() -> None:
    for letter in LETTERS:
        found = {iban for _, _, iban in iban_spans(letter.text)}
        for value in letter.planted["numbers"]:
            squeezed = value.replace(" ", "")
            if re.fullmatch(r"NL\d{2}[A-Z]{4}\d{10}", squeezed) and letter.id != "bank_ocr":
                assert squeezed in found, (letter.id, value)


# --- Recall --------------------------------------------------------------------------------


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_every_planted_value_is_masked(letter: Letter, policy: MaskPolicy) -> None:
    result = mask_text(letter.text, letter.known, policy)
    planted = [value for values in letter.planted.values() for value in values]
    if policy.strict:
        planted += letter.strict_only

    for value in planted:
        assert value not in result.text, value
    assert _fragments_left(planted, letter.text, result.text) == []


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("category", sorted(Category))
def test_one_category_on_masks_that_category(letter: Letter, category: Category) -> None:
    policy = MaskPolicy(Preset.MASKED, frozenset({category}))

    result = mask_text(letter.text, letter.known, policy)
    planted = letter.planted[category.value]

    for value in planted:
        assert value not in result.text, value
    assert _fragments_left(planted, letter.text, result.text) == []


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_strict_masks_more_than_masked(letter: Letter) -> None:
    masked = mask_text(letter.text, letter.known, MASKED).text
    strict = mask_text(letter.text, letter.known, STRICT).text

    for value in letter.strict_only:
        assert value in masked
        assert value not in strict
    assert _fragments_left(letter.strict_only, letter.text, strict) == []


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_the_counts_follow_the_planted_values(letter: Letter) -> None:
    counts = mask_text(letter.text, letter.known, MASKED).counts

    for category in Category:
        if letter.planted[category.value]:
            assert getattr(counts, category.value) > 0, category
    assert counts.bsn == len(letter.planted.get("bsn", []))


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_only_the_bsn_is_masked_under_bsn_only(letter: Letter) -> None:
    result = mask_text(letter.text, letter.known, MaskPolicy.bsn_only())

    assert result.counts.total == result.counts.bsn
    assert len(result.tag_map) == 0


# --- Dates and amounts, the guard, the way back ------------------------------------------


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_dates_and_amounts_survive(letter: Letter, policy: MaskPolicy) -> None:
    result = mask_text(letter.text, letter.known, policy)

    for value in letter.must_survive:
        assert value in result.text, value


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_the_guard_passes_the_masked_letter(letter: Letter, policy: MaskPolicy) -> None:
    result = mask_text(letter.text, letter.known, policy)

    assert guard_scan(result.text, letter.known, policy).total == 0


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_the_guard_stops_the_unmasked_letter(letter: Letter) -> None:
    assert guard_scan(letter.text, letter.known, MASKED).total > 0


@pytest.mark.parametrize("letter", LETTERS, ids=IDS)
def test_each_tag_restores_to_a_form_the_letter_prints(letter: Letter) -> None:
    result = mask_text(letter.text, letter.known, STRICT)
    source = " ".join(result.tag_map.source.split()).casefold()

    for tag in result.tag_map.tags():
        restored = restore(tag, result.tag_map)
        assert restored is not None
        assert " ".join(restored.split()).casefold() in source, tag
    assert restore(result.text, result.tag_map) is not None


# --- Speed: linear, no catastrophic pattern ------------------------------------------------

# Generous: CI runs with coverage on shared runners. A quadratic pattern on 30,000
# characters takes minutes, not seconds.
_BOUND_SECONDS = 10.0
_KNOWN_MANY = KnownEntities(
    persons=tuple(
        KnownPerson(
            uuid.UUID(int=index + 1),
            f"Persoon{index} van Achternaam{index}",
            (f"P. Achternaam{index}",),
        )
        for index in range(50)
    ),
    customer_numbers=tuple(str(10_000_000 + index) for index in range(50)),
    ibans=("NL91ABNA0417164300",),
)
_UNITS = {
    "digits": "0612345678 ",
    "zeros": "0",
    "at_signs": "a.a.a@",
    "brackets": "[",
    "half_tags": "[PERSOON_",
    "groups": "1234 ",
    "iban_starts": "NL91 ",
    "titles": "dhr. ",
    "keywords": "kenmerk ",
    "birth_words": "geb. ",
    "salutations": "Beste Jan ",
    "capitals": "DHR. P. SMIT ",
    "surname_first": "Bakker, ",
    "split_ibans": "NL91 ABNA\n",
    "phones": "(06) 1234 ",
    "lower_postcodes": "1234 ab ",
    "long_runs": "1 2 3 4 5 6 7 8 9 ",
    "amounts": "1250 euro ",
    "account_words": "rekeningnummer ",
    "initials": "J.",
    "postcodes": "1234 AB\n",
    "spaced_out": "a b c d ",
    "spaced_words": "l i j s t  1 7  ",
    "ocr_digits": "l7O0 ",
    "greeting_lines": "\nBeste jan en ",
}


def _sized(unit: str, size: int) -> str:
    return (unit * (size // len(unit) + 1))[:size]


def _seconds(text: str, policy: MaskPolicy) -> float:
    start = time.perf_counter()
    result = mask_text(text, _KNOWN_MANY, policy)
    guard_scan(result.text, _KNOWN_MANY, policy)
    return time.perf_counter() - start


def test_a_long_letter_is_masked_in_linear_time() -> None:
    letters = "\n\f".join(letter.text for letter in LETTERS)
    text = _sized(letters, 30_000)

    once = _seconds(text, STRICT)
    twice = _seconds(_sized(letters, 60_000), STRICT)

    assert once < _BOUND_SECONDS
    assert twice < max(4 * once, 1.0)


@pytest.mark.parametrize("unit", list(_UNITS.values()), ids=list(_UNITS))
def test_no_input_makes_the_masker_slow(unit: str) -> None:
    assert _seconds(_sized(unit, 30_000), STRICT) < _BOUND_SECONDS


# --- Purity ----------------------------------------------------------------------------------

_STDLIB = {
    "bisect",
    "collections",
    "dataclasses",
    "enum",
    "itertools",
    "re",
    "types",
    "typing",
    "uuid",
}
_PURE_APPS = {
    "apps.common.payment_ids",
    "apps.common.privacy",
    "apps.common.text",
    "apps.pipeline.choices",
}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def test_the_masking_package_is_pure() -> None:
    files = sorted(PACKAGE.glob("*.py"))
    assert files

    for path in files:
        for module in _imports(path):
            allowed = (
                module.split(".")[0] in _STDLIB
                or module in _PURE_APPS
                or module.startswith("apps.pipeline.masking")
            )
            assert allowed, (path.name, module)


def test_the_categories_are_the_designs_four() -> None:
    assert {category.value for category in ALL_CATEGORIES} == {
        "names", "addresses", "contact", "numbers",
    }  # fmt: skip


# --- One principle over every input: the guard never blocks what the masker sends -------
# The guard is strict and fails closed; the masker masks everything the guard would flag
# (over-masking costs little, a block costs the AI for the whole letter). Each input of
# the reviews' probes, with the values in it that must not survive.

PROBE_KNOWN = KnownEntities(
    persons=tuple(
        KnownPerson(uuid.UUID(int=index + 1), name, variants)
        for index, (name, variants) in enumerate(
            [
                ("Jan de Vries", ()),
                ("Anna Jansen", ("Anna Jansen-Bos",)),
                ("Pieter Bakker", ()),
                ("Jan de Groot", ()),
                ("Kees Bos", ()),
                ("Roos van Dijk", ()),
                ("Piet de Jong", ()),
                ("Kees de Boer", ()),
                ("Sanne Visser", ()),
                ("Tom van den Berg", ()),
                ("Sanne Verbeek", ("S. Verbeek",)),
                ("Daan Verbeek", ()),
            ]
        )
    ),
    ibans=("NL91ABNA0417164300",),
    customer_numbers=("778899001",),
    addresses=("Kerkstraat 12, 1234 AB Utrecht",),
    sender_names=("Stroomlijn Energie B.V.",),
)


def production_known(known: KnownEntities) -> KnownEntities:
    """What `apps.pipeline.outgoing.known_entities` gives the masker: persons (with their
    role) and senders only. Brievie stores no address, IBAN or customer number, so the
    masker must find those in the letter itself."""
    return KnownEntities(persons=known.persons, sender_names=known.sender_names)


PROBES: list[tuple[str, tuple[str, ...]]] = [
    ("DE HEER J DE VRIES\nKERKSTRAAT 12", ("VRIES", "KERKSTRAAT 12")),
    ("Dhr J de Vries", ("Vries",)),
    ("T.a.v. dhr. J de Vries", ("Vries",)),
    ("Geachte heer De Vries,", ("Vries",)),
    ("Jan de Vr-\nies", ("Vr-",)),  # a name broken off at a line end
    ("D E   V R I E S", ("V R I E S",)),
    ("A. Jansen-Bos", ("Jansen",)),
    ("IBAN: NL91 ABNA\n0417 1643 00", ("0417",)),
    ("Rekeningnummer NL91ABNA\n0417164300", ("0417164300",)),
    ("IBAN NL91 ABNA 0417 1643 01", ("0417",)),
    ("iban nl91 abna 0417 1643 00", ("0417",)),
    ("IBAN: NL91-ABNA-0417-1643-00", ("0417",)),
    ("Tel: 06-12-34-56-78", ("06-12",)),
    ("Tel: (06) 12345678", ("12345678",)),
    ("Tel: (030) 123 45 67", ("123 45",)),
    ("Tel: 06.12.34.56.78", ("06.12",)),
    ("Tel: 06\u201312345678", ("12345678",)),
    ("Tel: +31 (0)6 1234 5678", ("1234 5678",)),
    ("Tel: 030-1234567,06-12345678", ("1234567", "12345678")),
    ("bel 020 123 45 67 Meijer", ("123 45",)),
    ("Tel 06\t12345678", ("12345678",)),
    ("Tel 06\u202f12345678", ("12345678",)),
    ("Tel 06-\n12345678", ("12345678",)),
    ("Tel 06\n1234 5678", ("1234 5678",)),
    ("Tel 06 -- 12345678", ()),
    ("Tel 06 . 12 . 34 . 56 . 78", ()),
    ("Tel 0612345678/0687654321", ("0612345678", "0687654321")),
    ("06 12345678 3 mei 06 87654321", ("12345678", "87654321")),
    ("Tel: 010.12.03.2026", ("010.12",)),
    ("Bel \uff10\uff16\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18", ()),
    ("mail j.devries+post@mail.example.nl of jan.12-03-1980@gmail.com", ("devries", "1980")),
    ("mail: jan.devries @ gmail.com", ("devries",)),
    ("mail jan@ gmail.com", ("gmail",)),
    ("mail jan @gmail.com", ("gmail",)),
    ("mail jan(at)gmail.com", ()),
    ("jan@gmail .com", ("jan@gmail",)),
    ("Postcode 1234 ab Utrecht", ("1234 ab",)),
    ("Postcode 1234  AB Utrecht", ("1234  AB",)),
    ("Kerkstraat 12 III\n3511 AB Utrecht", ("3511 AB",)),
    ("Kerkstraat 12-3hg\n1012 AB Amsterdam", ("1012 AB",)),
    ("Lange Nieuwstraat 112bis\n3512 PN UTRECHT", ("112bis", "3512 PN")),
    ("Mw. J. Jansen\nDorpsweg 4\n3512PN Utrecht", ("Jansen", "3512PN")),
    ("Kerkstraat 12\n3511 ab", ("3511 ab",)),
    ("Wij leveren aan de Kerkstraat 12 in Utrecht.", ("Kerkstraat 12",)),
    ("Klantnummer 778 899 001", ("899",)),
    ("Klantnr 778-899-001 en 7788 99001", ("899", "99001")),
    ("Kenteken: 12-ABC-3, ook 1-ABC-23 en AB-123-C", ("12-ABC-3", "AB-123-C")),
    ("KvK 12345678 btw NL123456789B01", ("12345678", "123456789")),
    ("Betaal EUR 1.250,- voor 1 jan 2027 met kenmerk 1234 5678 9012 3456", ("9012",)),
    ("J. Bakker", ("Bakker",)),
    ("J Bakker", ("Bakker",)),
    ("P BAKKER", ("BAKKER",)),
    ("BAKKER, P.", ("BAKKER",)),
    ("Bakker, Pieter", ("Bakker", "Pieter")),
    ("Pieter\nBakker", ("Pieter", "Bakker")),
    ("Beste Pieter,", ("Pieter",)),
    ("Hallo  Pieter", ("Pieter",)),
    ("De Vries\nKerkstraat 1", ("Vries",)),
    ("dhr. J.P. de Vries", ("Vries",)),
    ("Pieters fiets", ()),
    ("JANSEN-\nBOS, A.", ()),
    ("Een jong gezin met een boer als buurman, de visser en de berg op.", ()),
    ("Er staat een groot bedrag open bij het waterschap voor de dijk.", ()),
    ("Wandeling door het bos. Het waterschap onderhoudt de dijk.", ()),
    ("Geachte heer bakker, t.a.v. j. de groot", ("bakker", "groot")),
    ("Ordercode WEBSHOP123456789 is verzonden.", ("123456789",)),
    ("Dosering 2500 mg per dag, perceel van 1000 ha.", ()),
    ("Neem 1000 mg Paracetamol. In 2026 ma-vr open. Sinds 2024 je abonnement.", ()),
    ("Tot 2026 bv, 1200 vs 1300, 3511 Ab Utrecht", ("3511 Ab",)),
    ("Sinds 2020 NL-breed geregeld.", ()),
    ("Artikel EAN 8712345678906, prijs € 12,50.", ("8712345678906",)),
    ("Zaaknummer Z/26/123456 en registratie 2026-000123456", ("123456",)),
    ("Periode 01-01-2026 t/m 31-12-2026 1.234.567 kWh", ()),
    ("Bedrag: 1 250,00 EUR en 1.250.000 euro", ()),
    ("1.\n2.\n3.\n4.\n5.\n6.\n7.\n8.\n9.\n10.", ()),
    ("Geboren op 3 mei 2020. Betaal voor 1 juni 2026.", ("3 mei 2020",)),
    ("Bel Jan 0612345678, betaal voor 1 Jan 2027.", ("0612345678",)),
    # The container test of 21-12 (main f4b8c9c): what went out there.
    (
        "Lijsterbeslaan 17\n3571 KB Utrecht\n\nWij sluiten de aansluiting op Lijsterbeslaan 17.",
        ("Lijsterbeslaan",),
    ),
    ("Uw nieuwe adres is Merelstraat 4-bis.", ("Merelstraat", "4-bis")),
    ("Lange Nieuwstraat 112bis, lijsterbeslaan 17a en Dorpsweg 112-2.", ("Nieuwstraat", "lijster")),
    ("Beste daan,", ("daan",)),
    ("Verbeeks auto staat fout.", ("Verbeek",)),
    ("Klant: VerbeekS (account).", ("VerbeekS",)),
    ("naar 3571kb utrecht", ("3571kb",)),
    ("kenteken 34-klt-8 is van u.", ("34-klt-8",)),
    ("Mail sanne&#64;example.nl", ("sanne", "example")),
    ("mail sanne [at] example.nl of sanne(at)example.nl", ("sanne", "example")),
    ("Stroomlijn Energie BV stuurt u dit.", ()),  # the sender: masked under strict
    ("Kijk op www.stroomlijnenergiebv.nl voor meer.", ()),
    ("Op de arbeidsmarkt 2026 en de vordering 12 is open.", ()),
]


@pytest.mark.parametrize("production", [False, True], ids=["known", "production"])
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_the_guard_never_blocks_what_the_masker_sends(policy: MaskPolicy, production: bool) -> None:
    def shaped(known: KnownEntities) -> KnownEntities:
        return production_known(known) if production else known

    inputs = [(letter.text, shaped(letter.known), ()) for letter in LETTERS] + [
        (text, shaped(PROBE_KNOWN), planted) for text, planted in PROBES
    ]
    inputs += [(letter.text, shaped(RETEST_KNOWN), letter.planted) for letter in RETEST]
    blocked, left = [], []
    for text, known, planted in inputs:
        result = mask_text(text, known, policy)
        if guard_scan(result.text, known, policy).total:
            blocked.append(text)
        left += [(text, value) for value in planted if value in result.text]

    assert blocked == []
    assert left == []


@pytest.mark.parametrize(("text", "planted"), PROBES, ids=range(len(PROBES)))
def test_every_planted_probe_value_is_masked(text: str, planted: tuple[str, ...]) -> None:
    for policy in (MASKED, STRICT):
        for known in (PROBE_KNOWN, production_known(PROBE_KNOWN)):
            masked_text = mask_text(text, known, policy).text

            assert [value for value in planted if value in masked_text] == []


@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_production_knows_no_address_and_still_masks_every_planted_value(
    policy: MaskPolicy,
) -> None:
    # The fixture's known addresses, IBANs and customer numbers never reach the masker in
    # production: every planted value must be found in the letter itself, at every place
    # the letter writes it ("Lijsterbeslaan 17" in the address block and in a sentence).
    left = []
    for letter in LETTERS:
        known = production_known(letter.known)
        result = mask_text(letter.text, known, policy)
        left += [
            (letter.id, value)
            for values in letter.planted.values()
            for value in values
            if value in result.text
        ]
        assert guard_scan(result.text, known, policy).total == 0, letter.id

    assert left == []


# --- The letters of the container retest (21-12): OCR, tables, salutations ------------------

_RETEST_DATA = json.loads(
    (Path(__file__).parent / "fixtures" / "ai_privacy_retest_letters.json").read_text(
        encoding="utf-8"
    )
)
RETEST_KNOWN = KnownEntities(
    persons=tuple(
        KnownPerson(uuid.UUID(int=1000 + index), person["display_name"], tuple(person["variants"]))
        for index, person in enumerate(_RETEST_DATA["persons"])
    ),
    sender_names=tuple(_RETEST_DATA["sender_names"]),
)


@dataclass(frozen=True)
class RetestLetter:
    id: str
    text: str
    planted: tuple[str, ...]
    must_survive: tuple[str, ...]


RETEST = [
    RetestLetter(
        item["id"],
        item["text"],
        tuple(value for values in item["planted"].values() for value in values),
        tuple(item["must_survive"]),
    )
    for item in _RETEST_DATA["letters"]
]


@pytest.mark.parametrize("letter", RETEST, ids=[letter.id for letter in RETEST])
@pytest.mark.parametrize("policy", [MASKED, STRICT], ids=["masked", "strict"])
def test_a_retest_letter_leaves_nothing_planted(letter: RetestLetter, policy: MaskPolicy) -> None:
    # Production's dictionary: persons and senders only (`known_entities`).
    result = mask_text(letter.text, RETEST_KNOWN, policy)

    assert [value for value in letter.planted if value in result.text] == []
    assert [value for value in letter.must_survive if value not in result.text] == []
    assert guard_scan(result.text, RETEST_KNOWN, policy).total == 0
    assert guard_scan(letter.text, RETEST_KNOWN, policy).total > 0
