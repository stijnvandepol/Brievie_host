"""The autopilot: apply the AI's strong picks (design (a)) and decide on confirming (b).

Applied are an AI pick from `AUTO_APPLY_FROM`, a name match from `PRESELECT_FROM`, and a
rule's label proposal that does not rest on a keyword in the running text
(`rule_labels_to_apply`). A rule's addressee proposal is never applied here: a word in
the letter's own text can have steered it.

The caller holds the document's row lock and the workspace's RLS context.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from itertools import product
from uuid import UUID

from django.db.models import Case, IntegerField, Value, When

from apps.common.privacy import holds_bsn, mask_bsns
from apps.documents import organise, suggestions, visibility
from apps.documents.models import (
    NEEDS_ATTENTION_BELOW,
    Document,
    DocumentAddressee,
    DocumentEvent,
    DocumentLabel,
    DocumentSuggestion,
)
from apps.documents.organise import ADDRESSEES_MAX, LABELS_MAX
from apps.documents.schemas import ConfirmIn, TaskIn
from apps.people.matching import PRESELECT_FROM
from apps.people.models import Person
from apps.pipeline.schema import ExtractionPayload
from apps.pipeline.settings_service import autopilot_in_force
from apps.pipeline.validation import (
    ACTION_TYPES,
    DOCUMENT_TYPES,
    MONTH_NAMES_PATTERN,
    MONTH_NUMBERS,
    ValidatedValue,
    plain_letters,
)
from apps.rules.engine import evaluate, holds_on_settled
from apps.rules.facts import active_specs, facts_for
from apps.tasks.models import Task
from apps.workspaces.models import Workspace

AUTO_APPLY_FROM = Decimal("0.800")
# More rule labels than this on one letter: the rules cast too wide a net, a person looks.
RULE_LABELS_MAX = 3

_ADD_LABEL = DocumentSuggestion.Action.ADD_LABEL
_ADD_ADDRESSEE = DocumentSuggestion.Action.ADD_ADDRESSEE


def apply_open_proposals(document: Document) -> int:
    """Apply the open proposals that qualify; how many were applied.

    Addressees first, then labels, each by confidence (highest first) and id.
    A target that is gone or an archived person is skipped, and so is anything that
    would take the document over its limit. An AI pick of a person is applied only when
    its quote names that person (`quote_names`); otherwise it stays open. A rule's label
    proposal is applied only when `rule_labels_to_apply` names it, decided after the
    addressees are applied (they are settled then) and only when the administrator
    agreed to the notice that says so (`Autopilot.rule_labels`). Inside the pipeline's
    addressee scope its own scope is a no-op; called alone, it syncs.
    """
    with visibility.addressee_scope(document):
        return _apply_open_proposals(document)


def _apply_open_proposals(document: Document) -> int:
    room: dict[str, int] = {
        _ADD_ADDRESSEE: ADDRESSEES_MAX
        - DocumentAddressee.objects.filter(document=document).count(),
        _ADD_LABEL: LABELS_MAX - DocumentLabel.objects.filter(document=document).count(),
    }
    rows = list(
        DocumentSuggestion.objects.filter(document=document, state=DocumentSuggestion.State.OPEN)
        .select_related("label", "person")
        .annotate(
            order=Case(
                When(action=_ADD_ADDRESSEE, then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            )
        )
        .order_by("order", "-confidence", "id")
    )
    active_persons = list(
        Person.objects.filter(workspace_id=document.workspace_id, archived_at__isnull=True)
    )
    rule_labels: frozenset[UUID] | None = None
    # An automatic change never widens a private letter's readers (PB T10): on a letter
    # that is private, or that a Zorg label this run may apply will make private, an
    # addressee stays a proposal. Read from the database, before every addressee: a
    # rule of this run may have made it private.
    zorg_ahead = _zorg_may_be_applied(document, rows)
    applied = 0
    for row in rows:
        if row.action == _ADD_LABEL and rule_labels is None:
            allowed = autopilot_in_force(document.workspace_id).rule_labels
            rule_labels = rule_labels_to_apply(document, rows) if allowed else frozenset()
        event_origin = _event_origin(row, rule_labels or frozenset())
        if event_origin is None or room[row.action] <= 0:
            continue
        if row.action == _ADD_LABEL:
            if row.label is None:
                continue
            added = organise.add_label(
                document,
                row.label,
                actor=None,
                origin=event_origin,
                rule=row.rule if event_origin == DocumentEvent.Origin.RULE_AUTOPILOT else None,
            )
        else:
            if row.person is None or row.person.archived_at is not None:
                continue
            if (
                zorg_ahead
                or visibility.visibility_of(document.id) == Document.Visibility.RESTRICTED
            ):
                continue
            if row.origin == DocumentSuggestion.Origin.AI and (
                not quote_names(row.quote, row.person)
                or named_by_another(row.quote, row.person, active_persons)
            ):
                continue  # the letter's own words must name this person, and only them
            added = organise.add_addressee(document, row.person, actor=None, origin=event_origin)
        if added:
            suggestions.mark_accepted(document, row.action, suggestions.target_id_of(row))
            room[row.action] -= 1
            applied += 1
    return applied


def quote_names(quote: str, person: Person) -> bool:
    """Whether `quote` holds the person's display name or one of their name variants.

    Case-insensitive, on whitespace-normalised text, as whole words. An AI pick of a person
    whose quote does not name them ("Geachte heer/mevrouw") stays a proposal: otherwise the
    letter alone could decide whose post it is. A name holding a (masked) BSN names
    nobody: every letter with any BSN holds the same mask.
    """
    return _named_length(_normalised(quote), person) > 0


def named_by_another(quote: str, person: Person, persons: Sequence[Person]) -> bool:
    """Whether `quote` names another of `persons` with a name at least as long as the
    longest one of `person`'s it names: then it does not tell whose letter it is (as name
    matching, which never preselects such a name)."""
    text = _normalised(quote)
    own = _named_length(text, person)
    return any(other.pk != person.pk and _named_length(text, other) >= own for other in persons)


def _named_length(text: str, person: Person) -> int:
    """The length of the longest of the person's names that `text` holds; 0 for none."""
    longest = 0
    for name in (person.display_name, *person.name_variants):
        if holds_bsn(str(name)):
            continue
        wanted = _normalised(str(name))
        if wanted and re.search(r"(?<!\w)" + re.escape(wanted) + r"(?!\w)", text):
            longest = max(longest, len(wanted))
    return longest


