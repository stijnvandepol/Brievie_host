"""An integration's address, consent and secret: the one writer of
`Integration.consented_address` and of `OutboundConsentEvent` (export-integration spec S 5.3,
S 5.4; `tests/test_integrations_consent.py` keeps it the only one).

Letters go to an address only while somebody's consent for exactly that address is in force:
another scheme, host, port or path asks again. The secret (a Paperless token, a webhook
secret) is sealed with the workspace key and an AAD that names its kind, the workspace, the
integration and the address, so it opens nowhere else: whoever changes the address in the
table behind Brievie's back gets a secret that no longer opens, and a changed address drops
it (the form asks for it again).

The caller authorises (an administrator in a web session; the endpoints come with slice 4)
and supplies the workspace's RLS context. Nothing here logs; no secret is returned by a
writer.
"""

import hashlib
import uuid
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from django.db import transaction
from django.utils import timezone

from apps.common import crypto, outbound
from apps.common.privacy import mask_bsns
from apps.integrations.models import Integration, OutboundConsentEvent
from apps.workspaces.keys import workspace_key

# The version of the notice an administrator agrees to (spec S 5.3). Raise it when the
# notice says more leaves the server; the event records which one was read.
NOTICE_VERSION: Final = 1
# At most this many integrations per workspace (plan Global Constraints).
MAX_INTEGRATIONS: Final = 10
MAX_NAME: Final = 100
COMMAND_LINE: Final = "command line"

# Own prefix per kind, never the AI's `_key_aad` (spec S 5.4).
_AAD_PREFIX: Final[dict[str, bytes]] = {
    Integration.Kind.PAPERLESS: b"paperless-secret-v1|",
    Integration.Kind.WEBHOOK: b"webhook-secret-v1|",
}


