"""`mask_text`: what goes to the AI.

The masker collects spans from every detector of the enabled categories over the
BSN-masked letter, settles overlaps once (`spans.resolve`) and replaces in one pass, so a
tag is never scanned again and a replacement never shifts another span.

Every value found is then masked wherever else the letter writes it (`repeated_spans`): an
address that the address block gives away ("Lijsterbeslaan 17" above a postcode) is
masked in a sentence further on as well, with the same tag.

The last check before sending is `guard.guard_scan`: it does not run these detectors, so
a miss here is not a miss there.
"""

import bisect
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import replace
from types import MappingProxyType
from uuid import UUID

from apps.common.privacy import MASK, find_bsns, mask_bsns
from apps.common.text import prepare
from apps.pipeline.masking import dictionary, names, patterns
from apps.pipeline.masking.spans import Protected, Rank, Span, resolve
from apps.pipeline.masking.tags import TagAllocator, TagKind, tag_spans
from apps.pipeline.masking.values import (
    Category,
    KnownEntities,
    MaskCounts,
    MaskPolicy,
    MaskResult,
    PersonRole,
)

_ROLE_KINDS: dict[PersonRole, TagKind] = {
    PersonRole.RECIPIENT: TagKind.RECIPIENT,
    PersonRole.PARTNER: TagKind.PARTNER,
    PersonRole.CHILD: TagKind.CHILD,
}


def _name_spans(text: str, known: KnownEntities, policy: MaskPolicy) -> list[Span]:
    prepared = prepare(text)
    found = list(
        dictionary.person_spans(prepared, known.persons, dictionary.name_forms(known.persons))
    )
    found += patterns.birthdate_spans(patterns.ocr_digits(text))
    if policy.strict:
        found += dictionary.sender_spans(prepared, known.sender_names)
        found += dictionary.sender_spans(
            prepared, known.uncounted_senders, prefix=dictionary.UNCOUNTED_SENDER
        )
        titled = list(names.titled_name_spans(text))
        found += _widened(found, titled)
        found += titled
    return found


def _widened(found: list[Span], titled: list[Span]) -> list[Span]:
    """A known name inside a name after a title, widened to the whole titled name: "Dhr.
    Van der Berg" where "Berg" is a known surname word is masked whole, never as "Van der
    [PERSOON_1]" (the known form outranks the titled one and would win alone)."""
    inner = sorted(
        (span for span in found if span.kind is TagKind.PERSON), key=lambda span: span.start
    )
    starts = [span.start for span in inner]
    widened: list[Span] = []
    for title in titled:
        index = bisect.bisect_left(starts, title.start)
        while index < len(inner) and inner[index].start < title.end:
            span = inner[index]
            if span.end <= title.end and (span.start, span.end) != (title.start, title.end):
                widened.append(replace(span, start=title.start, end=title.end))
            index += 1
    return widened


def _address_spans(text: str, known: KnownEntities) -> list[Span]:
    found = list(dictionary.address_spans(prepare(text), known.addresses))
    postcodes = list(patterns.postcode_spans(text))
    found += postcodes
    found += patterns.street_spans(text, postcodes)
    found += patterns.postcode_letter_spans(text)
    found += patterns.prose_street_spans(text)
    return found


def _number_spans(text: str, known: KnownEntities, protected: Protected) -> list[Span]:
    haystack = dictionary.squeezed(text)
    found = list(dictionary.number_spans(haystack, known.ibans, TagKind.IBAN, "iban"))
    found += dictionary.number_spans(haystack, known.customer_numbers, TagKind.NUMBER, "number")
    found += patterns.iban_spans(text)
    found += patterns.vat_spans(text)
    found += patterns.plate_spans(text)
    found += patterns.keyword_spans(text, protected)
    found += patterns.long_number_spans(text, protected)
    return found


def _shape_spans(
    text: str, known: KnownEntities, policy: MaskPolicy, protected: Protected
) -> list[Span]:
    """Addresses, contact details and numbers: what the patterns find."""
    found: list[Span] = []
    if policy.masks(Category.ADDRESSES):
        found += _address_spans(text, known)
    if policy.masks(Category.CONTACT):
        found += patterns.email_spans(text)
        found += patterns.obscured_email_spans(text)
        found += patterns.phone_spans(text)
        found += patterns.phone_run_spans(text, protected)
        if not policy.masks(Category.NUMBERS):
            # An IBAN with an l or O beside a digit ("nl91abna0417164300") reads, as OCR
            # may have meant it, as a phone number ("0417164300"); the guard reads it so.
            found += [
                span
                for span in patterns.iban_spans(text)
                if patterns.ocr_digits(text[span.start : span.end]) != text[span.start : span.end]
            ]
    if policy.masks(Category.NUMBERS):
        found += _number_spans(text, known, protected)
    return found


