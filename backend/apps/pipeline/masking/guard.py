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
  and "DEVRIES" are caught. A whole name and everything after the given name ("de vries",
  "van den berg") count in any case; a single word of a longer name with a capital
  ("Groot", "GROOT") or, in lower case, right after a salutation, a title, initials or a
  known given name ("dhr. groot", "j. bakker"; "een groot bedrag" passes); a given name
  with a capital, after a salutation ("Beste daan,") or anywhere in a line that opens
  with one ("Lieve Sanne en daan,"). Each also with an "s" after it
  ("Verbeeks"). A given name that is a month word with a day right before it or a year
  right after it ("1 Jan 2027") is a date. Otherwise a date or an amount around a name
  never hides it. Each half of a double name counts as such a word; a name word of two letters
  ("Jo", "Ng") only as written, with a capital, after name context or before a comma and
  initials or a known given name ("Ng, E."). A date right
  after a word that names a date of birth ("Geboortedatum:\\n12-08-1984", "Geboren te
  Utrecht op ...") counts too;
- addresses: every known address part with a digit, compared the same way, and every
  four digits and two letters ("1234 AB", "1234ab", "1234  Ab") except a year before a
  word in capitals ("IN 2026 EN") and, not in capitals, a unit or short word of a stoplist
  ("1000 mg", "2024 je") unless "postcode" stands before it; and every word ending in a
  street word ("straat", "laan", "weg", "plein", "gracht", ...) with a house number after
  it, in any case ("Lijsterbeslaan 17", "merelstraat 4-bis"; a bare year is no number);
- contact: every `@` between two word characters, also with a space on either side of
  it before a dotted domain ("jan @ gmail.com"), and an `@` written as "&#64;" or "[at]"
  before a dotted domain;
- numbers: every known IBAN and customer number (spaces, dots, line breaks ignored),
  every IBAN shape (two letters, two digits, then letters and digits in groups, also over
  two lines), licence plates in any case ("34-klt-8"), and every run of nine or more
  digits in groups ("1234 5678 9", "06-12345678", "06\t12345678") that is no plausible
  date or amount; a run may cross one line break only when it is ten digits starting
  with 0 ("06-\n12345678"); a run that looks like a phone number counts under contact
  when numbers are not masked;
- the BSN, whatever the policy.

The address, contact and number shapes are read three ways: as written, with OCR's
letters for digits read as digits (an l, I, O or o beside a digit: "Lijsterbeslaan l7",
"357l KB", "O6-..."), and with letters spaced out by OCR joined ("3 5 7 1  K B").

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
_SHORT_LENGTH = 2
_PARTICLES = frozenset({"van", "de", "der", "den", "ter", "ten", "te", "het", "in", "op",
                        "la", "le", "du", "von", "da", "di", "el", "al"})  # fmt: skip
_AT = re.compile(r"[\w.%+\-]{1,64}@[\w\-][\w.\-]{0,253}")
# OCR sometimes sets a space beside the `@`: then a dotted domain must follow.
_AT_SPACED = re.compile(
    r"[\w.%+\-]{1,64}(?:[ \u00a0]@[ \u00a0]?|@[ \u00a0])[\w\-]{1,63}(?:\.[\w\-]{1,63}){1,8}"
)
_DIGITS = re.compile(r"[0-9]{1,40}")
_DIGIT_GAPS = frozenset(" \t.-/()\u00a0\u2009\u202f\u2013")
_LONG_RUN = 9
# Six letters and digits in three hyphenated groups, both kinds present: a licence plate.
_PLATE = re.compile(r"(?<![\w-])[A-Za-z0-9]{1,3}-[A-Za-z0-9]{1,3}-[A-Za-z0-9]{1,3}(?![\w-])")
# An `@` written otherwise ("sanne&#64;example.nl", "sanne [at] example.nl").
_AT_OTHERWISE = re.compile(
    r"[\w.%+\-]{1,64}[ \u00a0]{0,2}(?:&#0{0,3}64;|&#x0{0,3}40;|&commat;|\[at\]|\(at\)|\{at\})"
    r"[ \u00a0]{0,2}[\w\-]{1,63}(?:\.[\w\-]{1,63}){1,8}",
    re.IGNORECASE,
)
# A street and house number anywhere, in any case: a word ending in a street word, and a
# number ("Lijsterbeslaan 17", "merelstraat 4-bis"). A bare year is no house number.
_STREET_WORDS = (
    "straat|straatweg|laan|weg|plein|gracht|kade|singel|dijk|hof|pad|steeg|dreef|park"
    "|plantsoen|erf|baan|markt|wal|haven|veld|boulevard|kanaal|oord|hoeve|gaarde|akker"
)
_STREET = re.compile(
    r"(?<![\w'\-])[\w'\-]{3,40}?(?:" + _STREET_WORDS + r")[ \u00a0]{1,2}"
    r"(?P<number>[1-9]\d{0,4})(?P<addition>[A-Za-z]|-|/)?(?![0-9%]|[.,:]\d)",
    re.IGNORECASE,
)
_ADDRESS_PARTS = re.compile(r"[,;\n]")
# An IBAN: contiguous (any case), or in groups of four with one gap or one line break.
_IBAN_WHOLE = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}[0-9A-Za-z]{11,30}(?![0-9A-Za-z])")
_IBAN_GROUPS = re.compile(
    r"(?<![0-9A-Za-z])[A-Z]{2}[0-9]{2}(?:[ \u00a0\-]{1,2}\n?|\n)[0-9A-Z]{4}"
    r"(?:(?:[ \u00a0\-]{1,2}\n?|\n)[0-9A-Z]{1,4}){1,7}(?![0-9A-Za-z])"
)
_POSTCODE = re.compile(r"(?<![0-9A-Za-z])([1-9][0-9]{3})[ \u00a0]{0,2}([A-Za-z]{2})(?![0-9A-Za-z])")
# Two letters after four digits that, not in capitals, are a unit or a word.
_NOT_POSTCODE = frozenset({
    "km", "kg", "cm", "mm", "ml", "cl", "dl", "mg", "ha", "kw", "mb", "gb", "pk",
    "en", "in", "op", "of", "te", "om", "nu", "al", "er", "is", "de", "na", "uw", "ca",
    "st", "eu", "af", "an", "at", "by", "he", "it", "no", "on", "or", "to", "we", "ja",
    "ik", "zo", "je", "ze", "me", "ma", "di", "wo", "do", "vr", "za", "bv", "vs", "pp",
    "nl", "ct", "nv", "ex", "ad", "ok", "ga", "ge", "as", "ei", "la", "mn", "oh", "os",
    "pa", "re", "ta", "ti", "zn", "am", "be", "go", "if", "my", "so", "up", "us",
    "sa", "sd", "ss",
})  # fmt: skip
_POSTCODE_WORD = re.compile(r"postcode[ \u00a0:]{0,3}$", re.IGNORECASE)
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


