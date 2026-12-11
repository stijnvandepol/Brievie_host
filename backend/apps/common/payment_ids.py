"""Recognise the two payment numbers a Dutch letter prints: an IBAN (ISO 13616) and the
16-digit betalingskenmerk. Pure and stdlib only: `apps.common.privacy` uses it to leave
these numbers whole, `apps.documents.payment` to read and check them.

Linear in the text: one regex pass finds the places an IBAN may start, and from each the
walk reads at most `_IBAN_WALK` characters; the reference pattern has bounded quantifiers
and nothing nested.
"""

import re

# The SEPA countries and the length of their IBAN (SWIFT IBAN registry). An IBAN of
# another country is not proposed: Brievie is for letters that ask for a SEPA transfer.
SEPA_IBAN_LENGTHS: dict[str, int] = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "GI": 23, "GR": 27,
    "HR": 21, "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20,
    "LV": 21, "MC": 27, "MT": 31, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "RO": 24,
    "SE": 24, "SI": 19, "SK": 24, "SM": 27, "VA": 22,
}  # fmt: skip
_IBAN_SHAPE = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}")
# Where an IBAN may start: two letters and two digits, not inside a word or number.
_IBAN_START = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}")
# Between the characters of a printed IBAN: one space (also a no-break or thin space) or
# one hyphen.
_IBAN_GAPS = frozenset(" \u00a0\u2009\u202f-")
# At most 34 characters and one gap after each.
_IBAN_WALK = 70

# 16 digits, in four groups of four with the same separator (or none) between them.
_REFERENCE = re.compile(r"(?<![0-9])[0-9]{4}([ .\-]?)[0-9]{4}\1[0-9]{4}\1[0-9]{4}(?![0-9])")
# The weights of the betalingskenmerk check digit, for the 15 digits after it, read from
# right to left (modulus 11). See `reference_check_digit_valid`.
_REFERENCE_WEIGHTS = (2, 4, 8, 5, 10, 9, 7, 3, 6, 1)


def normalise_iban(text: str) -> str:
    """Spaces and hyphens out, upper case: "nl91 abna 0417 1643 00" is "NL91ABNA0417164300"."""
    return "".join(c for c in text if c not in _IBAN_GAPS and not c.isspace()).upper()


def iban_valid(iban: str) -> bool:
    """Whether `iban` (normalised) is a SEPA IBAN of the right length whose ISO 13616
    check (mod 97) holds."""
    if not _IBAN_SHAPE.fullmatch(iban):
        return False
    if SEPA_IBAN_LENGTHS.get(iban[:2]) != len(iban):
        return False
    rearranged = iban[4:] + iban[:4]
    number = "".join(str(int(c, 36)) for c in rearranged)
    return int(number) % 97 == 1


def reference_check_digit_valid(digits: str) -> bool:
    """Whether a 16-digit betalingskenmerk's first digit is its check digit.

    The 15 digits after it are weighted from right to left with 2, 4, 8, 5, 10, 9, 7, 3,
    6, 1 (repeating); the check digit is 11 minus the sum modulo 11, where 10 becomes 1
    and 11 becomes 0. Every example in the Belastingdienst's "Specificatie
    Betalingskenmerk bepaling" (version 1.5) passes it (see docs/DECISIONS.md).
    """
    if len(digits) != 16 or not digits.isdigit():
        return False
    total = sum(
        int(digit) * _REFERENCE_WEIGHTS[position % len(_REFERENCE_WEIGHTS)]
        for position, digit in enumerate(reversed(digits[1:]))
    )
    check = 11 - total % 11
    check = {10: 1, 11: 0}.get(check, check)
    return check == int(digits[0])


def iban_spans(text: str) -> list[tuple[int, int, str]]:
    """Every valid SEPA IBAN printed in `text`: (start, end, normalised IBAN), in order.

    Read from each possible start: letters and digits with at most one space or hyphen
    between them, exactly the country's length, and no letter or digit straight after.
    """
    found: list[tuple[int, int, str]] = []
    for start in _IBAN_START.finditer(text):
        country = start.group()[:2].upper()
        length = SEPA_IBAN_LENGTHS.get(country)
        if length is None or (found and start.start() < found[-1][1]):
            continue
        span = _walk_iban(text, start.start(), length)
        if span is not None:
            found.append(span)
    return found


def _walk_iban(text: str, start: int, length: int) -> tuple[int, int, str] | None:
    chars: list[str] = []
    position = start
    gap = False
    limit = min(len(text), start + _IBAN_WALK)
    while position < limit and len(chars) < length:
        char = text[position]
        if char.isascii() and char.isalnum():
            chars.append(char.upper())
            gap = False
        elif char in _IBAN_GAPS and chars and not gap:
            gap = True
        else:
            break
        position += 1
    if len(chars) != length:
        return None
    if position < len(text) and text[position].isascii() and text[position].isalnum():
        return None
    iban = "".join(chars)
    return (start, position, iban) if iban_valid(iban) else None


def reference_spans(text: str) -> list[tuple[int, int, str]]:
    """Every 16-digit betalingskenmerk in `text` whose check digit holds: (start, end,
    the 16 digits), in order. Printed whole or in groups of four ("1036 0000 1263 0001",
    also with dots or hyphens)."""
    found: list[tuple[int, int, str]] = []
    for match in _REFERENCE.finditer(text):
        digits = re.sub(r"[^0-9]", "", match.group())
        if reference_check_digit_valid(digits):
            found.append((match.start(), match.end(), digits))
    return found


# A betalingskenmerk is printed after a word that names it. One in eleven 16-digit
# numbers passes the check digit by chance, so the BSN masking spares only a reference
# that is named as one (review of PR #133, minor 1): a BSN written into a longer number
# without such a word stays masked.
_REFERENCE_LABEL = re.compile(
    r"kenmerk|omschrijving|referentie|vermelding|o\.?v\.?v|reference", re.IGNORECASE
)
_REFERENCE_LABEL_WINDOW = 40


def payment_number_spans(text: str) -> list[tuple[int, int]]:
    """Where `text` prints a valid IBAN, or a betalingskenmerk whose check digit holds
    and which a word within 40 characters before it names ("Betalingskenmerk",
    "onder vermelding van"), sorted. Linear: a bounded window per found number."""
    spans = [(s, e) for s, e, _ in iban_spans(text)]
    spans += [
        (s, e)
        for s, e, _ in reference_spans(text)
        if _REFERENCE_LABEL.search(text, max(0, s - _REFERENCE_LABEL_WINDOW), s)
    ]
    return sorted(spans)
