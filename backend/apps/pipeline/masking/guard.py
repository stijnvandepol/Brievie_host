"""The guard: the last check on text about to go to an AI service.

It shares no decision with the masker on purpose: a rule that missed something in the
letter would miss it here too. It imports nothing from the masker's detectors (no
dictionary, pattern, shape or span module); it has its own, simpler and looser rules,
reads the outgoing text with our tags blanked out, and blocks on any hit. Only the tag
format (`tags`), text folding (`apps.common.text`) and the BSN rule every text gets
(`apps.common.privacy`) are shared.

- names: every word of every name the workspace knows (display name, variants; under
  `strict` also the senders), and each name whole, compared after folding case and
  accents and dropping every space, line break and punctuation mark, so "Jan de Vr-\\nies"
  and "DEVRIES" are caught. A surname word counts in any case ("bakker", "de vries"); a
  given name (the first word) only with a capital, so "jan" the month abbreviation in
  lower case passes, and a given name that is a month word with a day right before it or
  a year right after it ("1 Jan 2027") is a date.
  Otherwise a date or an amount around a name never hides it;
- addresses: every known address part with a digit, compared the same way, and every
  four digits and two letters ("1234 AB", "1234ab", "1234  ab"), except a two-letter word
  or unit in lower case ("1500 km", "2026 af") and a year before a word in capitals
  ("IN 2026 EN");
- contact: every `@` between two word characters (with the token around it);
- numbers: every known IBAN and customer number (spaces, dots, line breaks ignored),
  every IBAN shape (two letters, two digits, then letters and digits in groups, also over
  two lines), licence plates, and every run of nine or more digits in groups ("1234 5678
  9", "06-12345678") that is no plausible date or amount; a run that looks like a phone
  number counts under contact when numbers are not masked;
- the BSN, whatever the policy.

Each rule runs only for a category the policy masks. Linear: one pass per rule.
"""

import bisect
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from apps.common.privacy import find_bsns
from apps.common.text import Prepared, normalise, prepare
from apps.pipeline.masking.tags import tag_spans
from apps.pipeline.masking.values import Category, KnownEntities, MaskCounts, MaskPolicy

# What our tags become while the guard reads: one character that is neither a letter
# nor a digit and that no rule takes.
BLANK = "\uffff"

_MIN_LENGTH = 3
_PARTICLES = frozenset({"van", "de", "der", "den", "ter", "ten", "te", "het", "in", "op",
                        "la", "le", "du", "von", "da", "di", "el", "al"})  # fmt: skip
_AT = re.compile(r"[\w.%+\-]{1,64}@[\w\-][\w.\-]{0,253}")
_DIGITS = re.compile(r"[0-9]{1,40}")
_DIGIT_GAPS = frozenset(" .-/()\u00a0\u2013")
_LONG_RUN = 9
# Six letters and digits in three hyphenated groups, both kinds present: a licence plate.
_PLATE = re.compile(r"(?<![\w-])[A-Z0-9]{1,3}-[A-Z0-9]{1,3}-[A-Z0-9]{1,3}(?![\w-])")
_ADDRESS_PARTS = re.compile(r"[,;\n]")
# An IBAN: contiguous (any case), or in groups of four with one gap or one line break.
_IBAN_WHOLE = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}[0-9A-Za-z]{11,30}(?![0-9A-Za-z])")
_IBAN_GROUPS = re.compile(
    r"(?<![0-9A-Za-z])[A-Z]{2}[0-9]{2}(?:[ \u00a0\-]{1,2}\n?|\n)[0-9A-Z]{4}"
    r"(?:(?:[ \u00a0\-]{1,2}\n?|\n)[0-9A-Z]{1,4}){1,7}(?![0-9A-Za-z])"
)
_POSTCODE = re.compile(r"(?<![0-9A-Za-z])([1-9][0-9]{3})[ \u00a0]{0,2}([A-Za-z]{2})(?![0-9A-Za-z])")
# Two letters after four digits that, in lower case, are a unit or a word.
_NOT_POSTCODE = frozenset({
    "km", "kg", "cm", "mm", "ml", "cl", "dl", "kw", "mb", "gb", "kb", "pk", "en", "in",
    "op", "of", "te", "om", "nu", "al", "er", "is", "de", "na", "uw", "ca", "st", "eu",
    "af", "an", "at", "by", "he", "it", "no", "on", "or", "to", "we", "ja", "ik", "zo",
    "sa", "sd", "ss",
})  # fmt: skip
_YEAR_WORDS = frozenset({"AN", "AT", "BY", "DE", "EN", "HE", "IN", "IS", "IT", "NO", "OF",
                         "ON", "OP", "OR", "TE", "TO", "UW", "WE", "SA", "SD", "SS"})  # fmt: skip