def _normalised(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def rule_labels_to_apply(document: Document, rows: Sequence[DocumentSuggestion]) -> frozenset[UUID]:
    """The labels of the open rule proposals in `rows` that the autopilot applies.

    A rule's label qualifies when (a) the rule holds on settled facts alone
    (`holds_on_settled`): the labels and persons on the letter, the sender and type a
    person confirmed, and the letterhead; not on an open proposal, the AI's guess of the
    sender or type, or a word in the running text. Or (b) the AI's own pick of the same
    label reaches `AUTO_APPLY_FROM` (`ai_confidence`). None qualifies when the rules
    disagree on this letter (a rule that matches it adds a label that was said no to here)
    or more than `RULE_LABELS_MAX` qualify: then a person decides. Only a rule that
    matches the document now counts.
    """
    candidates = [
        row
        for row in rows
        if row.action == _ADD_LABEL
        and row.origin == DocumentSuggestion.Origin.RULE
        and row.state == DocumentSuggestion.State.OPEN
        and row.rule_id is not None
        and row.label_id is not None
    ]
    if not candidates:
        return frozenset()
    facts = facts_for(document)
    specs = active_specs(document.workspace_id)
    matched = set(evaluate(facts, specs).matched_rule_ids)
    by_id = {spec.id: spec for spec in specs if spec.id in matched}
    if any(
        action.type == _ADD_LABEL and action.target_id in facts.dismissed_label_ids
        for spec in by_id.values()
        for action in spec.actions
    ):
        return frozenset()
    confirmed = document.confirmed_at is not None
    settled = replace(
        facts,
        sender=document.sender if confirmed else "",
        document_type=document.document_type if confirmed else "",
        hoped_label_ids=frozenset(),
        hoped_addressee_ids=frozenset(),
    )
    qualifying = frozenset(
        row.label_id
        for row in candidates
        if row.label_id is not None
        and row.rule_id is not None
        and (spec := by_id.get(row.rule_id)) is not None
        and (row.ai_confidence >= AUTO_APPLY_FROM or holds_on_settled(spec, settled))
    )
    return qualifying if len(qualifying) <= RULE_LABELS_MAX else frozenset()


def _private(document: Document) -> bool:
    return visibility.visibility_of(document.id) == Document.Visibility.RESTRICTED


def _zorg_may_be_applied(document: Document, rows: Sequence[DocumentSuggestion]) -> bool:
    """Whether an open Zorg label proposal could be applied in this run where Zorg makes a
    letter private. A rule's proposal counts whatever `rule_labels_to_apply` will say:
    that is decided after the addressees, so this blocks rather than guesses."""
    if not Workspace.objects.filter(id=document.workspace_id, care_is_private=True).exists():
        return False
    return any(
        row.action == _ADD_LABEL
        and row.label is not None
        and row.label.system_key == organise.ZORG
        and (
            row.origin == DocumentSuggestion.Origin.RULE
            or _event_origin(row, frozenset()) is not None
        )
        for row in rows
    )


def _event_origin(row: DocumentSuggestion, rule_labels: frozenset[UUID]) -> str | None:
    """The history origin when this proposal may be applied on its own, else None."""
    if row.origin == DocumentSuggestion.Origin.RULE:
        if row.action == _ADD_LABEL and row.label_id in rule_labels:
            return DocumentEvent.Origin.RULE_AUTOPILOT
        return None
    if row.origin == DocumentSuggestion.Origin.AI and row.confidence >= AUTO_APPLY_FROM:
        return DocumentEvent.Origin.AI
    if (
        row.origin == DocumentSuggestion.Origin.NAME_MATCH
        and row.action == _ADD_ADDRESSEE
        and row.confidence >= PRESELECT_FROM
    ):
        return DocumentEvent.Origin.NAME_MATCH
    return None


MAX_ACTIONS = 20
# The limits of `ConfirmIn` and `TaskIn`: a longer value stays a proposal instead of failing.
_MAX_SENDER = 200
_MAX_SUMMARY = 5000
_MAX_DESCRIPTION = 500

_TENS = "twintig|dertig|veertig|vijftig|zestig|zeventig|tachtig|negentig"
_NUMBER_WORDS = (
    "een|één|eén|twee|drie|vier|vijf|zes|zeven|acht|negen|tien|elf|twaalf|dertien|veertien"
    "|vijftien|zestien|zeventien|achttien|negentien|honderd|" + _TENS + "|"
    "(?:een|één|eén|twee|tweeën|drie|vier|vijf|zes|zeven|acht|negen)(?:en|ën)(?:" + _TENS + ")"
)
_ONE_COUNT = r"(?:\d+|" + _NUMBER_WORDS + r")"
# "veertien (14)", "2 (twee)": legal Dutch repeats the number in brackets.
_BRACKETED = r"\s*\(\s*" + _ONE_COUNT + r"\s*\)"
_COUNT = _ONE_COUNT + r"(?:" + _BRACKETED + r")?"
_UNITS = (
    r"(?:dagen|dag|werkdagen|werkdag|kalenderdagen|kalenderdag"
    r"|weken|week|maanden|maand|jaren|jaar|dgn|wkn|mnd)"
)
_TERM_WORDS = re.compile(
    r"uiterlijk|uiterste|vervaldag|vervaldatum|betaaldatum|termijn|\bdeadline"
    r"|\bten\s+laatste\b|\bniet\s+later\s+dan\b|\btot\s+en\s+met\b|\bt/m\b"
    r"|\bv[oó][oó]r\s+of\s+op\b|\btussen\s+nu\s+en\b"
    r"|\bdue\s+(?:date|on|by)\b|\bno\s+later\s+than\b|\bon\s+or\s+before\b",
    re.IGNORECASE,
)
# A count that may be vague or a range: "anderhalve", "enkele", "10 tot 14", "2 à 3".
_VAGUE_COUNTS = "anderhalve?|halve|half|enkele|enige|paar"
_RANGE = r"(?:\s*(?:-|\u2013|à|tot|of)\s*" + _ONE_COUNT + r")?"
_ANY_COUNT = r"(?:(?:" + _VAGUE_COUNTS + r")|" + _COUNT + _RANGE + r")"
_UNITS_OR_HOURS = r"(?:" + _UNITS + r"|werkuren|uren|uur|kwartaal)"
# Words between "binnen" and the number: a fixed list, at most three of them.
_FILLERS = (
    r"(?:(?:de|het|een|deze|die|maximaal|max\.?|uiterlijk|hooguit|hoogstens|ten\s+hoogste"
    r"|ongeveer|circa|ca\.?|komende|eerste|eerstvolgende|nu\s+en|(?:periode|tijd)\s+van)\s+){0,3}"
)
# "binnen 14 dagen", "binnen veertien (14) dagen", "binnen 14dagen" (OCR drops the space),
# "binnen 48 uur", "binnen de 14 dagen", "binnen maximaal 14 dagen", "binnen de maand".
_WITHIN = re.compile(
    r"\bbinnen\s+" + _FILLERS + _ANY_COUNT + r"\s*" + _UNITS_OR_HOURS + r"\b"
    r"|\bbinnen\s+(?:de|deze|dezelfde)\s+(?:dag|week|maand)\b",
    re.IGNORECASE,
)
# A count of a unit and the word that makes it a term: "30 dagen netto", "veertien dagen na
# factuurdatum", "zes weken de tijd", "twee maanden om te", "24 uur van tevoren"; and any
# bracketed count ("zes (6) weken"), which needs no such word. One pattern, as every
# number in the letter starts it.
_COUNTED_TERM = re.compile(
    # Not the minutes of a clock time: "10.00 uur na het overleg".
    r"\b(?!(?<=\d[.:])\d{2}\s*(?:uur|uren)\b)(?:(?:"
    + _VAGUE_COUNTS
    + r")|"
    + _ONE_COUNT
    + r"(?P<bracketed>"
    + _BRACKETED
    + r")?"
    + _RANGE
    + r")\s*"
    + _UNITS_OR_HOURS
    + r"(?(bracketed)\b|\s+(?:netto\b|na\b|(?:de\s+)?(?:bedenk)?tijd\b|de\s+gelegenheid\b|om\b"
    r"|vanaf\b|nadat\b|v[oó][oó]r\b|van\s+tevoren\b|vooraf\b))",
    re.IGNORECASE,
)
_SHORT_WEEKDAYS = "ma|di|wo|do|vr|za|zo"
_WEEKDAYS = "maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag"
_DATE = (
    r"(?:\d{4}-\d{2}-\d{2}"
    # "1-12", "01-12-26", "1/12/2026"; not "1.500" (an amount)
    r"|\d{1,2}[-/.]\d{1,2}(?:[-/.]\d{2,4})?(?!\d)"
    r"|\d{1,2}(?:e|de|ste)?\s+(?:" + MONTH_NAMES_PATTERN + r")\b)"
)
# "vóór 1 december", "voor: maandag 01-12-2026", "tot 1 december", "voor de 15e januari"
_BEFORE_A_DATE = re.compile(
    r"\b(?:v[oó][oó]r|tot)[:\s]+(?:de\s+)?(?:(?:" + _WEEKDAYS + r")\s+)?" + _DATE,
    re.IGNORECASE,
)
# "over 14 dagen", "u heeft nog drie weken", "wij geven u 14 dagen", "in de komende 14 dagen",
# "niet langer dan 14 dagen"
_TIME_GIVEN = re.compile(
    r"\bniet\s+langer\s+dan\s+" + _ANY_COUNT + r"\s*" + _UNITS_OR_HOURS + r"\b|"
    r"\bover\s+(?:(?:maximaal|uiterlijk|ongeveer|circa|ca\.?)\s+)?"
    + _ANY_COUNT
    + r"\s*"
    + _UNITS_OR_HOURS
    + r"\b"
    r"|\b(?:nog|in\s+de\s+(?:komende|eerstvolgende)|heeft|hebt|heb|krijgt|krijg|geven|geef|bieden)\s+"
    r"(?:(?:u|je|jij|jou|wij|we|ik|nog|dan|nu|hiervoor|daarvoor|hierbij|maximaal)\s+){0,3}"
    + _ANY_COUNT
    + r"\s*"
    + _UNITS_OR_HOURS
    + r"\b",
    re.IGNORECASE,
)
_PERIODS = r"(?:" + MONTH_NAMES_PATTERN + r"|week|maand|kwartaal|jaar|\d{4})\b"
_WHICH = r"(?:(?:de|deze|die|dit|het|elke|iedere|volgende|komende|lopende)\s+)?"
_ORDINALS = (
    "eerste|tweede|derde|vierde|vijfde|zesde|zevende|achtste|negende|tiende|vijftiende"
    "|twintigste|vijfentwintigste|laatste"
)
# A moment without a full date: "voor eind december", "voor het einde van de maand", "voor
# de 15e", "op de eerste van de maand", "vóór januari" (with its accents only: "de
# factuur voor januari" is no term). Not "voor de 2e keer": the words that follow a rank are
# a fixed list.
_VAGUE_MOMENT = re.compile(
    r"\b(?:v[oó][oó]r|tot|per|uiterlijk)\s+(?:(?:de|het)\s+)?(?:einde?|begin|half(?!\s+jaar)|medio|midden)\s+"
    r"(?:van\s+)?"
    + _WHICH
    + _PERIODS
    + r"|\b(?:v[oó][oó]r|tot|op|per|uiterlijk)\s+"
    + _WHICH
    + r"(?:\d{1,2}(?:e|de|ste)|"
    + _ORDINALS
    + r")\s+(?:(?:werk|kalender)?dag\s+)?van\s+"
    + _WHICH
    + _PERIODS
    + r"|\b(?:v[oó][oó]r|tot|uiterlijk)\s+(?:de\s+)?\d{1,2}(?:e|de|ste)\b"
    r"(?!\s+(?:" + MONTH_NAMES_PATTERN + r"|keer|maal|verdieping|etage|persoon|kind|helft|klas"
    r"|editie|kwartaal|week|maand|jaar|termijn|rij|eeuw|verjaardag|fase|deel|auto|pas)\b)"
    r"|\b(?:vóór|vóor|voór)\s+(?:" + MONTH_NAMES_PATTERN + r"|\d{4})\b"
    r"|\b(?:v[oó][oó]r|uiterlijk)\s+(?:aanstaande|komende|volgende)\s+maand\b"
    r"|\beinde?\s+(?:van\s+)?(?:" + MONTH_NAMES_PATTERN + r")\b"
    r"|\buiterlijk\s+(?:deze|volgende|komende)\s+maand\b",
    re.IGNORECASE,
)
# A weekday without a date that `_PRINTED_DATES` reads behind it; it reads "vrijdag 18
# december" and "vrijdag 18-12-2026", not "vrijdag 18-12".
_NO_DATE_NEXT = (
    r"(?!,?\s+\d{1,2}(?:(?:e|de|ste)?\s+(?:" + MONTH_NAMES_PATTERN + r")\b|[-/.]\d{1,2}[-/.]\d))"
)
# "voor vrijdag", "uiterlijk op vrijdag", "komende donderdag", "dinsdagochtend", "donderdag
# om tien uur", "maandag tussen 9 en 12 uur", "donderdag, 19.30 uur", "volgende week". Not
# opening hours: "maandag van 9.00 tot 17.00 uur", "donderdagavond langer open".
_OPENING_HOURS = r"(?!\s+(?:(?:zijn|is)\s+(?:wij|we)\s+)?(?:langer\s+)?(?:open|geopend|gesloten)\b)"
_WEEKDAY_TERM = re.compile(
    r"\b(?:v[oó][oó]r|tegen|uiterlijk|niet\s+later\s+dan|aanstaande|komende|volgende|a\.s\.)\s+"
    r"(?:op\s+)?(?:"
    + _WEEKDAYS
    + r")\b"
    + _NO_DATE_NEXT
    + r"|\b(?:"
    + _WEEKDAYS
    + r")(?:ochtend|morgen|middag|avond)\b"
    + _NO_DATE_NEXT
    + _OPENING_HOURS
    + r"|\b(?:"
    + _WEEKDAYS
    + r"),?\s+(?:(?:om|te)\s+(?:\d|half\b|kwart\b|"
    + _NUMBER_WORDS
    + r")|tussen\s+\d|\d{1,2}[.:]\d{2}\s*uur\b(?!\s*(?:tot|-)\s*\d))"
    r"|\b(?:volgende|komende)\s+week\b|\buiterlijk\s+deze\s+week\b"
    r"|\bdeze\s+week\s+nog\b|\bnog\s+deze\s+week\b",
    re.IGNORECASE,
)
_EN_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
# As they stand after "by": "by Jan 15". Elsewhere "Jan 15" may be a name.
_EN_SHORT_MONTHS = "jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec"
_EN_WEEKDAYS = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_EN_COUNT = (
    r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen"
    r"|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|sixty|ninety"
    r"|a|an|twenty-(?:one|four|eight)|forty-(?:two|eight))"
)
_EN_UNITS = r"(?:(?:business|working|calendar)\s+)?(?:hours?|days?|weeks?|months?|years?)\b"
# "within 14 days", "within the next 48 hours", "you have six weeks", "in 14 days",
# "by the end of December", "by the 15th", "by next Friday", "Tuesday at 10",
# "due upon receipt"
_ENGLISH_VAGUE = re.compile(
    r"\bwithin\s+(?:(?:the|next|a|at\s+most|maximum|of|following)\s+){0,4}"
    + _EN_COUNT
    + r"(?:\s*\(\s*\d+\s*\))?\s*"
    + _EN_UNITS
    + r"|\b(?:in|have)\s+"
    + _EN_COUNT
    + r"\s*"
    + _EN_UNITS
    + r"|\b(?:by|before|until)\s+(?:the\s+)?(?:end|beginning|middle|close)\s+of\b"
    r"|\b(?:by|before|until)\s+the\s+\d{1,2}(?:st|nd|rd|th)\b"
    r"(?!\s+(?:of\s+)?(?:" + _EN_MONTHS + r")\b)"
    r"|\b(?:by|before|until|no\s+later\s+than|due(?:\s+on)?)\s+(?:(?:next|this)\s+)?"
    r"(?:" + _EN_WEEKDAYS + r")\b"
    r"(?!,?\s+(?:\d|(?:" + _EN_MONTHS + r")\b))"
    r"|\b(?:" + _EN_WEEKDAYS + r")\s+at\s+\d|\bdue\s+(?:up)?on\s+receipt\b|\btomorrow\b",
    re.IGNORECASE,
)
# "before 1 December 2026", "by December 1", "until 2026-12-01"
_ENGLISH_BEFORE_A_DATE = re.compile(
    r"\b(?:before|by|until)\s+(?:the\s+)?(?:(?:" + _EN_WEEKDAYS + r"),?\s+)?"
    r"(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:" + _EN_MONTHS + r")\b"
    r"|(?:" + _EN_MONTHS + "|" + _EN_SHORT_MONTHS + r")\.?\s+\d{1,2}(?:st|nd|rd|th)?\b"
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}[-/.]\d{1,2}(?:[-/.]\d{2,4})?(?!\d))",
    re.IGNORECASE,
)
# A demand to act now. "Direct" alone is too common ("directe", "u kunt direct terecht"):
# only "per direct" or close to a verb that asks something.
_URGENT = re.compile(
    r"\bper\s+(?:om(?:me)?gaande|direct)\b|\bzo\s+(?:spoedig|snel)\s+mogelijk\b|\bz\.?s\.?m\b"
    r"|\bten\s+spoedigste\b|\bmet\s+spoed\b|\bonmiddellijk\b|\bonverwijld\b"
    # Not "goede morgen" or "'s morgens".
    r"|\bvandaag\b|(?<!\bgoede )\b(?:over)?morgen\b"
    r"|\b(?:betaalt?|reageert?|belt?|neemt?|stuurt?|meldt?|onderneemt?|levert?)\s+"
    r"(?:\w{1,20}\s+){0,3}(?:direct|meteen)\b"
    r"|\b(?:direct|meteen)\s+(?:te\s+)?(?:betalen|voldoen|reageren|bellen|melden|opsturen"
    r"|terugsturen|inleveren|contact)\b"
    r"|\bas\s+soon\s+as\s+possible\b|\basap\b|\bimmediately\b|\bwithout\s+delay\b",
    re.IGNORECASE,
)
# Somewhere to be, or something to hand in: an appointment, a hearing, a time of day.
# Not "bezitting", "wij werken op afspraak" or "looking forward to hearing from you".
_APPOINTMENT = re.compile(
    r"(?<!be)zitting|spreekuur|(?<!\bop )(?<!\bvolgens )afspraak|\bafspraken\b"
    r"|\boproep\b|\bopgeroepen\b|\binleveren\b"
    r"|\bom\s+\d{1,2}(?:[.:]\d{2})?\s*(?:uur|u)\b|\bom\s+\d{1,2}:\d{2}\b"
    r"|\bappointment\b|(?<!\bto )\bhearing\b(?!\s+(?:from|aids?)\b)",
    re.IGNORECASE,
)