class IntegrationError(ValueError):
    """Settings that cannot be saved; `code` is the API error code (spec S 15)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ConsentRequiredError(IntegrationError):
    """The address has no consent in force and the caller did not bring one for it."""

    def __init__(self) -> None:
        super().__init__("consent_required")


@dataclass(frozen=True)
class Actor:
    """Who decides: an administrator, or whoever runs a command."""

    user_id: UUID | None = None
    label: str = COMMAND_LINE


def secret_aad(kind: str, workspace_id: UUID, integration_id: UUID, address: str) -> bytes:
    """The AAD a secret of `kind` is sealed with: its workspace, integration and address."""
    prefix = _AAD_PREFIX.get(kind)
    if prefix is None:
        raise IntegrationError("integration_kind_unknown")
    return prefix + b"|".join(
        (str(workspace_id).encode(), str(integration_id).encode(), address.encode())
    )


def open_secret(integration: Integration) -> str | None:
    """The integration's secret when it was sealed for this workspace, this integration and
    exactly its current address; None otherwise (or when there is none)."""
    if integration.sealed_secret is None:
        return None
    try:
        opened = crypto.open_sealed(
            workspace_key(integration.workspace_id),
            bytes(integration.sealed_secret),
            aad=secret_aad(
                integration.kind, integration.workspace_id, integration.id, integration.address
            ),
        )
    except crypto.DecryptionError:
        return None
    return opened.decode()


def consent_in_force(integration: Integration) -> bool:
    """Letters may go: somebody agreed to exactly the current address."""
    return bool(integration.address) and integration.consented_address == integration.address


def check_address(address: str, *, plain_http: bool) -> outbound.Target:
    """The address taken apart, or `IntegrationError` (`address_invalid`, `address_refused`).

    Only the form and a numeric address are judged here (no lookup inside a transaction);
    where a name points is judged again at every call (`apps.common.outbound.judge`)."""
    target = outbound.parse_target(address)
    if isinstance(target, outbound.Verdict):
        raise IntegrationError(target.code)
    if target.scheme == "http" and not plain_http:
        raise IntegrationError(outbound.REFUSED)
    # An address typed as a number is judged now (no lookup needed): loopback, link-local
    # (cloud metadata), multicast and the like are refused before anything is saved.
    if target.literal is not None and outbound.judge_one(target.literal, ()):
        raise IntegrationError(outbound.REFUSED)
    return target


def configure(
    *,
    workspace_id: UUID,
    kind: str,
    name: str,
    address: str,
    secret: str | None,
    actor: Actor,
    integration_id: UUID | None = None,
    plain_http: bool = False,
    ca_pem: str = "",
    consent_address: str | None = None,
) -> Integration:
    """Create (`integration_id` None) or change an integration. Needs the workspace's RLS
    context; the caller authorised `actor` as an administrator.

    An address without consent in force raises `ConsentRequiredError` unless
    `consent_address` equals it exactly (the address the actor saw in the notice). A given
    consent is recorded (`OutboundConsentEvent`), makes `actor` the owner and starts the
    integration again (`active`). Without `secret` the stored one stays, but only at the same
    address: a secret never moves to another address."""
    if kind not in _AAD_PREFIX:
        raise IntegrationError("integration_kind_unknown")
    shown = mask_bsns(name.strip())
    if not shown or len(shown) > MAX_NAME:
        raise IntegrationError("name_invalid")
    target = check_address(address, plain_http=plain_http)
    with transaction.atomic():
        current: Integration | None = None
        if integration_id is not None:
            current = (
                Integration.objects.select_for_update()
                .filter(workspace_id=workspace_id, id=integration_id)
                .first()
            )
            if current is None:
                raise IntegrationError("integration_not_found")
            if current.kind != kind:
                raise IntegrationError("integration_kind_unknown")
        elif Integration.objects.filter(workspace_id=workspace_id).count() >= MAX_INTEGRATIONS:
            raise IntegrationError("integrations_max")
        row = current or Integration(id=uuid.uuid4(), workspace_id=workspace_id, kind=kind)
        # A paused integration (its owner is no longer an administrator) starts again only
        # by a new consent for the same address: the actor becomes its owner.
        granted = (
            current is None
            or current.consented_address != address
            or (current.state == Integration.State.PAUSED and consent_address == address)
        )
        if granted and consent_address != address:
            raise ConsentRequiredError()
        # A new secret repairs what a secret that no longer opens broke (`secret_missing`,
        # review of PR #129, I1). The consent stays: same address, same certificate, same tick.
        repaired = (
            not granted
            and current is not None
            and current.state == Integration.State.BROKEN
            and bool(secret)
            and current.address == address
            and current.ca_pem == ca_pem.strip()
            and current.plain_http == plain_http
        )
        sealed: bytes | None
        if secret:
            sealed = crypto.seal(
                workspace_key(workspace_id),
                secret.encode(),
                aad=secret_aad(kind, workspace_id, row.id, address),
            )
        elif current is not None and current.address == address:
            sealed = bytes(current.sealed_secret) if current.sealed_secret is not None else None
        else:
            sealed = None
        row.name = shown
        row.address = address
        row.plain_http = plain_http
        row.ca_pem = ca_pem.strip()
        row.sealed_secret = sealed
        row.consented_address = address
        if granted:
            row.owner_id = actor.user_id
            row.state = Integration.State.ACTIVE
            row.failure_code = ""
        elif repaired:
            row.state = Integration.State.ACTIVE
            row.failure_code = ""
        row.save()
        if granted:
            event = _record(row, target, address, granted=True, actor=actor)
            # The consent in force: a delivery queued under another one is not sent.
            row.consent_id = event.id
            row.save(update_fields=["consent_id", "updated_at"])
    return row


def withdraw(*, workspace_id: UUID, integration_id: UUID, actor: Actor) -> bool:
    """Take the consent back (before an integration is removed, or to stop it): nothing goes
    to its address until somebody agrees again. False when there was none in force."""
    with transaction.atomic():
        row = (
            Integration.objects.select_for_update()
            .filter(workspace_id=workspace_id, id=integration_id)
            .first()
        )
        if row is None or not row.consented_address:
            return False
        address = row.consented_address
        target = outbound.parse_target(address)
        row.consented_address = ""
        row.consent_id = None
        row.save(update_fields=["consented_address", "consent_id", "updated_at"])
        if isinstance(target, outbound.Target):
            _record(row, target, address, granted=False, actor=actor)
    return True


def pause(integration: Integration, code: str) -> None:
    """Stop an integration from the delivery job (its owner is no longer an administrator,
    S 5.6). Needs a transaction and the row locked; the consent stays as it is."""
    integration.state = Integration.State.PAUSED
    integration.failure_code = code
    integration.save(update_fields=["state", "failure_code", "updated_at"])


def mark_broken(integration: Integration, code: str) -> None:
    """The integration cannot work as it is (its secret no longer opens): the admin must look.
    Needs a transaction and the row locked; the consent stays as it is."""
    integration.state = Integration.State.BROKEN
    integration.failure_code = code
    integration.save(update_fields=["state", "failure_code", "updated_at"])


def _record(
    row: Integration, target: outbound.Target, address: str, *, granted: bool, actor: Actor
) -> OutboundConsentEvent:
    return OutboundConsentEvent.objects.create(
        workspace_id=row.workspace_id,
        integration_id=row.id,
        kind=row.kind,
        host=target.host,
        port=target.port,
        address_sha256=hashlib.sha256(address.encode()).hexdigest(),
        granted=granted,
        notice_version=NOTICE_VERSION,
        actor_id=actor.user_id,
        actor_label=actor.label,
    )


def mark_success(integration: Integration) -> None:
    """A delivery went: the integration works (again)."""
    integration.last_success_at = timezone.now()
    integration.last_failure_code = ""
    integration.last_failure_at = None
    fields = ["last_success_at", "last_failure_code", "last_failure_at", "updated_at"]
    if integration.state == Integration.State.BROKEN:
        integration.state = Integration.State.ACTIVE
        integration.failure_code = ""
        fields += ["state", "failure_code"]
    integration.save(update_fields=fields)


__all__ = [
    "MAX_INTEGRATIONS",
    "NOTICE_VERSION",
    "Actor",
    "ConsentRequiredError",
    "IntegrationError",
    "check_address",
    "configure",
    "consent_in_force",
    "mark_broken",
    "mark_success",
    "open_secret",
    "pause",
    "secret_aad",
    "withdraw",
]