# What a masked span reads as when the letter is read again: one character that is no
# letter, digit, space or punctuation (the guard reads a tag as such a character too).
_BLANK = "\uffff"
# How often the letter is read again with what was found blanked out.
_REREADS = 3


def detect(text: str, known: KnownEntities, policy: MaskPolicy) -> list[Span]:
    """Every span to mask in `text` under `policy`, overlaps settled, in text order.

    The letter is read again with each span found as one blank character, as the guard
    reads the masked letter: a span that lost to an overlapping one ("2026-118804 3511 AB
    Utrecht", where the address wins), a salutation that a masked "M." no longer breaks or
    digits a cut date no longer protects ("Wijkpark 3 mei 2027 12081984") are then found."""
    settled = _detect_once(text, known, policy)
    for _ in range(_REREADS):
        view, origin = _blanked(text, settled)
        more = [
            replace(span, start=origin[start], end=origin[end - 1] + 1)
            for span in _detect_once(view, known, policy)
            for start, end in _outside_blanks(view, span.start, span.end)
        ]
        if not more:
            break
        # Settled against the dates and amounts as the reading saw them: a date a span
        # already cut ("[ADRES_1] mei 2027") protects nothing any more, as for the guard.
        settled = sorted([*settled, *more], key=lambda span: span.start)
    return settled


_PIECE = re.compile(r"[^\s" + _BLANK + r"](?:[^" + _BLANK + r"]*[^\s" + _BLANK + r"])?")


def _outside_blanks(view: str, start: int, end: int) -> list[tuple[int, int]]:
    """The pieces of `view[start:end]` between blanks, without the spaces around them that
    hold a letter or digit: a name read across a masked span ("mei [TEKST_1] Li" for "Mei
    Li") is masked piece by piece."""
    return [
        match.span()
        for match in _PIECE.finditer(view, start, end)
        if any(char.isalnum() for char in match.group())
    ]


def _blanked(text: str, spans: list[Span]) -> tuple[str, tuple[int, ...]]:
    """`text` with each span as one blank character, and per character its index in `text`."""
    parts: list[str] = []
    origin: list[int] = []
    position = 0
    for span in sorted(spans, key=lambda span: span.start):
        parts.append(text[position : span.start])
        origin += range(position, span.start)
        parts.append(_BLANK)
        origin.append(span.start)
        position = span.end
    parts.append(text[position:])
    origin += range(position, len(text))
    return "".join(parts), tuple(origin)


def _detect_once(text: str, known: KnownEntities, policy: MaskPolicy) -> list[Span]:
    """One reading of `text`. The patterns also read the letter as OCR may have meant it:
    an l, I or O beside a digit as that digit ("Lijsterbeslaan l7"), and spaced-out
    letters joined ("3 5 7 1  K B"); a span found so masks the letter's own characters."""
    digits = patterns.ocr_digits(text)
    protected = Protected(digits)
    found: list[Span] = list(patterns.literal_tag_spans(text))
    if policy.masks(Category.NAMES):
        found += _name_spans(text, known, policy)
    found += _shape_spans(text, known, policy, protected)
    if digits != text:
        found += _shape_spans(digits, known, policy, protected)
    joined = patterns.collapse_spaced(digits)
    if joined is not None:
        view, origin = joined
        found += [
            replace(span, start=origin[span.start], end=origin[span.end - 1] + 1)
            for span in _shape_spans(view, known, policy, Protected(view))
        ]
    settled = resolve(found, protected)
    return resolve([*settled, *repeated_spans(text, settled)], protected)


# A word of the letter: what stands between spaces. Punctuation is cut off only at the
# outer edges of a value ("op Lijsterbeslaan 17." holds "Lijsterbeslaan 17"); inside it,
# it must be the same ("Lotte, Hoekstra" is not "Lotte Hoekstra").
_WORD = re.compile(r"\S+")
_EDGES = "\"'.,;:!?()[]{}<>\u201c\u201d\u2018\u2019"
_MIN_REPEAT = 4


def _words(text: str, start: int = 0, end: int | None = None) -> list[tuple[int, int, int, int]]:
    """The words of `text[start:end]`: (start, end) as written and without the
    punctuation around them."""
    words: list[tuple[int, int, int, int]] = []
    for match in _WORD.finditer(text, start, len(text) if end is None else end):
        low, high = raw_low, raw_high = match.span()
        while low < high and text[low] in _EDGES:
            low += 1
        while high > low and text[high - 1] in _EDGES:
            high -= 1
        if low < high:
            words.append((raw_low, raw_high, low, high))
    return words


def _surface(text: str, words: list[tuple[int, int, int, int]]) -> tuple[str, ...]:
    """The words of a value: the first without what precedes it, the last without what
    follows it, the ones between as written."""
    last = len(words) - 1
    return tuple(
        text[(low if index == 0 else raw_low) : (high if index == last else raw_high)]
        for index, (raw_low, raw_high, low, high) in enumerate(words)
    )


