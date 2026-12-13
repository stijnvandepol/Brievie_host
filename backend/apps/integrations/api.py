"""Koppelingen (export-integration spec S 12): administrators in a web session only.

Every operation here is `auth=session_auth` (a device token answers 401) and so closed on
the public route. An answer that carries a webhook's secret sets `Cache-Control: no-store`;
no other answer ever holds it.
"""

from uuid import UUID

from django.http import HttpRequest, HttpResponse
from ninja import Router, Status

from apps.accounts.auth import session_auth
from apps.accounts.services import current_user
from apps.audit.services import actor_from_request
from apps.common.schemas import BODY_ERRORS, SESSION_WRITE_ERRORS, ErrorOut
from apps.common.throttling import CallerThrottle
from apps.integrations import sending, services
from apps.integrations.schemas import (
    DeliveryOut,
    DocumentDeliveriesOut,
    IntegrationCheckOut,
    IntegrationIn,
    IntegrationOut,
    IntegrationPreviewIn,
    IntegrationPreviewOut,
    IntegrationSavedOut,
    IntegrationUpdateIn,
    SendDocumentIn,
    SendTargetOut,
    delivery_out,
    integration_out,
    single_out,
)
from apps.workspaces.deps import workspace_member
from apps.workspaces.models import Membership

router = Router(tags=["integrations"])

_LIST = "/workspaces/{workspace_id}/integrations"
_ONE = "/workspaces/{workspace_id}/integrations/{integration_id}"
_SESSION_ONLY = "Administrators only, web session only (a device token answers 401)."


def _admin(request: HttpRequest, workspace_id: UUID) -> None:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)


def _saved(saved: services.Saved, response: HttpResponse) -> IntegrationSavedOut:
    if saved.secret:
        response["Cache-Control"] = "no-store"
    return IntegrationSavedOut(
        integration=single_out(saved.integration), webhook_secret=saved.secret
    )


@router.get(
    _LIST,
    response={200: list[IntegrationOut], 404: ErrorOut, 401: ErrorOut, 403: ErrorOut},
    auth=session_auth,
    operation_id="listIntegrations",
    description=f"The workspace's integrations, oldest first. No secret: `has_secret` says "
    f"whether one is stored. {_SESSION_ONLY}",
)
def list_integrations(request: HttpRequest, workspace_id: UUID) -> list[IntegrationOut]:
    _admin(request, workspace_id)
    return [integration_out(listed) for listed in services.list_integrations(workspace_id)]


