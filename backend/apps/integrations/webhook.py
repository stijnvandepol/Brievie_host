"""The webhook sender (export-integration spec S 7.3): ids and a link, signed, never content.

`POST <address>` with a JSON body of ids, a link to the letter and the time, and two
headers: `Brievie-Delivery` (the delivery's id, the same on every retry, so a receiver
drops a repeat, also one after a kill mid-call) and `Brievie-Signature`
(`t=<unix seconds>,v1=<hex HMAC-SHA256(secret, "<t>.<body>")>`). The key of the HMAC is
the secret exactly as Brievie showed it, as UTF-8 bytes; the message is the timestamp, a
dot and the exact bytes of the body that was sent. Any 2xx is success.

No sender, type, deadline, person or department goes (B3): a receiver routes by the rule
that fired it (one rule per department). The link opens only for a signed-in member who
may read the letter.
"""

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from django.conf import settings

from apps.common import outbound
from apps.common.links import web_urls
from apps.integrations.deliveries import SECRET_MISSING, Outcome, Prepared

VERSION: Final = 1
EVENT_LETTER: Final = "letter"
# "Verbinding testen": a signed body with no letter and no link.
EVENT_TEST: Final = "test"
DELIVERY_HEADER: Final = "Brievie-Delivery"
SIGNATURE_HEADER: Final = "Brievie-Signature"
# The receiver checks the signature's time within this many seconds (S 7.3).
WINDOW_SECONDS: Final = 300

type Caller = Callable[..., outbound.Answer]


def signature(secret: str, timestamp: int, body: bytes) -> str:
    """The `Brievie-Signature` value for `body` sent at `timestamp`."""
    message = str(timestamp).encode() + b"." + body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def verify(secret: str, header: str, body: bytes, *, now: int) -> bool:
    """What a receiver does (and the SELFHOST example): the signature over the exact body,
    compared in constant time, and its time within `WINDOW_SECONDS`."""
    parts = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    stamp, given = parts.get("t", ""), parts.get("v1", "")
    if not stamp.isdigit() or not given:
        return False
    if abs(now - int(stamp)) > WINDOW_SECONDS:
        return False
    expected = signature(secret, int(stamp), body).split("v1=", 1)[1]
    return hmac.compare_digest(expected, given)


def web_base() -> str:
    """Where a member opens a letter: the first address where the web interface answers,
    else the home name and port; "" without either (the link is then a path)."""
    urls = web_urls()
    if urls:
        return urls[0].rstrip("/")
    hostname: str = settings.BRIEVIE_HOSTNAME
    if hostname:
        port: int = settings.BRIEVIE_HTTPS_PORT
        return f"https://{hostname}" if port == 443 else f"https://{hostname}:{port}"
    return ""


def letter_link(workspace_id: UUID, document_id: UUID) -> str:
    """The letter's page in the web interface (`web/src/routes/document.tsx`)."""
    return f"{web_base()}/w/{workspace_id}/post/{document_id}"


def body(
    *,
    event: str,
    delivery_id: UUID,
    workspace_id: UUID,
    document_id: UUID | None,
    sent_at: datetime,
) -> bytes:
    """The JSON body, compact and in a fixed key order: what is signed is what is sent."""
    data: dict[str, object] = {
        "version": VERSION,
        "event": event,
        "delivery": str(delivery_id),
        "workspace": str(workspace_id),
    }
    if document_id is not None:
        data["letter"] = str(document_id)
        data["link"] = letter_link(workspace_id, document_id)
    data["sent_at"] = sent_at.isoformat(timespec="seconds")
    return json.dumps(data, separators=(",", ":")).encode()


def headers(secret: str, delivery_id: UUID, payload: bytes, *, timestamp: int) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "User-Agent": "Brievie",
        DELIVERY_HEADER: str(delivery_id),
        SIGNATURE_HEADER: signature(secret, timestamp, payload),
    }


def post(
    *,
    address: str,
    secret: str,
    event: str,
    delivery_id: UUID,
    workspace_id: UUID,
    document_id: UUID | None,
    plain_http: bool,
    ca_pem: str,
    caller: Caller = outbound.call,
    clock: Callable[[], float] = time.time,
) -> str:
    """One signed POST through the guard; the failure code ("" for any 2xx). The answer's
    body is never read past the guard's cap, never stored or logged."""
    timestamp = int(clock())
    payload = body(
        event=event,
        delivery_id=delivery_id,
        workspace_id=workspace_id,
        document_id=document_id,
        sent_at=datetime.fromtimestamp(timestamp, tz=UTC),
    )
    answer = caller(
        "POST",
        address,
        headers=headers(secret, delivery_id, payload, timestamp=timestamp),
        body=payload,
        allow_plain_http=plain_http,
        ca_pem=ca_pem,
    )
    return answer.code


def send(prepared: Prepared) -> Outcome:
    """The `webhook` sender of the outbox (`deliveries.SENDERS`). Never unsigned: a webhook
    without a secret that opens gives up."""
    if not prepared.secret:
        return Outcome(SECRET_MISSING)
    return Outcome(
        post(
            address=prepared.address,
            secret=prepared.secret,
            event=EVENT_LETTER,
            delivery_id=prepared.delivery_id,
            workspace_id=prepared.workspace_id,
            document_id=prepared.document_id,
            plain_http=prepared.plain_http,
            ca_pem=prepared.ca_pem,
        )
    )


def send_test(
    *, address: str, secret: str, workspace_id: UUID, plain_http: bool, ca_pem: str
) -> str:
    """ "Verbinding testen": a signed `test` event with a fresh id; the failure code."""
    return post(
        address=address,
        secret=secret,
        event=EVENT_TEST,
        delivery_id=uuid.uuid4(),
        workspace_id=workspace_id,
        document_id=None,
        plain_http=plain_http,
        ca_pem=ca_pem,
    )


__all__ = [
    "DELIVERY_HEADER",
    "SIGNATURE_HEADER",
    "WINDOW_SECONDS",
    "body",
    "letter_link",
    "send",
    "send_test",
    "signature",
    "verify",
]