# A term no task can date: its day is not printed, so no deadline can come from it.
_OPEN_TERMS = (_WITHIN, _COUNTED_TERM, _TIME_GIVEN, _VAGUE_MOMENT, _WEEKDAY_TERM, _ENGLISH_VAGUE)
# The terms whose words `term_phrase` quotes for a task without a date.
_TERM_PATTERNS = (*_OPEN_TERMS, _BEFORE_A_DATE, _TERM_WORDS, _ENGLISH_BEFORE_A_DATE)
# The term words that say little by themselves: "maandag t/m vrijdag", "het termijnbedrag".
_TELLING_WORDS = re.compile(
    r"(?!termijnbedrag|(?:t/m|tot\s+en\s+met)\s+(?!\d))(?:" + _TERM_WORDS.pattern + r")",
    re.IGNORECASE,
)
# The same patterns in the order `term_phrase` quotes them: a rank only when no earlier one
# is in the letter. "U krijgt over twee weken bericht" is often about the sender.
_PHRASE_RANKS = (
    (
        _WITHIN,
        _COUNTED_TERM,
        _VAGUE_MOMENT,
        _ENGLISH_VAGUE,
        _BEFORE_A_DATE,
        _ENGLISH_BEFORE_A_DATE,
        _TELLING_WORDS,
    ),
    (_TIME_GIVEN, _WEEKDAY_TERM),
    (_TERM_WORDS,),
)