@router.post(
    f"{_LIST}/preview",
    response={200: IntegrationPreviewOut, 404: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    auth=session_auth,
    operation_id="previewIntegration",
    description="The notice for an address: what leaves the server, and whether saving it "
    "needs a consent (`needs_consent`; send `address` back as `consent_address`). Stores "
    "nothing and makes no connection. Errors 422 `address_invalid`, `address_refused` "
    f'("Dit adres mag Brievie niet gebruiken."), `integration_kind_unknown`. {_SESSION_ONLY}',
)
def preview_integration(
    request: HttpRequest, workspace_id: UUID, payload: IntegrationPreviewIn
) -> IntegrationPreviewOut:
    _admin(request, workspace_id)
    found = services.preview(
        workspace_id=workspace_id,
        kind=payload.kind,
        address=payload.address,
        plain_http=payload.plain_http,
        integration_id=payload.integration_id,
    )
    return IntegrationPreviewOut(
        needs_consent=found.needs_consent,
        notice=found.notice,
        address=found.address,
        host=found.host,
    )


@router.post(
    _LIST,
    response={
        201: IntegrationSavedOut,
        404: ErrorOut,
        409: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    operation_id="createIntegration",
    description="Add an integration. Needs `consent_address` equal to the address "
    "(409 `consent_required` otherwise; show `previewIntegration`'s notice first). A webhook "
    "answers its new secret once in `webhook_secret` (Cache-Control: no-store). At most 10 "
    f"(409 `integrations_max`). {_SESSION_ONLY}",
)
def create_integration(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID, payload: IntegrationIn
) -> Status[IntegrationSavedOut]:
    _admin(request, workspace_id)
    saved = services.create(
        workspace_id=workspace_id,
        user=current_user(request),
        actor=actor_from_request(request),
        kind=payload.kind,
        name=payload.name,
        address=payload.address,
        plain_http=payload.plain_http,
        ca_pem=payload.ca_pem,
        consent_address=payload.consent_address,
        token=payload.token,
    )
    return Status(201, _saved(saved, response))


@router.patch(
    _ONE,
    response={
        200: IntegrationSavedOut,
        404: ErrorOut,
        409: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    operation_id="updateIntegration",
    description="Change an integration; a field left out stays. Another address needs the "
    "consent again (409 `consent_required`) and gives a webhook a new secret, answered once "
    "in `webhook_secret` (Cache-Control: no-store); waiting deliveries do not follow it. A "
    "paused integration starts again with `consent_address` equal to its address: the "
    f"caller becomes its owner. {_SESSION_ONLY}",
)
def update_integration(
    request: HttpRequest,
    response: HttpResponse,
    workspace_id: UUID,
    integration_id: UUID,
    payload: IntegrationUpdateIn,
) -> IntegrationSavedOut:
    _admin(request, workspace_id)
    saved = services.update(
        workspace_id=workspace_id,
        integration_id=integration_id,
        user=current_user(request),
        actor=actor_from_request(request),
        name=payload.name,
        address=payload.address,
        plain_http=payload.plain_http,
        ca_pem=payload.ca_pem,
        consent_address=payload.consent_address,
        token=payload.token,
    )
    return _saved(saved, response)


@router.post(
    f"{_ONE}/renew-secret",
    response={200: IntegrationSavedOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS},
    auth=session_auth,
    operation_id="renewWebhookSecret",
    description="A new webhook secret, answered once in `webhook_secret` (Cache-Control: "
    "no-store); the old one stops at once. 409 `integration_has_no_secret_to_renew` for "
    f"another kind. {_SESSION_ONLY}",
)
def renew_webhook_secret(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID, integration_id: UUID
) -> IntegrationSavedOut:
    _admin(request, workspace_id)
    saved = services.renew_secret(
        workspace_id=workspace_id,
        integration_id=integration_id,
        user=current_user(request),
        actor=actor_from_request(request),
    )
    return _saved(saved, response)


@router.post(
    f"{_ONE}/test",
    response={
        202: IntegrationCheckOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("integration_test", "10/h"),
    operation_id="testIntegration",
    description='"Verbinding testen": Brievie\'s courier calls the address once (a webhook '
    "gets a signed `test` event without a letter); the outcome shows as `last_test_code` on "
    "the integration. 409 `consent_required` or `integration_paused`; 10 an hour. "
    f"{_SESSION_ONLY}",
)
def start_integration_test(
    request: HttpRequest, workspace_id: UUID, integration_id: UUID
) -> Status[IntegrationCheckOut]:
    _admin(request, workspace_id)
    services.request_test(workspace_id=workspace_id, integration_id=integration_id)
    return Status(202, IntegrationCheckOut(queued=True))


@router.delete(
    _ONE,
    response={204: None, 404: ErrorOut, **SESSION_WRITE_ERRORS},
    auth=session_auth,
    operation_id="deleteIntegration",
    description="Remove an integration: its consent is taken back (recorded), what waits is "
    "`skipped`, and a rule's `send_to` to it sends nothing more (switch the rule off or "
    f"change it). {_SESSION_ONLY}",
)
def delete_integration(
    request: HttpRequest, workspace_id: UUID, integration_id: UUID
) -> Status[None]:
    _admin(request, workspace_id)
    services.delete(
        workspace_id=workspace_id,
        integration_id=integration_id,
        user=current_user(request),
        actor=actor_from_request(request),
    )
    return Status(204, None)


_LETTER = "/workspaces/{workspace_id}/documents/{document_id}"
_MEMBER_SESSION_ONLY = (
    "Web session only (a device token answers 401); on the public route only a session that "
    "passed the second step."
)


@router.post(
    f"{_LETTER}/send",
    response={
        202: DeliveryOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    # Generous for a person at the letter page, a ceiling for a script (review of PR #131,
    # M4): one count per caller over every letter.
    throttle=CallerThrottle("send_document", "60/m", per_path=False),
    operation_id="sendDocument",
    description='Send one letter to a Paperless integration ("Naar Paperless"), as the '
    "caller: a member (not a reader with the role viewer) who reads the letter. Brievie's "
    "courier sends it; `listDocumentDeliveries` shows how it went. A private letter needs "
    "`private_confirmed` (409 `document_private_needs_confirm`). Errors: 404 "
    "`document_not_found`, `integration_not_found`; 403 `grant_not_allowed` (a letter seen "
    "only through someone's grant), `emergency_read_only`; 409 "
    "`document_not_ready`, `integration_paused`, `already_sent` (send `again` for "
    '"Opnieuw sturen"); 429 after 60 sends a minute by one caller. '
    f"{_MEMBER_SESSION_ONLY}",
)
def send_document(
    request: HttpRequest, workspace_id: UUID, document_id: UUID, payload: SendDocumentIn
) -> Status[DeliveryOut]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    queued = sending.send_document(
        membership=membership,
        document_id=document_id,
        integration_id=payload.integration_id,
        private_confirmed=payload.private_confirmed,
        again=payload.again,
        actor=actor_from_request(request),
    )
    shown = sending.delivered(queued, admin=membership.role == Membership.Role.ADMIN)
    return Status(202, delivery_out(shown))


@router.get(
    f"{_LETTER}/deliveries",
    response={200: DocumentDeliveriesOut, 404: ErrorOut, 401: ErrorOut, 403: ErrorOut},
    auth=session_auth,
    operation_id="listDocumentDeliveries",
    description="Where the letter was sent (newest first, at most 50: state, kind, when, the "
    "integration's name; a link to the Paperless document for administrators only), and "
    "where the caller may send it (`targets`). For every reader of the letter; 404 "
    f"`document_not_found` otherwise. {_MEMBER_SESSION_ONLY}",
)
def list_document_deliveries(
    request: HttpRequest, workspace_id: UUID, document_id: UUID
) -> DocumentDeliveriesOut:
    membership = workspace_member(request, workspace_id)
    found = sending.document_deliveries(membership=membership, document_id=document_id)
    may_send = sending.may_send(membership=membership, document_id=document_id)
    targets = sending.targets(workspace_id) if may_send else []
    return DocumentDeliveriesOut(
        deliveries=[delivery_out(row) for row in found],
        targets=[SendTargetOut(id=t.id, kind=t.kind, name=t.name) for t in targets],
    )
