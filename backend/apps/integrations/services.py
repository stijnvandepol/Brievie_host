"""The Koppelingen page's operations (export-integration spec S 12): list, preview, create,
change, renew a webhook secret, test and remove an integration.

The caller (`apps.integrations.api`) authorised an administrator in a web session and holds
the workspace's RLS context. Consent and secrets are written only through
`settings_service.configure` and `withdraw`; a webhook's secret is made here, never taken
from a request, and returned once to the caller (who answers it with `no-store`). Audit rows
carry the integration's id, its kind and which setting changed: never its name, address,
certificate or secret. Nothing here calls out: a test is a `courier` job.
"""

import secrets
from dataclasses import dataclass, field
from typing import Final
from uuid import UUID

from django.db import models, transaction
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common import outbound
from apps.common.errors import ApiError
from apps.integrations import deliveries, settings_service
from apps.integrations.models import Integration, OutboundDelivery
from apps.integrations.settings_service import ConsentRequiredError, IntegrationError
from apps.workspaces.context import system_actor

# 32 random bytes, base64url: the secret a receiver checks signatures with (S 5.4).
SECRET_BYTES: Final = 32
API_LABEL: Final = "api"


@dataclass(frozen=True)
class Preview:
    needs_consent: bool
    notice: str
    address: str
    host: str


@dataclass(frozen=True)
class Saved:
    """The integration as stored, and its new webhook secret ("" when it did not change)."""

    integration: Integration
    # Never in a repr or a debug page's locals (review of PR #129, N3).
    secret: str = field(default="", repr=False)


def sendable_kinds() -> frozenset[str]:
    """The kinds an administrator may add: those with a sender (Paperless with slice 5)."""
    return frozenset(kind for kind in Integration.Kind.values if kind in deliveries.SENDERS)


def not_found() -> ApiError:
    return ApiError(404, "integration_not_found", _("We kunnen deze koppeling niet vinden."))


def _error(error: IntegrationError) -> ApiError:
    """The Dutch sentence for an integration that cannot be saved (spec S 15)."""
    if isinstance(error, ConsentRequiredError):
        return ApiError(
            409,
            "consent_required",
            _("Lees eerst wat er naar dit adres gaat en geef akkoord."),
        )
    if error.code == "integration_not_found":
        return not_found()
    if error.code == "integrations_max":
        return ApiError(
            409,
            "integrations_max",
            _("Je kunt hoogstens %(max)d koppelingen maken.")
            % {"max": settings_service.MAX_INTEGRATIONS},
        )
    messages = {
        outbound.INVALID: _("Dit adres klopt niet. Begin met https://."),
        outbound.REFUSED: _("Dit adres mag Brievie niet gebruiken."),
        "name_invalid": _("Geef de koppeling een naam van hoogstens 100 tekens."),
        "integration_kind_unknown": _("Dit soort koppeling kennen we niet."),
    }
    code = error.code if error.code in messages else "validation_error"
    message = messages.get(error.code, _("Deze koppeling klopt niet."))
    return ApiError(422, code, message)


# A Paperless API token as typed: printable ASCII without spaces (it goes in a header).
MAX_TOKEN: Final = 500


def _token(typed: str) -> str:
    """The token without surrounding spaces; "" when it is empty or could break a header."""
    token = typed.strip()
    if not token or len(token) > MAX_TOKEN:
        return ""
    if any(not (0x21 <= ord(char) <= 0x7E) for char in token):
        return ""
    return token


def _token_missing() -> ApiError:
    return ApiError(
        422, "token_missing", _("Vul de API-sleutel van Paperless in (zonder spaties).")
    )


def _check(address: str, plain_http: bool) -> outbound.Target:
    try:
        return settings_service.check_address(address, plain_http=plain_http)
    except IntegrationError as error:
        raise _error(error) from error


def notice(kind: str, host: str) -> str:
    """What leaves, in the words the administrator agrees to (spec S 5.3)."""
    if kind == Integration.Kind.WEBHOOK:
        return _(
            "Brievie stuurt een bericht naar %(host)s als een regel dat zegt. Daarin staan "
            "alleen nummers en een link naar de brief, geen afzender, geen soort en geen "
            "inhoud. De link opent alleen voor wie in Brievie inlogt en de brief mag lezen."
        ) % {"host": host}
    return _(
        "Brievie stuurt brieven naar %(host)s. Daar gaan heen: het bestand van de brief, de "
        "afzender, de datum, het soort brief en de labels. Op de pagina's is een BSN gewoon "
        "te lezen; Brievie kan dat op een foto niet weghalen. Wie daar mag kijken, ziet deze "
        "brieven."
    ) % {"host": host}


@dataclass(frozen=True)
class Listed:
    integration: Integration
    # Waiting deliveries, also of letters the administrator may not read.
    waiting_count: int


