"""The payment details of a `pay` task (spec S 8.2): checked, stored and read here only.

Only a person's confirm writes them (the review's confirm and `confirmTaskPayment`); the
autopilot never does (`apps.documents.review.confirm_automatically` refuses them). The
IBAN is sealed with the workspace key, bound to its workspace and task; its digest (an
HMAC under a key derived from the master key and the workspace id) only compares accounts
across letters. None of the three values is ever logged, audited or put in an error
message.
"""

import hashlib
import hmac
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from django.utils.translation import gettext as _

from apps.common import crypto
from apps.common.errors import ApiError
from apps.common.privacy import mask_bsns
from apps.documents import payment
from apps.tasks.models import Task
from apps.workspaces.keys import workspace_key


@dataclass(frozen=True)
class PaymentDetails:
    """Checked details: the payee as typed (whitespace collapsed), the normalised IBAN and
    reference; each may be empty."""

    payee_name: str = ""
    iban: str = ""
    payment_reference: str = ""
    # Details to take away (`PAYEE`, `IBAN`, `REFERENCE`): only a person asks for it.
    clear: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.payee_name or self.iban or self.payment_reference)


def parse(
    *, payee_name: str, iban: str, payment_reference: str, clear: tuple[str, ...] = ()
) -> PaymentDetails:
    """The details a person confirmed, checked: 422 `iban_invalid` for an IBAN that fails
    mod 97 (or is not a SEPA IBAN), 422 `payment_reference_invalid` for 16 digits with a
    wrong check digit. A value the BSN masking would change is refused rather than stored
    as `[BSN]`: a copied reference must be the letter's own. `clear` names details to take
    away: 422 `validation_error` for an unknown name or one that is also given a value."""
    given = {PAYEE: payee_name.strip(), IBAN: iban.strip(), REFERENCE: payment_reference.strip()}
    for name in clear:
        if name not in given or given[name]:
            raise ApiError(422, "validation_error", _("Deze gegevens kunnen we niet wissen."))
    payee = " ".join(payee_name.split())
    if payee and (mask_bsns(payee) != payee or len(payee) > payment.PAYEE_MAX):
        raise ApiError(422, "validation_error", _("Deze naam kunnen we niet opslaan."))
    account = payment.normalise_iban(iban)
    if account and not payment.iban_valid(account):
        raise ApiError(
            422, "iban_invalid", _("Dit rekeningnummer klopt niet. Kijk het na in de brief.")
        )
    reference = payment.normalise_reference(payment_reference)
    if reference and (not payment.reference_valid(reference) or mask_bsns(reference) != reference):
        raise ApiError(
            422,
            "payment_reference_invalid",
            _("Dit betalingskenmerk klopt niet. Kijk het na in de brief."),
        )
    return PaymentDetails(
        payee_name=payee,
        iban=account,
        payment_reference=reference,
        clear=tuple(dict.fromkeys(clear)),
    )


def require_pay_task(task_type: str, details: PaymentDetails) -> None:
    if not details.empty and task_type != Task.Type.PAY:
        raise ApiError(
            422, "payment_not_on_pay_task", _("Betaalgegevens horen bij een betaaltaak.")
        )


def iban_aad(workspace_id: UUID, task_id: UUID) -> bytes:
    """Binds a sealed IBAN to its task: it opens for no other task or workspace."""
    return f"task:{workspace_id}:{task_id}".encode("ascii")


def iban_digest(workspace_id: UUID, iban: str) -> str:
    """The hex HMAC-SHA256 of a normalised IBAN under the workspace's digest key."""
    key = crypto.derive_iban_digest_key(crypto.master_key(), workspace_id)
    return hmac.new(key, iban.encode("ascii"), hashlib.sha256).hexdigest()


# The details' names as the history records them (never their values).
PAYEE: Final = "payee_name"
IBAN: Final = "iban"
REFERENCE: Final = "payment_reference"


def changes(task: Task, details: PaymentDetails) -> list[str]:
    """Which of the task's details `details` would change, in a fixed order. An empty
    value changes nothing: a confirm never wipes a detail by leaving it out; only a name
    in `details.clear` takes a detail away (and only when the task holds it)."""
    changed: list[str] = []
    if (details.payee_name and details.payee_name != task.payee_name) or (
        PAYEE in details.clear and task.payee_name
    ):
        changed.append(PAYEE)
    if (details.iban and iban_digest(task.workspace_id, details.iban) != task.iban_digest) or (
        IBAN in details.clear and task.iban_digest
    ):
        changed.append(IBAN)
    if (details.payment_reference and details.payment_reference != task.payment_reference) or (
        REFERENCE in details.clear and task.payment_reference
    ):
        changed.append(REFERENCE)
    return changed


def apply(task: Task, details: PaymentDetails) -> list[str]:
    """Put the non-empty `details` that differ on `task`, and take away the ones named in
    `details.clear` (not saved); the fields to save, none when nothing changes. Needs the
    workspace's context (its key). Empty details clear nothing: they are not a confirm."""
    changed = changes(task, details)
    if not changed:
        return []
    fields = ["updated_at"]
    if PAYEE in changed:
        task.payee_name = details.payee_name if PAYEE not in details.clear else ""
        fields.append("payee_name")
    if REFERENCE in changed:
        task.payment_reference = details.payment_reference if REFERENCE not in details.clear else ""
        fields.append("payment_reference")
    if IBAN in changed and IBAN in details.clear:
        task.iban_sealed = None
        task.iban_digest = ""
        fields += ["iban_sealed", "iban_digest"]
    elif IBAN in changed:
        task.iban_sealed = crypto.seal(
            workspace_key(task.workspace_id),
            details.iban.encode("ascii"),
            aad=iban_aad(task.workspace_id, task.id),
        )
        task.iban_digest = iban_digest(task.workspace_id, details.iban)
        fields += ["iban_sealed", "iban_digest"]
    return fields


def has_details(task: Task) -> bool:
    return bool(task.payee_name or task.payment_reference or task.iban_digest)


def open_iban(task: Task, key: bytes) -> str:
    """The task's confirmed IBAN, or empty. `key` is its workspace's key (fetched once per
    answer by the caller)."""
    if not task.iban_sealed:
        return ""
    return crypto.open_sealed(
        key, bytes(task.iban_sealed), aad=iban_aad(task.workspace_id, task.id)
    ).decode("ascii")