def _flat_hits(
    flat: _Flat,
    value: str,
    *,
    capital: bool = False,
    plural: bool = False,
    min_length: int = _MIN_LENGTH,
) -> Iterator[tuple[int, int]]:
    """Where `value` stands in the letter however it is spaced, split or accented, as a
    whole: no letter or digit right before or after it. With `capital` its first letter
    must be a capital in the letter; with `plural` an "s" may follow ("Verbeeks")."""
    needle = _flat_needle(value)
    if len(needle) < min_length:
        return
    original = flat.original
    position = flat.text.find(needle)
    while position != -1:
        start = flat.origin[position]
        end = flat.origin[position + len(needle) - 1] + 1
        if plural and original[end : end + 1] in ("s", "S"):
            end += 1
        whole = (start == 0 or not original[start - 1].isalnum()) and (
            end == len(original) or not original[end].isalnum()
        )
        if whole and (not capital or original[start].isupper()):
            yield start, end
        position = flat.text.find(needle, position + 1)


# How much a name form needs in the letter; a form found twice keeps the lower.
_ANY_CASE, _CAPITAL, _GIVEN = 0, 1, 2  # _GIVEN: a capital, and a month word in a date passes
# A name word of two letters ("Jo", "Ng"): as written, with a capital, after name context.
_SHORT = 3


