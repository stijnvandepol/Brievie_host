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
NEAR_MARGIN = 10
_EPC_REMITTANCE_MAX = 140
_EPC_AMOUNT_MAX = Decimal("999999999.99")

# A reference typed or printed as digits with spaces, dots or hyphens between them.
_DIGITS_WITH_GAPS = re.compile(r"[0-9][0-9 .\-]{0,40}")
_WHITESPACE = re.compile(r"\s+")

# "Dit bedrag wordt automatisch afgeschreven", "via automatische incasso": the letter says
# the money is collected, so there is nothing to transfer.
_DIRECT_DEBIT = re.compile(
    r"automatische?\s{1,3}(?:incasso|afschrijving)"
    r"|automatisch\s{1,3}(?:afgeschreven|ge[iï]ncasseerd|van\s{1,3}uw\s{1,3}rekening)"
    r"|wordt\s{1,3}ge[iï]ncasseerd|via\s{1,3}(?:sepa[\s\-]{0,2})?incasso\b"
    r"|sepa[\s\-]{0,2}incasso\b",
    re.IGNORECASE,
)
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


def _gap(start: int, end: int, other_start: int, other_end: int) -> int:
    """The characters between two spans; 0 when they touch or overlap."""
    if other_end <= start:
        return start - other_end
    if other_start >= end:
        return other_start - end
    return 0


def _instruction_winner(
    spans: list[tuple[int, int, str]], starts: list[int], word: re.Match[str]
) -> str:
    """The account a pay instruction is for: the one it stands nearest to within
    `PAY_WINDOW`, and more than `NEAR_MARGIN` characters nearer than every other account
    in the quote; "" otherwise (fail closed). Only spans that can still matter are looked
    at (a gap of at most `PAY_WINDOW + NEAR_MARGIN`): a bounded few, since printed IBANs
    do not overlap."""
    limit = PAY_WINDOW + NEAR_MARGIN
    first = bisect.bisect_right(starts, word.start())
    best: dict[str, int] = {}
    index = first - 1
    while index >= 0 and word.start() - spans[index][1] <= limit:
        gap = _gap(spans[index][0], spans[index][1], word.start(), word.end())
        best[spans[index][2]] = min(gap, best.get(spans[index][2], gap))
        index -= 1
    index = first
    while index < len(spans) and spans[index][0] - word.end() <= limit:
        gap = _gap(spans[index][0], spans[index][1], word.start(), word.end())
        best[spans[index][2]] = min(gap, best.get(spans[index][2], gap))
        index += 1
    ranked = sorted((gap, account) for account, gap in best.items())
    if not ranked or ranked[0][0] > PAY_WINDOW:
        return ""
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] <= NEAR_MARGIN:
        return ""
    return ranked[0][1]


def pays_to(quote: str, iban: str) -> bool:
    """Whether `quote` says to pay to `iban` itself: a pay instruction within
    `PAY_WINDOW` characters of where the quote prints it, and clearly nearer to it than to
    every other account in the quote ("betaal aan NL.. of NL.." proposes the first; a tie,
    or a gap within `NEAR_MARGIN` characters, proposes neither). Decided per instruction
    over all printed accounts at once. A long passage that holds the instruction somewhere
    far from the account does not count (review of PR #133, I2).
    Linear: one pass over the instructions, each looking at a bounded few accounts."""
    # One coordinate system: the spans and the instruction matches are both taken from the
    # NFC form (normalising can change the length).
    quote = unicodedata.normalize("NFC", quote)
    spans = iban_spans(quote)  # in order, not overlapping
    if not any(found == iban for _start, _end, found in spans):
        return False
    starts = [start for start, _end, _found in spans]
    return any(
        _instruction_winner(spans, starts, word) == iban
        for word in _PAY_INSTRUCTION.finditer(quote)
    )


def collected_by_direct_debit(text: str) -> bool:
    """Whether the letter says the amount is collected ("automatisch afgeschreven",
    "automatische incasso"): the card then shows no payment block (S 8.1)."""
    return bool(_DIRECT_DEBIT.search(unicodedata.normalize("NFC", text)))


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