_MONTHS = (
    "januari|februari|maart|april|mei|juni|juli|augustus|september|oktober|november"
    "|december|jan|feb|mrt|apr|jun|jul|aug|sept|sep|okt|nov|dec"
)
_NUMERIC_DATE = re.compile(
    r"(?<![\d\-/.])(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?![\-/.]?\d)"
    r"|(?<![\d\-/.])(\d{4})-(\d{1,2})-(\d{1,2})(?![\-/.]?\d)"
)
_NAMED_DATE = re.compile(
    rf"(?<![\d\-/.])\d{{1,2}}[ \u00a0]{{1,3}}(?:{_MONTHS})(?![A-Za-z])\.?"
    rf"(?:[ \u00a0]{{1,3}}\d{{4}}(?!\d))?",
    re.IGNORECASE,
)
_AMOUNT = re.compile(
    r"(?:\u20ac|eur(?:o)?(?![A-Za-z]))[ \u00a0]{0,3}\d[\d.]{0,14}(?:,(?:\d{1,2}|-))?"
    r"|(?<![\w.,])\d[\d.]{0,14}(?:,(?:\d{1,2}|-))?[ \u00a0]{0,3}euro?(?![A-Za-z])"
    r"|(?<![\d.,])\d{1,9}(?:\.\d{3}){0,5},(?:\d{2}|-)(?![\d\-])",
    re.IGNORECASE,
)


def blank_tags(text: str) -> str:
    """`text` with each of our tags (and the BSN mask) replaced by one blank character."""
    parts: list[str] = []
    position = 0
    for start, end, _ in tag_spans(text):
        parts += (text[position:start], BLANK)
        position = end
    parts.append(text[position:])
    return "".join(parts)


# --- Dates and amounts: the guard's own reading -------------------------------------------


def _plausible(match: re.Match[str]) -> bool:
    if match.group(1) is not None:
        day, month = int(match.group(1)), int(match.group(2))
    else:
        month, day = int(match.group(5)), int(match.group(6))
    return 1 <= day <= 31 and 1 <= month <= 12


class _Kept:
    """Where the text writes a plausible date or an amount, to skip digits there."""

    def __init__(self, text: str) -> None:
        spans = [m.span() for m in _NUMERIC_DATE.finditer(text) if _plausible(m)]
        spans += [m.span() for m in _NAMED_DATE.finditer(text)]
        spans += [m.span() for m in _AMOUNT.finditer(text)]
        merged: list[tuple[int, int]] = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        self._spans = merged
        self._starts = [start for start, _ in merged]

    def outside(self, start: int, end: int) -> list[tuple[int, int]]:
        """The parts of `start:end` that no kept span covers."""
        parts: list[tuple[int, int]] = []
        index = max(bisect.bisect_right(self._starts, start) - 1, 0)
        position = start
        while index < len(self._spans) and self._spans[index][0] < end:
            low, high = self._spans[index]
            if high > position:
                if low > position:
                    parts.append((position, low))
                position = max(position, high)
            index += 1
        if position < end:
            parts.append((position, end))
        return parts

    def touches(self, start: int, end: int) -> bool:
        index = bisect.bisect_right(self._starts, start) - 1
        for candidate in (index, index + 1):
            if 0 <= candidate < len(self._spans):
                low, high = self._spans[candidate]
                if low < end and start < high:
                    return True
        return False


# --- Known values, folded -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Flat:
    """The letter folded (case, accents) with only its letters and digits, and per
    character its index in the original."""

    original: str
    text: str
    origin: tuple[int, ...]