def _short_word(word: str) -> bool:
    return len(word) == _SHORT_LENGTH and word.isalpha() and word.casefold() not in _PARTICLES


@dataclass(frozen=True, slots=True)
class _Form:
    phrase: str
    needle: str  # its letters and digits, folded
    need: int


def _forms_with_senders(known: KnownEntities) -> tuple[_Form, ...]:
    return _name_forms(known, senders=True)


def _forms_of_persons(known: KnownEntities) -> tuple[_Form, ...]:
    return _name_forms(known, senders=False)


def _name_forms(known: KnownEntities, *, senders: bool) -> tuple[_Form, ...]:
    """Every name and name word to look for, and what it needs: a whole name and the
    words after the given name together nothing; a single word of a longer name a capital
    or name context (the given name a capital and no date shape)."""
    forms: dict[str, int] = {}

    def add(form: str, need: int) -> None:
        needle = _flat_needle(form)
        if len(needle) >= _MIN_LENGTH or (need == _SHORT and len(needle) == _SHORT_LENGTH):
            forms[form] = min(forms.get(form, need), need)

    for person in known.persons:
        for phrase in (person.display_name, *person.variants):
            add(phrase, _ANY_CASE)
            for form, need in _phrase_forms(phrase):
                add(form, need)
    if senders:
        for name in (*known.sender_names, *known.uncounted_senders):
            add(name, _ANY_CASE)
    return tuple(_Form(form, _flat_needle(form), need) for form, need in forms.items())


def _phrase_forms(phrase: str) -> Iterator[tuple[str, int]]:
    """The parts of one name to look for besides the whole: the words after the given name
    together, each half of a double surname ("van den Berg" of "van den Berg-Jansen"), every
    word that is no particle (each part around a hyphen after the first word too), and every
    word of two letters."""
    words = [word.strip(".,'") for word in phrase.split()]
    for part in (part for word in words for part in word.split("-")):
        if _short_word(part):
            yield part, _SHORT
    if len(words) < 2:
        return
    if len(words) > 2:
        yield " ".join(words[1:]), _ANY_CASE  # "de Vries", "van den Berg"
    for half in " ".join(words[1:]).split("-"):
        if " " in half.strip():
            yield half.strip(), _ANY_CASE
    for index, word in enumerate(words):
        if word.casefold() not in _PARTICLES:
            yield word, _GIVEN if index == 0 else _CAPITAL
        for part in word.split("-") if "-" in word else []:
            if part.casefold() not in _PARTICLES:
                # Each half of a double name: a given name ("Marie"), a surname word.
                yield part, _GIVEN if index == 0 else _CAPITAL


# A salutation or title (with initials and particles after it), or initials, right
# before a lone surname word in lower case.
_PARTICLE_RUN = r"(?:(?:van|de|der|den|ter|ten|te|het|in|op|la|le|du|von)[ \u00a0]{1,2}){0,3}"
_TITLE_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:(?:geachte|beste|lieve|hallo|hoi|heer|mevrouw|mevr|mw|dhr|mr|dr|drs"
    r"|ir|ing|prof|fam|familie|t\.?[ \u00a0]?a\.?[ \u00a0]?v)\.?:?|aan:)[ \u00a0]{1,3}"
    r"(?:[A-Za-z]\.[ \u00a0]?|[A-Z][ \u00a0]){0,4}" + _PARTICLE_RUN + r"$"
    r"|(?<![A-Za-z.])(?:[A-Za-z]\.[ \u00a0]?){1,4}[ \u00a0]?" + _PARTICLE_RUN + r"$",
    re.IGNORECASE,
)


