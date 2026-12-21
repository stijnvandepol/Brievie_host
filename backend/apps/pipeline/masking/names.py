"""`strict` only: a name nobody in the workspace knows, recognised by the title before it.

"dhr. P. Smit", "mevrouw Van der Berg", "de heer Jansen-Bos", "t.a.v. familie Kok": after
the title come initials, particles and one or two capitalised words; those are masked.
This is a rule, not a model: a name without a title before it stays (the design says so
plainly), and a department after "t.a.v." may be masked as if it were a name, which is
the safe side.

Linear: one regex pass finds the titles (bounded, nothing nested), and from each a walk
reads at most six words of the same line.
"""

import re
from collections.abc import Iterator

from apps.common.text import normalise
from apps.pipeline.masking.spans import Rank, Span
from apps.pipeline.masking.tags import TagKind

_TITLE = re.compile(
    r"(?<![A-Za-z])(?:de heer|mevrouw|meneer|familie|mevr\.?|dhr\.?|mw\.?|mej\.?|fam\.?"
    r"|t\.a\.v\.?)(?=[ \u00a0])",
    re.IGNORECASE,
)
_INITIALS = re.compile(r"(?:[A-Z]\.){1,4}")
_NAME_PART = re.compile(r"[A-Z\u00c0-\u00de][a-z\u00df-\u00ff']{1,30}")
_PARTICLES = frozenset({"van", "de", "der", "den", "ter", "ten", "te", "het", "'t", "in", "op"})
# Words after a title that are no name: another title, or a word of the salutation.
_NOT_NAMES = frozenset({"de", "heer", "mevrouw", "meneer", "familie", "fam.", "dhr.", "mevr."})
_MAX_WORDS = 6
_MAX_NAME_WORDS = 2


def _words(text: str, start: int) -> Iterator[tuple[int, int]]:
    """The spans of at most `_MAX_WORDS` space-separated words from `start`, on one line."""
    position = start
    for _ in range(_MAX_WORDS):
        while position < len(text) and text[position] in " \u00a0":
            position += 1
        end = position
        while end < len(text) and not text[end].isspace() and end - position < 40:
            end += 1
        if end == position:
            return
        yield position, end
        position = end


def _is_name_word(word: str) -> bool:
    """A capitalised word, or capitalised parts joined by hyphens ("Smit-Bakker")."""
    parts = word.split("-")
    return len(parts) <= 3 and all(_NAME_PART.fullmatch(part) for part in parts)


def _name_after(text: str, start: int) -> tuple[int, int] | None:
    """The span of the name after a title ending at `start`, or None."""
    first: int | None = None
    last_end: int | None = None
    names = 0
    for word_start, word_end in _words(text, start):
        word = text[word_start:word_end].rstrip(",;:")
        folded = word.casefold()
        if names == 0 and folded in _NOT_NAMES and folded not in _PARTICLES:
            first = None  # "t.a.v. de heer": the "de" was part of the title
            continue
        if _INITIALS.fullmatch(word) or folded in _PARTICLES:
            first = word_start if first is None else first
            continue
        if not _is_name_word(word):
            break
        first = word_start if first is None else first
        last_end = word_start + len(word)
        names += 1
        if names == _MAX_NAME_WORDS or word != text[word_start:word_end]:
            break
    if first is None or last_end is None:
        return None
    return first, last_end


def titled_name_spans(text: str) -> Iterator[Span]:
    for title in _TITLE.finditer(text):
        found = _name_after(text, title.end())
        if found is not None:
            key = "name:" + normalise(text[found[0] : found[1]])
            yield Span(found[0], found[1], TagKind.PERSON, key, Rank.HEURISTIC)
