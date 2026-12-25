"""Whether a Dutch letter is about health, debts or justice: pure, no database, no AI.

A letter is recognised by its words. The lists below are written as people read them,
because the page "AI en privacy" shows them. An entry has one of three forms:

- a word (`CAK`): that whole word;
- a stem (`psychiat…`): every word that starts with it;
- a phrase (`officier van justitie`): those words side by side, the last one possibly a
  stem.

An entry of `strong` is enough on its own. An entry of `weak` stands in ordinary letters
too (the "rechtbank" of every appeal clause) and counts only beside another entry of the
same subject. A phrase of `everyday` is taken out of the text before that subject is
looked for: "een incassobureau" is the threat on an unpaid invoice, "het incassobureau"
is not.

The lists catch rather than spare: a letter kept home by mistake costs a summary, a
missed one goes to a service. Raise `SUBJECTS_VERSION` when a list changes.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final

from apps.common.text import normalise

SUBJECTS: Final[tuple[str, ...]] = ("health", "debt", "justice")
SUBJECTS_VERSION: Final[int] = 1

_STEM = "…"


@dataclass(frozen=True)
class _Words:
    strong: tuple[str, ...]
    weak: tuple[str, ...]
    everyday: tuple[str, ...]


_HEALTH = _Words(
    strong=(
        # Places and organisations.
        "academisch ziekenhuis",
        "arbodienst…",
        "CAK",
        "CIZ",
        "gezondheidscentrum",
        "GGZ",
        "huisartsenpraktijk…",
        "polikliniek…",
        "poliklinisch…",
        "revalid…",
        "spoedeisende hulp",
        "spoedpost",
        "streekziekenhuis",
        "thuiszorg…",
        "verpleeghuis…",
        "verslavingskliniek",
        "ziekenhuis…",
        "ziekenhuizen",
        # People who treat, and their fields.
        "allergoloog",
        "anesthesi…",
        "bedrijfsarts…",
        "behandelaar…",
        "cardiolo…",
        "chirurg…",
        "dermatolo…",
        "endocrinolo…",
        "ergotherap…",
        "fysiotherap…",
        "geriat…",
        "gynaecolo…",
        "hematolo…",
        "huidarts…",
        "interne geneeskunde",
        "internist…",
        "jeugdarts…",
        "je huisarts",
        "jouw huisarts",
        "kaakchirurg…",
        "keel-, neus- en oorheelkunde",
        "kinderarts…",
        "KNO",
        "logoped…",
        "longarts…",
        "longgeneeskunde",
        "maag-, darm- en leverziekten",
        "MDL",
        "medisch specialist…",
        "mondhygiënist…",
        "nefrolo…",
        "neurochirurg…",
        "neurolo…",
        "oefentherap…",
        "oncolo…",
        "oogarts…",
        "oogheelkund…",
        "orthodont…",
        "orthoped…",
        "patholo…",
        "patiënt…",
        "plastisch chirurg…",
        "podotherap…",
        "praktijkondersteuner",
        "psychiat…",
        "psycholo…",
        "psychotherap…",
        "radiolo…",
        "radiotherap…",
        "regiebehandelaar",
        "reumatolo…",
        "schoolarts",
        "tandarts…",
        "traumatolo…",
        "urolo…",
        "uw huisarts",
        "verloskund…",
        "verpleegkundig…",
        "verzekeringsarts…",
        "wijkverpleeg…",
        "wijkverpleging",
        # Care that somebody gets.
        "afspraak bij de huisarts",
        "behandelovereenkomst…",
        "behandelplan…",
        "behandelvoorstel…",
        "geneesmiddel…",
        "gehoorapparaat",
        "herhaalmedicatie",
        "herhaalrecept…",
        "hoortoestel…",
        "IVA-uitkering",
        "jeugdhulp…",
        "jeugdzorg…",
        "kraamzorg…",
        "langdurige zorg",
        "medicatie…",
        "medicijn…",
        "persoonsgebonden budget",
        "pgb",
        "rolstoel…",
        "verplicht eigen risico",
        "verwijsbrief…",
        "Wajong…",
        "WAO-uitkering",
        "WIA-aanvraag",
        "WIA-beoordeling",
        "WIA-uitkering",
        "Wmo",
        "ziekmelding…",
        "Ziektewet-uitkering",
        "zorgnota…",
        "zorgplan…",
        # Examinations and procedures.
        "bestraling…",
        "bevolkingsonderzoek…",
        "bloed prikken",
        "bloedafname",
        "bloeddruk…",
        "bloedonderzoek…",
        "bloedprikken",
        "bloedsuiker…",
        "chemotherap…",
        "coronaprik",
        "CT-scan",
        "darmonderzoek",
        "echografie…",
        "gebitsprothese",
        "griepprik…",
        "griepvaccinatie",
        "heupoperatie",
        "knieoperatie",
        "kunstgebit",
        "mammografie…",
        "MRI",
        "narcose",
        "rijksvaccinatieprogramma",
        "röntgen…",
        "staaroperatie",
        "uitstrijkje",
        "wortelkanaalbehandeling",
        # Illnesses and conditions.
        "abortus…",
        "ADHD",
        "alzheimer…",
        "angststoornis…",
        "astma…",
        "autis…",
        "baarmoederhalskanker",
        "beroerte",
        "borstkanker",
        "burn-out",
        "burnout",
        "COPD",
        "darmkanker",
        "dement…",
        "depressie…",
        "diabet…",
        "eetstoornis…",
        "epilep…",
        "gediagnosticeerd",
        "gedragstherap…",
        "gezondheidsklachten",
        "hartfalen",
        "hartinfarct",
        "hartritmestoornis…",
        "herseninfarct",
        "hiv",
        "huidkanker",
        "kanker",
        "longkanker",
        "parkinson…",
        "persoonlijkheidsstoornis…",
        "prostaatkanker",
        "psychische klachten",
        "psychose…",
        "PTSS",
        "reuma",
        "soa",
        "suïcid…",
        "trombose…",
        "tumor…",
        "uitzaaiing…",
        "verslaving",
        "verslavingszorg",
        "zelfdoding",
        "zwanger…",
    ),
    weak=(
        "apothe…",
        "arbeidsongeschikt…",
        "arts",
        "behandeling…",
        "diagnose…",
        "diëtist…",
        "dokter…",
        "GGD",
        "huisarts…",
        "ingreep",
        "kliniek…",
        "mantelzorg…",
        "medisch…",
        "operatie…",
        "opname",
        "pijn",
        "re-integratie…",
        "spreekuur…",
        "therap…",
        "uitslag…",
        "vaccin…",
        "Wlz",
        "wond…",
        "ziek",
        "ziekteverzuim…",
        "zorginstelling…",
        "zorgkosten",
        "zorgverlener…",
        "zorgverzekeraar…",
    ),
    everyday=(
        "behandeling van uw aanvraag",
        "behandeling van uw bezwaar",
        "behandeling van uw klacht",
        "behandeling van uw verzoek",
        "in behandeling genomen",
        "in behandeling nemen",
    ),
)

_DEBT = _Words(
    strong=(
        "afbetalingsregeling…",
        "akkoord met de betalingsregeling",
        "bankbeslag",
        "beschermingsbewind…",
        "beslag gelegd",
        "beslag leggen",
        "beslaglegging…",
        "beslagvrije voet",
        "betalingsregeling getroffen",
        "betekening van het vonnis",
        "bevestiging betalingsregeling",
        "bevestiging van uw betalingsregeling",
        "bewindvoer…",
        "BKR-registratie",
        "budgetbeheer…",
        "budgetcoach…",
        "derdenbeslag",
        "deurwaarder…",
        "dwangbevel…",
        "executoriaal beslag",
        "executoriale verkoop",
        "faillissement…",
        "gerechtsdeurwaarder…",
        "huisuitzetting",
        "huurachterstand…",
        "huurschuld",
        "incassobureau…",
        "kredietbank",
        "laat beslag",
        "leefgeld…",
        "leggen beslag",
        "loonbeslag…",
        "minnelijk traject",
        "minnelijke regeling",
        "ontruiming van de woning",
        "ontruiming van uw woning",
        "ontruimingsvonnis",
        "problematische schulden",
        "saneringskrediet",
        "schuldbemiddel…",
        "schuldeiser…",
        "schuldenaar…",
        "schuldenbewind",
        "schuldenlast",
        "schuldenvrij",
        "schuldhulp…",
        "schuldregel…",
        "schuldsanering…",
        "uithuiszetting",
        "uw achterstand",
        "uw schulden",
        "verzoek om een betalingsregeling",
        "vroegsignalering",
        "vrij te laten bedrag",
        "wanbetal…",
        "Wsnp",
    ),
    weak=(
        "achterstallig…",
        "achterstand…",
        "beslag",
        "betalingsachterstand…",
        "betalingsproblemen",
        "betalingsregeling…",
        "BKR",
        "geldzorgen",
        "incasso",
        "ontruiming",
        "schuld…",
        "sommatie…",
        "vordering…",
    ),
    everyday=(
        "automatische incasso",
        "bezittingen en schulden",
        # The fines office: justice, not debt.
        "Centraal Justitieel Incassobureau",
        "een incassobureau",
    ),
)

_JUSTICE = _Words(
    strong=(
        "aangifte van bedreiging",
        "aangifte van diefstal",
        "aangifte van een strafbaar feit",
        "aangifte van fraude",
        "aangifte van inbraak",
        "aangifte van mishandeling",
        "aangifte van oplichting",
        "aangifte van vernieling",
        "als verdachte",
        "arrondissementsparket",
        "bekeuring…",
        "benadeelde partij",
        "bureau Halt",
        "celstraf…",
        "Centraal Justitieel Incassobureau",
        "CJIB",
        "contactverbod",
        "dagvaarding…",
        "detentie…",
        "enkelband",
        "gebiedsverbod",
        "gedagvaard",
        "gedetineerde…",
        "geldboete…",
        "gevangenis…",
        "Halt-straf",
        "huis van bewaring",
        "huisverbod",
        "inverzekeringstelling",
        "jeugdreclassering",
        "justitiële documentatie",
        "justitiële inrichting…",
        "kinderrechter",
        "klaagschrift",
        "locatieverbod",
        "meervoudige kamer",
        "officier van justitie",
        "ondertoezichtstelling",
        "openbaar ministerie",
        "openlijke geweldpleging",
        "opsporingsambtena…",
        "paleis van justitie",
        "parketnummer",
        "penitentiair…",
        "politie",
        "politiebureau",
        "politierechter",
        "proces-verbaal",
        "processen-verbaal",
        "procesverbaal",
        "Raad voor de Kinderbescherming",
        "raadsman",
        "raadsvrouw",
        "rechter-commissaris",
        "reclassering…",
        "schadefonds geweldsmisdrijven",
        "slachtofferhulp",
        "snelheidsovertreding…",
        "straatverbod",
        "strafbeschikking…",
        "strafblad",
        "strafrecht…",
        "strafvervolging",
        "strafzaak",
        "strafzaken",
        "taakstraf…",
        "tbs",
        "verkeersboete…",
        "verkeersovertreding…",
        "voorarrest",
        "voorlopige hechtenis",
        "vrijspraak",
        "werkstraf…",
        "wetboek van strafrecht",
    ),
    weak=(
        "advoca…",
        "dader…",
        "dagvaarden",
        "getuige…",
        "Halt",
        "justitie",
        "kantonrechter",
        "misdrijf",
        "officier",
        "parket",
        "rechercheur…",
        "rechtbank…",
        "slachtoffer…",
        "straf",
        "verdachte…",
        "verdenking",
        "verhoor…",
        "veroordel…",
        "vervolging",
        "vonnis…",
        "zitting",
    ),
    everyday=(
        "brandweer en politie",
        "geen advocaat nodig",
        "politie en brandweer",
        "politie, brandweer",
    ),
)

_LISTS: Final[dict[str, _Words]] = {"health": _HEALTH, "debt": _DEBT, "justice": _JUSTICE}

# A word, or the character that stands for a masked number (`apps.common.text`): kept as
# a word of its own, so that no phrase runs across it.
_WORD = re.compile("[^\\W_]+|\uffff")
# A hyphen (also a soft one, or what a reader of a scan makes of it) with the white space
# after it. One quantifier: linear, whatever the text.
_HYPHEN = re.compile("[-\u2010\u2011\u2013\u00ac\u00ad]\\s+")
_LINE_BREAKS = frozenset("\n\r\f\v\x85\u2028\u2029")


def _spaced(text: str) -> str:
    """The normalised words of `text` with one space around each: " proces verbaal "."""
    return f" {' '.join(_WORD.findall(normalise(text)))} "


def _join(match: re.Match[str]) -> str:
    gap = match.group()
    return gap if _LINE_BREAKS.isdisjoint(gap) else ""


@dataclass(frozen=True)
class _Entries:
    """A list made ready to look up: every key is the entry as people read it."""

    words: frozenset[str]
    stems: frozenset[str]
    stem_lengths: tuple[int, ...]
    # As they stand in `_spaced` text; a phrase that ends in a stem has no last space.
    # Searched there as whole words, which is what `find_phrase` does after normalising
    # the letter once more.
    phrases: tuple[str, ...]

    def found(self, text: str, words: Iterable[str]) -> set[str]:
        """Which entries stand in `text` (`_spaced`), whose words are `words`."""
        hits = {phrase for phrase in self.phrases if phrase in text}
        for word in words:
            if word in self.words:
                hits.add(word)
            for length in self.stem_lengths:
                if word[:length] in self.stems:
                    hits.add(word[:length] + _STEM)
        return hits


def _entries(listed: Iterable[str]) -> _Entries:
    words: set[str] = set()
    stems: set[str] = set()
    phrases: list[str] = []
    for entry in listed:
        spaced = _spaced(entry.removesuffix(_STEM))
        is_stem = entry.endswith(_STEM)
        if " " in spaced.strip():
            phrases.append(spaced.rstrip() if is_stem else spaced)
        elif is_stem:
            stems.add(spaced.strip())
        else:
            words.add(spaced.strip())
    lengths = tuple(sorted({len(stem) for stem in stems}))
    return _Entries(frozenset(words), frozenset(stems), lengths, tuple(phrases))


@dataclass(frozen=True)
class _Lookup:
    strong: _Entries
    weak: _Entries
    everyday: tuple[str, ...]


_LOOKUPS: Final[dict[str, _Lookup]] = {
    subject: _Lookup(
        _entries(listed.strong),
        _entries(listed.weak),
        tuple(_spaced(phrase) for phrase in listed.everyday),
    )
    for subject, listed in _LISTS.items()
}


def _is_about(lookup: _Lookup, forms: Iterable[str]) -> bool:
    weak: set[str] = set()
    for form in forms:
        text = form
        for phrase in lookup.everyday:
            # A mark in its place, so that the words around it do not become neighbours.
            text = text.replace(phrase, " | ")
        words = set(text.split())
        if lookup.strong.found(text, words):
            return True
        weak |= lookup.weak.found(text, words)
    return len(weak) >= 2


def subject_words(subject: str) -> tuple[str, ...]:
    """The words a subject is recognised by, as shown to people: a stem ends in `…`, in
    the order of a dictionary. The weak ones are among them."""
    listed = _LISTS[subject]
    return tuple(sorted(listed.strong + listed.weak, key=normalise))


def subjects_in(text: str) -> frozenset[str]:
    """The subjects of `SUBJECTS` that `text` is about; time linear in its length.

    A word broken by a hyphen at the end of a line is looked at both ways: joined
    ("zieken-/huis") and as two words ("GGZ-/instelling").
    """
    forms = {_spaced(text), _spaced(_HYPHEN.sub(_join, text))}
    return frozenset(subject for subject in SUBJECTS if _is_about(_LOOKUPS[subject], forms))