def _given_names(known: KnownEntities) -> frozenset[str]:
    return frozenset(
        _flat_needle(words[0])
        for person in known.persons
        for phrase in (person.display_name, *person.variants)
        if len(words := phrase.split()) > 1
    )


def _named_before(text: str, start: int, givens: frozenset[str]) -> bool:
    """A salutation, a title, initials or a known given name right before `start`."""
    window = text[max(0, start - 48) : start]
    if _TITLE_BEFORE.search(window):
        return True
    if not window[-1:].isspace():
        return False
    words = window.split()
    while words and words[-1].casefold() in _PARTICLES:
        words.pop()
    return bool(words) and _flat_needle(words[-1]) in givens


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


# A date of birth: its own reading. Right after a word that names one, past colons, table
# bars, dashes, two line breaks and at most five words (none after a full stop; a word may
# hold an apostrophe or a slash: "'s-Hertogenbosch", "a/d"), may stand no date.
_BIRTH = re.compile(
    r"(?<![A-Za-z])(?:geboortedatum|geboorte[ \u00a0-]datum"
    r"|datum[ \u00a0]{1,2}van[ \u00a0]{1,2}geboorte|d\.[ \u00a0]?d\.[ \u00a0]?geboorte"
    r"|geb\.?[ \u00a0]?datum|geboren|geb\.?)(?![A-Za-z])",
    re.IGNORECASE,
)
_BIRTH_SKIP = frozenset(" \u00a0\t:|.-")
_BIRTH_MARKS = frozenset("'\u2019/")
_BIRTH_WORDS = 5
_BIRTH_LINES = 2
_BIRTH_REACH = 120
_EIGHT_DIGITS = re.compile(r"(\d\d)(\d\d)(?:19|20)\d\d(?!\d)")
_SPACED_DATE = re.compile(
    r"(?<![\d\-/.])(\d{1,2}) {0,2}[-/.] {0,2}(\d{1,2}) {0,2}[-/.] {0,2}(?:\d{4}|\d{2})"
    r"(?![\-/.]?\d)"
)


def _birth_dates(text: str) -> Iterator[tuple[int, int]]:
    """The date right after each word that names a date of birth, as the guard reads it."""
    for word in _BIRTH.finditer(text):
        position, words, lines, stopped = word.end(), 0, 0, False
        until = min(len(text), position + _BIRTH_REACH)
        while position < until:
            char = text[position]
            if char in _BIRTH_SKIP or (char == "\n" and lines < _BIRTH_LINES):
                lines += char == "\n"
                stopped = stopped or char == "."
                position += 1
            elif (char.isalpha() or char in _BIRTH_MARKS) and words < _BIRTH_WORDS and not stopped:
                end = position
                while end < until and (text[end].isalpha() or text[end] in _BIRTH_MARKS):
                    end += 1
                if end < len(text) and text[end].isdigit():
                    break
                words, position = words + 1, end
            else:
                break
        found = _date_at(text, position)
        if found is not None:
            yield position, found


def _date_at(text: str, position: int) -> int | None:
    """The end of a plausible date written at `position` (also "12 - 08 - 1984"), or None."""
    spaced = _SPACED_DATE.match(text, position)
    if spaced is not None and 1 <= int(spaced.group(1)) <= 31 and 1 <= int(spaced.group(2)) <= 12:
        return spaced.end()
    numeric = _NUMERIC_DATE.match(text, position)
    if numeric is not None and _plausible(numeric):
        return numeric.end()
    named = _NAMED_DATE.match(text, position)
    if named is not None:
        return named.end()
    eight = _EIGHT_DIGITS.match(text, position)
    if eight is not None and 1 <= int(eight.group(1)) <= 31 and 1 <= int(eight.group(2)) <= 12:
        return eight.end()
    return None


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
            yield match.span()
            continue
        before = text[max(0, match.start() - 12) : match.start()]
        if _POSTCODE_WORD.search(before) or letters.casefold() not in _NOT_POSTCODE:
            yield match.span()