# A line break after a hyphen, with a letter on both sides (so no date or number).
_BROKEN_WORD = re.compile(r"(?<=[^\W\d_])-[ \t\r]{0,3}\n[ \t]{0,3}(?=[^\W\d_])")
_WRONG_ACCENTS = str.maketrans({"ò": "ó", "Ò": "Ó"})


def _readings(text: str) -> tuple[str, ...]:
    """The text as the term patterns read it: NFC (OCR and PDF text often holds "vóór" as
    `o` plus a combining accent), without lookalike letters or the wrong accent of "vòòr".

    Twice when a hyphen ends a line: with the parts joined ("bin-\\nnen") and as it stands
    ("Let op-\\nbinnen 14 dagen"). Which of the two it is, nobody can tell; both are read.
    """
    text = plain_letters(unicodedata.normalize("NFC", text)).translate(_WRONG_ACCENTS)
    joined = _BROKEN_WORD.sub("", text)
    return (text,) if joined == text else (joined, text)


def mentions_term(text: str) -> bool:
    """Whether the letter names a term or deadline in words ("binnen 14 dagen", "binnen 48
    uur", "zes weken de tijd", "uiterlijk", "vóór 1 december", "voor eind december", "voor
    de 15e", "vervaldag", "30 dagen netto", "termijn"), asks for something at once ("per
    omgaande", "zo spoedig mogelijk"), or names an appointment ("zitting", "spreekuur",
    "afspraak", "om 10.00 uur"); and the English forms ("within 14 days", "by the end of").

    Pure, and linear in the text (bounded or non-nested quantifiers). The models miss such
    terms, so a letter that names one is not confirmed unless every action has a date. The
    text is read as `_readings` gives it. Blocking too often is better than too rarely: a
    word that merely contains "termijn" matches too. A bare date is `_dates_ahead`'s: it
    needs today.
    """
    patterns = (*_TERM_PATTERNS, _URGENT, _APPOINTMENT)
    return any(p.search(reading) for reading in _readings(text) for p in patterns)