def list_integrations(workspace_id: UUID) -> list[Listed]:
    """The workspace's integrations, oldest first, each with its waiting deliveries (counted
    as the system: a delivery follows its letter)."""
    rows = list(
        Integration.objects.filter(workspace_id=workspace_id)
        .select_related("owner")
        .order_by("created_at", "id")
    )
    with system_actor():
        counts = dict(
            OutboundDelivery.objects.filter(
                integration_id__in=[row.id for row in rows],
                state=OutboundDelivery.State.WAITING,
            )
            .values("integration_id")
            .annotate(count=models.Count("id"))
            .values_list("integration_id", "count")
        )
    return [Listed(row, counts.get(row.id, 0)) for row in rows]


def waiting_count(row: Integration) -> int:
    """One integration's waiting deliveries (as the system, as above)."""
    with system_actor():
        return OutboundDelivery.objects.filter(
            integration_id=row.id, state=OutboundDelivery.State.WAITING
        ).count()


def get(workspace_id: UUID, integration_id: UUID) -> Integration:
    row = Integration.objects.filter(workspace_id=workspace_id, id=integration_id).first()
    if row is None:
        raise not_found()
    return row


def preview(
    *,
    workspace_id: UUID,
    kind: str,
    address: str,
    plain_http: bool,
    integration_id: UUID | None = None,
) -> Preview:
    """The notice for an address, and whether saving it needs a consent. Stores nothing and
    looks nothing up: where the name points is judged at every call."""
    if kind not in Integration.Kind.values:
        raise _error(IntegrationError("integration_kind_unknown"))
    target = _check(address, plain_http)
    current = get(workspace_id, integration_id) if integration_id is not None else None
    if current is not None:
        # The notice of the integration being changed, never another kind's (review N1).
        kind = current.kind
    needs = (
        current is None
        or current.consented_address != address
        or current.state == Integration.State.PAUSED
    )
    return Preview(
        needs_consent=needs, notice=notice(kind, target.host), address=address, host=target.host
    )


def _actor(user: User) -> settings_service.Actor:
    return settings_service.Actor(user_id=user.id, label=API_LABEL)


def _audit(
    code: AuditCode, workspace_id: UUID, actor: AuditActor, row: Integration, **values: str
) -> None:
    record(
        code,
        actor=actor,
        target=AuditTarget(TargetKind.INTEGRATION, row.id),
        workspace_id=workspace_id,
        values=values or None,
    )


def new_secret() -> str:
    return secrets.token_urlsafe(SECRET_BYTES)


def create(
    *,
    workspace_id: UUID,
    user: User,
    actor: AuditActor,
    kind: str,
    name: str,
    address: str,
    plain_http: bool,
    ca_pem: str,
    consent_address: str,
    token: str = "",
) -> Saved:
    """A new integration, with the consent the administrator just gave for `address`. A
    webhook gets a secret made here (answered once); Paperless takes the administrator's
    token (sealed, never answered)."""
    if kind not in sendable_kinds():
        raise _error(IntegrationError("integration_kind_unknown"))
    if kind == Integration.Kind.PAPERLESS:
        typed = _token(token)
        if not typed:
            raise _token_missing()
        secret = typed
    else:
        secret = new_secret()
    with transaction.atomic():
        try:
            row = settings_service.configure(
                workspace_id=workspace_id,
                kind=kind,
                name=name,
                address=address,
                secret=secret or None,
                actor=_actor(user),
                plain_http=plain_http,
                ca_pem=ca_pem,
                consent_address=consent_address or None,
            )
        except IntegrationError as error:
            raise _error(error) from error
        _audit(AuditCode.INTEGRATION_CREATED, workspace_id, actor, row, kind=row.kind)
        _audit(AuditCode.INTEGRATION_CONSENT_GIVEN, workspace_id, actor, row, kind=row.kind)
    # Only a secret Brievie made is answered (once); a typed token never comes back.
    return Saved(row, secret if kind == Integration.Kind.WEBHOOK else "")