# Four digits right before one of our postcode tags, right after a date's day and month:
# where a date protects its year, the postcode's letters alone may have gone.
_DIGITS_BEFORE_TAG = re.compile(
    rf"(?:(?<![A-Za-z])(?:{_MONTHS})\.?[ \u00a0]{{1,3}}|(?<!\d)\d{{1,2}}[-/.]\d{{1,2}}[-/.])"
    r"([1-9][0-9]{3})[ \u00a0]{0,2}\Z",
    re.IGNORECASE,
)
_CUT_REACH = 24


def _cut_postcodes(outgoing_text: str) -> Iterator[tuple[int, int]]:
    """Postcode digits before a postcode tag after a date's day and month, where they are
    no credible year (a year before the letters of a name is the masker's `year_only`):
    positions in the text with every tag one blank."""
    shift = 0
    for start, end, tag in tag_spans(outgoing_text):
        if tag.startswith("[POSTCODE"):
            window = outgoing_text[max(0, start - _CUT_REACH) : start]
            match = _DIGITS_BEFORE_TAG.search(window)
            if match is not None and not 1900 <= int(match.group(1)) <= 2099:
                head = start - shift
                yield head - (len(window) - match.start(1)), head + 1
        shift += end - start - 1


def _ibans(text: str) -> Iterator[tuple[int, int]]:
    for match in _IBAN_WHOLE.finditer(text):
        if sum(char.isdigit() for char in match.group()) >= 8:
            yield match.span()
    for match in _IBAN_GROUPS.finditer(text):
        if sum(char.isalnum() for char in match.group()) >= 15:
            yield match.span()


def _a_gap(between: str) -> bool:
    """Separators between two digit groups: up to two on one line, or one line break
    with up to two separators around it."""
    if between.count("\n") == 1:
        return len(between) <= 3 and all(c in _DIGIT_GAPS or c == "\n" for c in between)
    return len(between) <= 2 and all(char in _DIGIT_GAPS for char in between)


def _digit_runs(text: str, kept: _Kept) -> Iterator[tuple[int, int, str]]:
    """Every run of nine or more digits, in groups with separators between them, as
    (start, end, digits). A run crosses a line break only as a phone number (ten digits
    starting with 0); otherwise each line's part is judged alone. A date or an amount
    ends the run; only the digits inside it are skipped, so "3 mei 0612345678" still has
    its phone number."""
    run: list[tuple[int, int, str]] = []

    def judge(part: list[tuple[int, int, str]]) -> Iterator[tuple[int, int, str]]:
        digits = "".join(group for _, _, group in part)
        if len(digits) >= _LONG_RUN:
            yield part[0][0], part[-1][1], digits

    def flush() -> Iterator[tuple[int, int, str]]:
        digits = "".join(group for _, _, group in run)
        lines = [0] + [
            index for index in range(1, len(run)) if "\n" in text[run[index - 1][1] : run[index][0]]
        ]
        if len(lines) == 1 or (len(digits) == 10 and digits.startswith("0")):
            yield from judge(run)
        else:
            for first, last in zip(lines, [*lines[1:], len(run)], strict=True):
                yield from judge(run[first:last])
        run.clear()

    for match in _DIGITS.finditer(text):
        group_start, group_end = match.span()
        for start, end in kept.outside(group_start, group_end):
            if start > group_start:
                yield from flush()  # a date or amount stood before this part
            if run and not _a_gap(text[run[-1][1] : start]):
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


