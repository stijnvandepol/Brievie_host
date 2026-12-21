"""Layer 2: identifiers recognised by their shape, with a checksum where one exists.

- IBAN: every SEPA IBAN whose mod-97 check holds (`apps.common.payment_ids`); close
  after "IBAN" or "rekeningnummer" also one whose check fails (an OCR misread).
- E-mail: anchored on the `@`, with bounded parts on both sides.
- Phone: Dutch numbers (`06-12345678`, `030 123 45 67`, `+31 (0)6 1234 5678`,
  `0031 20 1234567`, `0800-1234`): exactly the digits a Dutch number has.
- Postcode (`1234 AB`), and the street line next to it (same line or the line above).
- Licence plate: the fourteen Dutch side codes, with their hyphens.
- VAT id (`NL123456789B01`, also `NL[BSN]B01` when the BSN mask took its digits).
- Reference numbers close after a word that names one ("klantnummer", "kenmerk",
  "polisnummer", "KvK"): the first token with enough digits, also on the next line (a
  header row "Ons kenmerk  Datum" with the values below it).

Dates and amounts are never taken: `spans.resolve` drops every span here that touches
one. Every regex has bounded quantifiers and nothing nested; the walks read a bounded
window from each start. The whole layer is linear in the text.
"""

import re
from collections.abc import Iterator

from apps.common.payment_ids import SEPA_IBAN_LENGTHS, iban_spans
from apps.common.privacy import MASK
from apps.pipeline.masking.dictionary import squeeze
from apps.pipeline.masking.spans import Protected, Rank, Span
from apps.pipeline.masking.tags import TAG_PATTERN, TagKind, is_tag_word

# --- IBAN ---------------------------------------------------------------------------------


def iban_key(iban: str) -> str:
    return f"iban:{squeeze(iban)}"


def valid_iban_spans(text: str) -> Iterator[Span]:
    for start, end, iban in iban_spans(text):
        yield Span(start, end, TagKind.IBAN, iban_key(iban), Rank.CHECKSUM)


_IBAN_START = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}")
_IBAN_GAPS = frozenset(" \u00a0\u2009\u202f-")
_IBAN_MIN, _IBAN_MAX = 15, 34


def loose_iban_at(text: str, start: int) -> tuple[int, int] | None:
    """An IBAN-shaped token at `start` without its check: two letters, two digits, then
    letters and digits with at most one gap between them, as long as the country's IBAN
    (or 15 to 34 characters for an unknown country)."""
    length = SEPA_IBAN_LENGTHS.get(text[start : start + 2].upper())
    limit = length if length is not None else _IBAN_MAX
    count = 0
    position = start
    end = start
    gap = False
    while position < len(text) and position < start + 2 * _IBAN_MAX and count < limit:
        char = text[position]
        if char.isascii() and char.isalnum():
            count += 1
            gap = False
            end = position + 1
        elif char in _IBAN_GAPS and count and not gap:
            gap = True
        else:
            break
        position += 1
    if length is not None and count != length:
        return None
    if count < _IBAN_MIN:
        return None
    return start, end


# --- E-mail -------------------------------------------------------------------------------

_LOCAL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-")
_DOMAIN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")
_LOCAL_MAX, _DOMAIN_MAX = 64, 253


def email_spans(text: str) -> Iterator[Span]:
    """Every e-mail address: from each `@`, the local part to the left (at most 64
    characters) and the domain to the right (at most 253, with a dot and a top-level
    domain of letters)."""
    at = text.find("@")
    while at != -1:
        start = at
        while start > 0 and at - start < _LOCAL_MAX and text[start - 1] in _LOCAL_CHARS:
            start -= 1
        end = at + 1
        while end < len(text) and end - at <= _DOMAIN_MAX and text[end] in _DOMAIN_CHARS:
            end += 1
        while start < at and text[start] in "._%+-":
            start += 1
        while end > at + 1 and text[end - 1] in ".-":
            end -= 1
        domain = text[at + 1 : end]
        top = domain.rsplit(".", 1)[-1] if "." in domain else ""
        if start < at and 2 <= len(top) <= 24 and top.isalpha() and ".." not in domain:
            address = text[start:end]
            yield Span(start, end, TagKind.EMAIL, f"email:{address.casefold()}", Rank.PATTERN)
        at = text.find("@", at + 1)


# --- Phone --------------------------------------------------------------------------------

