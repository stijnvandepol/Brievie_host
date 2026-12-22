"""Layer 2: identifiers recognised by their shape, with a checksum where one exists.

- IBAN: every SEPA IBAN shape (exactly the country's length), also printed over two
  lines; checksum rank when its mod-97 check holds, pattern rank when it fails (an OCR
  misread).
- E-mail: anchored on the `@`, with bounded parts on both sides.
- Phone: Dutch numbers (`06-12345678`, `(06) 12345678`, `06.12.34.56.78`, `030 123 45 67`,
  `+31 (0)6 1234 5678`, `0031 20 1234567`, `0800-1234`): exactly the digits a Dutch
  number has.
- Postcode (`1234 AB`, `1234  AB`, `postcode 1234 ab`), and the street line next to it
  (same line, also after a comma, or the line above).
- Licence plate: the fourteen Dutch side codes, with their hyphens.
- VAT id (`NL123456789B01`, `NL8123.45.678.B01`, also `NL[BSN]B01`).
- Long numbers: nine digits or more, in groups or not ("F-2026-118804"), with the
  separators the guard reads.
- Reference numbers close after a word that names one ("klantnummer", "kenmerk",
  "polisnummer", "KvK"): the first token with enough digits, on the same or the next line
  (a header row "Ons kenmerk  Datum" with the values below it), never past the end of
  the sentence.
- A date of birth after "geboortedatum", "datum van geboorte", "geboren (te ... op)" or
  "geb." (names category).

Dates and amounts are never taken: `spans.resolve` drops a span that touches one, unless
the span is a fixed shape that contains it whole (a phone number is not a date). Every
regex has bounded quantifiers and nothing nested; the walks read a bounded window from
each start. The whole layer is linear in the text.
"""

import re
from collections.abc import Iterator

from apps.common.payment_ids import SEPA_IBAN_LENGTHS, iban_valid
from apps.common.privacy import MASK
from apps.pipeline.masking.dictionary import squeeze
from apps.pipeline.masking.shapes import POSTCODE, STREET_MAX, is_street_line, postcode_counts
from apps.pipeline.masking.spans import DATES, Protected, Rank, Span, plausible_date
from apps.pipeline.masking.tags import TAG_PATTERN, TagKind, is_tag_word

# --- IBAN ---------------------------------------------------------------------------------

_IBAN_START = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{2}[0-9]{2}")
# Between the characters of a printed IBAN: up to two of these, at most one line break.
_IBAN_GAPS = frozenset(" \u00a0\u2009\u202f-")


def iban_key(iban: str) -> str:
    return f"iban:{squeeze(iban)}"


def iban_walk(text: str, start: int) -> tuple[int, int, str] | None:
    """The IBAN-shaped token at `start`: exactly the country's number of letters and
    digits, with at most two gap characters at a time and one line break in all, nothing
    alphanumeric glued after it. Its check is not judged here."""
    length = SEPA_IBAN_LENGTHS.get(text[start : start + 2].upper())
    if length is None:
        return None
    chars: list[str] = []
    position, end, gap, newline = start, start, 0, False
    while position < len(text) and position < start + 3 * length and len(chars) < length:
        char = text[position]
        if char.isascii() and char.isalnum():
            chars.append(char.upper())
            gap, end = 0, position + 1
        elif chars and gap < 2 and (char in _IBAN_GAPS or (char == "\n" and not newline)):
            newline = newline or char == "\n"
            gap += 1
        else:
            break
        position += 1
    if len(chars) != length or (end < len(text) and text[end].isascii() and text[end].isalnum()):
        return None
    return start, end, "".join(chars)


def iban_spans(text: str) -> Iterator[Span]:
    """Every SEPA IBAN shape: rank checksum when its mod-97 check holds, else rank
    pattern (an OCR misread is still somebody's account)."""
    last_end = 0
    for match in _IBAN_START.finditer(text):
        if match.start() < last_end:
            continue
        found = iban_walk(text, match.start())
        if found is None:
            continue
        start, end, iban = found
        rank = Rank.CHECKSUM if iban_valid(iban) else Rank.PATTERN
        last_end = end
        yield Span(start, end, TagKind.IBAN, iban_key(iban), rank)


