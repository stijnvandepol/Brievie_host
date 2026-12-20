"""Payment details of a letter: checks that need no database (spec S 8).

Pure: text in, answers out. The numbers themselves are recognised by
`apps.common.payment_ids` (also used by the BSN masking, so a printed IBAN or
betalingskenmerk is never cut). Every pattern here has bounded quantifiers and nothing
nested: linear in the text.
"""

import bisect
import re
import unicodedata
from decimal import Decimal

from apps.common.payment_ids import (
    iban_spans,
    iban_valid,
    normalise_iban,
    reference_check_digit_valid,
    reference_spans,
)

__all__ = [
    "EPC_MAX_BYTES",
    "PAYEE_MAX",
    "PAY_WINDOW",
    "QUOTE_MAX",
    "REFERENCE_MAX",
    "EpcValueError",
    "collected_by_direct_debit",
    "epc_payload",
    "group_iban",
    "iban_valid",
    "ibans_in",
    "names_pay_instruction",
    "normalise_iban",
    "normalise_reference",
    "pays_to",
    "reference_spans",
    "reference_valid",
    "several_ibans",
]

# The SEPA remittance limit for a reference, and the EPC limit for a name.
REFERENCE_MAX = 35
PAYEE_MAX = 70
# EPC069-12: the whole QR payload is at most 331 bytes.
EPC_MAX_BYTES = 331
# A payment value's quote is one short passage, never a page (review of PR #133, I2).
QUOTE_MAX = 200
# How close a pay instruction must stand to the IBAN it is about.
PAY_WINDOW = 60
_EPC_REMITTANCE_MAX = 140
_EPC_AMOUNT_MAX = Decimal("999999999.99")

# A reference typed or printed as digits with spaces, dots or hyphens between them.
_DIGITS_WITH_GAPS = re.compile(r"[0-9][0-9 .\-]{0,40}")
_WHITESPACE = re.compile(r"\s+")

# "Dit bedrag wordt automatisch afgeschreven", "via automatische incasso": the letter says
# the money is collected, so there is nothing to transfer. Judged per sentence, together
# with `_DIRECT_DEBIT_OFFER`.
_DIRECT_DEBIT = re.compile(
    r"automatische?\s{1,3}(?:incasso|afschrijving)"
    r"|automatisch\s{1,3}(?:afgeschreven|ge[iï]ncasseerd|van\s{1,3}uw\s{1,3}rekening)"
    r"|wordt\s{1,3}ge[iï]ncasseerd|via\s{1,3}(?:sepa[\s\-]{0,2})?incasso\b"
    r"|sepa[\s\-]{0,2}incasso\b",
    re.IGNORECASE,
)
# The words that make a sentence about a direct debit an offer, a condition or a denial,
# not a statement that the amount is collected (browser test of 0.9.8, B8): "U kunt ook
# kiezen voor automatische incasso", "Machtig ons", "Wilt u ...?", "Als u ...", "niet".
# Hiding the payment block wrongly can cost a reminder, so any of them is enough.
_DIRECT_DEBIT_OFFER = re.compile(
    r"\b(?:kunt|kun|kunnen|kan|wilt|wil|kies|kiest|kiezen|liever|mogelijk|mogelijkheid"
    r"|machtig|machtigt|machtigen|machtigingsformulier|aanvragen|aanmelden|meld|afsluiten"
    r"|overweeg|overweegt|indien|wanneer|als|niet|geen)\b",
    re.IGNORECASE,
)
# The end of a sentence: a full stop, question or exclamation mark, or an empty line. A
# single line break is not one: scanned text breaks lines inside sentences.
_SENTENCE_END = re.compile(r"[.!?]|\n[ \t\r\f\v]{0,20}\n")
# The words next to an IBAN that say: pay to this account.
_PAY_INSTRUCTION = re.compile(
    r"\bmaak\b[^.\n]{0,40}\bover\b|\bover\s{0,3}maken\b|\bovermaken\b|\bbetalen\b|\bbetaal\b|\bbetaling\b"
    r"|\bt\.?\s?n\.?\s?v\b|\bten\s{1,3}name\s{1,3}van\b|\bop\s{1,3}rekening\b"
    r"|\bstorten\b|\bpay\b|\btransfer\b",
    re.IGNORECASE,
)


def ibans_in(text: str) -> list[str]:
    """Every valid SEPA IBAN printed in `text`, normalised, once each, in order."""
    seen: list[str] = []
    for _start, _end, iban in iban_spans(text):
        if iban not in seen:
            seen.append(iban)
    return seen


def several_ibans(text: str) -> bool:
    """Whether the letter prints more than one account (your own, a direct-debit notice):
    then no IBAN is proposed unless its quote says to pay to it (S 8.1)."""
    return len(ibans_in(text)) > 1


def names_pay_instruction(quote: str) -> bool:
    """Whether the words around an IBAN say to pay to it ("maak over op", "t.n.v.")."""
    return bool(_PAY_INSTRUCTION.search(unicodedata.normalize("NFC", quote)))


