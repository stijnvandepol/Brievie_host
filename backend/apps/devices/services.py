import hashlib
import hmac
import json
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlencode
from uuid import UUID, uuid4

from django.conf import settings
from django.db import DatabaseError, transaction
from django.db.models import QuerySet, Subquery
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.access.services import server_addresses
from apps.accounts.authority import account_authority
from apps.accounts.models import AccountNotice, User, UserSession
from apps.accounts.notices import notify
from apps.accounts.second_factor_policy import (
    admin_rule_applies,
    check_admin_power,
    check_power_over,
    has_factor,
    must_set_up_first,
)
from apps.accounts.services import current_user
from apps.accounts.sessions import recently_authenticated, session_passed_second_factor
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, actor_from_request, record
from apps.common.alphabet import CODE_ALPHABET
from apps.common.crypto import DecryptionError
from apps.common.errors import ApiError
from apps.devices import pki
from apps.devices.models import Device, PairingChallenge, PairingCode, TokenExpiryStart
from apps.devices.proof import (
    derive_proof_key,
    normalise_code,
    open_proof_key,
    pairing_proof,
    seal_proof_key,
    trust_bindings,
)

logger = logging.getLogger(__name__)

CODE_LENGTH = 8
CODE_VALIDITY = timedelta(minutes=10)
LAST_SEEN_INTERVAL = timedelta(minutes=1)
# A token stops this long after the device's last use (D 7.1).
TOKEN_IDLE_LIMIT = timedelta(days=180)
# The app sends its version in this header (D 7.1); a 1c app sends none.
APP_VERSION_HEADER = "X-Brievie-App-Version"
APP_VERSION_INTERVAL = timedelta(hours=24)
_APP_VERSION = re.compile(r"[0-9A-Za-z.+()\- ]{1,50}")
CHALLENGE_VALIDITY = timedelta(minutes=5)
# After this many wrong proofs the code is burned, for the QR path as well.
MAX_FAILED_PROOFS = 5
# Compared against when there is no usable code, so that path does the same work.
_NO_KEY = bytes(32)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def clean_app_version(raw: str) -> str:
    """The app version as reported, trimmed; "" when it is not a plain version string."""
    value = raw.strip()
    return value if _APP_VERSION.fullmatch(value) else ""


def create_pairing_code(
    user: User, *, paired_via: str = UserSession.Method.PASSWORD
) -> tuple[PairingCode, str]:
    """A new code for `user`, shown as XXXX-XXXX; their older unused codes stop working.

    `paired_via` is the sign-in method of the web session that asked for it.
    """
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    pairing_id = uuid4()
    # Slow on purpose (key stretching); outside the transaction.
    sealed_key = seal_proof_key(derive_proof_key(code, pairing_id), pairing_id)
    now = timezone.now()
    with transaction.atomic():
        _forget_expired_proof_keys(now)
        PairingCode.objects.filter(user=user, used_at__isnull=True).delete()
        pairing_code = PairingCode.objects.create(
            id=pairing_id,
            user=user,
            code_hash=sha256_hex(code),
            expires_at=now + CODE_VALIDITY,
            paired_via=paired_via,
            proof_key_sealed=sealed_key,
        )
    return pairing_code, format_code(code)


@dataclass(frozen=True)
class IssuedPairingCode:
    code: str
    expires_at: datetime
    qr_payload: str
    server_link: str


