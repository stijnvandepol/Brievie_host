"""Dutch legal terms Brievie may calculate (spec S 7, SPEC 10.7).

One rule today: the objection term of the Algemene wet bestuursrecht (six weeks, art. 6:7,
starting the day after the decision was made known, art. 6:8). The rules are a typed,
frozen table instead of YAML files (no parser dependency for one rule; docs/DECISIONS.md):
a second rule moves them to data files.

Pure: no database, no Django. A calculated date is only ever a proposal a person confirms;
the autopilot never confirms it (`apps.pipeline.autopilot.decide_confirmation` only takes
dates the letter prints).
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from apps.common.privacy import mask_bsns


@dataclass(frozen=True)
class TermRule:
    id: str
    version: int
    weeks: int
    # The letter types (`Document.Type` codes) the rule applies to.
    applies_to: tuple[str, ...]
    # The task type it dates.
    task_type: str
    source: str
    url: str
    checked_on: date


AWB_6_7: Final = TermRule(
    id="awb_6_7",
    version=1,
    weeks=6,
    applies_to=("decision", "assessment"),
    task_type="object",
    source="Awb art. 6:7 en 6:8",
    url="https://wetten.overheid.nl/BWBR0005537/#Hoofdstuk6_Afdeling6.2_Artikel6:7",
    checked_on=date(2026, 12, 10),
)
RULES: Final[dict[str, TermRule]] = {AWB_6_7.id: AWB_6_7}


def objection_deadline(letter_date: date | None, today: date) -> date | None:
    """The last day to object: the letter's date plus six weeks.

    Awb 6:8 starts the term the day after the decision was made known, usually the day it
    was sent, which is often but not always the letter's date; the card says so. A term
    that ends on a weekend or holiday is not extended (Algemene termijnenwet): the date
    errs early, the safe side. None without a letter date, for a date in the future (a
    misread), or when the term has already ended.
    """
    if letter_date is None or letter_date > today:
        return None
    end = letter_date + timedelta(weeks=AWB_6_7.weeks)
    return None if end < today else end


# "bezwaar", "bezwaarschrift", "bezwaartermijn", "Bezwaar maken": the word, then the words
# that say an objection can be made, read in a bounded window around it.
_OBJECTION = re.compile(r"bezwaar", re.IGNORECASE)
_MAKE = re.compile(r"maken|indienen|termijn|aantekenen|instellen", re.IGNORECASE)
_WINDOW_BEFORE = 60
_WINDOW_AFTER = 80
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|\n\s*\n")
_WHITESPACE = re.compile(r"\s+")
QUOTE_MAX = 200


def _objection_match(text: str) -> re.Match[str] | None:
    """The first "bezwaar" with a word of making an objection close to it. Each window is
    bounded, so the scan is linear in the text."""
    for found in _OBJECTION.finditer(text):
        start = max(0, found.start() - _WINDOW_BEFORE)
        if _MAKE.search(text, start, min(len(text), found.end() + _WINDOW_AFTER)):
            return found
    return None


def names_objection(text: str) -> bool:
    """Whether the letter says that one can object ("U kunt bezwaar maken", "binnen zes
    weken een bezwaarschrift indienen", "de bezwaartermijn")."""
    return _objection_match(unicodedata.normalize("NFC", text)) is not None


def objection_quote(text: str) -> str:
    """The letter's sentence about objecting, for "Waar staat dit?": from the start of the
    sentence that holds the first match to its end, whitespace collapsed, BSNs masked, at
    most 200 characters (cut on a word). Empty when `names_objection` is false."""
    text = unicodedata.normalize("NFC", text)
    found = _objection_match(text)
    if found is None:
        return ""
    lower = max(0, found.start() - 2 * QUOTE_MAX)
    start = lower
    for end_match in _SENTENCE_END.finditer(text, lower, found.start()):
        start = end_match.end()
    after = _SENTENCE_END.search(text, found.end(), found.end() + 2 * QUOTE_MAX)
    end = after.end() if after is not None else min(len(text), found.end() + QUOTE_MAX)
    sentence = _WHITESPACE.sub(" ", mask_bsns(text[start:end])).strip()
    if len(sentence) > QUOTE_MAX:
        cut = sentence[: QUOTE_MAX + 1]
        space = cut.rfind(" ")
        sentence = cut[:space] if space > 0 else sentence[:QUOTE_MAX]
    return sentence


@dataclass(frozen=True)
class ObjectionProposal:
    deadline: date
    rule: str
    quote: str


def objection_proposal(
    *,
    document_type: str,
    letter_date: date | None,
    text: str,
    has_object_deadline: bool,
    today: date,
) -> ObjectionProposal | None:
    """The calculated objection term a review proposes (S 7): only for a decision or an
    assessment that names bezwaar and has no object action with a date the letter prints,
    and only while the term runs."""
    if document_type not in AWB_6_7.applies_to or has_object_deadline:
        return None
    deadline = objection_deadline(letter_date, today)
    if deadline is None or not names_objection(text):
        return None
    return ObjectionProposal(deadline=deadline, rule=AWB_6_7.id, quote=objection_quote(text))


def calculated_deadline(
    rule_id: str, *, document_type: str, task_type: str, letter_date: date | None, today: date
) -> date | None:
    """The date a rule gives for this letter and task, as the server recomputes it at
    confirm; None when the rule is unknown, does not apply to this letter type or task
    type, or gives no date (`objection_deadline`)."""
    rule = RULES.get(rule_id)
    if rule is None or document_type not in rule.applies_to or task_type != rule.task_type:
        return None
    return objection_deadline(letter_date, today)