# --- E-mail -------------------------------------------------------------------------------

_LOCAL_MARKS = frozenset("._%+-")
_DOMAIN_MARKS = frozenset("._-")
_LOCAL_MAX, _DOMAIN_MAX = 64, 253


def _word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _local(char: str) -> bool:
    return _word(char) or char in _LOCAL_MARKS


def _domain(char: str) -> bool:
    return _word(char) or char in _DOMAIN_MARKS


def email_spans(text: str) -> Iterator[Span]:
    """Every e-mail address: from each `@`, the local part to the left (at most 64
    characters) and the domain to the right (at most 253, with a dot and a top-level
    domain of letters). One space on either side of the `@` is read through ("jan @
    gmail.com", an OCR habit). Without a dotted domain ("jan@gmail .com", "x@y") the word
    on each side is masked all the same: the guard stops every `@` between two words."""
    at = text.find("@")
    while at != -1:
        left = at - 1 if at > 1 and text[at - 1] in " \u00a0" else at
        right = (
            at + 2 if text[at + 1 : at + 2] in (" ", "\u00a0") and at + 2 < len(text) else at + 1
        )
        start = left
        while start > 0 and left - start < _LOCAL_MAX and _local(text[start - 1]):
            start -= 1
        end = right
        while end < len(text) and end - right < _DOMAIN_MAX and _domain(text[end]):
            end += 1
        while start < left and text[start] in "._%+-":
            start += 1
        while end > right and text[end - 1] in ".-":
            end -= 1
        domain = text[right:end]
        top = domain.rsplit(".", 1)[-1] if "." in domain else ""
        spaced = left != at or right != at + 1
        dotted = 2 <= len(top) <= 24 and top.isalpha()
        if (
            start < left
            and end > right
            and _word(text[left - 1])
            and _word(text[right])
            and (dotted or not spaced)
        ):
            address = text[start:end]
            yield Span(start, end, TagKind.EMAIL, f"email:{address.casefold()}", Rank.PATTERN)
        at = text.find("@", at + 1)


# An `@` written otherwise ("sanne&#64;example.nl", "sanne [at] example.nl", "(at)").
_OTHER_AT = re.compile(
    r"(?<![\w.%+\-])[\w.%+\-]{1,64}[ \u00a0]{0,2}"
    r"(?:&#0{0,3}64;|&#x0{0,3}40;|&commat;|\[at\]|\(at\)|\{at\})"
    r"[ \u00a0]{0,2}[\w\-]{1,63}(?:\.[\w\-]{1,63}){1,8}",
    re.IGNORECASE,
)


def obscured_email_spans(text: str) -> Iterator[Span]:
    """An e-mail address with its `@` written as an HTML entity or as "[at]"."""
    for match in _OTHER_AT.finditer(text):
        key = "email:" + " ".join(match.group().casefold().split())
        yield Span(match.start(), match.end(), TagKind.EMAIL, key, Rank.PATTERN)


# --- Phone --------------------------------------------------------------------------------

_PHONE_START = re.compile(r"(?<![\w+(])(?:\+31|0031|\(0|0)")
_PHONE_GAPS = frozenset(" \t\u00a0\u2009\u202f-.\u2013/")
_PHONE_GAP_MAX = 3
_NATIONAL_LENGTH = 10
# Service numbers: 0800, 0900, 0906 and 0909 with four or seven digits after them.
_SERVICE_PREFIXES = ("0800", "0900", "0906", "0909")
_SERVICE_LENGTHS = (8, 11)


