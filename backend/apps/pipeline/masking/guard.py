"""The guard: the last check on text about to go to an AI service.

It does not run the masker's detectors on purpose: a detector that missed something in
the letter would miss it here too. It reuses only small shared helpers (the IBAN length
walk, the date and amount spans, how a surname is derived) and reads the outgoing text
with its own, simpler and looser rules, with our tags blanked out:

- names: every form the workspace knows of a person (display name, variants, surnames,
  given names; under `strict` also the senders), compared after folding case and
  accents and dropping every space, line break and punctuation mark, so "Jan de Vr-\\nies"
  and "DEVRIES" are caught; a one-word or derived form only where the letter writes it
  with a capital ("Bakker" the name, not "bakker" the trade; "de Winter" the surname,
  not "in de winter"), and a derived one not inside a date ("1 Jan 2027");
- addresses: every known address part with a digit, compared the same way, and every
  Dutch postcode ("1234 AB", "1234ab", "1234  AB"; a lower-case pair before a town);
- contact: every `@` between two word characters (with the token around it);
- numbers: every known IBAN and customer number (spaces, dots, line breaks ignored),
  every IBAN shape of a SEPA country whether or not its check holds (also over two
  lines), and every run of nine or more digits in groups ("1234 5678 9", "06-12345678")
  that is no date or amount; a run that looks like a phone number counts under contact
  when numbers are not masked;
- the BSN, whatever the policy.

Each rule runs only for a category the policy masks. Any hit means: do not send.
Linear: one pass per rule, bounded windows.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from apps.common.privacy import find_bsns
from apps.common.text import Prepared, normalise, prepare
from apps.pipeline.masking.dictionary import (
    MIN_FORM_LENGTH,
    given_name_of,
    surname_of,
)
from apps.pipeline.masking.patterns import iban_walk
from apps.pipeline.masking.shapes import POSTCODE, postcode_counts
from apps.pipeline.masking.spans import Protected
from apps.pipeline.masking.tags import tag_spans
from apps.pipeline.masking.values import Category, KnownEntities, MaskCounts, MaskPolicy

# What our tags become while the guard reads: one character that is neither a letter
# nor a digit and that no rule takes.
BLANK = "\uffff"

_AT = re.compile(r"[\w.%+\-]{1,64}@[\w\-][\w.\-]{0,253}")
_IBAN_START = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}")
_DIGITS = re.compile(r"[0-9]{1,40}")
_DIGIT_GAPS = frozenset(" .-/()\u00a0\u2013")
_LONG_RUN = 9
# Six letters and digits in three hyphenated groups, both kinds present: a licence plate.
_PLATE = re.compile(r"(?<![\w-])[A-Z0-9]{1,3}-[A-Z0-9]{1,3}-[A-Z0-9]{1,3}(?![\w-])")
_ADDRESS_PARTS = re.compile(r"[,;\n]")


def blank_tags(text: str) -> str:
    """`text` with each of our tags (and the BSN mask) replaced by one blank character."""
    parts: list[str] = []
    position = 0
    for start, end, _ in tag_spans(text):
        parts += (text[position:start], BLANK)
        position = end
    parts.append(text[position:])
    return "".join(parts)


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
    flat: _Flat, value: str, *, capital: str = "", protected: Protected | None = None
) -> Iterator[tuple[int, int]]:
    """Where `value` stands in the letter however it is spaced, split or accented, as a
    whole: no letter or digit right before or after it. `capital` "first" or "last": that
    word must start with a capital in the letter. With `protected`, a hit that touches a
    date or an amount does not count."""
    needle = _flat_needle(value)
    if len(needle) < MIN_FORM_LENGTH:
        return
    last_word = len(_flat_needle(value.split()[-1])) if capital == "last" else len(needle)
    original = flat.original
    position = flat.text.find(needle)
    while position != -1:
        start = flat.origin[position]
        end = flat.origin[position + len(needle) - 1] + 1
        whole = (start == 0 or not original[start - 1].isalnum()) and (
            end == len(original) or not original[end].isalnum()
        )
        first_letter = flat.origin[position + len(needle) - last_word]
        if (
            whole
            and (not capital or original[first_letter].isupper())
            and (protected is None or not protected.touches(start, end))
        ):
            yield start, end
        position = flat.text.find(needle, position + 1)


@dataclass(frozen=True, slots=True)
class _NameForm:
    phrase: str
    capital: str  # "", "first" or "last"
    derived: bool


def _name_forms(known: KnownEntities, policy: MaskPolicy) -> list[_NameForm]:
    """Every name form to look for, with the proof the masker asks of it: a form the
    workspace typed counts as it is (one word needs a capital); a derived surname or given
    name needs a capital and gives way to a date or an amount."""
    forms: list[_NameForm] = []
    for person in known.persons:
        for phrase in (person.display_name, *person.variants):
            one_word = len(phrase.split()) == 1
            forms.append(_NameForm(phrase, "first" if one_word else "", derived=False))
            surname = surname_of(phrase)
            if surname is not None:
                forms.append(_NameForm(surname, "last", derived=True))
        given = given_name_of(person.display_name)
        if given is not None:
            forms.append(_NameForm(given, "first", derived=True))
    if policy.strict:
        forms += [_NameForm(name, "", derived=False) for name in known.sender_names]
    seen: dict[str, _NameForm] = {}
    for form in forms:
        needle = _flat_needle(form.phrase)
        known_form = seen.get(needle)
        if known_form is None or (known_form.derived and not form.derived):
            seen[needle] = form
    return list(seen.values())


def _postcodes(text: str, protected: Protected) -> Iterator[tuple[int, int]]:
    """Every postcode, up to two spaces, either case (`shapes.postcode_counts` decides
    for a lower-case pair, as the masker does: "1500 km" is no postcode)."""
    for match in POSTCODE.finditer(text):
        if not protected.touches(*match.span()) and postcode_counts(text, match):
            yield match.span()


def _ibans(text: str) -> Iterator[tuple[int, int]]:
    for match in _IBAN_START.finditer(text):
        found = iban_walk(text, match.start())
        if found is not None:
            yield found[0], found[1]


def _known_hits(flat: _Flat, values: Sequence[str]) -> list[tuple[int, int]]:
    return [span for value in values for span in _flat_hits(flat, value)]


def _digit_runs(text: str, protected: Protected) -> Iterator[tuple[int, int, str]]:
    """Every run of nine or more digits, in groups with up to two separators between
    them on one line, as (start, end, digits); a group in a date or an amount ends the
    run."""
    run: list[tuple[int, int, str]] = []

    def flush() -> Iterator[tuple[int, int, str]]:
        digits = "".join(group for _, _, group in run)
        if len(digits) >= _LONG_RUN:
            yield run[0][0], run[-1][1], digits
        run.clear()

    for match in _DIGITS.finditer(text):
        start, end = match.span()
        if run:
            between = text[run[-1][1] : start]
            if not (len(between) <= 2 and all(char in _DIGIT_GAPS for char in between)):
                yield from flush()
        if protected.touches(start, end):
            yield from flush()
            continue
        run.append((start, end, match.group()))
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
    protected = Protected(text)
    flat = _flatten(prepare(text))
    found: dict[Category, list[tuple[int, int]]] = {category: [] for category in Category}
    if policy.masks(Category.NAMES):
        for form in _name_forms(known, policy):
            found[Category.NAMES] += _flat_hits(
                flat,
                form.phrase,
                capital=form.capital,
                protected=protected if form.derived else None,
            )
    if policy.masks(Category.ADDRESSES):
        parts = [
            part.strip()
            for address in known.addresses
            for part in _ADDRESS_PARTS.split(address)
            if any(char.isdigit() for char in part)
        ]
        found[Category.ADDRESSES] += _known_hits(flat, parts)
        found[Category.ADDRESSES] += _postcodes(text, protected)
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
    for start, end, digits in _digit_runs(judged, protected):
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
