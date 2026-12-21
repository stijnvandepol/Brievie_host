"""`mask_text` (what goes to the AI) and `guard_scan` (the last check before it goes).

The masker collects spans from every detector of the enabled categories over the
BSN-masked letter, settles overlaps once (`spans.resolve`) and replaces in one pass, so a
tag is never scanned again and a replacement never shifts another span.

The guard runs the detectors that need no context (the dictionary and the patterns with
a checksum or a fixed shape) over the text that is about to leave, with our own tags
blanked out. Anything it finds means: do not send. The keyword and layout heuristics
are left out of the guard on purpose: they read context the tags replaced, and a guard
that blocks on its own output blocks every letter.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from uuid import UUID

from apps.common.privacy import MASK, find_bsns, mask_bsns
from apps.common.text import prepare
from apps.pipeline.masking import dictionary, names, patterns
from apps.pipeline.masking.spans import Protected, Span, resolve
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
# What our tags become while the guard reads: one character that is neither a letter
# nor a digit (a word boundary) and that no detector takes.
_BLANK = "\uffff"


def _name_spans(text: str, known: KnownEntities, policy: MaskPolicy, *, guard: bool) -> list[Span]:
    prepared = prepare(text)
    found = list(
        dictionary.person_spans(prepared, known.persons, dictionary.name_forms(known.persons))
    )
    if policy.strict:
        found += dictionary.sender_spans(prepared, known.sender_names)
        if not guard:
            found += names.titled_name_spans(text)
    return found


def _address_spans(text: str, known: KnownEntities, *, guard: bool) -> list[Span]:
    found = list(dictionary.address_spans(prepare(text), known.addresses))
    postcodes = list(patterns.postcode_spans(text))
    found += postcodes
    if not guard:
        found += patterns.street_spans(text, postcodes)
    return found


def _number_spans(
    text: str, known: KnownEntities, protected: Protected, *, guard: bool
) -> list[Span]:
    haystack = dictionary.squeezed(text)
    found = list(dictionary.number_spans(haystack, known.ibans, TagKind.IBAN, "iban"))
    found += dictionary.number_spans(haystack, known.customer_numbers, TagKind.NUMBER, "number")
    found += patterns.valid_iban_spans(text)
    found += patterns.vat_spans(text)
    found += patterns.plate_spans(text)
    if not guard:
        found += patterns.keyword_spans(text, protected)
    return found


def detect(
    text: str, known: KnownEntities, policy: MaskPolicy, *, guard: bool = False
) -> list[Span]:
    """Every span to mask in `text` under `policy`, overlaps settled, in text order.

    With `guard` only the detectors that need no context run (see the module text).
    """
    protected = Protected(text)
    found: list[Span] = [] if guard else list(patterns.literal_tag_spans(text))
    if policy.masks(Category.NAMES):
        found += _name_spans(text, known, policy, guard=guard)
    if policy.masks(Category.ADDRESSES):
        found += _address_spans(text, known, guard=guard)
    if policy.masks(Category.CONTACT):
        found += patterns.email_spans(text)
        found += patterns.phone_spans(text)
    if policy.masks(Category.NUMBERS):
        found += _number_spans(text, known, protected, guard=guard)
    return resolve(found, protected)


def _counts(spans: Iterable[Span], bsn: int) -> MaskCounts:
    per = Counter(span.category for span in spans if span.category is not None)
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
    masked = "".join(parts)
    return MaskResult(
        text=masked,
        tag_map=allocator.build(source),
        counts=_counts(spans, source.count(MASK)),
        person_tags=MappingProxyType(person_tags),
    )


def blank_tags(text: str) -> str:
    """`text` with each of our tags (and the BSN mask) replaced by one blank character."""
    parts: list[str] = []
    position = 0
    for start, end, _ in tag_spans(text):
        parts += (text[position:start], _BLANK)
        position = end
    parts.append(text[position:])
    return "".join(parts)


def guard_scan(outgoing_text: str, known: KnownEntities, policy: MaskPolicy) -> MaskCounts:
    """What is still recognisable in the text about to be sent, per category. Our tags
    are ignored. Any count above zero (`.total`) means: do not send.

    Run it on everything that leaves: the masked letter and the person and label lists.
    """
    blanked = blank_tags(outgoing_text)
    return _counts(detect(blanked, known, policy, guard=True), len(find_bsns(blanked)))