def _names_open_term(text: str) -> bool:
    """Whether `text` (of `_readings`) names a term without a printed day ("binnen 14
    dagen"). A task's deadline is always a printed date, so no task can hold this one."""
    return any(p.search(text) for p in (*_OPEN_TERMS, _URGENT))


_EN_MONTH_NUMBERS = {name: number for number, name in enumerate(_EN_MONTHS.split("|"), start=1)}
_EN_MONTH_NUMBERS |= {"mar": 3, "oct": 10}  # the short ones Dutch does not share
_ALL_MONTHS = MONTH_NAMES_PATTERN + "|" + _EN_MONTHS + "|mar|oct"
_YEAR = r"(?P<year>(?:19|20)\d{2})"
# Every way a letter prints a day. A numeric day without a year ("1-12") only counts right
# after a word that makes it a date; elsewhere it is a house number or a range.
_PRINTED_DATES = (
    re.compile(r"(?<!\d)" + _YEAR + r"-(?P<month>\d{2})-(?P<day>\d{2})(?!\d)"),
    re.compile(
        r"(?<![\d/.-])(?P<day>\d{1,2})\s?[-/.]\s?(?P<month>\d{1,2})\s?[-/.]\s?"
        r"(?P<year>(?:19|20)\d{2}|\d{2})(?!\d|[-/.]\d)"
    ),
    re.compile(
        r"(?<!\d)(?P<day>\d{1,2})(?:e|de|ste|st|nd|rd|th)?\s+(?:of\s+)?"
        r"(?P<month>" + _ALL_MONTHS + r")\b\.?(?:,?\s*" + _YEAR + r"(?!\d))?",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?P<month>" + _EN_MONTHS + r")\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?\b"
        r"(?:,?\s*" + _YEAR + r"(?!\d))?",
        re.IGNORECASE,
    ),
    # "by Jan 15": a short month before its day, only after such a word.
    re.compile(
        r"\b(?:by|before|until|than|due|on)\s+(?P<month>" + _EN_SHORT_MONTHS + r")\.?\s+"
        r"(?P<day>\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*" + _YEAR + r"(?!\d))?",
        re.IGNORECASE,
    ),
    # "01/15/2027": the American order, only where the Dutch one gives no month.
    re.compile(
        r"(?<![\d/.-])(?P<month>0?[1-9]|1[0-2])/(?P<day>1[3-9]|2\d|3[01])/" + _YEAR + r"(?![\d/])"
    ),
    re.compile(
        r"\b(?:v[oó][oó]r|tot|uiterlijk|t/m|before|by|until|(?:later|due)\s+(?:dan|than|on))"
        r"[:\s]+(?P<year>)(?:op\s+)?(?:(?:"
        + _WEEKDAYS
        + "|"
        + _EN_WEEKDAYS
        + r"|(?:"
        + _SHORT_WEEKDAYS
        + r")\.?),?\s+)?"
        r"(?P<day>\d{1,2})[-/](?P<month>\d{1,2})(?!\d|[-/.]\d)",
        re.IGNORECASE,
    ),
)
# What makes the date right after it a term: "uiterlijk op", "Uiterste betaaldatum:", "tot".
# Between a term word and its date may stand a clock time, "a.s.", "d.d." or a short weekday
# ("vr."), no other number or stop.
_CUE_WINDOW = 90
_TERM_CUE = re.compile(
    r"(?:" + _TERM_WORDS.pattern + r")"
    r"(?:a\.s\.|d\.d\.|\b(?:" + _SHORT_WEEKDAYS + r")\.(?=\s+$)|\d{1,2}:\d{2}"
    r"|\d{1,2}(?:\.\d{2})?(?=\s*u(?:ur)?\b)|[^\d.!?]){0,60}$"
    r"|\b(?:v[oó][oó]r|tot|before|by|until)[:\s]+(?:(?:de|the)\s+)?"
    r"(?:(?:a\.s\.|aanstaande|komende|volgende|next|this)\s+)?"
    r"(?:(?:" + _WEEKDAYS + "|" + _EN_WEEKDAYS + r"|(?:" + _SHORT_WEEKDAYS + r")\.?),?\s+)?$",
    re.IGNORECASE,
)
# "uw brief van 12 juni": a date without a year here is a day that was, however long ago.
_REFERENCE = re.compile(
    r"\buw\s+(?:e-?mail|brief|aanvraag|schrijven|bericht)\s+(?:van|d\.d\.)\s+$", re.IGNORECASE
)
# A date without a year that passed at most this long ago is that day ("uw brief van 2
# november"); any other is read as the next one, so an old one blocks rather than slips by.
_JUST_PASSED = timedelta(days=120)
# Stands for a day that does not exist: later than any deadline, so no task ever has it.
_NO_SUCH_DAY = date.max