def _phone_digits(text: str, start: int) -> tuple[str, list[int]] | None:
    """The national digits of a number starting at `start` and the end of each digit.

    "+31" and "0031" become "0" and "(0)" after them is skipped; "(030)" closes its
    bracket after the area code. At most three separators between digits (one line
    break among them in the whole number: "06-\\n12345678"), at most twelve national
    digits.
    """
    prefix = _PHONE_START.match(text, start)
    if prefix is None:
        return None
    digits, ends, position = "0", [prefix.end()], prefix.end()
    open_bracket = prefix.group() == "(0"
    if prefix.group() in ("+31", "0031"):
        skipped = text[position : position + 6].lstrip(" \u00a0")
        if skipped.startswith("(0)"):
            position = text.index("(0)", position) + 3
    gap, line_break = 0, False
    while position < len(text) and len(digits) < 12:
        char = text[position]
        if char.isdigit() and char.isascii():
            digits += char
            ends.append(position + 1)
            gap = 0
        elif char == ")" and open_bracket and 2 <= len(digits) <= 4:
            open_bracket = False
            gap += 1
        elif char in _PHONE_GAPS and gap < _PHONE_GAP_MAX:
            gap += 1
        elif char == "\n" and not line_break and len(digits) > 1 and gap < _PHONE_GAP_MAX:
            line_break = True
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


def postcode_spans(text: str) -> Iterator[Span]:
    """Each postcode whole. Unless its digits may be the year of a date before it
    (`year_only`), it is masked even where it cuts that date ("14 december 3511 AB",
    "14 december 2026 AB"): the date's year is the cost, the postcode never half-read."""
    for match in POSTCODE.finditer(text):
        if postcode_counts(text, match):
            key = f"postcode:{match.group(1)}{match.group(2).upper()}"
            yield Span(
                match.start(),
                match.end(),
                TagKind.POSTCODE,
                key,
                Rank.PATTERN,
                covers_protected=not year_only(match),
            )


def year_only(match: re.Match[str]) -> bool:
    """Whether a `POSTCODE` match may be a year and a word: a credible year (1900-2099)
    before two letters that are not both capitals ("12-08-2026 Ng"). The guard reads the
    same: four other digits before a postcode tag it flags."""
    return 1900 <= int(match.group(1)) <= 2099 and not match.group(2).isupper()


def postcode_letter_spans(text: str) -> Iterator[Span]:
    """The two letters of a postcode alone, where its digits may be the year of a date
    (`year_only`): the date wins over the postcode, and its letters masked alone leave
    the guard no postcode to read."""
    for match in POSTCODE.finditer(text):
        if year_only(match) and postcode_counts(text, match):
            key = f"postcode:{match.group(1)}{match.group(2).upper()}"
            yield Span(match.start(2), match.end(), TagKind.POSTCODE, key, Rank.PATTERN)


def _line_start(text: str, position: int) -> int:
    """Where the line of `position` starts, read back at most twice a street's length (a
    long line is no address block; bounded, so many postcodes on one line stay linear)."""
    reach = max(0, position - STREET_MAX * 2)
    found = max(text.rfind("\n", reach, position), text.rfind("\f", reach, position))
    return found + 1 if found != -1 else reach


def _street_span(text: str, start: int, end: int) -> tuple[int, int] | None:
    """The street line inside `text[start:end]` (one line), trimmed, or None.

    The street is after the last colon, semicolon or comma ("J. de Vries, Kerkstraat 12,
    3511 AB"); words in lower case before it ("levering Merelstraat 4") are the sentence.
    """
    line = text[start:end].rstrip(" \t\u00a0,")
    cut = max(line.rfind(":"), line.rfind(";"), line.rfind(",")) + 1
    line, start = line[cut:], start + cut
    stripped = line.strip(" \t\u00a0")
    if not is_street_line(stripped):
        return None
    offset = start + line.index(stripped)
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
        line_start = _line_start(text, postcode.start)
        found = _street_span(text, line_start, postcode.start)
        if found is None and line_start > 0 and text[line_start - 1] in "\n\f":
            above = _line_start(text, line_start - 1)
            if line_start - 1 - above <= STREET_MAX * 2:
                found = _street_span(text, above, line_start - 1)
        if found is not None:
            street = text[found[0] : found[1]]
            key = "address:" + " ".join(street.casefold().split())
            yield Span(found[0], found[1], TagKind.ADDRESS, key, Rank.HEURISTIC)