def _flatten(prepared: Prepared) -> _Flat:
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(prepared.normalised):
        if char.isalnum():
            chars.append(char)
            origin.append(prepared.origin[index])
    return _Flat(prepared.original, "".join(chars), tuple(origin))


def _flat_needle(value: str) -> str:
    return "".join(char for char in normalise(value) if char.isalnum())


def _flat_hits(flat: _Flat, value: str, *, capital: bool = False) -> Iterator[tuple[int, int]]:
    """Where `value` stands in the letter however it is spaced, split or accented, as a
    whole: no letter or digit right before or after it. With `capital` its first letter
    must be a capital in the letter."""
    needle = _flat_needle(value)
    if len(needle) < _MIN_LENGTH:
        return
    original = flat.original
    position = flat.text.find(needle)
    while position != -1:
        start = flat.origin[position]
        end = flat.origin[position + len(needle) - 1] + 1
        whole = (start == 0 or not original[start - 1].isalnum()) and (
            end == len(original) or not original[end].isalnum()
        )
        if whole and (not capital or original[start].isupper()):
            yield start, end
        position = flat.text.find(needle, position + 1)


def _name_forms(known: KnownEntities, policy: MaskPolicy) -> dict[str, bool]:
    """Every name and name word to look for, and whether it needs a capital: only a given
    name (the first word of a name of more than one) does."""
    forms: dict[str, bool] = {}

    def add(form: str, capital: bool) -> None:
        needle = _flat_needle(form)
        if len(needle) >= _MIN_LENGTH:
            forms[form] = forms.get(form, True) and capital

    for person in known.persons:
        for phrase in (person.display_name, *person.variants):
            add(phrase, capital=False)
            words = [word.strip(".,'") for word in phrase.split()]
            for index, word in enumerate(words):
                if word.casefold() not in _PARTICLES:
                    add(word, capital=index == 0 and len(words) > 1)
    if policy.strict:
        for name in known.sender_names:
            add(name, capital=False)
    return forms


_MONTH_NAME = re.compile(rf"(?:{_MONTHS})", re.IGNORECASE)
_DAY_BEFORE = re.compile(r"(?<!\d)(?:[1-9]|0[1-9]|[12]\d|3[01])[ \u00a0]{1,2}$")
_YEAR_AFTER = re.compile(r"[ \u00a0]{1,2}(?:19|20)\d\d(?!\d)")


def _a_date(text: str, start: int, end: int) -> bool:
    """A month word in a strict date shape: a day (1 to 31) right before it or a year
    (1900 to 2099) right after it ("1 Jan 2027", "Mei 2026"). In doubt it is a name."""
    if _MONTH_NAME.fullmatch(text, start, end) is None:
        return False
    return (
        _DAY_BEFORE.search(text, max(0, start - 3), start) is not None
        or _YEAR_AFTER.match(text, end) is not None
    )


def _known_hits(flat: _Flat, values: Sequence[str]) -> list[tuple[int, int]]:
    return [span for value in values for span in _flat_hits(flat, value)]


# --- Shapes ---------------------------------------------------------------------------------


def _postcodes(text: str) -> Iterator[tuple[int, int]]:
    for match in _POSTCODE.finditer(text):
        digits, letters = int(match.group(1)), match.group(2)
        if letters.upper() in ("SA", "SD", "SS"):
            continue  # letter pairs no Dutch postcode has
        if letters.isupper():
            if 1900 <= digits <= 2099 and letters in _YEAR_WORDS:
                continue
        elif letters.casefold() in _NOT_POSTCODE:
            continue
        yield match.span()


def _ibans(text: str) -> Iterator[tuple[int, int]]:
    for match in _IBAN_WHOLE.finditer(text):
        if sum(char.isdigit() for char in match.group()) >= 8:
            yield match.span()
    for match in _IBAN_GROUPS.finditer(text):
        if sum(char.isalnum() for char in match.group()) >= 15:
            yield match.span()