def _dates_ahead(text: str, today: date, letter_date: date) -> tuple[set[date], set[date]]:
    """The days after today that `text` (of `_readings`) prints, and the days that are a
    term: a day after a term word, or any day ahead in a letter that names an appointment.

    A term counts from the letter's date, also when it has passed since: the letter waited,
    and a person must know. On the letter's own date the term word must stand on the same
    line: in a table that date often comes right under "Vervaldatum". A day that does not
    exist ("vóór 31 november") is a term too, as `_NO_SUCH_DAY`. Linear in the text: each
    date looks back over a fixed window."""
    appointment = _APPOINTMENT.search(text) is not None
    ahead: set[date] = set()
    terms: set[date] = set()
    for pattern in _PRINTED_DATES:
        for found in pattern.finditer(text):
            day = _day_of(found["day"], found["month"], found["year"] or "", today)
            if day is None:
                if not _meant_as_date(found["day"], found["month"], found["year"] or ""):
                    continue
                day = _NO_SUCH_DAY
            if day < letter_date:
                continue
            # Where the date itself starts, whichever of its parts comes first.
            start = min(found.start(part) for part in ("day", "month", "year") if found[part])
            before = text[max(0, start - _CUE_WINDOW) : start]
            if not found["year"] and _REFERENCE.search(before):
                continue
            if day == letter_date:
                before = before.rsplit("\n", 1)[-1]
            is_ahead = today < day < _NO_SUCH_DAY
            if is_ahead:
                ahead.add(day)
            if (appointment and is_ahead) or _TERM_CUE.search(before):
                terms.add(day)
    return ahead, terms


