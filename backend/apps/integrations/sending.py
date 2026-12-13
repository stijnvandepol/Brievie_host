"""A member sends one letter to Paperless, and sees where it went (export-integration spec
S 7.2, S 12: `sendDocument`, `listDocumentDeliveries`).

The caller (`apps.integrations.api`) authorised a member in a web session and holds the
workspace's RLS context as that member. The letter is found through the one seam
(`documents.services.get_document`, so one the member may not see is not found), and the
delivery runs as the member: the `deliver` job checks again that they still read it.

A private letter goes only with `private_confirmed` ("Deze brief is privé. In Paperless ziet
iedereen met toegang hem."), and the confirmation is stored only for a letter that is
private when it is queued: a client that always sends `true` confirms nothing for a letter
made private later (the job then skips it). A rule never sends a private letter.

Audit: one `document_sent` row per member's send (`integration_kind`; the letter and the
integration are ids, never a name or an address).
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common.errors import ApiError
from apps.documents import services as document_services
from apps.documents import visibility
from apps.documents.models import Document
from apps.integrations import deliveries, settings_service
from apps.integrations.models import Integration, OutboundDelivery
from apps.workspaces.context import system_actor
from apps.workspaces.models import Membership

# The kinds a member's button sends to (a webhook goes by a rule only, S 13).
BUTTON_KINDS = frozenset({Integration.Kind.PAPERLESS})


@dataclass(frozen=True)
class Target:
    """A way out a member may press for a letter: "Naar Paperless" per active integration."""

    id: UUID
    kind: str
    name: str


@dataclass(frozen=True)
class Delivered:
    """One delivery of the letter, as the letter page shows it."""

    id: UUID
    kind: str
    # None after the integration was removed.
    integration_id: UUID | None
    integration_name: str
    state: str
    failure_code: str
    # True once Paperless made a document of it (`remote_id` "doc:<n>").
    in_paperless: bool
    # The document's page in Paperless, for administrators only (S 14: the host is shown to
    # administrators); "" otherwise.
    link: str
    created_at: datetime
    finished_at: datetime | None


def _integration_not_found() -> ApiError:
    return ApiError(404, "integration_not_found", _("We kunnen deze koppeling niet vinden."))


def targets(workspace_id: UUID) -> list[Target]:
    """The active integrations with a consent in force that a member's button sends to."""
    rows = Integration.objects.filter(
        workspace_id=workspace_id, kind__in=BUTTON_KINDS, state=Integration.State.ACTIVE
    ).order_by("created_at", "id")
    return [
        Target(row.id, row.kind, row.name) for row in rows if settings_service.consent_in_force(row)
    ]


