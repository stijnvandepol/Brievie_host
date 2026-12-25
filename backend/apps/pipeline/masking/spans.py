"""Spans: what a detector found, which category it belongs to, and how overlapping finds
are settled. Also the protected spans (dates and amounts) that no pattern may
touch, because a deadline or a payment must reach the AI unchanged.

Every regex here has bounded quantifiers and nothing nested: linear in the text.
"""

import bisect
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import IntEnum
from uuid import UUID

from apps.pipeline.masking.tags import TagKind
from apps.pipeline.masking.values import Category


class Rank(IntEnum):
    """How sure a detector is; the lower wins an overlap. A dictionary hit (the
    workspace knows the value) beats a checksum, a checksum beats a shape, a shape beats
    a keyword, a keyword beats a layout heuristic."""

    DICTIONARY = 0
    CHECKSUM = 1
    PATTERN = 2
    KEYWORD = 3
    HEURISTIC = 4


KIND_CATEGORY: dict[TagKind, Category | None] = {
    TagKind.PERSON: Category.NAMES,
    TagKind.RECIPIENT: Category.NAMES,
    TagKind.PARTNER: Category.NAMES,
    TagKind.CHILD: Category.NAMES,
    TagKind.SENDER: Category.NAMES,
    TagKind.ADDRESS: Category.ADDRESSES,
    TagKind.POSTCODE: Category.ADDRESSES,
    TagKind.PHONE: Category.CONTACT,
    TagKind.EMAIL: Category.CONTACT,
    TagKind.IBAN: Category.NUMBERS,
    TagKind.NUMBER: Category.NUMBERS,
    TagKind.PLATE: Category.NUMBERS,
    TagKind.BIRTHDATE: Category.NAMES,
    TagKind.LITERAL: None,
}


@dataclass(frozen=True, slots=True)
class Span:
    """A piece of the letter to mask.

    `key` names the entity, so every occurrence (and every alias) of it gets one tag:
    `person:<id>`, `iban:NL91ABNA0417164300`. `primary` is the form a restore uses by
    default (a known person's display name); empty means the text itself. `persons` are the
    known persons the name found may mean, also when it has a key of its own because
    several persons share it.
    """

    start: int
    end: int
    kind: TagKind
    key: str
    rank: Rank
    primary: str = ""
    # A date of birth is itself a date: it may cover a protected span.
    covers_protected: bool = False
    persons: frozenset[UUID] = frozenset()

    @property
    def category(self) -> Category | None:
        return KIND_CATEGORY[self.kind]

    def overlaps(self, start: int, end: int) -> bool:
        return self.start < end and start < self.end


# --- Protected spans: dates and amounts -------------------------------------------------

_MONTHS = (
    "januari|februari|maart|april|mei|juni|juli|augustus|september|oktober|november"
    "|december|jan|feb|mrt|apr|jun|jul|aug|sept|sep|okt|nov|dec"
)
# Dates: nothing glued on either side that would make them part of a longer number or
# word ("06-12-34-56-78" is a phone number, "12 Januaristraat" a street).
DATES = (
    re.compile(r"(?<![\d\-/.])\d{4}-(?P<month>\d{1,2})-(?P<day>\d{1,2})(?![\-/.]?\d)"),
    re.compile(r"(?<![\d\-/.])(?P<day>\d{1,2})([-/.])(?P<month>\d{1,2})\2(?:\d{4}|\d{2})"
               r"(?![\-/.]?\d)"),
    re.compile(rf"(?<![\d\-/.])(?P<day>\d{{1,2}})[ \u00a0]{{1,3}}(?:{_MONTHS})(?![A-Za-z])\.?"
               rf"(?:[ \u00a0]{{1,3}}\d{{4}}(?!\d))?", re.IGNORECASE),
)  # fmt: skip
# Money: a currency sign before a number, a number before "euro", or cents after it
# (`12,50`, `12,-`, `1.234,56`).
_AMOUNTS = (
    re.compile(r"(?:\u20ac|EUR(?![A-Za-z]))[ \u00a0]{0,3}\d[\d.]{0,14}(?:,(?:\d{1,2}|-))?",
               re.IGNORECASE),
    re.compile(r"(?<![\d.,])\d[\d.]{0,14}(?:,(?:\d{1,2}|-))?[ \u00a0]{0,3}(?:euro|eur)(?![A-Za-z])",
               re.IGNORECASE),
    re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d{3}){0,5},(?:\d{2}|-)(?![\d\-])"),
    re.compile(r"(?<![\d.,])\d{1,9},(?:\d{2}|-)(?![\d\-])"),
)  # fmt: skip