_PHONE_START = re.compile(r"(?<![\w+])(?:\+31|0031|0)")
_PHONE_GAPS = frozenset(" \u00a0-")
_PHONE_GAP_MAX = 3
_NATIONAL_LENGTH = 10
# Service numbers: 0800, 0900, 0906 and 0909 with four or seven digits after them.
_SERVICE_PREFIXES = ("0800", "0900", "0906", "0909")
_SERVICE_LENGTHS = (8, 11)


def _phone_digits(text: str, start: int) -> tuple[str, list[int]] | None:
    """The national digits of a number starting at `start` and the end of each digit.

    "+31" and "0031" become "0"; "(0)" after them is skipped. At most three separators
    between digits, at most twelve national digits.
    """
    prefix = _PHONE_START.match(text, start)
    if prefix is None:
        return None
    digits = "0"
    ends = [prefix.end()]
    position = prefix.end()
    if prefix.group() != "0":
        skipped = text[position : position + 6].lstrip(" \u00a0")
        if skipped.startswith("(0)"):
            position = text.index("(0)", position) + 3
    gap = 0
    while position < len(text) and len(digits) < 12:
        char = text[position]
        if char.isdigit() and char.isascii():
            digits += char
            ends.append(position + 1)
            gap = 0
        elif char in _PHONE_GAPS and gap < _PHONE_GAP_MAX:
            gap += 1
        else:
            break
        position += 1
    return digits, ends


def _phone_end(text: str, digits: str, ends: list[int]) -> tuple[int, str] | None:
    """Where a valid Dutch number made of the first digits ends, and its national digits;
    None when there is none. The digit after it may not follow without a separator (then
    it is part of a longer number)."""
    if len(digits) < 2 or digits[1] == "0":
        return None
    lengths = _SERVICE_LENGTHS if digits.startswith(_SERVICE_PREFIXES) else (_NATIONAL_LENGTH,)
    for length in lengths:
        if len(digits) < length:
            continue
        end = ends[length - 1]
        glued = end < len(text) and (text[end].isalnum() or text[end] == "@")
        if not glued:
            return end, digits[:length]
    return None


def phone_spans(text: str) -> Iterator[Span]:
    position = 0
    for match in _PHONE_START.finditer(text):
        if match.start() < position:
            continue
        found = _phone_digits(text, match.start())
        number = _phone_end(text, *found) if found is not None else None
        if number is None:
            continue
        end, national = number
        yield Span(match.start(), end, TagKind.PHONE, f"phone:{national}", Rank.PATTERN)
        position = end


# --- Postcode and the street line next to it ------------------------------------------

_POSTCODE = re.compile(
    r"(?<![0-9A-Za-z])([1-9][0-9]{3})[ \u00a0]?((?!SA|SD|SS)[A-Z]{2})(?![0-9A-Za-z])"
)
# Two-letter words that follow a year in a sentence written in capitals ("IN 2026 EN"):
# with a year before them they are no postcode.
_YEAR_WORDS = frozenset({"AN", "AT", "BY", "DE", "EN", "HE", "IN", "IS", "IT", "NO", "OF",
                         "ON", "OP", "OR", "TE", "TO", "UW", "WE"})  # fmt: skip
# A street line: a name (letters, spaces, dots, apostrophes, hyphens) and a house number
# with an optional addition ("12", "12a", "12 A", "9-11", "3 bis", "14/2").
_STREET = re.compile(
    r"[A-Za-z\u00c0-\u024f'][A-Za-z\u00c0-\u024f'. \-]{1,48} [1-9][0-9]{0,4}"
    r"(?: ?[A-Za-z]{1,2}\b|[-/][0-9A-Za-z]{1,4}| bis)?"
)
_LINE_MAX = 64


def postcode_key(digits: str, letters: str) -> str:
    return f"postcode:{digits}{letters}"


def postcode_spans(text: str) -> Iterator[Span]:
    for match in _POSTCODE.finditer(text):
        digits, letters = match.group(1), match.group(2)
        if 1900 <= int(digits) <= 2099 and letters in _YEAR_WORDS:
            continue
        yield Span(match.start(), match.end(), TagKind.POSTCODE,
                   postcode_key(digits, letters), Rank.PATTERN)  # fmt: skip


