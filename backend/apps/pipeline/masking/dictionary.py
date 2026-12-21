"""Layer 1: what the workspace already knows, found in the letter.

Persons are found by every form the workspace has for them (display name and the
variants members typed) through `apps.common.text.find_all_phrases`: accents and case
ignored, whole words only, a line break inside a name allowed. Two forms are derived
from the display name and only count where the letter shows they are a name:

- the surname ("de Vries" of "Jan de Vries") after a title ("dhr.", "mevrouw",
  "de heer") or after initials ("J.P. de Vries"; the initials are masked with it);
- the given name ("Jan") after a salutation or a relation word ("Beste", "zoon").

A one-word form also needs a capital in the letter: "Bakker" is a name, "bakker" a
trade. A form that belongs to more than one person (two members of one family share a
surname) gets a tag of its own, never the tag of one of them.

Known IBANs and customer numbers are compared without spaces, dots and hyphens, so
"NL91 ABNA 0417 1643 00" and "NL91ABNA0417164300" are the same value.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from enum import IntEnum
from uuid import UUID

from apps.common.text import Prepared, find_all_phrases, normalise
from apps.pipeline.masking.spans import Rank, Span
from apps.pipeline.masking.tags import TagKind
from apps.pipeline.masking.values import KnownEntities, KnownPerson

MIN_FORM_LENGTH = 3
# How far before a surname or given name a title or salutation may stand (same line).
_LEAD_REACH = 30
_LINE_BREAKS = "\n\r\f"

_PARTICLES = frozenset(
    {"van", "de", "der", "den", "ter", "ten", "te", "het", "'t", "in", "op", "la", "le",
     "du", "von", "vande", "vander", "d'"}
)  # fmt: skip
TITLES = (
    "dhr.", "dhr", "de heer", "heer", "mevrouw", "mevr.", "mevr", "mw.", "mw", "mr.", "mr",
    "mej.", "mej", "meneer", "fam.", "fam", "familie", "t.a.v.", "tav", "ter attentie van",
)  # fmt: skip
SALUTATIONS = (
    "beste", "lieve", "hoi", "hallo", "dag", "geachte", "zoon", "dochter", "kind",
    "leerling", "partner", "echtgenoot", "echtgenote",
)  # fmt: skip
_TITLES = tuple(normalise(word) for word in TITLES)
_SALUTATIONS = tuple(normalise(word) for word in SALUTATIONS)

# Between the characters of a printed number: at most two of these.
_NUMBER_GAPS = frozenset(" .-/\u00a0\u2009\u202f")
_MIN_NUMBER_LENGTH = 4
_ADDRESS_PARTS = re.compile(r"[,;\n]")
_POSTCODE_PART = re.compile(r"[1-9][0-9]{3}[ \u00a0]?[A-Za-z]{2}")


class Shape(IntEnum):
    """How much proof a form needs in the letter; lower is more lenient."""

    FULL = 0  # more than one word: a whole-word match is enough
    SINGLE = 1  # one word the workspace typed: needs a capital
    SURNAME = 2  # needs a title or initials before it, and a capital
    GIVEN = 3  # needs a salutation before it, and a capital


@dataclass(frozen=True, slots=True)
class NameForm:
    phrase: str
    shape: Shape
    person_ids: frozenset[UUID]


def surname_of(display_name: str) -> str | None:
    """The surname of a Dutch name: from the first particle after the given name ("de
    Vries" of "Jan de Vries"), else the last word. None for a one-word name."""
    words = display_name.split()
    if len(words) < 2:
        return None
    for index in range(1, len(words) - 1):
        if words[index].casefold() in _PARTICLES:
            return " ".join(words[index:])
    return words[-1]


def given_name_of(display_name: str) -> str | None:
    """The first word of a name of two or more words, unless it is an initial."""
    words = display_name.split()
    if len(words) < 2 or "." in words[0] or len(words[0]) < MIN_FORM_LENGTH:
        return None
    return words[0]


def name_forms(persons: Sequence[KnownPerson]) -> list[NameForm]:
    """Every form to look for, once per normalised form, with the persons it may mean."""
    table: dict[str, tuple[str, Shape, set[UUID]]] = {}

    def add(phrase: str, shape: Shape, person_id: UUID) -> None:
        needle = normalise(phrase)
        if len(needle) < MIN_FORM_LENGTH:
            return
        if " " not in needle and shape is Shape.FULL:
            shape = Shape.SINGLE
        known = table.get(needle)
        if known is None:
            table[needle] = (phrase, shape, {person_id})
        else:
            known[2].add(person_id)
            table[needle] = (known[0], min(known[1], shape), known[2])

    for person in persons:
        for phrase in (person.display_name, *person.variants):
            add(phrase, Shape.FULL, person.person_id)
        surname = surname_of(person.display_name)
        if surname is not None:
            add(surname, Shape.SURNAME, person.person_id)
        given = given_name_of(person.display_name)
        if given is not None:
            add(given, Shape.GIVEN, person.person_id)
    return [NameForm(phrase, shape, frozenset(ids)) for phrase, shape, ids in table.values()]


def _lead(text: str, start: int) -> str:
    """The normalised text before `start` on the same line, up to `_LEAD_REACH`."""
    lead = text[max(0, start - _LEAD_REACH) : start]
    for line_break in _LINE_BREAKS:
        lead = lead.rsplit(line_break, 1)[-1]
    return normalise(lead).rstrip(" ,:;")


def preceded_by(text: str, start: int, words: Sequence[str]) -> bool:
    """Whether one of `words` (normalised) ends the line just before `start`."""
    lead = _lead(text, start)
    for word in words:
        if lead.endswith(word):
            before = len(lead) - len(word)
            if before == 0 or not lead[before - 1].isalnum():
                return True
    return False


def initials_start(text: str, start: int) -> int:
    """Where initials written just before `start` begin ("J.P. " or "J. P. "), or
    `start` itself. Reads back at most four initials."""
    position = start
    for _ in range(4):
        cursor = position
        spaces = 0
        while cursor > 0 and text[cursor - 1] == " " and spaces < 2:
            cursor -= 1
            spaces += 1
        is_initial = (
            cursor >= 2
            and text[cursor - 1] == "."
            and text[cursor - 2].isupper()
            and (cursor == 2 or not text[cursor - 3].isalpha())
        )
        if not is_initial:
            break
        position = cursor - 2
    return position


def _capitalised(text: str, start: int, end: int, *, last_word: bool) -> bool:
    words = text[start:end].split()
    word = words[-1] if last_word else words[0]
    letter = next((char for char in word if char.isalpha()), "")
    return letter.isupper()


def _accepted_span(text: str, form: NameForm, span: tuple[int, int], *, named: bool) -> int | None:
    """Where the masked span starts when this match of `form` counts, else None.

    `named`: the letter names this form's person in full elsewhere, so a capitalised
    surname or given name refers to them without a title or salutation before it.
    """
    start, end = span
    if form.shape is Shape.FULL:
        return start
    if form.shape is Shape.SINGLE:
        return start if _capitalised(text, start, end, last_word=False) else None
    if form.shape is Shape.GIVEN:
        if not _capitalised(text, start, end, last_word=False):
            return None
        return start if named or preceded_by(text, start, _SALUTATIONS) else None
    if not _capitalised(text, start, end, last_word=True):
        return None
    begin = initials_start(text, start)
    if named or begin < start or preceded_by(text, start, _TITLES):
        return begin
    return None


def person_spans(
    prepared: Prepared, persons: Sequence[KnownPerson], forms: Sequence[NameForm]
) -> Iterator[Span]:
    """Every place a known person is named. One person: key `person:<id>`, restored to
    the display name by default. A form of several persons: key `name:<form>`.

    The full forms are looked for first: a person named in full makes their surname and
    given name count anywhere else in the letter (written with a capital).
    """
    display = {person.person_id: person.display_name for person in persons}
    text = prepared.original
    named: set[UUID] = set()
    for form in sorted(forms, key=lambda f: f.shape):
        single = len(form.person_ids) == 1
        if single:
            (person_id,) = form.person_ids
            key, primary = f"person:{person_id}", display[person_id]
        else:
            key, primary = f"name:{normalise(form.phrase)}", ""
        is_named = single and form.person_ids <= named
        for span in find_all_phrases(prepared, form.phrase, whole_words=True):
            begin = _accepted_span(text, form, span, named=is_named)
            if begin is None:
                continue
            if single and form.shape <= Shape.SINGLE:
                named |= form.person_ids
            yield Span(begin, span[1], TagKind.PERSON, key, Rank.DICTIONARY, primary)


def sender_spans(prepared: Prepared, sender_names: Sequence[str]) -> Iterator[Span]:
    """Every place a known sender is named (`strict` only)."""
    for name in sender_names:
        needle = normalise(name)
        if len(needle) < MIN_FORM_LENGTH:
            continue
        for start, end in find_all_phrases(prepared, name, whole_words=True):
            yield Span(start, end, TagKind.SENDER, f"sender:{needle}", Rank.DICTIONARY)


def address_spans(prepared: Prepared, addresses: Sequence[str]) -> Iterator[Span]:
    """Every part of a known address that holds a digit (street and number, postcode)."""
    for address in addresses:
        for raw in _ADDRESS_PARTS.split(address):
            part = raw.strip()
            needle = normalise(part)
            if len(needle) < _MIN_NUMBER_LENGTH or not any(c.isdigit() for c in part):
                continue
            if _POSTCODE_PART.fullmatch(part):
                kind, key = TagKind.POSTCODE, f"postcode:{squeeze(part)}"
            else:
                kind, key = TagKind.ADDRESS, f"address:{needle}"
            for start, end in find_all_phrases(prepared, part, whole_words=True):
                yield Span(start, end, kind, key, Rank.DICTIONARY)


# --- Numbers compared without their separators -------------------------------------------


def squeeze(value: str) -> str:
    """Letters and digits only, upper case: "nl91 abna-0417" is "NL91ABNA0417"."""
    return "".join(char for char in value if char.isascii() and char.isalnum()).upper()


@dataclass(frozen=True, slots=True)
class Squeezed:
    """A text with only its ASCII letters and digits, upper case, and per character its
    index in the original: to find a number however it is spaced."""

    original: str
    text: str
    origin: tuple[int, ...]


def squeezed(text: str) -> Squeezed:
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        if char.isascii() and char.isalnum():
            chars.append(char.upper())
            origin.append(index)
    return Squeezed(text, "".join(chars), tuple(origin))


def _printed_as_one(text: str, start: int, end: int) -> bool:
    """Whether `text[start:end]` is one printed number: nothing alphanumeric touches it,
    and between its characters stand at most two separators at a time."""
    if start > 0 and text[start - 1].isalnum():
        return False
    if end < len(text) and text[end].isalnum():
        return False
    gap = 0
    for char in text[start:end]:
        if char.isascii() and char.isalnum():
            gap = 0
        elif char in _NUMBER_GAPS and gap < 2:
            gap += 1
        else:
            return False
    return True


def number_spans(
    haystack: Squeezed, values: Sequence[str], kind: TagKind, prefix: str
) -> Iterator[Span]:
    """Every place one of `values` is printed, spaced or not. Key `<prefix>:<value>`."""
    for value in values:
        needle = squeeze(value)
        if len(needle) < _MIN_NUMBER_LENGTH:
            continue
        position = haystack.text.find(needle)
        while position != -1:
            start = haystack.origin[position]
            end = haystack.origin[position + len(needle) - 1] + 1
            if _printed_as_one(haystack.original, start, end):
                yield Span(start, end, kind, f"{prefix}:{needle}", Rank.DICTIONARY)
            position = haystack.text.find(needle, position + 1)


def known_spans(prepared: Prepared, haystack: Squeezed, known: KnownEntities) -> Iterator[Span]:
    """The addresses, IBANs and customer numbers of the workspace found in the letter."""
    yield from address_spans(prepared, known.addresses)
    yield from number_spans(haystack, known.ibans, TagKind.IBAN, "iban")
    yield from number_spans(haystack, known.customer_numbers, TagKind.NUMBER, "number")