def send_document(
    *,
    membership: Membership,
    document_id: UUID,
    integration_id: UUID,
    private_confirmed: bool,
    again: bool,
    actor: AuditActor,
) -> OutboundDelivery:
    """Queue one letter for one integration, as the member. Errors (S 15): 404
    `document_not_found` / `integration_not_found`, 403 `grant_not_allowed` (a letter seen
    only through someone's grant), `emergency_read_only`, 409
    `document_not_ready`, `document_private_needs_confirm`, `integration_paused`,
    `already_sent`."""
    workspace_id = membership.workspace_id
    with transaction.atomic():
        document = document_services.get_document(membership=membership, document_id=document_id)
        # A grant never passes the letter on (spec 2026-12-09 S 4.3): 403 `grant_not_allowed`.
        visibility.require_not_through_grant(document)
        # Emergency access reads only: what lasts beyond its hour never leaves by it.
        visibility.require_editable(document)
        integration = (
            Integration.objects.filter(workspace_id=workspace_id, id=integration_id)
            .select_for_update()
            .first()
        )
        if (
            integration is None
            or integration.kind not in BUTTON_KINDS
            or not settings_service.consent_in_force(integration)
        ):
            raise _integration_not_found()
        if integration.state != Integration.State.ACTIVE:
            raise ApiError(
                409,
                "integration_paused",
                _("Deze koppeling werkt nu niet. Vraag een beheerder om ernaar te kijken."),
            )
        if document.status in (Document.Status.PROCESSING, Document.Status.FAILED):
            raise ApiError(
                409,
                "document_not_ready",
                _("Deze brief is nog niet klaar. Stuur hem als hij verwerkt is."),
            )
        private = document.visibility == Document.Visibility.RESTRICTED
        if private and not private_confirmed:
            raise ApiError(
                409,
                "document_private_needs_confirm",
                _("Deze brief is privé. In Paperless ziet iedereen met toegang hem."),
            )
        # Queued as the system (`queue_delivery` enters it: a delivery follows its letter),
        # after the checks above as the member.
        queued = deliveries.queue_delivery(
            workspace_id=workspace_id,
            document_id=document.id,
            kind=integration.kind,
            integration_id=integration.id,
            origin=OutboundDelivery.Origin.MEMBER,
            started_by=membership.user_id,
            private_confirmed=private and private_confirmed,
            again=again,
        )
        if queued is None:
            raise ApiError(
                409,
                "already_sent",
                _("Deze brief is al verstuurd of wacht al om verstuurd te worden."),
            )
        record(
            AuditCode.DOCUMENT_SENT,
            actor=actor,
            target=AuditTarget(TargetKind.DOCUMENT, document.id),
            workspace_id=workspace_id,
            values={"integration_kind": integration.kind},
        )
    return queued


def document_deliveries(*, membership: Membership, document_id: UUID) -> list[Delivered]:
    """The letter's deliveries, newest first, for a member who reads it (404 otherwise). Read
    as the system after the seam said yes: a delivery a rule queued has no member's name on
    it, and the integration's name is the administrator's word, never its address."""
    document = document_services.get_document(membership=membership, document_id=document_id)
    admin = membership.role == Membership.Role.ADMIN
    with system_actor():
        rows = list(
            OutboundDelivery.objects.filter(document_id=document.id)
            .select_related("integration")
            .order_by("-created_at", "-id")[:50]
        )
    return [delivered(row, admin=admin) for row in rows]


def delivered(row: OutboundDelivery, *, admin: bool) -> Delivered:
    """One delivery as the letter page shows it (the integration read with it)."""
    integration = row.integration
    document_number = paperless_document_id(row.remote_id)
    link = ""
    if admin and integration is not None and document_number is not None:
        link = paperless_link(integration.address, document_number)
    return Delivered(
        id=row.id,
        kind=row.kind,
        integration_id=row.integration_id,
        integration_name=integration.name if integration is not None else "",
        state=row.state,
        failure_code=row.failure_code,
        in_paperless=document_number is not None,
        link=link,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def may_send(*, membership: Membership, document_id: UUID) -> bool:
    """Whether the member's button may send this letter at all (it is shown): a member who
    reads it other than through emergency access or someone's grant. 404 like
    `get_document` otherwise."""
    document = document_services.get_document(membership=membership, document_id=document_id)
    return (
        membership.has_role(Membership.Role.MEMBER)
        and not visibility.only_through_emergency(document)
        and not visibility.only_through_grant(document)
    )


# `remote_id` of a Paperless delivery: its consumption task, then the document it became.
TASK_PREFIX = "task:"
DOCUMENT_PREFIX = "doc:"


def paperless_document_id(remote_id: str) -> int | None:
    if not remote_id.startswith(DOCUMENT_PREFIX):
        return None
    number = remote_id[len(DOCUMENT_PREFIX) :]
    return int(number) if number.isdigit() else None


def paperless_link(address: str, document_id: int) -> str:
    """The document's page in Paperless (`<address>/documents/<id>/details`)."""
    return f"{address.rstrip('/')}/documents/{document_id}/details"


__all__ = [
    "BUTTON_KINDS",
    "DOCUMENT_PREFIX",
    "TASK_PREFIX",
    "Delivered",
    "Target",
    "delivered",
    "document_deliveries",
    "may_send",
    "paperless_document_id",
    "paperless_link",
    "send_document",
    "targets",
]