def issue_pairing_code(request: HttpRequest) -> IssuedPairingCode:
    """A new pairing code for the signed-in caller, with the QR payload that carries it
    and the link (without the code) that opens the app.

    Only a session that signed in or typed the password again within the last minutes
    (`recently_authenticated`): a browser left open must not become a phone that keeps
    access after the owner changes the password. With two-step verification on, only a
    session that passed the code (at sign-in or when typing the password again).
    """
    user = current_user(request)
    if not recently_authenticated(request):
        raise ApiError(
            403,
            "reauthentication_required",
            _("Vul eerst je wachtwoord opnieuw in."),
        )
    # A device token is a second factor of its own (two-step sign-in, S 8): getting one is
    # not easier than signing in, so with two-step verification on, only a session that
    # passed the code may make a pairing code.
    if must_set_up_first(user, now=timezone.now()):
        raise ApiError(
            403,
            "second_factor_required",
            _("Stel eerst tweestapsverificatie in op de webinterface."),
        )
    if admin_rule_applies(user):
        # A server admin's phone: a factor at least a day old and a session that typed its
        # code, as for the master key (review M-d of PR #145).
        # The server's own setup session counts at once (re-review 2 R2-M6).
        check_admin_power(user, session_key=request.session.session_key, first_setup_counts=True)
    elif has_factor(user) and not session_passed_second_factor(request):
        raise ApiError(
            403,
            "second_factor_session_required",
            _("Log opnieuw in met je code om dit te doen."),
        )
    method = (
        UserSession.objects.filter(session_key=request.session.session_key)
        .values_list("method", flat=True)
        .first()
    )
    pairing_code, code = create_pairing_code(user, paired_via=method or UserSession.Method.PASSWORD)
    return IssuedPairingCode(
        code=code,
        expires_at=pairing_code.expires_at,
        qr_payload=qr_payload(code),
        server_link=server_link(pairing_code.id),
    )


def qr_payload(code: str) -> str:
    """What the QR code holds: a JSON string the app parses (version 1).

    `ca_sha256` pins Caddy's private root; it is null when there is none (yet).
    """
    payload: dict[str, object] = {
        "v": 1,
        "urls": list(settings.BRIEVIE_PUBLIC_URLS),
        "code": code,
        "ca_sha256": pki.ca_certificate_sha256(),
    }
    # Additive (security review of PR #53, point 5): which of `urls` carry a public
    # certificate, from the admin's own screen. Only when there are any, so the QR of a
    # home installation stays exactly as it was.
    public = server_addresses().public_urls
    if public:
        payload["public_urls"] = public
    return json.dumps(payload, separators=(",", ":"))


def server_link(pairing_id: UUID) -> str:
    """The `brievie://server#…` link that opens the app (D 6.2, D 20).

    It carries no secret: the server's addresses, its CA pin (left out without a private
    CA) and the id of the pairing code, which identifies the code for a proof but does
    not redeem it. Values in the fragment are form-encoded.
    """
    fields: list[tuple[str, str]] = [("v", "1")]
    fields += [("url", url) for url in settings.BRIEVIE_PUBLIC_URLS]
    pin = pki.ca_certificate_sha256()
    if pin is not None:
        fields.append(("ca_sha256", pin))
    fields.append(("pairing", str(pairing_id)))
    return "brievie://server#" + urlencode(fields)


def pair_device(
    *, code: str, device_name: str, app_version: str = "", client_ip: str | None = None
) -> tuple[Device, str]:
    """Exchange a valid, unused code for a device and its bearer token (shown once).

    The code is looked up by its hash, so the database compares hashes, never the
    code itself; the final comparison is constant-time as well.
    """
    name = device_name.strip()
    if not name:
        raise ApiError(422, "validation_error", _("Geef het apparaat een naam."))
    code_hash = sha256_hex(normalise_code(code))
    with transaction.atomic():
        pairing_code = (
            PairingCode.objects.select_for_update()
            .select_related("user")
            .filter(code_hash=code_hash, used_at__isnull=True, expires_at__gt=timezone.now())
            .first()
        )
        if (
            pairing_code is None
            or not hmac.compare_digest(pairing_code.code_hash, code_hash)
            or not pairing_code.user.is_active
        ):
            raise ApiError(
                400,
                "pairing_code_invalid",
                _("Deze koppelcode klopt niet of is verlopen. Maak een nieuwe code aan."),
            )
        return _create_device(
            pairing_code, name=name, app_version=app_version, client_ip=client_ip, via="code"
        )