def repeated_spans(text: str, spans: list[Span]) -> list[Span]:
    """Every other place the letter writes a value already found, as a span with the
    same key (so the same tag). Compared word by word: spaces and line breaks between the
    words do not matter, and case only for names ("Bos" is a person, "het bos" not).

    One pass over the letter's words: per word, only the word counts of the values found
    are tried, so it stays linear in the letter."""
    wanted: dict[tuple[str, ...], Span] = {}
    lengths: set[int] = set()
    for span in spans:
        if span.kind is TagKind.LITERAL:
            continue
        surface = _surface(text, _words(text, span.start, span.end))
        if not surface or sum(len(word) for word in surface) < _MIN_REPEAT:
            continue
        names = span.category is Category.NAMES
        key = surface if names else tuple(word.casefold() for word in surface)
        wanted.setdefault(("N" if names else "V", *key), span)
        lengths.add(len(surface))
    if not wanted:
        return []
    words = _words(text)
    found: list[Span] = []
    for index in range(len(words)):
        for length in lengths:
            if index + length > len(words):
                continue
            surface = _surface(text, words[index : index + length])
            folded = tuple(word.casefold() for word in surface)
            for mark, key in (("N", surface), ("V", folded)):
                original = wanted.get((mark, *key))
                if original is None:
                    continue
                start, end = words[index][2], words[index + length - 1][3]
                if mark == "N" and dictionary.is_month_beside_digits(text, start, end):
                    continue  # "1 Jan 2027": a date, also where Jan is a name
                if start != original.start:
                    found.append(
                        Span(
                            start,
                            end,
                            original.kind,
                            original.key,
                            original.rank,
                            original.primary,
                            original.covers_protected,
                        )
                    )
    return found


def _counts(spans: Iterable[Span], bsn: int) -> MaskCounts:
    """How many places per category; a sender known only from private letters is masked
    but never counted (`KnownEntities.uncounted_senders`)."""
    per = Counter(
        span.category
        for span in spans
        if span.category is not None and not span.key.startswith(dictionary.UNCOUNTED_SENDER)
    )
    return MaskCounts(
        names=per[Category.NAMES],
        addresses=per[Category.ADDRESSES],
        contact=per[Category.CONTACT],
        numbers=per[Category.NUMBERS],
        bsn=bsn,
    )


def _role_kinds(known: KnownEntities, policy: MaskPolicy) -> Mapping[str, TagKind]:
    """Under `strict`, the tag kind of each person with a role, by span key."""
    if not policy.strict:
        return {}
    return {
        f"person:{person.person_id}": _ROLE_KINDS[person.role]
        for person in known.persons
        if person.role is not None
    }


def mask_text(text: str, known: KnownEntities, policy: MaskPolicy) -> MaskResult:
    """`text` with every recognised entity of the enabled categories replaced by its tag.

    The BSN is masked first, whatever the policy. Dates and amounts are never touched.
    """
    source = mask_bsns(text)
    spans = detect(source, known, policy)
    roles = _role_kinds(known, policy)
    persons = {f"person:{person.person_id}": person.person_id for person in known.persons}
    allocator = TagAllocator()
    person_tags: dict[UUID, str] = {}
    parts: list[str] = []
    position = 0
    for span in spans:
        kind = roles.get(span.key, span.kind)
        surface = source[span.start : span.end]
        tag = allocator.tag_for(span.key, kind, surface, span.primary or None)
        if span.key in persons:
            person_tags[persons[span.key]] = tag
        parts += (source[position : span.start], tag)
        position = span.end
    parts.append(source[position:])
    masked, more_bsns = _bsns_through_tags("".join(parts))
    return MaskResult(
        text=masked,
        tag_map=allocator.build(source),
        counts=_counts(spans, source.count(MASK) + more_bsns),
        person_tags=MappingProxyType(person_tags),
    )


def _bsns_through_tags(masked: str) -> tuple[str, int]:
    """`masked` with the numbers that read as a BSN once each tag is one character (as the
    guard reads it) masked too, and how many: a long masked address can bring a number
    within reach of the word "BSN" before it."""
    view, origin = _blanked(masked, [Span(start, end, TagKind.LITERAL, "", Rank.PATTERN)
                                     for start, end, _ in tag_spans(masked)])  # fmt: skip
    found = [
        (origin[start], origin[end - 1] + 1)
        for start, end in find_bsns(view)
        if _BLANK not in view[start:end]
    ]
    if not found:
        return masked, 0
    parts: list[str] = []
    position = 0
    for start, end in found:
        parts += (masked[position:start], MASK)
        position = end
    parts.append(masked[position:])
    return "".join(parts), len(found)