def plausible_date(match: re.Match[str]) -> bool:
    """Whether a `DATES` match has a day and a month that exist: "06-13-45" in a phone
    number is no date, so it protects nothing."""
    groups = match.groupdict()
    month = groups.get("month")
    return 1 <= int(groups["day"]) <= 31 and (month is None or 1 <= int(month) <= 12)


def protected_spans(text: str) -> list[tuple[int, int]]:
    """Where `text` writes a plausible date or an amount, sorted and merged."""
    dates = (m.span() for pattern in DATES for m in pattern.finditer(text) if plausible_date(m))
    amounts = (m.span() for pattern in _AMOUNTS for m in pattern.finditer(text))
    return _merge([*dates, *amounts])


def _merge(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


class Protected:
    """The protected spans of one text, to ask "does this touch one?" in log time."""

    def __init__(self, text: str) -> None:
        self._spans = protected_spans(text)
        self._starts = [start for start, _ in self._spans]

    def within(self, start: int, end: int) -> bool:
        """Whether every protected span that `start:end` touches lies inside it."""
        index = bisect.bisect_right(self._starts, start) - 1
        index = max(index, 0)
        while index < len(self._spans) and self._spans[index][0] < end:
            s, e = self._spans[index]
            if e > start and (s < start or e > end):
                return False
            index += 1
        return True

    def touches(self, start: int, end: int) -> bool:
        index = bisect.bisect_right(self._starts, start) - 1
        for candidate in (index, index + 1):
            if 0 <= candidate < len(self._spans):
                s, e = self._spans[candidate]
                if s < end and start < e:
                    return True
        return False


# --- Settling overlaps ------------------------------------------------------------------


def _survives(span: Span, protected: Protected) -> bool:
    if span.rank in (Rank.DICTIONARY, Rank.CHECKSUM) or span.covers_protected:
        return True
    if not protected.touches(span.start, span.end):
        return True
    # An e-mail address may hold a date ("jan.12-03-1980@..."); a phone number may not:
    # its walk would take a real date and the digits after it ("05-03-2026 14:30").
    return span.kind is TagKind.EMAIL and protected.within(span.start, span.end)


def resolve(spans: Sequence[Span], protected: Protected) -> list[Span]:
    """The spans to mask: without overlaps, in text order.

    A span that touches a date or an amount is dropped, except a dictionary span (the
    workspace's own value), a checksum span (a valid IBAN or VAT id before "EUR"), a date
    of birth, and an e-mail address that holds the date whole. Of overlapping spans the
    best rank wins, then the longest, then the first. O(n log n) in the spans.
    """
    candidates = [span for span in spans if span.end > span.start and _survives(span, protected)]
    candidates.sort(key=lambda s: (s.rank, s.start - s.end, s.start))
    starts: list[int] = []
    chosen: list[Span] = []
    for span in candidates:
        index = bisect.bisect_left(starts, span.start)
        before = chosen[index - 1] if index > 0 else None
        after = chosen[index] if index < len(chosen) else None
        if before is not None and before.end > span.start:
            continue
        if after is not None and after.start < span.end:
            continue
        starts.insert(index, span.start)
        chosen.insert(index, span)
    return chosen