# --- A street and house number anywhere ("op Lijsterbeslaan 17", "Merelstraat 4-bis") ---

# The last part of a Dutch street name. Not "ring" ("vordering 12"), "dam" ("Amsterdam
# 2026") or "plaats" ("woonplaats"): words that end so are too often no street.
_STREET_ENDS = (
    "straat|straatweg|laan|weg|plein|gracht|kade|singel|dijk|hof|pad|steeg|dreef|park"
    "|plantsoen|erf|baan|markt|wal|haven|veld|boulevard|kanaal|oord|hoeve|gaarde|akker"
)
_PROSE_STREET = re.compile(
    r"(?<![\w'\-])(?:[A-Z][A-Za-z\u00c0-\u024f'\-]{1,20}[ \u00a0]){0,2}"
    r"(?P<street>[A-Za-z\u00c0-\u024f'\-]{3,40}?(?i:" + _STREET_ENDS + r"))"
    r"[ \u00a0]{1,2}(?P<number>[1-9][0-9]{0,4})"
    r"(?P<addition>[A-Za-z]{1,3}(?![A-Za-z])|-?bis(?![A-Za-z])"
    r"|[ \u00a0](?:I{1,3}|IV|hs|bis|[A-Z])(?![A-Za-z])|[-/][0-9A-Za-z]{1,5}(?![0-9A-Za-z]))?"
    r"(?![0-9%]|[.,:][0-9])"
)


def _whole_date_from(text: str, start: int) -> int:
    """The end of a numeric date with a year that starts at `start` ("12-03-2026"), else 0."""
    date = DATES[1].match(text, start)
    return date.end() if date is not None and plausible_date(date) else 0


def _in_postcode(text: str, start: int, street: int) -> bool:
    """Whether a postcode (`postcode_counts`) reaches into `start:street`."""
    return any(
        match.end() > start and postcode_counts(text, match)
        for match in POSTCODE.finditer(text, max(0, start - 8), street)
    )


def prose_street_spans(text: str) -> Iterator[Span]:
    """A street and house number wherever the letter writes it, in any case: a word
    ending in a Dutch street word, up to two capitalised words before it, and a number
    with its addition ("17a", "4-bis", "12 III", "112-2"). A bare year ("Arbeidsmarkt
    2026") is no house number. The guard reads the same shape."""
    for match in _PROSE_STREET.finditer(text):
        if match["addition"] is None and 1900 <= int(match["number"]) <= 2099:
            continue
        number = match.start("number")
        if match["addition"] is not None and _whole_date_from(text, number) > match.end():
            # "Gerechtshof 12-03-2026": the number and its "addition" begin a whole date
            # with a year, which no house number is. The street word alone is masked, so
            # the date stays and the guard finds no street with a number.
            end, covers = len(text[:number].rstrip(" \u00a0")), False
        else:
            # Also where a bare number could be the day of a date ("Kerstmarkt 14
            # december", "Dorpsstraat 14 december"): the guard reads a street with a number
            # there, and a house number may not leave, so the address wins and the day
            # goes with it.
            end, covers = match.end(), match["addition"] is None
        # With the capitalised words before it, and without them: where those words belong
        # to a span that wins ("3511 AB Utrecht Kerkweg 12"), the street still is masked.
        # Never from the letters of a postcode ("3511 AB Kerstmarkt 14"): that would leave
        # its digits behind.
        starts = (match.start(), match.start("street"))
        for start in dict.fromkeys(s for s in starts if not _in_postcode(text, s, starts[1])):
            key = "address:" + " ".join(text[start:end].casefold().split())
            yield Span(start, end, TagKind.ADDRESS, key, Rank.PATTERN, covers_protected=covers)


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
# NL, nine digits (dots or spaces between them allowed), B, two digits.
_VAT = re.compile(
    r"(?<![0-9A-Za-z])NL[ .]?(?:[0-9][0-9 .]{8,12}|"
    + re.escape(MASK)
    + r")[ .]?B[ .]?[0-9]{2}(?![0-9A-Za-z])"
)