def _streets(text: str) -> Iterator[tuple[int, int]]:
    for match in _STREET.finditer(text):
        if match["addition"] is None and 1900 <= int(match["number"]) <= 2099:
            continue
        yield match.span()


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


def _shapes(
    text: str,
    policy: MaskPolicy,
    *,
    judge_digits: bool,
    set_apart: Sequence[tuple[int, int]],
) -> dict[Category, list[tuple[int, int]]]:
    """Postcodes, streets, e-mail addresses, IBANs, plates and (with `judge_digits`) runs
    of nine digits or more in one reading of the text."""
    found: dict[Category, list[tuple[int, int]]] = {category: [] for category in Category}
    if policy.masks(Category.ADDRESSES):
        found[Category.ADDRESSES] += _postcodes(text)
        found[Category.ADDRESSES] += _streets(text)
    emails = [match.span() for match in _AT.finditer(text)]
    emails += [match.span() for match in _AT_SPACED.finditer(text)]
    emails += [match.span() for match in _AT_OTHERWISE.finditer(text)]
    if policy.masks(Category.CONTACT):
        found[Category.CONTACT] += emails
    ibans = list(_ibans(text))
    if policy.masks(Category.NUMBERS):
        found[Category.NUMBERS] += ibans
        found[Category.NUMBERS] += _plates(text)
    if not judge_digits:
        return found
    # The digits of an IBAN, a known number, an e-mail address or a BSN are judged apart.
    judged = _blanked(text, [*ibans, *emails, *set_apart])
    for start, end, digits in _digit_runs(judged, _Kept(judged)):
        if _looks_like_phone(digits) and policy.masks(Category.CONTACT):
            found[Category.CONTACT].append((start, end))
        elif policy.masks(Category.NUMBERS):
            found[Category.NUMBERS].append((start, end))
    return found


_LOOKALIKES = {"l": "1", "I": "1", "O": "0", "o": "0"}


def _as_digits(text: str) -> str:
    """Each l, I, O or o beside a digit as that digit (OCR's "l7", "O6"); same length."""
    out = list(text)
    for index, char in enumerate(text):
        if char in _LOOKALIKES and (
            (index > 0 and text[index - 1].isdigit())
            or (index + 1 < len(text) and text[index + 1].isdigit())
        ):
            out[index] = _LOOKALIKES[char]
    return "".join(out)


# Single characters set apart by one or two spaces, four or more in a row.
_SET_APART = re.compile(r"(?<!\S)\S(?: {1,2}\S(?!\S)){3,}")


def _joined(text: str) -> tuple[str, tuple[int, ...]] | None:
    """`text` with spaced-out letters joined ("l i j s t e r b e s l a a n  1 7" reads
    "lijsterbeslaan 17") and each character's index in `text`; None if there is none."""
    if _SET_APART.search(text) is None:
        return None
    out: list[str] = []
    origin: list[int] = []
    position = 0
    for match in _SET_APART.finditer(text):
        out += text[position : match.start()]
        origin += range(position, match.start())
        run = match.group()
        for offset, char in enumerate(run):
            index = match.start() + offset
            if char != " ":
                out.append(char)
                origin.append(index)
            elif run[offset - 1] == " ":
                out.append(" ")  # the second of two spaces: a space between words
                origin.append(index)
        position = match.end()
    out += text[position:]
    origin += range(position, len(text))
    return "".join(out), tuple(origin)


# A salutation opening the line, with no punctuation between it and the name.
_GREETING_LINE = re.compile(
    r"(?:(?:^|\n|[.!?][ \t]{1,3})[ \t]*(?:beste|lieve|geachte|hallo|hoi|dag|goedemorgen"
    r"|goedemiddag|goedenavond|hi|hey)"
    # Mid-line, a greeting word with a capital ("... nl Beste Sanne, Ed en Jo,").
    r"|(?<=[ \t])(?-i:Beste|Lieve|Geachte|Hallo|Hoi|Dag|Goedemorgen|Goedemiddag|Goedenavond"
    r"|Hi|Hey))(?![A-Za-z])[^\n.;:!?]{0,80}$"
    # The line after a closing ("Met vriendelijke groet,\nJo"), up to two empty lines on.
    r"|(?<![A-Za-z])(?:groet|groeten|groetjes|liefs|mvg|bedankt)[ \t]{0,3}[,.!]?[ \t]{0,3}"
    r"(?:\n[ \t]{0,3}){1,3}$",
    re.IGNORECASE,
)


