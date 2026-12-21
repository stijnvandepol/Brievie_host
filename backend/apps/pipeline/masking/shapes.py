"""Shapes of a Dutch address that more than one layer reads: the postcode and the street
line. Pure, bounded regexes, nothing nested."""

import re

# Four digits (no leading zero), up to two spaces, two letters. The letters' case is
# judged by `postcode_counts`.
POSTCODE = re.compile(r"(?<![0-9A-Za-z])([1-9][0-9]{3})[ \u00a0]{0,2}([A-Za-z]{2})(?![0-9A-Za-z])")
# Letter pairs a postcode never has.
_NEVER_LETTERS = frozenset({"SA", "SD", "SS"})
# Two-letter words that follow a year in a sentence written in capitals ("IN 2026 EN"):
# with a year before them they are no postcode.
_YEAR_WORDS = frozenset({"AN", "AT", "BY", "DE", "EN", "HE", "IN", "IS", "IT", "NO", "OF",
                         "ON", "OP", "OR", "TE", "TO", "UW", "WE"})  # fmt: skip
_POSTCODE_WORD = re.compile(r"postcode[ \u00a0:]{0,3}$", re.IGNORECASE)
_CAPITAL_AFTER = re.compile(r"[ \u00a0]{1,3}[A-Z\u00c0-\u00de]")
# Units that follow a number in lower case: no postcode, also before a capital.
_UNITS = frozenset({"mg", "ml", "cl", "dl", "kg", "km", "cm", "mm", "ha", "kw", "gb", "mb"})

# A street line: a name (letters, spaces, dots, apostrophes, hyphens) and a house number
# with an optional addition ("12", "12a", "12 A", "12 III", "112bis", "9-11", "14/2",
# "12-3hg", "4 hs").
STREET = re.compile(
    r"[A-Za-z\u00c0-\u024f'][A-Za-z\u00c0-\u024f'. \-]{1,48} [1-9][0-9]{0,4}"
    r"(?:[A-Za-z]{1,3}\b| (?:[A-Z]{1,3}|hs|bis|zw|rd)\b|[-/][0-9A-Za-z]{1,5})?"
)
STREET_MAX = 64


def postcode_counts(text: str, match: re.Match[str]) -> bool:
    """Whether a `POSTCODE` match is a postcode. Capitals: unless the pair is never used
    or the digits are a year before a capitalised word ("2026 EN"). Lower case ("3511
    ab"): only with "postcode" or a street line before it (on its line or the line
    above), or a capitalised word (the town) after it, so "1500 km" and "2026 af" stay."""
    digits, letters = match.group(1), match.group(2)
    if letters.upper() in _NEVER_LETTERS:
        return False
    if letters.isupper():
        return not (1900 <= int(digits) <= 2099 and letters in _YEAR_WORDS)
    before = text[max(0, match.start() - 12) : match.start()]
    if _POSTCODE_WORD.search(before):
        return True
    if letters not in _UNITS and _CAPITAL_AFTER.match(text, match.end()):
        return True
    return _after_street_line(text, match.start())


def _after_street_line(text: str, position: int) -> bool:
    """Whether a street line stands right before `position`: on its line (after the
    last comma) or, when the line starts there, as the whole line above."""
    line_start = text.rfind("\n", 0, position) + 1
    head = text[max(line_start, position - STREET_MAX * 2) : position]
    if head.strip(" \t\u00a0,"):
        return is_street_line(head.rstrip(" \t\u00a0,").rsplit(",", 1)[-1])
    if line_start == 0:
        return False
    above = text[max(0, line_start - 1 - STREET_MAX * 2) : line_start - 1]
    return is_street_line(above.rsplit("\n", 1)[-1])


def is_street_line(line: str) -> bool:
    stripped = line.strip(" \t\u00a0,")
    return 0 < len(stripped) <= STREET_MAX and STREET.fullmatch(stripped) is not None