def update(
    *,
    workspace_id: UUID,
    integration_id: UUID,
    user: User,
    actor: AuditActor,
    name: str | None,
    address: str | None,
    plain_http: bool | None,
    ca_pem: str | None,
    consent_address: str,
    token: str | None = None,
) -> Saved:
    """Change what was sent; what was not sent stays. Another address needs the consent
    again and gets a new webhook secret (the old one does not move to it), or needs the
    Paperless token typed again; so does another certificate for Paperless. One audit row
    per changed setting, never its value; a certificate change too (review of PR #127, M6)."""
    with transaction.atomic():
        current = (
            Integration.objects.select_for_update()
            .filter(workspace_id=workspace_id, id=integration_id)
            .first()
        )
        if current is None:
            raise not_found()
        wanted_address = current.address if address is None else address
        wanted = {
            "name": current.name if name is None else name,
            "address": wanted_address,
            "plain_http": current.plain_http if plain_http is None else plain_http,
            "ca_pem": current.ca_pem if ca_pem is None else ca_pem.strip(),
        }
        moved = wanted_address != current.address
        if current.kind == Integration.Kind.PAPERLESS:
            typed = _token(token or "") if token is not None else ""
            if token is not None and not typed:
                raise _token_missing()
            if moved and not typed:
                # A token never moves to another address (its AAD names the address).
                raise _token_missing()
            if wanted["ca_pem"] != current.ca_pem and not typed:
                # Nor to another certificate (security review of 0.9.0, K7): whoever holds
                # the new certificate's key could read the token, so the administrator
                # types it again. A webhook's secret never leaves (it only signs).
                raise _token_missing()
            secret = typed
        else:
            secret = new_secret() if moved else ""
        consent_before = current.consent_id
        old = {
            "name": current.name,
            "address": current.address,
            "plain_http": current.plain_http,
            "ca_pem": current.ca_pem,
        }
        try:
            row = settings_service.configure(
                workspace_id=workspace_id,
                kind=current.kind,
                name=str(wanted["name"]),
                address=wanted_address,
                secret=secret or None,
                actor=_actor(user),
                integration_id=current.id,
                plain_http=bool(wanted["plain_http"]),
                ca_pem=str(wanted["ca_pem"]),
                consent_address=consent_address or None,
            )
        except IntegrationError as error:
            raise _error(error) from error
        now = {
            "name": row.name,
            "address": row.address,
            "plain_http": row.plain_http,
            "ca_pem": row.ca_pem,
        }
        for setting in ("name", "address", "plain_http", "ca_pem"):
            if now[setting] != old[setting]:
                _audit(AuditCode.INTEGRATION_CHANGED, workspace_id, actor, row, setting=setting)
        if secret:
            _audit(AuditCode.INTEGRATION_CHANGED, workspace_id, actor, row, setting="secret")
        if row.consent_id != consent_before:
            _audit(AuditCode.INTEGRATION_CONSENT_GIVEN, workspace_id, actor, row, kind=row.kind)
    return Saved(row, secret if current.kind == Integration.Kind.WEBHOOK else "")


def renew_secret(
    *, workspace_id: UUID, integration_id: UUID, user: User, actor: AuditActor
) -> Saved:
    """A new webhook secret; the old one stops at once (a delivery's next attempt signs
    with the new one). An integration stopped because its secret no longer opened
    (`broken`, `secret_missing`) works again: same address, same certificate, the consent
    unchanged (review of PR #129, I1)."""
    with transaction.atomic():
        # Locked, so a PATCH at the same time cannot be undone by the old values (review N4).
        current = (
            Integration.objects.select_for_update()
            .filter(workspace_id=workspace_id, id=integration_id)
            .first()
        )
        if current is None:
            raise not_found()
        if current.kind != Integration.Kind.WEBHOOK:
            raise ApiError(
                409,
                "integration_has_no_secret_to_renew",
                _("Alleen een webhook krijgt een geheim van Brievie."),
            )
        secret = new_secret()
        try:
            row = settings_service.configure(
                workspace_id=workspace_id,
                kind=current.kind,
                name=current.name,
                address=current.address,
                secret=secret,
                actor=_actor(user),
                integration_id=current.id,
                plain_http=current.plain_http,
                ca_pem=current.ca_pem,
            )
        except IntegrationError as error:
            raise _error(error) from error
        _audit(AuditCode.INTEGRATION_CHANGED, workspace_id, actor, row, setting="secret")
    return Saved(row, secret)


def delete(*, workspace_id: UUID, integration_id: UUID, user: User, actor: AuditActor) -> None:
    """Take the consent back (recorded), mark what waits `skipped`, remove the row."""
    with transaction.atomic():
        row = get(workspace_id, integration_id)
        kind = row.kind
        settings_service.withdraw(
            workspace_id=workspace_id, integration_id=row.id, actor=_actor(user)
        )
        # Deliveries follow their letters: the ones of letters this administrator may not
        # read are reached as the system, after the authorisation as the administrator.
        with system_actor():
            deliveries.skip_waiting(row.id, deliveries.NO_LONGER_ALLOWED)
            Integration.objects.filter(id=row.id).delete()
        _audit(AuditCode.INTEGRATION_DELETED, workspace_id, actor, row, kind=kind)


def request_test(*, workspace_id: UUID, integration_id: UUID) -> None:
    """ "Verbinding testen": a `courier` job calls out; its code lands on the row."""
    row = get(workspace_id, integration_id)
    if not settings_service.consent_in_force(row):
        raise _error(ConsentRequiredError())
    if row.state == Integration.State.PAUSED:
        raise ApiError(
            409, "integration_paused", _("Deze koppeling is gestopt. Geef eerst opnieuw akkoord.")
        )
    # Late: the job module imports `deliveries`, which this module imports.
    from apps.integrations.jobs import check_integration

    check_integration.configure(lock=f"integration-test:{row.id}").defer(
        workspace_id=str(workspace_id), integration_id=str(row.id)
    )


__all__ = [
    "Listed",
    "Preview",
    "Saved",
    "create",
    "delete",
    "list_integrations",
    "notice",
    "preview",
    "renew_secret",
    "request_test",
    "sendable_kinds",
    "update",
]