def _create_device(
    pairing_code: PairingCode, *, name: str, app_version: str, client_ip: str | None, via: str
) -> tuple[Device, str]:
    """Use up `pairing_code` (locked by the caller, inside its transaction) and create the
    device with a new bearer token; log it as `device_paired` with `via`."""
    now = timezone.now()
    pairing_code.used_at = now
    pairing_code.proof_key_sealed = None
    pairing_code.save(update_fields=["used_at", "proof_key_sealed", "updated_at"])
    token = secrets.token_urlsafe(32)
    version = clean_app_version(app_version)
    device = Device.objects.create(
        user=pairing_code.user,
        name=name,
        token_hash=sha256_hex(token),
        app_version=version,
        app_version_at=now if version else None,
        paired_via=pairing_code.paired_via,
    )
    record(
        AuditCode.DEVICE_PAIRED,
        actor=AuditActor.for_user(pairing_code.user, client_ip=client_ip),
        target=AuditTarget(kind=TargetKind.DEVICE, id=device.id, name=device.name),
        values={"via": via},
    )
    # The owner learns of every new device, also one paired from a browser they left open.
    notify(
        pairing_code.user,
        AccountNotice.Code.DEVICE_PAIRED,
        actor_name=pairing_code.user.name,
        values={"device": device.name},
    )
    return device, token


def create_pairing_challenge() -> PairingChallenge:
    """A new one-time nonce for a pairing proof, valid for five minutes. Expired
    challenges and the keys of expired codes are cleared first."""
    now = timezone.now()
    with transaction.atomic():
        _forget_expired_challenges(now)
        _forget_expired_proof_keys(now)
        return PairingChallenge.objects.create(
            nonce=secrets.token_urlsafe(32), expires_at=now + CHALLENGE_VALIDITY
        )


def forget_expired_pairing_material() -> None:
    """For the periodic job: what `create_pairing_challenge` clears, also when nobody asks
    for a code or a challenge."""
    now = timezone.now()
    with transaction.atomic():
        _forget_expired_challenges(now)
        _forget_expired_proof_keys(now)


def _forget_expired_challenges(now: datetime) -> None:
    PairingChallenge.objects.filter(expires_at__lt=now).delete()


def _forget_expired_proof_keys(now: datetime) -> None:
    PairingCode.objects.filter(expires_at__lte=now, proof_key_sealed__isnull=False).update(
        proof_key_sealed=None
    )


def pair_device_with_proof(
    *,
    pairing_id: UUID,
    nonce: str,
    proof: str,
    device_name: str,
    app_version: str = "",
    client_ip: str | None = None,
) -> tuple[Device, str]:
    """Pair from a link (D 6.2): the app proves it knows the code, bound to the CA or host
    it connected to, without sending the code.

    The nonce is used up first, in a block that stays written when the answer is an
    error. An unknown, expired, used, burned or keyless code answers exactly like a
    wrong proof for a live one (same status and body); only a live code counts the
    wrong proof, and its fifth burns it for the QR path too.
    """
    name = device_name.strip()
    if not name:
        raise ApiError(422, "validation_error", _("Geef het apparaat een naam."))
    now = timezone.now()
    with transaction.atomic():
        challenge = PairingChallenge.objects.select_for_update().filter(nonce=nonce).first()
        challenge_valid = (
            challenge is not None and challenge.used_at is None and challenge.expires_at > now
        )
        if challenge is not None and challenge_valid:
            challenge.used_at = now
            challenge.save(update_fields=["used_at", "updated_at"])
    if challenge is None or not challenge_valid:
        raise ApiError(
            400,
            "pairing_challenge_invalid",
            _("Het koppelen duurde te lang. Probeer het opnieuw."),
        )
    with transaction.atomic():
        pairing_code = (
            PairingCode.objects.select_for_update()
            .select_related("user")
            .filter(
                id=pairing_id,
                used_at__isnull=True,
                expires_at__gt=now,
                proof_key_sealed__isnull=False,
                user__is_active=True,
            )
            .first()
        )
        matches = _proof_matches(pairing_code, nonce=challenge.nonce, proof=proof)
        if pairing_code is not None and matches:
            return _create_device(
                pairing_code, name=name, app_version=app_version, client_ip=client_ip, via="proof"
            )
        if pairing_code is not None:
            _count_failed_proof(pairing_code, now)
    raise ApiError(
        400,
        "pairing_code_invalid",
        _("Deze koppelcode klopt niet of is verlopen. Maak een nieuwe code aan."),
    )