def _digit_runs(text: str, kept: _Kept) -> Iterator[tuple[int, int, str]]:
    """Every run of nine or more digits, in groups with up to two separators between
    them on one line, as (start, end, digits). A date or an amount ends the run; only
    the digits inside it are skipped, so "3 mei 0612345678" still has its phone number."""
    run: list[tuple[int, int, str]] = []

    def flush() -> Iterator[tuple[int, int, str]]:
        digits = "".join(group for _, _, group in run)
        if len(digits) >= _LONG_RUN:
            yield run[0][0], run[-1][1], digits
        run.clear()

    for match in _DIGITS.finditer(text):
        group_start, group_end = match.span()
        for start, end in kept.outside(group_start, group_end):
            if start > group_start:
                yield from flush()  # a date or amount stood before this part
            if run:
                between = text[run[-1][1] : start]
                if not (len(between) <= 2 and all(char in _DIGIT_GAPS for char in between)):
                    yield from flush()
            run.append((start, end, text[start:end]))
            if end < group_end:
                yield from flush()  # a date or amount follows this part
        if kept.touches(group_start, group_end):
            last_kept = kept.outside(group_start, group_end)
            if not last_kept or last_kept[-1][1] < group_end:
                yield from flush()
    yield from flush()


def _looks_like_phone(digits: str) -> bool:
    return (digits.startswith("0") and len(digits) in (10, 11)) or (
        digits.startswith("31") and len(digits) == 11
    )


def _plates(text: str) -> Iterator[tuple[int, int]]:
    for match in _PLATE.finditer(text):
        value = match.group().replace("-", "")
        if len(value) == 6 and not value.isdigit() and not value.isalpha():
            yield match.span()


def _blanked(text: str, spans: Sequence[tuple[int, int]]) -> str:
    """`text` with each span overwritten by blanks of the same length."""
    chars = list(text)
    for start, end in spans:
        chars[start:end] = BLANK * (end - start)
    return "".join(chars)


def _merged_count(spans: Sequence[tuple[int, int]]) -> int:
    """How many places: overlapping spans count once."""
    count, last_end = 0, -1
    for start, end in sorted(spans):
        if start >= last_end:
            count += 1
        last_end = max(last_end, end)
    return count


def guard_scan(outgoing_text: str, known: KnownEntities, policy: MaskPolicy) -> MaskCounts:
    """What is still recognisable in the text about to be sent, per category: the number
    of places. Our tags are ignored. Any count above zero (`.total`) means: do not send.

    Run it on everything that leaves: the masked letter and the person and label lists.
    """
    text = blank_tags(outgoing_text)
    flat = _flatten(prepare(text))
    found: dict[Category, list[tuple[int, int]]] = {category: [] for category in Category}
    if policy.masks(Category.NAMES):
        for form, capital in _name_forms(known, policy).items():
            found[Category.NAMES] += [
                (start, end)
                for start, end in _flat_hits(flat, form, capital=capital)
                if not capital or not _a_date(text, start, end)
            ]
    if policy.masks(Category.ADDRESSES):
        parts = [
            part.strip()
            for address in known.addresses
            for part in _ADDRESS_PARTS.split(address)
            if any(char.isdigit() for char in part)
        ]
        found[Category.ADDRESSES] += _known_hits(flat, parts)
        found[Category.ADDRESSES] += _postcodes(text)
    emails = [match.span() for match in _AT.finditer(text)]
    if policy.masks(Category.CONTACT):
        found[Category.CONTACT] += emails
    ibans = list(_ibans(text))
    known_numbers = _known_hits(flat, [*known.ibans, *known.customer_numbers])
    if policy.masks(Category.NUMBERS):
        found[Category.NUMBERS] += ibans + known_numbers
        found[Category.NUMBERS] += _plates(text)
    bsns = find_bsns(text)
    # The digits of an IBAN, a known number, an e-mail address or a BSN are judged apart.
    judged = _blanked(text, ibans + known_numbers + emails + bsns)
    for start, end, digits in _digit_runs(judged, _Kept(judged)):
        if _looks_like_phone(digits) and policy.masks(Category.CONTACT):
            found[Category.CONTACT].append((start, end))
        elif policy.masks(Category.NUMBERS):
            found[Category.NUMBERS].append((start, end))
    return MaskCounts(
        names=_merged_count(found[Category.NAMES]),
        addresses=_merged_count(found[Category.ADDRESSES]),
        contact=_merged_count(found[Category.CONTACT]),
        numbers=_merged_count(found[Category.NUMBERS]),
        bsn=len(bsns),
    )
