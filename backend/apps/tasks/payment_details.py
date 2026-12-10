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
from uuid import UUID

from django.utils.translation import gettext as _

from apps.common import crypto
from apps.common.errors import ApiError
from apps.common.privacy import mask_bsns
from apps.documents import payment
from apps.tasks.models import Task
from apps.workspaces.keys import workspace_key

_FIELDS = ["payee_name", "payment_reference", "iban_sealed", "iban_digest", "updated_at"]


@dataclass(frozen=True)
class PaymentDetails:
    """Checked details: the payee as typed (whitespace collapsed), the normalised IBAN and
    reference; each may be empty."""

    payee_name: str = ""
    iban: str = ""
    payment_reference: str = ""

    @property
    def empty(self) -> bool:
        return not (self.payee_name or self.iban or self.payment_reference)


def parse(*, payee_name: str, iban: str, payment_reference: str) -> PaymentDetails:
    """The details a person confirmed, checked: 422 `iban_invalid` for an IBAN that fails
    mod 97 (or is not a SEPA IBAN), 422 `payment_reference_invalid` for 16 digits with a
    wrong check digit. A value the BSN masking would change is refused rather than stored
    as `[BSN]`: a copied reference must be the letter's own."""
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
    return PaymentDetails(payee_name=payee, iban=account, payment_reference=reference)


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


def apply(task: Task, details: PaymentDetails) -> list[str]:
    """Put `details` on `task` (not saved); the fields to save. Needs the workspace's
    context (its key). Empty details clear nothing: they are not a confirm."""
    task.payee_name = details.payee_name
    task.payment_reference = details.payment_reference
    if details.iban:
        task.iban_sealed = crypto.seal(
            workspace_key(task.workspace_id),
            details.iban.encode("ascii"),
            aad=iban_aad(task.workspace_id, task.id),
        )
        task.iban_digest = iban_digest(task.workspace_id, details.iban)
    else:
        task.iban_sealed = None
        task.iban_digest = ""
    return _FIELDS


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