def _proof_matches(pairing_code: PairingCode | None, *, nonce: str, proof: str) -> bool:
    """Whether `proof` is this code's proof for `nonce` and one of the server's trust
    bindings. Every candidate is compared in constant time, also after a match, and
    without a usable code the same comparisons run against a dummy key."""
    key = _NO_KEY
    if pairing_code is not None and pairing_code.proof_key_sealed is not None:
        try:
            key = open_proof_key(bytes(pairing_code.proof_key_sealed), pairing_code.id)
        except DecryptionError:
            # Another master key since the code was made; the code cannot pair by proof.
            logger.warning("A pairing code's proof key could not be opened")
            pairing_code = None
    given = proof.encode("utf-8")
    matched = False
    for binding in sorted(trust_bindings()):
        expected = pairing_proof(key, nonce=nonce, trust_binding=binding).encode("ascii")
        matched |= hmac.compare_digest(expected, given)
    return matched and pairing_code is not None


def _count_failed_proof(pairing_code: PairingCode, now: datetime) -> None:
    pairing_code.failed_proofs += 1
    fields = ["failed_proofs", "updated_at"]
    if pairing_code.failed_proofs >= MAX_FAILED_PROOFS:
        pairing_code.used_at = now
        pairing_code.proof_key_sealed = None
        fields += ["used_at", "proof_key_sealed"]
    pairing_code.save(update_fields=fields)


def token_expired(device: Device, *, baseline: datetime | None, now: datetime) -> bool:
    """Whether the device has been idle for `TOKEN_IDLE_LIMIT`.

    Idle time counts from the later of the device's last use (its pairing when it was
    never used) and `baseline`, the moment the update that introduced expiry was
    installed, so no phone stops working on the day of the update.
    """
    reference = device.last_seen_at or device.created_at
    if baseline is not None and baseline > reference:
        reference = baseline
    return now - reference >= TOKEN_IDLE_LIMIT


def _devices_with_baseline() -> QuerySet[Device]:
    start = TokenExpiryStart.objects.order_by("started_at").values("started_at")[:1]
    return Device.objects.annotate(expiry_baseline=Subquery(start))


def _baseline_of(device: Device) -> datetime | None:
    baseline: datetime | None = getattr(device, "expiry_baseline", None)
    return baseline


def expire_device(device: Device, *, now: datetime) -> bool:
    """Revoke `device` because it was idle too long; True when this call did it.

    The update is conditional on the device still being active, so two requests that
    find the same expiry at once write one `revoked_at` and one `device_expired` row;
    the second waits for the first and updates nothing. A database error here is logged
    (no token, no hash) and leaves the device as it was: the caller answers 401 anyway
    and the next request tries again.
    """
    try:
        with transaction.atomic():
            revoked = Device.objects.filter(pk=device.pk, revoked_at__isnull=True).update(
                revoked_at=now
            )
            if revoked == 1:
                record(
                    AuditCode.DEVICE_EXPIRED,
                    actor=AuditActor.system(),
                    target=AuditTarget(kind=TargetKind.DEVICE, id=device.id, name=device.name),
                )
            return revoked == 1
    except DatabaseError:
        logger.warning("Could not record the expiry of device %s", device.id)
        return False


def device_for_token(token: str, *, app_version: str = "") -> Device | None:
    """The active device of an active user that holds this bearer token, if any.

    A device idle for `TOKEN_IDLE_LIMIT` is revoked here and answers like a revoked one
    (None). `last_seen_at` is written at most once a minute and the reported app version
    at most once a day (D 7.1), in one update when both are due.
    """
    device = (
        _devices_with_baseline()
        .select_related("user")
        .filter(token_hash=sha256_hex(token), revoked_at__isnull=True, user__is_active=True)
        .first()
    )
    if device is None:
        return None
    now = timezone.now()
    if token_expired(device, baseline=_baseline_of(device), now=now):
        expire_device(device, now=now)
        return None
    changes: dict[str, datetime | str] = {}
    if device.last_seen_at is None or now - device.last_seen_at >= LAST_SEEN_INTERVAL:
        changes["last_seen_at"] = now
    version = clean_app_version(app_version)
    if (
        version
        and version != device.app_version
        and (device.app_version_at is None or now - device.app_version_at >= APP_VERSION_INTERVAL)
    ):
        changes["app_version"] = version
        changes["app_version_at"] = now
    if changes:
        with transaction.atomic():
            Device.objects.filter(pk=device.pk).update(**changes)
        for field, value in changes.items():
            setattr(device, field, value)
    return device