# Any three hyphenated groups of six letters and digits in all, both present, in any case
# ("34-klt-8"): what the guard reads as a plate, so the masker takes it too.
_PLATE_SHAPE = re.compile(r"(?<![\w-])[A-Za-z0-9]{1,3}-[A-Za-z0-9]{1,3}-[A-Za-z0-9]{1,3}(?![\w-])")


def plate_spans(text: str) -> Iterator[Span]:
    for match in _PLATE.finditer(text):
        key = "plate:" + match.group().replace("-", "")
        yield Span(match.start(), match.end(), TagKind.PLATE, key, Rank.PATTERN)
    for match in _PLATE_SHAPE.finditer(text):
        value = match.group().replace("-", "")
        if len(value) == 6 and not value.isdigit() and not value.isalpha():
            key = "plate:" + value.upper()
            yield Span(match.start(), match.end(), TagKind.PLATE, key, Rank.PATTERN)


def vat_spans(text: str) -> Iterator[Span]:
    for match in _VAT.finditer(text):
        value = match.group()
        if MASK not in value and sum(c.isdigit() for c in value) != 11:
            continue
        yield Span(match.start(), match.end(), TagKind.NUMBER, "number:" + squeeze(value),
                   Rank.CHECKSUM)  # fmt: skip


# --- Long numbers -------------------------------------------------------------------------

_DIGIT_GROUP = re.compile(r"[0-9]{1,30}")
# The separators the guard reads between digit groups (`guard._DIGIT_GAPS`): a tab, brackets
# and an en dash too, so "(030) 123 45 67" with contact off and "Nr. 12345 (6789)" are one
# number for both.
_GROUP_GAPS = frozenset(" \t.-/()\u00a0\u2009\u202f\u2013")
_LONG_NUMBER_DIGITS = 9
_PHONE_LENGTH = 10
# Letters glued before the digits ("F-2026-118804", "WEBSHOP123456789") go with them.
_PREFIX = re.compile(r"(?<![0-9A-Za-z])[A-Za-z]{1,16}-?\Z")
_PREFIX_REACH = 17


def _gap(between: str) -> bool:
    """Separators between two digit groups, as the guard reads them: up to two on one line,
    or one line break with up to two separators around it."""
    if between.count("\n") == 1:
        return len(between) <= 3 and all(c in _GROUP_GAPS or c == "\n" for c in between)
    return len(between) <= 2 and all(char in _GROUP_GAPS for char in between)


def digit_runs(text: str, protected: Protected) -> Iterator[tuple[int, int, str]]:
    """Every run of nine digits or more in groups with separators between them, as (start,
    end, digits). A run crosses a line break only as a phone number (ten digits starting
    with 0); otherwise each line's part is judged alone. A group that is part of a date or
    an amount ends the run. The guard reads runs the same way."""
    groups: list[tuple[int, int]] = []

    def judge(part: list[tuple[int, int]]) -> Iterator[tuple[int, int, str]]:
        digits = "".join(text[start:end] for start, end in part)
        if len(digits) >= _LONG_NUMBER_DIGITS:
            yield part[0][0], part[-1][1], digits

    def flush() -> Iterator[tuple[int, int, str]]:
        digits = "".join(text[start:end] for start, end in groups)
        lines = [0] + [
            index
            for index in range(1, len(groups))
            if "\n" in text[groups[index - 1][1] : groups[index][0]]
        ]
        if len(lines) == 1 or (len(digits) == _PHONE_LENGTH and digits.startswith("0")):
            yield from judge(groups)
        else:
            for first, last in zip(lines, [*lines[1:], len(groups)], strict=True):
                yield from judge(groups[first:last])
        groups.clear()

    for match in _DIGIT_GROUP.finditer(text):
        start, end = match.span()
        if protected.touches(start, end):
            yield from flush()
            continue
        if groups and not _gap(text[groups[-1][1] : start]):
            yield from flush()
        groups.append((start, end))
    yield from flush()


