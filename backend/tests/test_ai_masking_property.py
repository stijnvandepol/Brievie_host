"""What leaves passes the guard: `guard_scan(mask_text(x)) == 0` for generated letters.

Seeded, so a failure repeats. The fragments hold the shapes the masker and the guard read
apart (two-letter names, halves of double names, names written surname first, dates of
birth across lines and words, street words before dates, digit groups beside dates, OCR's
letters for digits) and ordinary words that look like them. Pure: no database.
"""

import itertools
import random
import re
import uuid

import pytest

from apps.pipeline.masking import (
    Category,
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    Preset,
    guard_scan,
    mask_text,
)


def _person(number: int, name: str, *variants: str) -> KnownPerson:
    return KnownPerson(uuid.UUID(int=number), name, variants)


KNOWN = KnownEntities(
    persons=(
        _person(101, "Jo Jansen"),
        _person(102, "Mei Li"),
        _person(104, "Ed Ng"),
        _person(105, "Anne-Marie van den Berg-Jansen"),
        _person(107, "Jan de Vries"),
        _person(108, "Sanne Bakker"),
        _person(109, "Daan Verbeek", "D. Verbeek"),
        _person(110, "Wil van 't Hof"),
    ),
    addresses=("Kerkstraat 12, 3511 AB Utrecht",),
    ibans=("NL91ABNA0417164300",),
    customer_numbers=("KL-48213",),
    sender_names=("Belastingdienst", "Gemeente Utrecht", "Jansen & Zn B.V."),
)
NAMES, ADDRESSES, CONTACT, NUMBERS = (
    Category.NAMES,
    Category.ADDRESSES,
    Category.CONTACT,
    Category.NUMBERS,
)