def list_devices(user: User) -> list[Device]:
    """The user's active devices, oldest first; a device idle for too long is left out."""
    now = timezone.now()
    devices = _devices_with_baseline().filter(user=user, revoked_at__isnull=True)
    return [
        device
        for device in devices.order_by("created_at")
        if not token_expired(device, baseline=_baseline_of(device), now=now)
    ]


def revoke_own_device(request: HttpRequest, device_id: UUID) -> None:
    """Revoke one of the caller's own devices (`revokeDevice`). A server admin needs the
    conditions of `check_admin_power` for it, except a phone that signs itself off:
    otherwise a fresh session with only the password and an own factor unpairs the owner's
    phones, the one channel that shows them the warning (`UserOut.security_alert`;
    re-review 2 R2-I2 of PR #145)."""
    user = current_user(request)
    calling = getattr(request, "device", None)
    itself = isinstance(calling, Device) and calling.id == device_id
    if admin_rule_applies(user) and not itself:
        check_admin_power(user, session_key=request.session.session_key)
    revoke_device(user, device_id, actor=actor_from_request(request))


def revoke_device(user: User, device_id: UUID, *, actor: AuditActor) -> None:
    """Revoke `user`'s device and log `device_revoked` with `actor`; 404 when there is no
    such active device."""
    with transaction.atomic():
        device = (
            Device.objects.select_for_update()
            .filter(id=device_id, user=user, revoked_at__isnull=True)
            .first()
        )
        if device is None:
            raise ApiError(404, "device_not_found", _("We kunnen dit apparaat niet vinden."))
        device.revoked_at = timezone.now()
        device.save(update_fields=["revoked_at", "updated_at"])
        record(
            AuditCode.DEVICE_REVOKED,
            actor=actor,
            target=AuditTarget(kind=TargetKind.DEVICE, id=device.id, name=device.name),
        )


def list_user_devices(request: HttpRequest, *, target_id: UUID) -> list[Device]:
    """The active devices of another person's account, for whoever may act on it."""
    return list_devices(account_authority(current_user(request), target_id).target)


def revoke_user_device(request: HttpRequest, *, target_id: UUID, device_id: UUID) -> None:
    """Revoke a device of another person's account. `revoke_device` writes the server log
    row; the account's only workspace gets its own row, and the member a notice. A device
    of another account answers 404 `device_not_found` like an unknown one."""
    actor = current_user(request)
    with transaction.atomic():
        authority = account_authority(actor, target_id)
        target = authority.target
        check_power_over(actor.id, target, session_key=request.session.session_key)
        device = Device.objects.filter(id=device_id, user=target, revoked_at__isnull=True).first()
        if device is None:
            raise ApiError(404, "device_not_found", _("We kunnen dit apparaat niet vinden."))
        audit_actor = actor_from_request(request)
        revoke_device(target, device_id, actor=audit_actor)
        if authority.workspace_id is not None:
            record(
                AuditCode.DEVICE_REVOKED,
                actor=audit_actor,
                target=AuditTarget(kind=TargetKind.DEVICE, id=device.id, name=device.name),
                workspace_id=authority.workspace_id,
            )
        notify(
            target,
            AccountNotice.Code.DEVICE_REVOKED,
            actor_name=actor.name,
            values={"device": device.name},
        )


def ca_certificate_pem() -> str:
    pem = pki.load_ca_certificate_pem()
    if pem is None:
        raise ApiError(404, "no_private_ca", _("Deze server gebruikt geen eigen certificaat."))
    return pem