def _rival_near(
    spans: list[tuple[int, int, str]], starts: list[int], word: re.Match[str], iban: str
) -> bool:
    """Whether another account is printed within `PAY_WINDOW` characters of the pay
    instruction (so it is not clear which one is meant). Only the spans that reach into
    that window are looked at: a bounded few, since printed IBANs do not overlap."""
    low, high = word.start() - PAY_WINDOW, word.end() + PAY_WINDOW
    first = bisect.bisect_right(starts, word.start())
    for index in range(first - 1, -1, -1):
        if spans[index][1] <= low:
            break
        if spans[index][2] != iban:
            return True
    for index in range(first, len(spans)):
        if spans[index][0] >= high:
            break
        if spans[index][2] != iban:
            return True
    return False


def pays_to(quote: str, iban: str) -> bool:
    """Whether `quote` says to pay to `iban` itself: a pay instruction within
    `PAY_WINDOW` characters of where the quote prints it, and no other account within
    that window of the account or of the instruction. Two accounts close together
    ("betaal aan NL.. of NL..") propose neither: the person fills in the one meant. A long
    passage that holds the instruction somewhere and two accounts does not count (review
    of PR #133, I2). Linear: one window per printed IBAN, a bounded few neighbours each."""
    # One coordinate system: the spans and the instruction matches come from the same string.
    quote = unicodedata.normalize("NFC", quote)
    spans = iban_spans(quote)  # in order, not overlapping
    starts = [start for start, _end, _found in spans]
    for index, (start, end, found) in enumerate(spans):
        if found != iban:
            continue
        low, high = max(0, start - PAY_WINDOW), end + PAY_WINDOW
        # Only the neighbours that reach into the window: a bounded few.
        near = []
        before = index - 1
        while before >= 0 and spans[before][1] > low:
            near.append(spans[before][2])
            before -= 1
        after = index + 1
        while after < len(spans) and spans[after][0] < high:
            near.append(spans[after][2])
            after += 1
        if any(other != iban for other in near):
            continue
        # The real text, not a slice: `endpos` would make the cut look like the end of the
        # text, so a longer word cut at `high` could pass for a pay word. A word counts
        # when it lies wholly inside the window.
        for word in _PAY_INSTRUCTION.finditer(quote, low):
            if word.end() > high:
                break
            if not _rival_near(spans, starts, word, iban):
                return True
    return False


def collected_by_direct_debit(text: str) -> bool:
    """Whether the letter says the amount is collected ("automatisch afgeschreven",
    "via automatische incasso"): the card then shows no payment block (S 8.1). Only a
    sentence that states it counts; one that offers it ("U kunt ook kiezen voor
    automatische incasso"), makes it a condition or denies it does not
    (`_DIRECT_DEBIT_OFFER`). Linear: every sentence is searched once by each pattern."""
    normal = unicodedata.normalize("NFC", text)
    return any(
        _DIRECT_DEBIT.search(sentence) and not _DIRECT_DEBIT_OFFER.search(sentence)
        for sentence in _SENTENCE_END.split(normal)
    )


def normalise_reference(text: str) -> str:
    """A betalingskenmerk as stored: 16 digits printed in groups become the 16 digits; any
    other reference keeps its characters, whitespace collapsed."""
    stripped = _WHITESPACE.sub(" ", text).strip()
    if _DIGITS_WITH_GAPS.fullmatch(stripped):
        digits = re.sub(r"[^0-9]", "", stripped)
        if len(digits) == 16:
            return digits
    return stripped


def reference_valid(reference: str) -> bool:
    """Whether a normalised reference may be stored: 16 digits only with a valid check
    digit; anything else up to 35 characters as read (the SEPA remittance limit)."""
    if not reference or len(reference) > REFERENCE_MAX:
        return False
    if reference.isdigit() and len(reference) == 16:
        return reference_check_digit_valid(reference)
    return reference.isprintable()


def group_iban(iban: str) -> str:
    """An IBAN as people read it: in groups of four ("NL91 ABNA 0417 1643 00")."""
    return " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))


class EpcValueError(ValueError):
    """A value the EPC QR standard does not take (the reason in the message, no value)."""


def epc_payload(*, name: str, iban: str, amount: Decimal | None, remittance: str) -> str:
    """The text of an EPC QR code ("SEPA credit transfer", EPC069-12, version 002).

    UTF-8, BIC empty (allowed in version 002 within the EEA), the amount as `EUR` with
    two decimals or empty, the betalingskenmerk as unstructured remittance (it is not an
    RF creditor reference). Lines end in LF; nothing after the last filled line. Raises
    `EpcValueError` for a value the standard does not take or a payload over 331 bytes.
    """
    normalised = normalise_iban(iban)
    if not iban_valid(normalised):
        raise EpcValueError("IBAN")
    name = name.strip()
    if not name or len(name) > PAYEE_MAX or "\n" in name:
        raise EpcValueError("name")
    remittance = remittance.strip()
    if len(remittance) > _EPC_REMITTANCE_MAX or "\n" in remittance:
        raise EpcValueError("remittance")
    money = ""
    if amount is not None:
        if not Decimal("0.01") <= amount <= _EPC_AMOUNT_MAX:
            raise EpcValueError("amount")
        money = f"EUR{amount.quantize(Decimal('0.01'))}"
    lines = ["BCD", "002", "1", "SCT", "", name, normalised, money, "", "", remittance]
    while lines and lines[-1] == "":
        lines.pop()
    payload = "\n".join(lines)
    if len(payload.encode("utf-8")) > EPC_MAX_BYTES:
        raise EpcValueError("size")
    return payload
