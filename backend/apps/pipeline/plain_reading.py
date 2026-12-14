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
import unicodedata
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
# How far before and after a date its own line (and the line above) is read.
BEFORE = 40
AFTER = 25
# A letter's date is not older than this many years.
MAX_AGE_YEARS = 2
# A known sender shorter than this (after normalising) matches nothing.
SENDER_MIN = 2
# A known sender of at most this many characters ("ING", "KPN", "NS") is too easily a
# stray word: it counts only written exactly so, as a whole word, in the first
# `SHORT_SENDER_LINES` lines of the letterhead, on a line that is not the address block.
SHORT_SENDER_MAX = 3
SHORT_SENDER_LINES = 3


# The passes of `letter_date`, in order.
_LABELLED = "labelled"
_LETTERHEAD = "letterhead"
_PLACE_LINE = "place_line"


@dataclass(frozen=True)
class Found:
    """What plain reading found: the value (an ISO date for a letter date) and the exact
    text it came from."""

    value: str
    quote: str


_MONTHS = {
    "jan": 1, "januari": 1, "feb": 2, "febr": 2, "februari": 2, "mrt": 3, "maart": 3,
    "apr": 4, "april": 4, "mei": 5, "jun": 6, "juni": 6, "jul": 7, "juli": 7, "aug": 8,
    "augustus": 8, "sep": 9, "sept": 9, "september": 9, "okt": 10, "oktober": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}  # fmt: skip
_MONTH_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
# Blanks inside a line: a space, a tab, a no-break space (PDF text layers).
_SP = r"[ \t\u00a0]"
_BLANKS = " \t\u00a0"

_DATE = re.compile(
    r"(?<![\d/.-])(?:"
    r"(?P<iso_year>\d{4})-(?P<iso_month>\d{2})-(?P<iso_day>\d{2})"
    r"|(?P<num_day>\d{1,2})(?P<sep>[-/])(?P<num_month>\d{1,2})(?P=sep)(?P<num_year>\d{4})"
    r"|(?P<named_day>\d{1,2})"
    + _SP
    + r"{1,3}(?P<named_month>"
    + _MONTH_NAMES
    + r")\.?"
    + _SP
    + r"{1,3}(?P<named_year>\d{4})"
    r")(?![\d/-])",
    re.IGNORECASE,
)
# A label right before the date on its line: "Datum", "Datum:", "Dagtekening". The left
# boundary keeps "Vervaldatum" and "Geboortedatum" out.
_LABEL = re.compile(
    r"(?<!\w)(?P<label>(?:datum|dagtekening)" + _SP + r"{0,3}:?)" + _SP + r"{0,3}$",
    re.IGNORECASE,
)
# A label alone on the line above the date (letters laid out in columns).
_LABEL_LINE = re.compile(
    r"^" + _SP + r"{0,8}(?P<label>(?:datum|dagtekening)" + _SP + r"{0,3}:?)" + _SP + r"{0,3}$",
    re.IGNORECASE,
)
# In the letterhead only: a place of one or two capitalised words and a comma that open
# the date's line ("Amsterdam, ", "Den Haag, ", "'s-Hertogenbosch, ").
_UPPER = "A-Z\u00c0-\u00d6\u00d8-\u00de"
_PLACE = re.compile(
    r"^" + _SP + r"{0,8}(?P<label>(?:'s-)?[" + _UPPER + r"][^\W\d_]{1,30}"
    r"(?:,| [" + _UPPER + r"][^\W\d_]{1,30},))" + _SP + r"{0,3}$"
)
_WEEKDAYS = frozenset(
    {"maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"}
)
# Words before a date (on its line, or alone on the line above) that point elsewhere: a
# deadline, a period, a birth date, the reader's own letter, a reference, a weekday.
_BLOCK_WORDS = re.compile(
    r"(?<!\w)(?:betalen|betaal|uiterlijk|uiterste|v[o\u00f3][o\u00f3]r|geboren|verval|vervalt"
    r"|periode|t/m|tot|vanaf|sinds|per|op|geldig|termijn|ontvangen|ingang|afspraak|d\.d\."
    r"|nummer|nr|kenmerk|uw" + _SP + r"{1,3}brief|brief" + _SP + r"{1,3}van"
    r"|maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)(?!\w)",
    re.IGNORECASE,
)
# A compound that ends in one of these names another date or a number: "Vervaldatum",
# "Uiterste betaaldatum", "Geboortedatum", "Ingangsdatum", "Factuurnummer".
_BLOCK_COMPOUND = re.compile(r"[^\W\d_](?:datum|nummer|kenmerk)(?!\w)", re.IGNORECASE)
# Right before a date: the end of a period ("1 november 2026 - 30 november 2026").
_RANGE_BEFORE = re.compile(r"\d" + _SP + r"{0,3}[-\u2013]" + _SP + r"{0,3}$")
# Right after a date: the start of a period ("3 december 2026 t/m ...", "... - 4 januari").
_BLOCK_AFTER = re.compile(
    r"^" + _SP + r"{0,3}(?:t/m|tot(?!\w)|[-\u2013]" + _SP + r"{0,3}\d)", re.IGNORECASE
)
# A line of the address block: it opens with the reader's name ("T.a.v.", "Dhr.", ...) or
# holds a Dutch postcode ("1234 AB").
_ADDRESSEE = re.compile(
    r"^" + _SP + r"{0,8}(?:t\.?a\.?v\.?|aan|dhr\.?|mevr\.?|de" + _SP + r"heer|mevrouw"
    r"|fam\.?|familie)(?!\w)",
    re.IGNORECASE,
)
_POSTCODE = re.compile(r"(?<!\d)\d{4}" + _SP + r"?[A-Z]{2}(?![A-Za-z])")