_AFTER_COMMA = re.compile(
    r",[ \u00a0]{1,2}(?:(?P<initial>[A-Z])(?![^\W\d_])|(?P<word>[^\W\d_]{2,40}))"
)


def _named_after(text: str, end: int, givens: frozenset[str]) -> bool:
    """A comma and an initial ("Ng, E.", "Li, M") or a known given name ("Li, Mei") right
    after `end`: a surname written first."""
    match = _AFTER_COMMA.match(text, end)
    if match is None:
        return False
    word = match.group("word")
    return word is None or (word[:1].isupper() and _flat_needle(word) in givens)


# The two halves of a name beside each other: past spaces, line breaks and marks (six at
# most) and up to three particles, read in one go.
_HALF = r"[^\W\d_](?:[^\W\d_]|[\u0300-\u036f'\u2019\-]){0,40}"
_HALVES = re.compile(
    rf"(?<![^\W_])({_HALF})"
    rf"(?=[\s,;:()\[\]/|.\-\u2013]{{1,6}}(?i:{_PARTICLE_RUN})({_HALF})(?![^\W_]))"
)


# Never half of a name: "jan t/m mrt" is no "Jan van 't Hof", "van de berg" no person.
_NEVER_HALF = _PARTICLES | {"vande", "vander"}
# As the first word these are a given name ("Al Bakker", "Le Nguyen"), as is an initial.
_GIVEN_TOO = frozenset({"la", "le", "du", "von", "da", "di", "el", "al"})


def _is_half(place: int, word: str, part: str) -> bool:
    """Whether `part` of the word at `place` names the person beside another word."""
    if place == 0 and not word.startswith(("'", "\u2019")):
        return part != "" and part not in _NEVER_HALF - _GIVEN_TOO
    return len(part) > 1 and part not in _NEVER_HALF


# The same without particles between: "le" of "nguyen, le" is a given name, no particle.
_HALVES_NEXT = re.compile(
    rf"(?<![^\W_])({_HALF})(?=[\s,;:()\[\]/|.\-\u2013]{{1,6}}({_HALF})(?![^\W_]))"
)


def _name_pairs(known: KnownEntities) -> frozenset[tuple[str, str]]:
    """Every two words that name a person beside each other, folded."""
    pairs: set[tuple[str, str]] = set()
    for person in known.persons:
        for phrase in (person.display_name, *person.variants):
            told = [
                (place, needle)
                for place, word in enumerate(phrase.split())
                for part in {word, *word.split("-")}
                if _is_half(place, word, needle := _flat_needle(part))
            ]
            pairs |= {(one, two) for at, one in told for place, two in told if at != place}
    return frozenset(pairs)


def _halves_beside(text: str, pairs: frozenset[tuple[str, str]]) -> frozenset[int]:
    """Where a word starts that names a person together with the word beside it, either way
    round, in any case and across a comma or the like ("verbeek, sanne", "verbeek/sanne",
    "jan, de vries"): the starts of both words."""
    starts: set[int] = set()
    for reading in (_HALVES, _HALVES_NEXT):
        for match in reading.finditer(text):
            if (_flat_needle(match.group(1)), _flat_needle(match.group(2))) in pairs:
                starts |= {match.start(1), match.start(2)}
    return frozenset(starts)