def _street_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    """The street line inside `text[start:end]` (one line), trimmed, or None."""
    line = text[start:end]
    # "Betreft: levering Merelstraat 4, 3572 AN": the street is after the last colon.
    cut = max(line.rfind(":"), line.rfind(";")) + 1
    line, start = line[cut:], start + cut
    stripped = line.strip(" \t\u00a0,")
    if not stripped or len(stripped) > _LINE_MAX or not _STREET.fullmatch(stripped):
        return None
    offset = start + line.index(stripped)
    # A street name starts with a capital: words in lower case before it ("levering
    # Merelstraat 4") are the sentence, not the address.
    words = stripped.split(" ")
    while len(words) > 2 and words[0][:1].islower():
        offset += len(words[0]) + 1
        stripped = stripped[len(words[0]) + 1 :]
        words = words[1:]
    return offset, offset + len(stripped)


def street_spans(text: str, postcodes: list[Span]) -> Iterator[Span]:
    """The street line of each postcode: the text before it on its line, else the line
    above it (a letter's address block)."""
    for postcode in postcodes:
        line_start = (
            max(text.rfind("\n", 0, postcode.start), text.rfind("\f", 0, postcode.start)) + 1
        )
        found = _street_span(text, line_start, postcode.start)
        if found is None and line_start > 0:
            above = (
                max(text.rfind("\n", 0, line_start - 1), text.rfind("\f", 0, line_start - 1)) + 1
            )
            if line_start - 1 - above <= _LINE_MAX * 2:
                found = _street_span(text, above, line_start - 1)
        if found is not None:
            street = text[found[0] : found[1]]
            key = "address:" + " ".join(street.casefold().split())
            yield Span(found[0], found[1], TagKind.ADDRESS, key, Rank.HEURISTIC)


# --- Licence plate and VAT id ---------------------------------------------------------

# The Dutch side codes (L letter, D digit): LL-DD-DD, DD-DD-LL, DD-LL-DD, LL-DD-LL,
# LL-LL-DD, DD-LL-LL, DD-LLL-D, D-LLL-DD, LL-DDD-L, L-DDD-LL, LLL-DD-L, L-DD-LLL,
# D-LL-DDD, DDD-LL-D. Always printed with hyphens; letters in capitals.
_SIDECODES = (
    r"[A-Z]{2}-\d{2}-\d{2}", r"\d{2}-\d{2}-[A-Z]{2}", r"\d{2}-[A-Z]{2}-\d{2}",
    r"[A-Z]{2}-\d{2}-[A-Z]{2}", r"[A-Z]{2}-[A-Z]{2}-\d{2}", r"\d{2}-[A-Z]{2}-[A-Z]{2}",
    r"\d{2}-[A-Z]{3}-\d", r"\d-[A-Z]{3}-\d{2}", r"[A-Z]{2}-\d{3}-[A-Z]",
    r"[A-Z]-\d{3}-[A-Z]{2}", r"[A-Z]{3}-\d{2}-[A-Z]", r"[A-Z]-\d{2}-[A-Z]{3}",
    r"\d-[A-Z]{2}-\d{3}", r"\d{3}-[A-Z]{2}-\d",
)  # fmt: skip
_PLATE = re.compile(r"(?<![0-9A-Za-z-])(?:" + "|".join(_SIDECODES) + r")(?![0-9A-Za-z-])")
_VAT = re.compile(
    r"(?<![0-9A-Za-z])NL[ .]?(?:[0-9]{9}|"
    + re.escape(MASK)
    + r")[ .]?B[ .]?[0-9]{2}(?![0-9A-Za-z])"
)


def plate_spans(text: str) -> Iterator[Span]:
    for match in _PLATE.finditer(text):
        key = "plate:" + match.group().replace("-", "")
        yield Span(match.start(), match.end(), TagKind.PLATE, key, Rank.PATTERN)


def vat_spans(text: str) -> Iterator[Span]:
    for match in _VAT.finditer(text):
        key = "number:" + squeeze(match.group())
        yield Span(match.start(), match.end(), TagKind.NUMBER, key, Rank.CHECKSUM)


# --- Numbers named by a keyword ---------------------------------------------------------

