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
looked for: an "automatische incasso" says nothing about debts. It never holds an entry of
`strong`: the page says that one of those is enough.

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
class SubjectWords:
    """The words of a subject, as shown to people."""

    # One of these is enough.
    alone: tuple[str, ...]
    # One of these counts only beside another of the same subject, from either list.
    together: tuple[str, ...]
    # These are skipped, although a word of `together` may stand in them.
    ignored: tuple[str, ...]


@dataclass(frozen=True)
class _Words:
    strong: tuple[str, ...]
    weak: tuple[str, ...]
    everyday: tuple[str, ...]


_HEALTH = _Words(
    strong=(
        # Places and organisations.
        "arbodienst…",
        "bloedbank",
        "CAK",
        "CIZ",
        "consultatiebureau",
        "GGZ",
        "huisartsenpraktijk…",
        "jeugdgezondheidszorg",
        "polikliniek…",
        "poliklinisch…",
        "revalid…",
        "slaappoli",
        "spoedeisende hulp",
        "spoedpost",
        "streekziekenhuis",
        "thuiszorg…",
        "verslavingskliniek",
        "woonzorg…",
        "ziekenhuis…",
        "zorgboerderij",
        "zorgkantoor",
        # People who treat, and their fields.
        "acupunct…",
        "allergoloog",
        "anesthesi…",
        "audicien…",
        "audiolo…",
        "bedrijfsarts…",
        "behandelaar…",
        "cardiolo…",
        "chiroprac…",
        "chirurg…",
        "dermatolo…",
        "endocrinolo…",
        "ergotherap…",
        "fysiotherap…",
        "geriat…",
        "gynaecolo…",
        "haptonom…",
        "hematolo…",
        "huidarts…",
        "huidtherap…",
        "interne geneeskunde",
        "internist…",
        "je huisarts",
        "jeugdarts…",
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
        "osteopa…",
        "patholo…",
        "podolo…",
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
        "seksuolo…",
        "tandarts…",
        "traumatolo…",
        "urolo…",
        "uw huisarts",
        "verloskund…",
        "verpleegkundig…",
        "verzekeringsarts…",
        "wijkverpleeg…",
        "wijkverpleging",
        "zorgbemiddel…",
        # Care that somebody gets.
        "afspraak bij de huisarts",
        "anticonceptie",
        "begeleid wonen",
        "behandelovereenkomst…",
        "behandelplan…",
        "behandelvoorstel…",
        "beschermd wonen",
        "bloeddonor…",
        "dagbesteding",
        "dialyse…",
        "donorbloed",
        "gehoorapparaat",
        "gehooronderzoek",
        "gehoortest",
        "geneesmiddel…",
        "herhaalmedicatie",
        "herhaalrecept…",
        "hoortoestel…",
        "incontinentie…",
        "insuline",
        "IVA-uitkering",
        "IVF",
        "katheter…",
        "kraamzorg…",
        "langdurige zorg",
        "medicatie…",
        "medicijn…",
        "persoonsgebonden budget",
        "pgb",
        "spiraaltje",
        "steunzolen",
        "stoma",
        "verplicht eigen risico",
        "verwijsbrief…",
        "Wajong…",
        "WAO-uitkering",
        "WIA-aanvraag",
        "WIA-beoordeling",
        "WIA-uitkering",
        "Wmo",
        "ziek gemeld",
        "ziekgemeld",
        "ziekmelding…",
        "Ziektewet-uitkering",
        "zorgnota…",
        "zorgplan…",
        # Examinations and procedures.
        "amputatie…",
        "bestraling…",
        "bevolkingsonderzoek…",
        "biopsie…",
        "bloed prikken",
        "bloedafname",
        "bloeddruk…",
        "bloedonderzoek…",
        "bloedprikken",
        "bloedsuiker…",
        "bloedwaarde…",
        "chemotherap…",
        "colonoscopie",
        "coloscopie",
        "coronaprik",
        "CT-scan",
        "darmonderzoek",
        "ECG",
        "echografie…",
        "EEG",
        "endoscopie",
        "gastroscopie",
        "gebitsprothese",
        "gipskamer",
        "gipsverband",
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
        "slaaponderzoek",
        "staaroperatie",
        "transplantatie…",
        "uitstrijkje",
        "wortelkanaalbehandeling",
        # Illnesses and conditions.
        "abortus…",
        "ADHD",
        "angststoornis…",
        "artrose",
        "astma…",
        "autis…",
        "baarmoederhalskanker",
        "borstkanker",
        "burn-out",
        "burnout",
        "COPD",
        "darmkanker",
        "diabet…",
        "eczeem",
        "eetstoornis…",
        "epilep…",
        "gediagnosticeerd",
        "gedragstherap…",
        "gehoorverlies",
        "gezondheidsklachten",
        "hartfalen",
        "hartinfarct",
        "hartritmestoornis…",
        "hepatitis",
        "hernia",
        "herseninfarct",
        "hersenletsel",
        "hersenschudding",
        "hiv",
        "huidkanker",
        "longembolie",
        "longkanker",
        "migraine",
        "multiple sclerose",
        "nierfalen",
        "ontwikkelingsstoornis…",
        "osteoporose",
        "parkinson…",
        "persoonlijkheidsstoornis…",
        "prostaatkanker",
        "psoriasis",
        "psychische klachten",
        "psychose…",
        "PTSS",
        "schildklier…",
        "slaapapneu",
        "soa",
        "suïcid…",
        "trombose…",
        "tuberculose",
        "tumor…",
        "uitzaaiing…",
        "verslavingszorg",
        "zelfdoding",
        "zwanger…",
        # Words of patients' letters and of care at home.
        "antibiotica",
        "bloedverdunner…",
        "dagbehandeling",
        "dagopname",
        "depressieve…",
        "doktersassistent…",
        "euthanasie…",
        "gehandicapt",
        "gehandicapte",
        "gehandicaptenparkeerkaart…",
        "gehandicaptenzorg",
        "gezondheidsonderzoek…",
        "gezondheidsverklaring…",
        "glaucoom",
        "hospice",
        "huishoudelijke hulp",
        "infuus",
        "kunstlens",
        "lichamelijke klachten",
        "longontsteking",
        "maatwerkvoorziening…",
        "medisch centrum",
        "medisch dossier",
        "medische keuring",
        "mondzorg…",
        "nuchter te zijn",
        "nuchter zijn",
        "ontlastingsonderzoek",
        "oogkliniek",
        "palliatie…",
        "parodont…",
        "patiënt",
        "patiëntendossier…",
        "patiëntenportaal",
        "patiëntnummer…",
        "scootmobiel…",
        "tandheelkund…",
        "tandvlees",
        "traplift",
        "UMC",
        "urineonderzoek",
        "verdoving",
        "zorgindicatie…",
    ),
    weak=(
        "alzheimer…",
        "apothe…",
        "arbeidsongeschikt…",
        "arts",
        "behandeling…",
        "beroerte",
        "bloed",
        "casemanager",
        "dement…",
        "depressie",
        "diagnose…",
        "diëtist…",
        "dokter",
        "echo",
        "gebit…",
        "gezondheidscentrum",
        "GGD",
        "hechtingen",
        "heup",
        "huisarts…",
        "inenting…",
        "ingreep",
        "invalid…",
        "jeugdhulp…",
        "jeugdzorg…",
        "kanker",
        "kliniek…",
        "knie",
        "koorts",
        "letsel…",
        "mantelzorg…",
        "medisch…",
        "mg",
        "nuchter",
        "ontsteking…",
        "operatie",
        "operaties",
        "opereren",
        "opname",
        "paracetamol",
        "patiënten",
        "pedicure",
        "pijn",
        "poli",
        "prikken",
        "re-integratie…",
        "reuma",
        "rolstoel",
        "spreekuur…",
        "staar",
        "stoornis…",
        "therap…",
        "uitslag…",
        "UWV",
        "vaccin…",
        "verpleeghuis…",
        "verslaving",
        "verzuim",
        "wachtlijst",
        "Wlz",
        "wond",
        "wondverzorging",
        "wondzorg…",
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
        "een apotheek",
        "een huisarts",
        "in behandeling genomen",
        "in behandeling nemen",
    ),
)