def _short_hits(
    text: str, flat: _Flat, form: str, givens: frozenset[str], halves: frozenset[int]
) -> Iterator[tuple[int, int]]:
    """A name word of two letters, written whole with a capital, right after a salutation,
    a title, initials or a known given name, or in a line that opens with a salutation."""
    for start, end in _flat_hits(flat, form, min_length=_SHORT_LENGTH):
        if end - start != _SHORT_LENGTH:
            continue
        if start in halves:
            yield start, end
            continue
        if not text[start].isupper():
            continue
        if (
            _named_before(text, start, givens)
            or _named_after(text, end, givens)
            or _GREETING_LINE.search(text, max(0, start - 100), start) is not None
        ):
            yield start, end


def guard_scan(outgoing_text: str, known: KnownEntities, policy: MaskPolicy) -> MaskCounts:
    """What is still recognisable in the text about to be sent, per category: the number
    of places. Our tags are ignored. Any count above zero (`.total`) means: do not send.

    Run it on everything that leaves: the masked letter and the person and label lists.
    """
    text = blank_tags(outgoing_text)
    flat = _flatten(prepare(text))
    found: dict[Category, list[tuple[int, int]]] = {category: [] for category in Category}
    if policy.masks(Category.NAMES):
        givens = known.once(_given_names)
        halves = _halves_beside(text, known.once(_name_pairs))
        for wanted in known.once(_forms_with_senders if policy.strict else _forms_of_persons):
            if wanted.needle not in flat.text:
                continue
            form, need = wanted.phrase, wanted.need
            if need == _SHORT:
                found[Category.NAMES] += _short_hits(text, flat, form, givens, halves)
                continue
            for start, end in _flat_hits(flat, form, plural=True):
                if need == _GIVEN:
                    named = (
                        text[start].isupper()
                        or start in halves
                        or _named_before(text, start, frozenset())
                        or _GREETING_LINE.search(text, max(0, start - 100), start) is not None
                    ) and not _a_date(text, start, end)
                elif need == _CAPITAL:
                    named = (
                        text[start].isupper()
                        or start in halves
                        or _named_before(text, start, givens)
                        or _GREETING_LINE.search(text, max(0, start - 100), start) is not None
                    )

                else:
                    named = True
                if named:
                    found[Category.NAMES].append((start, end))
        found[Category.NAMES] += _birth_dates(text)
    if policy.masks(Category.ADDRESSES):
        parts = [
            part.strip()
            for address in known.addresses
            for part in _ADDRESS_PARTS.split(address)
            if any(char.isdigit() for char in part)
        ]
        found[Category.ADDRESSES] += _known_hits(flat, parts)
        found[Category.ADDRESSES] += _cut_postcodes(outgoing_text)
    known_numbers = _known_hits(flat, [*known.ibans, *known.customer_numbers])
    if policy.masks(Category.NUMBERS):
        found[Category.NUMBERS] += known_numbers
    bsns = find_bsns(text)
    # The shapes are read in the text as written, with OCR's letters for digits read as
    # digits ("357l KB"), and with spaced-out letters joined ("3 5 7 1  K B").
    as_digits = _as_digits(text)
    views: list[tuple[str, tuple[int, ...] | None]] = [(text, None)]
    if as_digits != text:
        views.append((as_digits, None))
    joined = _joined(as_digits)
    if joined is not None:
        views.append(joined)
    for view, origin in views:
        shapes = _shapes(view, policy, judge_digits=origin is None, set_apart=known_numbers + bsns)
        for category, spans in shapes.items():
            found[category] += (
                spans if origin is None else [(origin[a], origin[b - 1] + 1) for a, b in spans]
            )
    return MaskCounts(
        names=_merged_count(found[Category.NAMES]),
        addresses=_merged_count(found[Category.ADDRESSES]),
        contact=_merged_count(found[Category.CONTACT]),
        numbers=_merged_count(found[Category.NUMBERS]),
        bsn=len(bsns),
    )