_NUMBER_WORDS = (
    r"(?:klant|polis|dossier|relatie|contract|lid|leerling|pati[e\u00eb]nt|personeels"
    r"|aansluit|verzekerden|registratie|zaak|aanslag|beschikkings|vorderings|debiteur"
    r"|debiteuren|cli[e\u00eb]nt|bsn|kvk|referentie|order|abonnements|meter)[- ]?(?:nummer|nr)"
    r"|(?:betalings)?kenmerk|referentie|ean(?:-code)?|kvk|kamer van koophandel|handelsregister"
)
_IBAN_WORDS = r"iban|rekeningnummer|bankrekening|rekening"
_KEYWORD = re.compile(rf"(?<![A-Za-z])(?:(?P<iban>{_IBAN_WORDS})|{_NUMBER_WORDS})", re.IGNORECASE)
# How far after the keyword its value may start: past the end of the line, into the next.
_KEYWORD_REACH = 80
_TOKEN_SEPARATORS = frozenset("-./")
_TOKEN_MAX = 40
_MIN_TOKEN_DIGITS = 3


def _token_at(text: str, start: int) -> int:
    """The end of the token starting at `start`: letters and digits, one `-./` between
    them, and a space only between two digits ("1234 5678 9012 3456")."""
    position = start
    while position < len(text) and position - start < _TOKEN_MAX:
        char = text[position]
        nxt = text[position + 1] if position + 1 < len(text) else ""
        if (
            (char.isascii() and char.isalnum())
            or (char in _TOKEN_SEPARATORS and nxt.isascii() and nxt.isalnum())
            or (char == " " and text[position - 1].isdigit() and nxt.isdigit())
        ):
            position += 1
        else:
            break
    return position


def _is_year(token: str) -> bool:
    return len(token) == 4 and token.isdigit() and 1900 <= int(token) <= 2099


def _keyword_value(
    text: str, window: tuple[int, int], protected: Protected, claimed: set[int]
) -> tuple[int, int] | None:
    """The first token in the window with at least three digits that is no date, amount,
    year, or value of an earlier keyword (a header row names several values on the line
    below it); None when a tag or nothing comes first."""
    position, until = window
    while position < until:
        char = text[position]
        if char == "[":
            tag = TAG_PATTERN.match(text, position)
            if tag is not None and (tag.group() == MASK or is_tag_word(tag["kind"])):
                return None
        if not (char.isascii() and char.isalnum()) or (
            position > 0 and text[position - 1].isalnum()
        ):
            position += 1
            continue
        end = _token_at(text, position)
        token = text[position:end]
        digits = sum(c.isdigit() for c in token)
        if (
            digits >= _MIN_TOKEN_DIGITS
            and position not in claimed
            and not _is_year(token)
            and not protected.touches(position, end)
        ):
            return position, end
        # A token glued by spaces ("12-03-2026 778899001") is tried again from its next
        # group, so a date before the value does not hide it.
        space = token.find(" ")
        retry = space != -1 and position not in claimed and protected.touches(position, end)
        position = position + space + 1 if retry else end
    return None


def _loose_iban(text: str, window: tuple[int, int]) -> tuple[int, int] | None:
    loose = _IBAN_START.search(text, *window)
    return loose_iban_at(text, loose.start()) if loose is not None else None


def keyword_spans(text: str, protected: Protected) -> Iterator[Span]:
    """The value after each word that names a number. After an IBAN word an IBAN-shaped
    token is taken even when its check fails; otherwise the first token with digits."""
    claimed: set[int] = set()
    for match in _KEYWORD.finditer(text):
        window = (match.end(), min(len(text), match.end() + _KEYWORD_REACH))
        iban = _loose_iban(text, window) if match["iban"] else None
        if match["iban"] and iban is None and not match["iban"].casefold().endswith("nummer"):
            continue  # "rekening" alone names no number often enough to take one
        if iban is not None:
            claimed.add(iban[0])
            # As sure as a shape: it beats a phone number read inside its digits.
            yield Span(*iban, TagKind.IBAN, iban_key(text[iban[0] : iban[1]]), Rank.PATTERN)
            continue
        value = _keyword_value(text, window, protected, claimed)
        if value is not None:
            claimed.add(value[0])
            key = "number:" + squeeze(text[value[0] : value[1]])
            yield Span(*value, TagKind.NUMBER, key, Rank.KEYWORD)


# --- Text that already looks like a tag -------------------------------------------------


def literal_tag_spans(text: str) -> Iterator[Span]:
    """A tag of ours that the letter itself prints: masked as text, so it comes back as
    written and is never read as one of our tags."""
    for match in TAG_PATTERN.finditer(text):
        if match.group() != MASK and is_tag_word(match["kind"]):
            yield Span(match.start(), match.end(), TagKind.LITERAL,
                       f"literal:{match.group()}", Rank.DICTIONARY)  # fmt: skip