_DEBT = _Words(
    strong=(
        "aankondiging afsluiting",
        "afbetalingsafspraak",
        "afbetalingsregeling…",
        "afgesloten van energie",
        "aflossingscapaciteit",
        "aflossingsregeling…",
        "aflossingsvoorstel…",
        "akkoord met de betalingsregeling",
        "ambtshandeling…",
        "bankbeslag",
        "beheerrekening",
        "belastingdeurwaarder…",
        "beschermingsbewind…",
        "beslag gelegd",
        "beslag leggen",
        "beslag op het loon",
        "beslag op loon",
        "beslag op uw auto",
        "beslag op uw bankrekening",
        "beslag op uw inboedel",
        "beslag op uw inkomen",
        "beslag op uw loon",
        "beslag op uw rekening",
        "beslag op uw spullen",
        "beslag op uw uitkering",
        "beslag op uw woning",
        "beslaglegging…",
        "beslagvrije voet",
        "betalingsonmacht",
        "betalingsregeling getroffen",
        "betekening van het vonnis",
        "bevestiging betalingsregeling",
        "bevestiging van uw betalingsregeling",
        "bewindvoer…",
        "BKR-registratie",
        "budgetbeheer…",
        "budgetcoach…",
        "debiteurendienst",
        "derdenbeslag",
        "deurwaarder…",
        "dwangbevel…",
        "energie wordt afgesloten",
        "executiekantoor",
        "executieverkoop",
        "executoriaal beslag",
        "executoriale titel",
        "executoriale verkoop",
        "exploot",
        "faillissement…",
        "finale kwijting",
        "financiële problemen",
        "geen huur betaald",
        "geldproblemen",
        "gerechtsdeurwaarder…",
        "huisuitzetting",
        "hulp bij geldzaken",
        "huur niet betaald",
        "huur niet ontvangen",
        "huurachterstand…",
        "huurschuld",
        "incassobureau…",
        "incassopauze",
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
        "openbare verkoop",
        "problematische schulden",
        "roodstand",
        "saneringskrediet",
        "schuldbemiddel…",
        "schuldeiser…",
        "schuldenaar…",
        "schuldenbewind",
        "schuldenlast",
        "schuldenregister",
        "schuldenvrij",
        "schuldhulp…",
        "schuldregel…",
        "schuldsanering…",
        "stroom wordt afgesloten",
        "surseance…",
        "toegevoegd kandidaat",
        "uithuiszetting",
        "uw achterstand",
        "uw rekeningen niet meer",
        "uw schulden",
        "verzoek om een betalingsregeling",
        "vrij te laten bedrag",
        "vroegsignalering",
        "wanbetal…",
        "Wsnp",
    ),
    weak=(
        "achterstallig…",
        "achterstand…",
        "afsluiting",
        "belastingschuld…",
        "beslag",
        "betaalachterstand…",
        "betalingsachterstand…",
        "betalingsproblemen",
        "betalingsregeling…",
        "BKR",
        "boedel",
        "crediteuren",
        "geldzorgen",
        "gerechtelijke stappen",
        "griffierecht",
        "incasso",
        "invorderingskosten",
        "kantonrechter",
        "moeite met betalen",
        "ontruiming",
        "onvoldaan",
        "onze cliënt",
        "onze cliënte",
        "onze opdrachtgever",
        "opeisbaar",
        "openstaand saldo",
        "roerende zaken",
        "rondkomen",
        "schone lei",
        "schuld…",
        "sommatie…",
        "terugbetalen",
        "terugvordering…",
        "vaste lasten",
        "veertiendagenbrief",
        "voedselbank",
        "vordering",
        "wijkteam…",
    ),
    everyday=(
        "automatische incasso",
        "bezittingen en schulden",
        "in beslag genomen",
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
        "ademanalyse",
        "advocaat-generaal",
        "als verdachte",
        "arrestant…",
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
        "geseponeerd",
        "gevangenhouding",
        "gevangenis…",
        "gezinsvoogd…",
        "gratieverzoek",
        "Halt-straf",
        "hechtenis",
        "hoofdofficier",
        "huis van bewaring",
        "huiselijk geweld",
        "huisverbod",
        "in beslag genomen",
        "inbeslag…",
        "inverzekeringstelling",
        "invordering rijbewijs",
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
        "politieagent…",
        "politiebureau",
        "politierechter",
        "proces-verbaal",
        "processen-verbaal",
        "procesverbaal",
        "Raad voor de Kinderbescherming",
        "raadkamer",
        "raadsman",
        "raadsvrouw",
        "rechter-commissaris",
        "reclassering…",
        "rijbewijs ingevorderd",
        "schadefonds geweldsmisdrijven",
        "schadevergoedingsmaatregel",
        "sepot…",
        "slachtofferhulp",
        "snelheidsovertreding…",
        "staande gehouden",
        "straatverbod",
        "strafbeschikking…",
        "strafblad",
        "strafkamer",
        "strafrecht…",
        "strafsector",
        "strafvervolging",
        "strafzaak",
        "strafzaken",
        "taakstraf…",
        "tbs",
        "ten laste gelegd",
        "tenlastelegging",
        "terechtstaan",
        "terechtzitting",
        "verbalisant",
        "verkeersboete…",
        "verkeersovertreding…",
        "voorarrest",
        "vrijgesproken",
        "vrijspraak",
        "werkstraf…",
        "zwijgrecht",
    ),
    weak=(
        "aangehouden",
        "aanhouding",
        "advoca…",
        "boete",
        "dader…",
        "dagvaarden",
        "diefstal",
        "DNA",
        "echtscheiding…",
        "geflitst",
        "gerechtshof",
        "getuige…",
        "griffier",
        "Halt",
        "Justis",
        "justitie",
        "kantonrechter",
        "misdrijf",
        "mishandel…",
        "officier",
        "onder invloed",
        "oplichting",
        "opsporing",
        "parket",
        "recherche…",
        "rechtbank",
        "schorsing",
        "slachtoffer…",
        "spreekrecht",
        "straf",
        "verbaal",
        "verdachte…",
        "verdenking",
        "verdovende middelen",
        "verhoor…",
        "veroordel…",
        "vervolging",
        "VOG",
        "vonnis…",
        "voogdij",
        "vuurwapen…",
        "zitting",
    ),
    everyday=(
        "beroep bij de rechtbank",
        "beroep bij het gerechtshof",
        "beroep instellen bij de rechtbank",
        "beroep open bij de rechtbank",
        "geen advocaat nodig",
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


def join_broken(text: str, hyphen: str = "") -> str:
    """`text` with every word that a hyphen breaks at the end of a line in one piece, with
    `hyphen` where it was broken."""

    def join(match: re.Match[str]) -> str:
        gap = match.group()
        return gap if _LINE_BREAKS.isdisjoint(gap) else hyphen

    return _HYPHEN.sub(join, text)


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
    for form in forms:
        text = form
        for phrase in lookup.everyday:
            # A mark in its place, so that the words around it do not become neighbours.
            # Twice: two in a row share a space, so the first pass skips every other one.
            text = text.replace(phrase, " | ").replace(phrase, " | ")
        words = set(text.split())
        if lookup.strong.found(text, words):
            return True
        # Counted per form: a broken word is one word joined and another one in two parts.
        if len(lookup.weak.found(text, words)) >= 2:
            return True
    return False


def subject_words(subject: str) -> SubjectWords:
    """The words a subject is recognised by, as shown to people: a stem ends in `…`, in
    the order of a dictionary."""
    listed = _LISTS[subject]
    return SubjectWords(
        alone=tuple(sorted(listed.strong, key=normalise)),
        together=tuple(sorted(listed.weak, key=normalise)),
        ignored=tuple(sorted(listed.everyday, key=normalise)),
    )


def subjects_in(text: str) -> frozenset[str]:
    """The subjects of `SUBJECTS` that `text` is about; time linear in its length.

    A word broken by a hyphen at the end of a line is looked at both ways: joined
    ("zieken-/huis") and as two words ("GGZ-/instelling").
    """
    forms = {_spaced(text), _spaced(join_broken(text))}
    return frozenset(subject for subject in SUBJECTS if _is_about(_LOOKUPS[subject], forms))