def looks_like_phone(digits: str) -> bool:
    """A run of digits the guard reads as a phone number."""
    return (digits.startswith("0") and len(digits) in (10, 11)) or (
        digits.startswith("31") and len(digits) == 11
    )


def phone_run_spans(text: str, protected: Protected) -> Iterator[Span]:
    """Digit runs that read as a phone number however they are grouped ("(030) 2026-2027",
    "010.12.03.2026", "06\n1234 5678"): what the guard counts as contact."""
    for start, end, digits in digit_runs(text, protected):
        if looks_like_phone(digits):
            yield Span(start, end, TagKind.PHONE, f"phone:{digits}", Rank.KEYWORD)


def long_number_spans(text: str, protected: Protected) -> Iterator[Span]:
    """Nine digits or more, in groups with up to two separators between them ("1234 5678
    9", "2026.00.481.553", "F-2026-118804" with its letter prefix; a phone number also
    across one line break). A group that is part of a date or an amount ends the number."""
    for start, end, _digits in digit_runs(text, protected):
        prefix = _PREFIX.search(text, max(0, start - _PREFIX_REACH), start)
        if prefix is not None:
            start = prefix.start()
        yield Span(start, end, TagKind.NUMBER, "number:" + squeeze(text[start:end]),
                   Rank.KEYWORD)  # fmt: skip


# --- Numbers named by a keyword ---------------------------------------------------------

_NUMBER_WORDS = (
    r"(?:klant|polis|dossier|relatie|contract|lid|leerling|pati[e\u00eb]nt|personeels"
    r"|aansluit|verzekerden|registratie|zaak|aanslag|factuur|schade|nota|burger|beschikkings|vorderings|debiteur"
    r"|debiteuren|cli[e\u00eb]nt|bsn|kvk|referentie|order|abonnements|meter)[- ]?"
    r"(?:nummer|nr\.?)"
    r"|(?:betalings)?kenmerk|referentie|ean(?:-code)?|kvk|kamer van koophandel|handelsregister"
)
_IBAN_WORDS = r"iban|rekeningnummer|bankrekeningnummer|bankrekening|rekening"
_KEYWORD = re.compile(
    rf"(?<![A-Za-z])(?:(?P<iban>{_IBAN_WORDS})|{_NUMBER_WORDS})(?![A-Za-z])", re.IGNORECASE
)
# How far after the keyword its value may start: to the end of the next line at most,
# and never past the end of the sentence.
_KEYWORD_REACH = 80
_SENTENCE_END = re.compile(r"[.!?][ \u00a0]{1,3}[A-Z\u00c0-\u00de]")
_TOKEN_SEPARATORS = frozenset("-./")
_TOKEN_MAX = 40
_MIN_TOKEN_DIGITS = 3
_LETTER_PREFIX = re.compile(r"(?<![0-9A-Za-z])[A-Z]{1,4} $")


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


def _window(text: str, start: int) -> tuple[int, int]:
    until = min(len(text), start + _KEYWORD_REACH)
    first = text.find("\n", start, until)
    if first != -1:
        second = text.find("\n", first + 1, until)
        if second != -1:
            until = second
    sentence = _SENTENCE_END.search(text, start, until)
    return start, sentence.start() + 1 if sentence is not None else until


def _with_letter_prefix(text: str, start: int, window_start: int) -> int:
    """`start`, or the start of a short capital prefix before it ("AV 7712 3349")."""
    prefix = _LETTER_PREFIX.search(text, max(window_start, start - 5), start)
    return prefix.start() if prefix is not None else start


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
        end = min(_token_at(text, position), until)
        token = text[position:end]
        digits = sum(c.isdigit() for c in token)
        begin = _with_letter_prefix(text, position, window[0])
        if (
            digits >= _MIN_TOKEN_DIGITS
            and position not in claimed
            and begin not in claimed
            and not _is_year(token)
            and not protected.touches(position, end)
        ):
            return begin, end
        # A token glued by spaces ("12-03-2026 778899001") is tried again from its next
        # group, so a date before the value does not hide it.
        space = token.find(" ")
        retry = space != -1 and position not in claimed and protected.touches(position, end)
        position = position + space + 1 if retry else end
    return None


