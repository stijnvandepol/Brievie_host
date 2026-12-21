"""`mask_text`: what goes to the AI.

The masker collects spans from every detector of the enabled categories over the
BSN-masked letter, settles overlaps once (`spans.resolve`) and replaces in one pass, so a
tag is never scanned again and a replacement never shifts another span.

The last check before sending is `guard.guard_scan`: it shares no detector with this
module, so a miss here is not a miss there.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from types import MappingProxyType
from uuid import UUID

from apps.common.privacy import MASK, mask_bsns
from apps.common.text import prepare
from apps.pipeline.masking import dictionary, names, patterns
from apps.pipeline.masking.spans import Protected, Span, resolve
from apps.pipeline.masking.tags import TagAllocator, TagKind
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
    found += patterns.birthdate_spans(text)
    if policy.strict:
        found += dictionary.sender_spans(prepared, known.sender_names)
        found += names.titled_name_spans(text)
    return found


def _address_spans(text: str, known: KnownEntities) -> list[Span]:
    found = list(dictionary.address_spans(prepare(text), known.addresses))
    postcodes = list(patterns.postcode_spans(text))
    found += postcodes
    found += patterns.street_spans(text, postcodes)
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


def detect(text: str, known: KnownEntities, policy: MaskPolicy) -> list[Span]:
    """Every span to mask in `text` under `policy`, overlaps settled, in text order."""
    protected = Protected(text)
    found: list[Span] = list(patterns.literal_tag_spans(text))
    if policy.masks(Category.NAMES):
        found += _name_spans(text, known, policy)
    if policy.masks(Category.ADDRESSES):
        found += _address_spans(text, known)
    if policy.masks(Category.CONTACT):
        found += patterns.email_spans(text)
        found += patterns.phone_spans(text)
    if policy.masks(Category.NUMBERS):
        found += _number_spans(text, known, protected)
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