def _meant_as_date(day: str, month: str, year: str) -> bool:
    """Whether what is no day still looks like one ("31 november", "31-11"), and not like a
    range ("voor 12-14 personen")."""
    if year or not month.isdigit():
        return True
    return 1 <= int(day) <= 31 and 1 <= int(month) <= 12


def _day_of(day: str, month: str, year: str, today: date) -> date | None:
    """The day a printed date means, None when there is no such day."""
    name = month.lower()
    number = int(month) if month.isdigit() else MONTH_NUMBERS.get(name) or _EN_MONTH_NUMBERS[name]
    if year:
        return _date_or_none(int(year) + (2000 if len(year) == 2 else 0), number, int(day))
    # Up to eight years ahead: 29 February can be that far away.
    days = [_date_or_none(today.year + n, number, int(day)) for n in range(-1, 9)]
    return next((d for d in days if d is not None and d >= today - _JUST_PASSED), None)


def _date_or_none(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


# The end of the sentence a term is in: a stop followed by a space or the end, or a line
# break. A stop inside a date ("1.12.2026") or an amount does not end it.
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|\n")
_WHITESPACE = re.compile(r"\s+")
TERM_PHRASE_MAX = 200


def term_phrase(text: str) -> str:
    """The words of the letter that name a term, for a task without a date ("binnen zes
    weken na dagtekening bezwaar maken"): from the first term of the highest rank
    (`_PHRASE_RANKS`) to the end of that sentence, whitespace collapsed, BSNs masked, at most
    200 characters (cut on a word boundary). Empty when `mentions_term(text)` is false, and
    when only a demand to act at once or an appointment makes it true: those words are no
    date to fill in.

    Pure and linear in the text: the term patterns of `mentions_term`, each searched once a reading,
    then one search for the sentence's end.
    """
    first: re.Match[str] | None = None
    for rank, reading in product(_PHRASE_RANKS, _readings(text)):
        found = [m for m in (p.search(reading) for p in rank) if m is not None]
        if found:
            first = min(found, key=lambda m: m.start())
            break
    if first is None:
        return ""
    text = first.string
    start = first.start()
    end_match = _SENTENCE_END.search(text, first.end())
    end = end_match.start() if end_match is not None else len(text)
    # Room for masking and collapsing before the cut; never more than needed.
    raw = text[start : min(end, start + 4 * TERM_PHRASE_MAX)]
    phrase = _WHITESPACE.sub(" ", mask_bsns(raw)).strip()
    if len(phrase) > TERM_PHRASE_MAX:
        cut = phrase[: TERM_PHRASE_MAX + 1]
        space = cut.rfind(" ")
        phrase = cut[:space] if space > 0 else phrase[:TERM_PHRASE_MAX]
    return phrase.rstrip(" ,:-")


def decide_confirmation(
    *,
    payload: ExtractionPayload,
    values: Sequence[ValidatedValue],
    text: str,
    today: date,
) -> ConfirmIn | None:
    """The review to confirm on its own, or None when any guard rail fails (design (b)).

    The hard rule: without at least one task that has a deadline a person looks, whatever
    the letter says. The term patterns miss ordinary sentences, and a letter confirmed
    without a dated task would show as handled. The other rails come on top.

    Pure: no database. The open-proposal rail is the caller's. Only values with a source
    in the letter count as a signal; a generated value (type, summary, description) always
    carries 0.500 and is never judged by its confidence.
    """
    sender = _best(values, "sender", 0)
    letter_date = _best(values, "letter_date", 0)
    if sender is None or letter_date is None:
        return None
    if sender.confidence < NEEDS_ATTENTION_BELOW or letter_date.confidence < NEEDS_ATTENTION_BELOW:
        return None
    if len(sender.value) > _MAX_SENDER:
        return None
    day = date.fromisoformat(letter_date.value)
    if day > today:
        return None  # a letter is not dated in the future: a misread
    document_type = DOCUMENT_TYPES.get(payload.document_type.strip().lower())
    if document_type is None or len(payload.actions) > MAX_ACTIONS:
        return None
    tasks: list[TaskIn] = []
    for group, action in enumerate(payload.actions, start=1):
        task = _task(
            action.type, action.description, action.deadline.value, values, group, day, today
        )
        if task is None:
            return None
        tasks.append(task)
    if all(task.deadline is None for task in tasks):
        return None  # the hard rule; also without any task
    if any(_leaves_a_term(reading, tasks, today, day) for reading in _readings(text)):
        return None
    # The invoice names a due date (any confidence): there must be a payment, and every
    # payment must carry a deadline.
    if any(v.field == "invoice_due_date" for v in values):
        payments = [task for task in tasks if task.type == Task.Type.PAY]
        if not payments or any(task.deadline is None for task in payments):
            return None
    summary = _best(values, "summary", 0)
    if summary is not None and len(summary.value) > _MAX_SUMMARY:
        return None
    return ConfirmIn(
        sender=sender.value,
        document_type=document_type,
        letter_date=day,
        summary=summary.value if summary is not None else "",
        # Without a summary there is nothing the AI wrote.
        summary_by_ai=summary is not None and bool(summary.value.strip()),
        tasks=tasks,
        sets_organisation=False,
    )


def _leaves_a_term(text: str, tasks: Sequence[TaskIn], today: date, letter_date: date) -> bool:
    """Whether `text` (of `_readings`) names a term that is not the date of a task.

    - A term without a printed day ("binnen 14 dagen") never is: a person looks, however
      many tasks have a date.
    - A term with a day must be the deadline of a task. So the same day named twice is one
      term, and a second day needs a second task.
    - With a task without a date, any other sign counts too: a term word, an appointment, or
      a day in the future (the model may have missed what it is for). So it would without
      tasks, but `decide_confirmation` refuses such a letter before it asks.
    """
    if _names_open_term(text):
        return True
    deadlines = {task.deadline for task in tasks}
    ahead, terms = _dates_ahead(text, today, letter_date)
    if terms - deadlines:
        return True
    if tasks and None not in deadlines:
        return False
    return mentions_term(text) or bool(ahead - deadlines)


def _task(
    action_type: str,
    description: str,
    deadline_value: str | None,
    values: Sequence[ValidatedValue],
    group: int,
    letter_date: date,
    today: date,
) -> TaskIn | None:
    code = ACTION_TYPES.get(action_type.strip().lower())
    text = description.strip()
    if code is None or not text or len(text) > _MAX_DESCRIPTION:
        return None
    amount = _quoted_amount(values) if code == Task.Type.PAY else ""
    if not (deadline_value or "").strip():
        return TaskIn(
            type=code,
            description=text,
            deadline_source=Task.DeadlineSource.MANUAL,
            amount=amount,
        )
    found = _best(values, "action_deadline", group)
    if found is None or found.confidence < NEEDS_ATTENTION_BELOW:
        return None
    deadline = date.fromisoformat(found.value)
    if deadline < today or deadline < letter_date:
        return None
    return TaskIn(
        type=code,
        description=text,
        deadline=deadline,
        deadline_source=Task.DeadlineSource.IN_DOCUMENT,
        deadline_quote=found.quote,
        amount=amount,
    )


_PLAIN_AMOUNT = re.compile(r"[0-9]{1,10}\.[0-9]{2}")


def _quoted_amount(values: Sequence[ValidatedValue]) -> str:
    """The invoice's amount for a payment, only when its quote holds it (the validation
    gives zero confidence otherwise): "1234.56", else empty."""
    found = _best(values, "invoice_amount_incl", 0)
    if found is None or found.confidence <= 0 or not _PLAIN_AMOUNT.fullmatch(found.value):
        return ""
    return found.value


def _best(values: Sequence[ValidatedValue], field: str, group: int) -> ValidatedValue | None:
    """The first validated value of a field in a group."""
    return next((v for v in values if v.field == field and v.group == group), None)