def letter_date(text: str, *, today: date) -> Found | None:
    """The letter's own date: the first labelled date in its opening ("Datum" on the date's
    line or alone on the line above), else the first date in its letterhead (also after a
    place: "Amsterdam, ..."), else the first place-and-date line in its opening (the date's
    whole line: "Teststad, 11 december 2026" below the address block). A date after
    `today`, older than `MAX_AGE_YEARS`, a two-digit year, or an unlabelled date with a
    word before it that points elsewhere ("uiterlijk", "voor", "Uw brief van",
    "periode", "t/m", "Vervaldatum", "maandag", ...) is passed over; when nothing else
    qualifies, None."""
    oldest = _years_before(today, MAX_AGE_YEARS)
    opening = text[:LABEL_WINDOW]
    head = letterhead(text)
    # The letterhead is the start of the text, so its dates come before any place-and-date
    # line further down: the passes keep the first qualifying date in the text.
    for source, mode in ((opening, _LABELLED), (head, _LETTERHEAD), (opening, _PLACE_LINE)):
        for match in _DATE.finditer(source):
            found = _judge(source, match, oldest, today, mode=mode)
            if found is not None:
                return found
    return None


def sender(text: str, known: Sequence[str], *, exclude: Sequence[str] = ()) -> Found | None:
    """A sender this workspace confirmed before (`known`) whose words are in the letterhead
    as whole words, ignoring case and accents (a short one, see `SHORT_SENDER_MAX`, only
    written exactly so near the top). Only when exactly one matches, or when the longest
    match holds every other one as whole words ("Belastingdienst" in "Belastingdienst
    Toeslagen"); otherwise None. A known sender that is, or is part of, a name in
    `exclude` (the workspace's own name, its persons' names and variants) never counts:
    the letterhead holds the reader's address. Two spellings of one name ("KPN", "kpn")
    are one sender: the first one in `known` is the value."""
    head_text = letterhead(text)
    head = prepare(head_text)
    if not head.normalised:
        return None
    excluded = [key for key in (searchable(name) for name in exclude) if key]
    seen: set[str] = set()
    hits: list[tuple[str, str, tuple[int, int]]] = []
    for name in known:
        key = searchable(name)
        if len(key) < SENDER_MIN or key in seen:
            continue
        seen.add(key)
        if any(_words_in(key, other) for other in excluded):
            continue
        if len(key) <= SHORT_SENDER_MAX:
            span = _short_span(head_text, name.strip())
        else:
            span = find_phrase(head, name, whole_words=True)
        if span is not None:
            hits.append((key, name.strip(), span))
    if not hits:
        return None
    key, name, (start, end) = max(hits, key=lambda hit: len(hit[0]))
    if any(other != key and not _words_in(other, key) for other, _, _ in hits):
        return None
    return Found(value=name, quote=head_text[start:end])


