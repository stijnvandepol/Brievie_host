"""Plain reading: a letter's sender and date from its text, without an AI service.

Pure functions, like `apps.rules.engine`: no Django, no database. The pipeline runs them
when a workspace has no AI provider, and stores what they find as ordinary proposals with
a modest confidence (`CONFIDENCE`), so a person always confirms and nothing automatic
builds on them.

Both functions block rather than guess: a date that may be a deadline, a period or a
birth date gives nothing, and a sender is only one this workspace confirmed before. Every
regex is linear-time (bounded quantifiers, no nested repetition), and the windows around
a date are a fixed number of characters, so a hostile text of any length stays cheap.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from apps.common.text import find_phrase, prepare, searchable
from apps.rules.engine import letterhead

# The `Extraction.provider` of a plain proposal: no AI service read the letter.
PROVIDER = "plain"
# Below `AUTO_APPLY_FROM` (0.8) and `PRESELECT_FROM` (0.85): nothing automatic uses it,
# and above 0, so the list and the review show it as a proposal.
CONFIDENCE = Decimal("0.500")

# A labelled date ("Datum: ...") counts only in the opening of the letter: further on a
# "Datum" is more often a line of a table (payments, appointments) than the letter's own.
LABEL_WINDOW = 3000
# How far before and after a date its own line is read for a label or a blocking word.
BEFORE = 40
AFTER = 25
# A letter's date is not older than this many years.
MAX_AGE_YEARS = 2
# A known sender shorter than this (after normalising) is too likely to be a stray word.
SENDER_MIN = 3


@dataclass(frozen=True)
class Found:
    """What plain reading found: the value (an ISO date for a letter date) and the exact
    text it came from."""

    value: str
    quote: str


_MONTHS = {
    "jan": 1, "januari": 1, "feb": 2, "februari": 2, "mrt": 3, "maart": 3, "apr": 4,
    "april": 4, "mei": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7, "aug": 8,
    "augustus": 8, "sep": 9, "sept": 9, "september": 9, "okt": 10, "oktober": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}  # fmt: skip
_MONTH_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))

_DATE = re.compile(
    r"(?<![\d/.-])(?:"
    r"(?P<iso_year>\d{4})-(?P<iso_month>\d{2})-(?P<iso_day>\d{2})"
    r"|(?P<num_day>\d{1,2})(?P<sep>[-/])(?P<num_month>\d{1,2})(?P=sep)(?P<num_year>\d{4})"
    r"|(?P<named_day>\d{1,2})[ \t]{1,3}(?P<named_month>" + _MONTH_NAMES + r")\.?"
    r"[ \t]{1,3}(?P<named_year>\d{4})"
    r")(?![\d/-])",
    re.IGNORECASE,
)
# A label right before the date: "Datum", "Datum:", "Dagtekening". The left boundary keeps
# "Vervaldatum" and "Geboortedatum" out.
_LABEL = re.compile(r"(?<!\w)(?P<label>(?:datum|dagtekening)[ \t]{0,3}:?)[ \t]{0,3}$", re.I)
# A place and a comma that open the line: "Amsterdam, ", "'s-Hertogenbosch, ".
_PLACE = re.compile(r"^[ \t]{0,8}(?P<label>(?:'s-)?[^\W\d_](?:[^\W\d_]|[' -]){1,40},)[ \t]{0,3}$")
# Words before a date on its line that point elsewhere: a deadline, a period, a birth date.
_BLOCK_BEFORE = re.compile(
    r"(?<!\w)(?:betalen|betaal|uiterlijk|v[oó][oó]r|geboortedatum|geboren|vervaldatum"
    r"|verval|vervalt|periode|t/m|tot|vanaf|geldig|termijn)(?!\w)",
    re.IGNORECASE,
)
# Right before a date: the end of a period ("1 november 2026 - 30 november 2026").
_RANGE_BEFORE = re.compile(r"\d[ \t]{0,3}[-\u2013][ \t]{0,3}$")
# Right after a date: the start of a period ("3 december 2026 t/m ...", "... - 4 januari").
_BLOCK_AFTER = re.compile(r"^[ \t]{0,3}(?:t/m|tot(?!\w)|[-\u2013][ \t]{0,3}\d)", re.IGNORECASE)


def letter_date(text: str, *, today: date) -> Found | None:
    """The letter's own date: the first labelled date in its opening, else the first date
    in its letterhead. A date after `today`, older than `MAX_AGE_YEARS`, or with a word
    on its line that points elsewhere ("uiterlijk", "vóór", "periode", "t/m",
    "geboortedatum", ...) is passed over; when nothing else qualifies, None."""
    oldest = _years_before(today, MAX_AGE_YEARS)
    opening = text[:LABEL_WINDOW]
    for match in _DATE.finditer(opening):
        found = _judge(opening, match, oldest, today, labelled_only=True)
        if found is not None:
            return found
    head = letterhead(text)
    for match in _DATE.finditer(head):
        found = _judge(head, match, oldest, today, labelled_only=False)
        if found is not None:
            return found
    return None


def sender(text: str, known: Sequence[str]) -> Found | None:
    """A sender this workspace confirmed before (`known`) whose words are in the letterhead
    as whole words, ignoring case and accents. When several are, the longest; when the
    longest is a tie, None. Two spellings of one name ("KPN", "kpn") are one sender: the
    first one in `known` is the value."""
    head = prepare(letterhead(text))
    if not head.normalised:
        return None
    seen: set[str] = set()
    hits: list[tuple[int, str, str]] = []
    for name in known:
        key = searchable(name)
        if len(key) < SENDER_MIN or key in seen:
            continue
        seen.add(key)
        span = find_phrase(head, name, whole_words=True)
        if span is None:
            continue
        hits.append((len(key), name.strip(), " ".join(head.original[span[0] : span[1]].split())))
    if not hits:
        return None
    longest = max(length for length, _, _ in hits)
    best = [(name, quote) for length, name, quote in hits if length == longest]
    if len(best) > 1:
        return None
    name, quote = best[0]
    return Found(value=name, quote=quote)


def _judge(
    text: str, match: re.Match[str], oldest: date, today: date, *, labelled_only: bool
) -> Found | None:
    value = _as_date(match)
    if value is None or not oldest <= value <= today:
        return None
    start, end = match.span()
    line_start = text.rfind("\n", max(0, start - BEFORE), start) + 1
    window_start = max(line_start, start - BEFORE)
    before = text[window_start:start]
    line_end = text.find("\n", end, end + AFTER)
    after = text[end : line_end if line_end != -1 else end + AFTER]
    if _BLOCK_BEFORE.search(before) or _RANGE_BEFORE.search(before) or _BLOCK_AFTER.match(after):
        return None
    label = _LABEL.search(before)
    if label is None and window_start == line_start:
        label = _PLACE.match(before)
    if label is not None:
        quote_start = window_start + label.start("label")
    elif labelled_only:
        return None
    else:
        quote_start = start
    return Found(value=value.isoformat(), quote=text[quote_start:end])


def _as_date(match: re.Match[str]) -> date | None:
    if match["iso_year"]:
        year, month, day = match["iso_year"], match["iso_month"], match["iso_day"]
    elif match["num_year"]:
        year, month, day = match["num_year"], match["num_month"], match["num_day"]
    else:
        year, day = match["named_year"], match["named_day"]
        month = str(_MONTHS[match["named_month"].lower()])
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _years_before(today: date, years: int) -> date:
    try:
        return today.replace(year=today.year - years)
    except ValueError:  # 29 February
        return today.replace(year=today.year - years, day=28)