def keyword_spans(text: str, protected: Protected) -> Iterator[Span]:
    """The value after each word that names a number. After an IBAN word an IBAN-shaped
    token is taken even when its check fails; otherwise the first token with digits."""
    claimed: set[int] = set()
    for match in _KEYWORD.finditer(text):
        window = _window(text, match.end())
        iban = None
        if match["iban"]:
            start = _IBAN_START.search(text, *window)
            iban = iban_walk(text, start.start()) if start is not None else None
            if iban is None and not match["iban"].casefold().endswith("nummer"):
                continue  # "rekening" alone names no number often enough to take one
        if iban is not None:
            claimed.add(iban[0])
            # As sure as a shape: it beats a phone number read inside its digits.
            yield Span(iban[0], iban[1], TagKind.IBAN, iban_key(iban[2]), Rank.PATTERN)
            continue
        value = _keyword_value(text, window, protected, claimed)
        if value is not None:
            claimed.add(value[0])
            key = "number:" + squeeze(text[value[0] : value[1]])
            yield Span(*value, TagKind.NUMBER, key, Rank.KEYWORD)


# --- Date of birth ------------------------------------------------------------------------

# The words that name a date of birth: "geboortedatum", "datum van geboorte", "d.d. geboorte",
# "geb. datum", "geboren", "geb.". Not "geboorte" alone ("na de geboorte") or a compound
# ("geboortezorg"): those name no date of birth, and their dates are appointments.
_BIRTH_KEY = re.compile(
    r"(?<![A-Za-z])(?:geboortedatum|geboorte[ \u00a0-]datum"
    r"|datum[ \u00a0]{1,2}van[ \u00a0]{1,2}geboorte|d\.[ \u00a0]?d\.[ \u00a0]?geboorte"
    r"|geb\.?[ \u00a0]?datum|geboren|geb\.?)(?![A-Za-z])",
    re.IGNORECASE,
)
# Between the word and the date: colons, table bars, dashes, up to two line breaks (a label
# above its value, a blank line) and up to five words ("kind", "te Alphen a/d Rijn op",
# "te 's-Hertogenbosch op"). A full stop ends the words: a date in the next sentence is no
# date of birth ("Uw kind is geboren. Betaal vóór ..."). The guard reads the same reach.
_BIRTH_SKIP = frozenset(" \u00a0\t:|.-")
_BIRTH_IN_WORD = frozenset("'\u2019/")
_BIRTH_WORDS = 5
_BIRTH_BREAKS = 2
_BIRTH_REACH = 120
# A date of birth as digits, also with spaces around its separators ("12 - 08 - 1984").
_BIRTH_NUMERIC = re.compile(
    r"(?<![0-9\-/.])(?P<day>[0-9]{1,2})[ \u00a0]{0,2}[-/.][ \u00a0]{0,2}(?P<month>[0-9]{1,2})"
    r"[ \u00a0]{0,2}[-/.][ \u00a0]{0,2}(?:[0-9]{4}|[0-9]{2})(?![\-/.]?[0-9])"
)
# A date of birth written as eight digits, day, month and year ("12081984").
_EIGHT_DIGITS = re.compile(r"(?P<day>[0-9]{2})(?P<month>[0-9]{2})(?:19|20)[0-9]{2}(?![0-9])")
_BIRTH_DATES = (_BIRTH_NUMERIC, DATES[0], DATES[2], _EIGHT_DIGITS)