def _words_in(needle: str, haystack: str) -> bool:
    """Whether the normalised `needle` is `haystack` or a whole-word part of it."""
    return needle == haystack or find_phrase(haystack, needle, whole_words=True) is not None


def _short_span(head: str, name: str) -> tuple[int, int] | None:
    pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)")
    offset = 0
    for index, line in enumerate(head.split("\n")):
        if index == SHORT_SENDER_LINES:
            break
        if not (_ADDRESSEE.search(line) or _POSTCODE.search(line)):
            match = pattern.search(line)
            if match is not None:
                return offset + match.start(), offset + match.end()
        offset += len(line) + 1
    return None


def _judge(
    text: str, match: re.Match[str], oldest: date, today: date, *, mode: str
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
    if _BLOCK_AFTER.match(after) or _RANGE_BEFORE.search(before):
        return None
    # The line above, when the date (or a place and the date) opens its line: a label
    # alone there, or a blocking word ("Betaal uiterlijk:" above "Teststad, 30 november").
    opens_line = not before.strip(_BLANKS) or (
        window_start == line_start and _PLACE.match(before) is not None
    )
    above, above_whole = _line_above(text, line_start) if opens_line else ("", False)
    if mode == _PLACE_LINE:
        return _place_line(text, match, value, before, above, window_start, line_start)
    label = _LABEL.search(before)
    if label is not None:
        return Found(value.isoformat(), text[window_start + label.start("label") : end])
    above_label = _LABEL_LINE.match(above) if above_whole else None
    if above_label is not None:
        quote_start = line_start - 1 - len(above) + above_label.start("label")
        return Found(value.isoformat(), text[quote_start:end])
    if mode != _LETTERHEAD or _blocked(before) or _blocked(above):
        return None
    place = _PLACE.match(before) if window_start == line_start else None
    if place is not None and place["label"].rstrip(",").lower() not in _WEEKDAYS:
        return Found(value.isoformat(), text[window_start + place.start("label") : end])
    return Found(value.isoformat(), text[start:end])


def _place_line(
    text: str,
    match: re.Match[str],
    value: date,
    before: str,
    above: str,
    window_start: int,
    line_start: int,
) -> Found | None:
    """A place and a date that make up their whole line ("Teststad, 11 december 2026"),
    anywhere in the opening: below the address block, where Dutch letters often put it."""
    end = match.end()
    line_end = text.find("\n", end, end + AFTER)
    rest = text[end : line_end if line_end != -1 else end + AFTER]
    if rest.strip(_BLANKS) or (line_end == -1 and end + AFTER < len(text)):
        return None
    if window_start != line_start or _blocked(before) or _blocked(above):
        return None
    place = _PLACE.match(before)
    if place is None or place["label"].rstrip(",").lower() in _WEEKDAYS:
        return None
    return Found(value.isoformat(), text[window_start + place.start("label") : end])


def _line_above(text: str, line_start: int) -> tuple[str, bool]:
    """The end (at most `BEFORE` characters) of the line above the one starting at
    `line_start`, and whether that is the whole line."""
    if line_start == 0:
        return "", False
    limit = max(0, line_start - 1 - BEFORE)
    newline = text.rfind("\n", limit, line_start - 1)
    whole = newline != -1 or limit == 0
    return text[newline + 1 if newline != -1 else limit : line_start - 1], whole


def _blocked(window: str) -> bool:
    folded = unicodedata.normalize("NFC", window)
    return bool(_BLOCK_WORDS.search(folded) or _BLOCK_COMPOUND.search(folded))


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
