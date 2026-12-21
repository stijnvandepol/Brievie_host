"""Typed, numbered tags and the in-memory map back to the letter's own words.

A tag names what was there, never the value: `[PERSOON_1]`, `[IBAN_2]`. Each distinct
entity gets one tag per letter, numbered by first appearance per kind; every alias of one
person shares that person's tag, and the same value always gets the same tag. Two
roles of `strict` are unique per letter and carry no number the first time:
`[ONTVANGER]`, `[AFZENDER]` (a second one becomes `[ONTVANGER_2]`).

The `TagMap` lives only in memory for one request. It keeps, per tag, every way the
letter wrote the entity (`surfaces`), so a quote the AI copied can be restored to the
exact words of the letter (see `apps.pipeline.masking.restore`).
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from apps.common.privacy import MASK


class TagKind(StrEnum):
    """The kinds of tag; the value is the word inside the brackets."""

    PERSON = "PERSOON"
    RECIPIENT = "ONTVANGER"
    PARTNER = "PARTNER"
    CHILD = "KIND"
    SENDER = "AFZENDER"
    ADDRESS = "ADRES"
    POSTCODE = "POSTCODE"
    PHONE = "TEL"
    EMAIL = "EMAIL"
    IBAN = "IBAN"
    NUMBER = "NUMMER"
    PLATE = "KENTEKEN"
    BIRTHDATE = "GEBOORTEDATUM"
    # Text in the letter that already looks like a tag: masked too, so a restore can never
    # mistake it for one of ours.
    LITERAL = "TEKST"


# Kinds that are one per letter: the first carries no number.
_UNNUMBERED_FIRST = frozenset({TagKind.RECIPIENT, TagKind.SENDER})
_KIND_WORDS = "|".join(sorted((kind.value for kind in TagKind), key=len, reverse=True))

# A well-formed tag: a kind word, optionally `_` and a number without a leading zero.
# Bounded quantifiers, nothing nested.
TAG_PATTERN = re.compile(r"\[(?P<kind>[A-Z]{3,14})(?:_(?P<number>[1-9][0-9]{0,3}))?\]")
# Something that tries to be one of our tags but is not well formed: an opening bracket,
# a kind word in any case and then a number or the closing bracket ("[persoon 1]",
# "[IBAN_1", "[iban]"), or a kind word with `_` and a digit outside brackets
# ("PERSOON_1"). Ordinary words ("het adres", "[Kinderbijslag] aanvragen") never match.
# Spaces and invisible characters someone may put inside a tag.
_GAP = r"[ \t\u200b\u200c\u200d\u2060\ufeff]"
MALFORMED_TAG = re.compile(
    rf"\[{_GAP}{{0,3}}(?:{_KIND_WORDS}){_GAP}{{0,3}}_?{_GAP}{{0,3}}[0-9\]]"
    rf"|(?<![A-Za-z])(?:{_KIND_WORDS}){_GAP}{{0,3}}_[0-9]",
    re.IGNORECASE,
)


def is_tag_word(word: str) -> bool:
    """Whether `word` is the kind word of one of our tags."""
    return word in TagKind._value2member_map_


def normalise_quote(text: str) -> str:
    """Whitespace runs to one space, case folded: how `validation.quote_in_text`
    compares a quote with the letter."""
    return " ".join(text.split()).casefold()


def format_tag(kind: TagKind, number: int) -> str:
    if number == 1 and kind in _UNNUMBERED_FIRST:
        return f"[{kind.value}]"
    return f"[{kind.value}_{number}]"


def tag_spans(text: str) -> Iterator[tuple[int, int, str]]:
    """Every well-formed tag in `text` whose kind is ours, and the BSN mask: (start,
    end, tag)."""
    for match in TAG_PATTERN.finditer(text):
        if match.group() == MASK or is_tag_word(match["kind"]):
            yield match.start(), match.end(), match.group()


@dataclass(frozen=True, slots=True)
class TagEntry:
    """One tag's way back: the form to restore by default and every form the letter
    used, in order of appearance."""

    primary: str
    surfaces: tuple[str, ...]


class TagMap:
    """Tag to original, for one request, in memory only.

    `repr` shows the number of tags and nothing else: a tag map in a log line or a
    traceback must not print a name or a number from a letter.
    """

    __slots__ = ("_entries", "_normalised_source", "_source")

    def __init__(self, entries: Mapping[str, TagEntry], source: str) -> None:
        self._entries: Mapping[str, TagEntry] = MappingProxyType(dict(entries))
        # The letter as it was before masking (BSN already masked): a quote is restored
        # to the forms that make it a literal piece of this text.
        self._source = source
        self._normalised_source = normalise_quote(source)

    def __repr__(self) -> str:
        return f"TagMap({len(self._entries)} tags)"

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, tag: object) -> bool:
        return tag in self._entries

    def tags(self) -> tuple[str, ...]:
        return tuple(self._entries)

    def entry(self, tag: str) -> TagEntry | None:
        return self._entries.get(tag)

    @property
    def source(self) -> str:
        return self._source

    @property
    def normalised_source(self) -> str:
        return self._normalised_source


EMPTY_TAG_MAP = TagMap({}, "")


class TagAllocator:
    """Hands out tags while the masker walks the letter: one per entity key, numbered
    per kind in order of first appearance, and remembers the original forms."""

    def __init__(self) -> None:
        self._by_key: dict[str, str] = {}
        self._next: dict[TagKind, int] = {}
        self._primary: dict[str, str] = {}
        self._surfaces: dict[str, list[str]] = {}

    def tag_for(self, key: str, kind: TagKind, surface: str, primary: str | None = None) -> str:
        """The tag of entity `key`, made on first sight; `surface` is how the letter
        wrote it here, `primary` the form to restore by default (the first surface when
        not given)."""
        tag = self._by_key.get(key)
        if tag is None:
            number = self._next.get(kind, 0) + 1
            self._next[kind] = number
            tag = format_tag(kind, number)
            self._by_key[key] = tag
            self._primary[tag] = primary if primary is not None else surface
            self._surfaces[tag] = []
        if surface not in self._surfaces[tag]:
            self._surfaces[tag].append(surface)
        return tag

    def build(self, source: str) -> TagMap:
        return TagMap(
            {
                tag: TagEntry(self._primary[tag], tuple(surfaces))
                for tag, surfaces in self._surfaces.items()
            },
            source,
        )