def _birth_date_start(text: str, position: int) -> int:
    """Where the date after a word that names a date of birth may start: past what may
    stand between them (see `_BIRTH_SKIP`); a word glued to digits ends the reading."""
    words = breaks = 0
    stopped = False
    until = min(len(text), position + _BIRTH_REACH)
    while position < until:
        char = text[position]
        if char in _BIRTH_SKIP or (char == "\n" and breaks < _BIRTH_BREAKS):
            breaks += char == "\n"
            stopped = stopped or char == "."
            position += 1
        elif (char.isalpha() or char in _BIRTH_IN_WORD) and words < _BIRTH_WORDS and not stopped:
            end = position
            while end < until and (text[end].isalpha() or text[end] in _BIRTH_IN_WORD):
                end += 1
            if end < len(text) and text[end].isdigit():
                break
            words, position = words + 1, end
        else:
            break
    return position


def birthdate_spans(text: str) -> Iterator[Span]:
    """The date written straight after a word that names a date of birth ("geboortedatum",
    "datum van geboorte", "geboren (op)", "geb. datum", "geb."), also across a colon, a
    table bar, line breaks or up to five words ("Geboortedatum kind:", "Geboren te Den Haag
    op"), with spaces around its separators or as eight digits ("12081984"): the one date
    that is masked (names category). No other date ever is."""
    for word in _BIRTH_KEY.finditer(text):
        start = _birth_date_start(text, word.end())
        for pattern in _BIRTH_DATES:
            date = pattern.match(text, start)
            if date is not None and plausible_date(date):
                key = "birthdate:" + squeeze(date.group())
                yield Span(date.start(), date.end(), TagKind.BIRTHDATE, key, Rank.KEYWORD,
                           covers_protected=True)  # fmt: skip
                break


# --- OCR: letters read for digits, letters spaced out -------------------------------------

_DIGIT_LOOKALIKES = {"l": "1", "I": "1", "O": "0", "o": "0"}


def ocr_digits(text: str) -> str:
    """`text` with an l, I, O or o right next to a digit read as the digit it was
    ("Lijsterbeslaan l7", "357l KB", "O6-87654321"), same length, so a span found in it is
    the same span in the letter."""
    chars = list(text)
    for index, char in enumerate(text):
        digit = _DIGIT_LOOKALIKES.get(char)
        if digit is None:
            continue
        before = text[index - 1] if index > 0 else ""
        after = text[index + 1] if index + 1 < len(text) else ""
        if before.isdigit() or after.isdigit():
            chars[index] = digit
    return "".join(chars)


# Four or more single characters with one or two spaces between them: OCR of letters set
# apart ("l i j s t e r b e s l a a n  1 7", "3 5 7 1  K B").
_SPACED_OUT = re.compile(r"(?<!\S)\S(?: {1,2}\S(?!\S)){3,}")


def collapse_spaced(text: str) -> tuple[str, tuple[int, ...]] | None:
    """`text` with each run of spaced-out characters joined (one space dropped, two
    spaces read as one), and per character its index in `text`; None when the letter has
    no such run."""
    chars: list[str] = []
    origin: list[int] = []
    position = 0
    for match in _SPACED_OUT.finditer(text):
        chars += text[position : match.start()]
        origin += range(position, match.start())
        index = match.start()
        while index < match.end():
            char = text[index]
            if char != " ":
                chars.append(char)
                origin.append(index)
                index += 1
            elif text[index + 1] == " ":
                chars.append(" ")
                origin.append(index)
                index += 2
            else:
                index += 1
        position = match.end()
    if not origin:
        return None
    chars += text[position:]
    origin += range(position, len(text))
    return "".join(chars), tuple(origin)


# --- Text that already looks like a tag -------------------------------------------------


def literal_tag_spans(text: str) -> Iterator[Span]:
    """A tag of ours that the letter itself prints: masked as text, so it comes back as
    written and is never read as one of our tags."""
    for match in TAG_PATTERN.finditer(text):
        if match.group() != MASK and is_tag_word(match["kind"]):
            yield Span(match.start(), match.end(), TagKind.LITERAL,
                       f"literal:{match.group()}", Rank.DICTIONARY)  # fmt: skip
