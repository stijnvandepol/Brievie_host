from datetime import datetime
from uuid import UUID

from ninja import Field, Schema

from apps.common.schemas import InputSchema
from apps.integrations.models import Integration
from apps.integrations.sending import Delivered
from apps.integrations.services import Listed, waiting_count
from apps.integrations.settings_service import consent_in_force


class IntegrationOut(Schema):
    id: UUID
    # paperless or webhook.
    kind: str
    # The administrator's own word ("Paperless thuis").
    name: str
    # The full address, for the form (administrators only, web session only).
    address: str
    # "Zonder https (alleen op je eigen netwerk)".
    plain_http: bool
    # A certificate of the receiver's own CA (PEM), not secret; "" = the system's.
    ca_pem: str
    # active, paused (its owner is no longer an administrator) or broken.
    state: str
    # Why it is paused or broken; "" otherwise.
    failure_code: str
    # Whether a secret is stored. The secret itself is never answered again.
    has_secret: bool
    # Whether somebody's consent is in force for exactly this address.
    consent_in_force: bool
    # The administrator a rule's delivery runs as; "" when there is none.
    owner_name: str = ""
    last_success_at: datetime | None = None
    # The last delivery's failure since the last success, as a code (e.g. timeout,
    # unauthorized, queue_full, own_addresses_unknown); "" when none.
    last_failure_code: str = ""
    last_failure_at: datetime | None = None
    # "Verbinding testen": "" when it answered, else a code; null before the first test.
    last_test_code: str = ""
    last_test_at: datetime | None = None
    # Deliveries waiting for their turn.
    waiting_count: int = 0


def integration_out(listed: Listed) -> IntegrationOut:
    row = listed.integration
    return IntegrationOut(
        id=row.id,
        kind=row.kind,
        name=row.name,
        address=row.address,
        plain_http=row.plain_http,
        ca_pem=row.ca_pem,
        state=row.state,
        failure_code=row.failure_code,
        has_secret=row.sealed_secret is not None,
        consent_in_force=consent_in_force(row),
        owner_name=row.owner.name if row.owner is not None else "",
        last_success_at=row.last_success_at,
        last_failure_code=row.last_failure_code,
        last_failure_at=row.last_failure_at,
        last_test_code=row.last_test_code,
        last_test_at=row.last_test_at,
        waiting_count=listed.waiting_count,
    )


def single_out(row: Integration) -> IntegrationOut:
    return integration_out(Listed(row, waiting_count(row)))


class IntegrationPreviewIn(InputSchema):
    # paperless or webhook.
    kind: str
    address: str = Field(max_length=2048)
    plain_http: bool = False
    # The integration being changed; null for a new one.
    integration_id: UUID | None = None


class IntegrationPreviewOut(Schema):
    # Saving needs the administrator's consent first: show `notice`, then send `address`
    # back as `consent_address`.
    needs_consent: bool
    notice: str
    address: str
    # The host the notice names.
    host: str


class IntegrationIn(InputSchema):
    # paperless or webhook.
    kind: str
    name: str = Field(min_length=1, max_length=100)
    address: str = Field(max_length=2048)
    plain_http: bool = False
    ca_pem: str = Field(default="", max_length=20000)
    # The address of the notice the administrator agreed to (`previewIntegration`).
    consent_address: str = Field(default="", max_length=2048)
    # Paperless: the API token of the Paperless user Brievie sends as. Write-only: sealed,
    # never answered, logged or audited (`has_secret` says one is stored).
    token: str = Field(default="", max_length=500)


class IntegrationUpdateIn(InputSchema):
    # Each field left out (null) stays as it is.
    name: str | None = Field(default=None, min_length=1, max_length=100)
    address: str | None = Field(default=None, max_length=2048)
    plain_http: bool | None = None
    ca_pem: str | None = Field(default=None, max_length=20000)
    # Needed when the address changes or the integration is paused.
    consent_address: str = Field(default="", max_length=2048)
    # Paperless: a new API token (write-only). Needed again with another address: a token
    # never moves to another address.
    token: str | None = Field(default=None, max_length=500)


class IntegrationSavedOut(Schema):
    integration: IntegrationOut
    # A webhook's new secret, shown this once (Cache-Control: no-store): on create, on an
    # address change and on renew. "" when it did not change. Receivers check
    # `Brievie-Signature` with it (HMAC-SHA256 over "<t>.<body>", the secret as UTF-8).
    webhook_secret: str = ""


class IntegrationCheckOut(Schema):
    # The test was queued; its result shows as `last_test_code` on the integration.
    queued: bool


class SendDocumentIn(InputSchema):
    # A Paperless integration from `listDocumentDeliveries`' `targets`.
    integration_id: UUID
    # The member read "Deze brief is privé. In Paperless ziet iedereen met toegang hem." and
    # still sends it; needed for a private letter (409 `document_private_needs_confirm`).
    private_confirmed: bool = False
    # "Opnieuw sturen": send it again although it went before.
    again: bool = False


class DeliveryOut(Schema):
    id: UUID
    # paperless or webhook.
    kind: str
    # The integration it went to (a target of `targets`); null after it was removed.
    integration_id: UUID | None = None
    # The administrator's word for the integration ("Paperless thuis"); "" after it was
    # removed.
    integration_name: str
    # waiting, sent, failed (Paperless could not use the file), gave_up or skipped.
    state: str
    # Why it failed, gave up or was skipped (e.g. unauthorized, paperless_duplicate,
    # no_longer_allowed); "" otherwise.
    failure_code: str = ""
    # Paperless made a document of it.
    in_paperless: bool = False
    # That document's page in Paperless: for administrators only, "" for others.
    link: str = ""
    created_at: datetime
    finished_at: datetime | None = None


class SendTargetOut(Schema):
    id: UUID
    # paperless.
    kind: str
    name: str


class DocumentDeliveriesOut(Schema):
    # Newest first, at most 50.
    deliveries: list[DeliveryOut]
    # Where the caller may send this letter ("Naar Paperless" per active integration);
    # empty for a reader who may not send it.
    targets: list[SendTargetOut]


def delivery_out(row: Delivered) -> DeliveryOut:
    return DeliveryOut(
        id=row.id,
        kind=row.kind,
        integration_id=row.integration_id,
        integration_name=row.integration_name,
        state=row.state,
        failure_code=row.failure_code,
        in_paperless=row.in_paperless,
        link=row.link,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )
