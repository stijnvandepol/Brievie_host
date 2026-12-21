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
# Two letters after four digits that, not in capitals, are a unit or a word ("1000 mg",
# "2024 je"). The guard keeps the same list in its own module.
NOT_POSTCODE = frozenset({
    "km", "kg", "cm", "mm", "ml", "cl", "dl", "mg", "ha", "kw", "mb", "gb", "kb", "pk",
    "en", "in", "op", "of", "te", "om", "nu", "al", "er", "is", "de", "na", "uw", "ca",
    "st", "eu", "af", "an", "at", "by", "he", "it", "no", "on", "or", "to", "we", "ja",
    "ik", "zo", "je", "ze", "me", "ma", "di", "wo", "do", "vr", "za", "bv", "vs", "pp",
    "nl", "ct", "nv", "ex", "ad", "ok", "ga", "ge", "as", "ei", "la", "mn", "oh", "os",
    "pa", "re", "ta", "ti", "zn", "am", "be", "go", "if", "my", "so", "up", "us",
    "sa", "sd", "ss",
})  # fmt: skip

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
    or the digits are a year before a capitalised word ("2026 EN"). Otherwise ("3511 ab",
    "3511 Ab"): unless the pair is a unit or a short word (`NOT_POSTCODE`), except right
    after "postcode". The guard flags the same set: what it would stop is masked."""
    digits, letters = match.group(1), match.group(2)
    if letters.upper() in _NEVER_LETTERS:
        return False
    if letters.isupper():
        return not (1900 <= int(digits) <= 2099 and letters in _YEAR_WORDS)
    before = text[max(0, match.start() - 12) : match.start()]
    return bool(_POSTCODE_WORD.search(before)) or letters.casefold() not in NOT_POSTCODE


def is_street_line(line: str) -> bool:
    stripped = line.strip(" \t\u00a0,")
    return 0 < len(stripped) <= STREET_MAX and STREET.fullmatch(stripped) is not None