# Ordinary text (some of it looks like a name and is masked): it may never stop a letter.
PLAIN = (
    "Ad hoc", "Li-ion", "An", "De", "Berg", "Den Haag", "Uiterlijk 31 december 2026",
    "Ma t/m vr 9-17 uur", "Do 12 maart", "Datum: 12-08-2026", "Betaal € 80 vóór 1-2-2027.",
    "\t", "Berg uw fiets op.", "Berg en Dal", "Beste allen\nMa 12 jan",
    "Seizoen 2026-2027 (12 lessen)", "Termijn 2025\N{EN DASH}2026 (12 maanden), totaal 123",
    "Kerstmarkt 14 december", "Gerechtshof 3 juni", "Zitting Gerechtshof 12-03-2026 om 10 uur",
    "Betaal via de betaalweg 12-08-2026 uiterlijk.", "Ok.", "Tekst,", "Dank.",
    "Gemeente Utrecht", "Belastingdienst", "Uw kind is geboren. Betaal vóór 12-08-2026.",
    "Wijkpark 3 mei", "Kerkweg 3 mei 2027", "Jansens", "Ng", "Jo",
    "jan t/m dec", "Openingstijden wil t/m", "het hof van jan", "wil t.a.v. de",
)  # fmt: skip
# Text with a value to hide: (fragment, the value, its category; None for the BSN).
SECRET: tuple[tuple[str, str, Category | None], ...] = (
    ("Beste Jo,", "Jo", NAMES),
    ("Geachte heer Ng,", "Ng", NAMES),
    ("Geachte mevrouw Li,", "Li", NAMES),
    ("Hoi Jo", "Jo", NAMES),
    ("Ok. Hoi Jo,", "Jo", NAMES),
    ("mevrouw Jansen", "Jansen", NAMES),
    ("A.M. van den Berg", "Berg", NAMES),
    ("Beste Sanne, Ed en Jo,", "Ed", NAMES),
    ("Dank. Beste Mei en Jo,", "Jo", NAMES),
    ("Aan: Jo", "Jo", NAMES),
    ("Ng, E.", "Ng", NAMES),
    ("Ng, E-mail: x", "Ng", NAMES),
    ("in Ng, A-weg", "Ng", NAMES),
    ("Beste Ed (Ng),", "Ng", NAMES),
    ("Li, M.", "Li", NAMES),
    ("Li, Mei", "Li", NAMES),
    ("van bakker, sanne naar elders", "sanne", NAMES),
    ("van sanne, bakker naar elders", "sanne", NAMES),
    ("vries, jan de", "vries", NAMES),
    ("li; mei", "li", NAMES),
    ("jan, de vries", "jan", NAMES),
    ("bakker sanne", "sanne", NAMES),
    ("bakker / sanne", "bakker", NAMES),
    ("1 mei, li", "li", NAMES),
    ("De heer E Ng", "Ng", NAMES),
    ("Beste Marie,", "Marie", NAMES),
    ("Lieve Mei en Jo, Li", "Mei", NAMES),
    ("dhr. E. Ng", "Ng", NAMES),
    ("Wij spraken Berg gisteren.", "Berg", NAMES),
    ("BAKKER, S.", "BAKKER", NAMES),
    ("D. Verbeek", "Verbeek", NAMES),
    ("Met vriendelijke groet,\nJo Jansen", "Jansen", NAMES),
    ("Geboortedatum:\n12-08-1984", "1984", NAMES),
    ("geb\n12-08-1984", "1984", NAMES),
    ("Geboren te Utrecht\nop 12-08-1984", "1984", NAMES),
    ("geboren\nop 3 mei 1980", "1980", NAMES),
    ("geboren te Kinderziekenhuisafdelingenzorg 12-08-1984", "1984", NAMES),
    ("Geboren te Ἀθήνα op 12-08-1984", "1984", NAMES),
    ("Geboren te Den Haag op 12-08-1984", "1984", NAMES),
    ("Geboren te 's-Hertogenbosch op 12-08-1984", "1984", NAMES),
    ("Geboren te Alphen a/d Rijn op 12-08-1984", "1984", NAMES),
    ("geboortedatum 12 - 08 - 1984", "1984", NAMES),
    ("Geboortedatum:\n\n12-08-1984", "1984", NAMES),
    ("Geb. 12 aug. 1984", "1984", NAMES),
    ("Kerkstraat 12", "Kerkstraat", ADDRESSES),
    ("3511 AB Utrecht", "3511", ADDRESSES),
    ("3511 AB Utrecht Kerkweg 12", "Kerkweg", ADDRESSES),
    ("Dorpsstraat 14 december verhuisd", "Dorpsstraat", ADDRESSES),
    ("Tel. (030) 123 45 67", "123 45 67", CONTACT),
    ("06-12345678", "12345678", CONTACT),
    ("Ed Ng\n06 12 34 56 78", "34 56 78", CONTACT),
    ("j.de.vries@example.nl", "example", CONTACT),
    ("+31 (0)6 1234 5678", "1234 5678", CONTACT),
    ("IBAN NL91 ABNA 0417 1643 00", "0417", NUMBERS),
    ("nl91abna0417164300", "0417164300", NUMBERS),
    ("Factuur F-2026-118804", "118804", NUMBERS),
    ("Uw kenmerk: KL-48213", "48213", NUMBERS),
    ("BSN 123456782", "123456782", None),
)
POLICIES = [
    MaskPolicy(preset, frozenset(categories))
    for preset in (Preset.MASKED, Preset.STRICT)
    for size in range(1, len(Category) + 1)
    for categories in itertools.combinations(Category, size)
]
_LETTERS = 3000


def _letters(seed: int) -> list[tuple[str, MaskPolicy]]:
    rng = random.Random(seed)  # noqa: S311 - test data, not a secret
    letters: list[tuple[str, MaskPolicy]] = []
    for _ in range(_LETTERS):
        text = ""
        for _ in range(rng.randint(1, 4)):
            piece = rng.choice(PLAIN) if rng.random() < 0.4 else rng.choice(SECRET)[0]
            text += (rng.choice((" ", "\n", ". ")) if text else "") + piece
        letters.append((text, rng.choice(POLICIES)))
    return letters


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_generated_letter_never_stops_at_the_guard(seed: int) -> None:
    stopped = [
        (text, policy)
        for text, policy in _letters(seed)
        if guard_scan(mask_text(text, KNOWN, policy).text, KNOWN, policy).total
    ]

    assert stopped == []


@pytest.mark.parametrize(("fragment", "value", "category"), SECRET)
def test_each_value_is_gone_under_every_choice_that_masks_it(
    fragment: str, value: str, category: Category | None
) -> None:
    for policy in POLICIES:
        if category is not None and not policy.masks(category):
            continue
        masked = mask_text(fragment, KNOWN, policy).text
        assert guard_scan(masked, KNOWN, policy).total == 0
        assert re.search(rf"(?<!\w){re.escape(value)}(?!\w)", masked) is None, (policy, masked)
