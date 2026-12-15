"""The webhook sender (export-integration spec S 7.3): the signature vector, the body and its
headers, the time window, and any 2xx as success."""

import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID

import pytest
from django.test import override_settings

from apps.common import outbound
from apps.integrations import deliveries, webhook
from apps.integrations.deliveries import Prepared
from apps.integrations.models import Integration

SECRET = "whsec-test-geheim"
# printf '1765271700.{"version":1}' | openssl dgst -sha256 -hmac whsec-test-geheim
VECTOR = "498174e0374e74e51d73c216fd0c7d48deb52369dc9a6edea21f90c7051db941"
WORKSPACE = UUID("11111111-1111-4111-8111-111111111111")
LETTER = UUID("22222222-2222-4222-8222-222222222222")
DELIVERY = UUID("33333333-3333-4333-8333-333333333333")
NOW = 1765271700


def test_the_signature_matches_the_published_vector() -> None:
    assert webhook.signature(SECRET, NOW, b'{"version":1}') == f"t={NOW},v1={VECTOR}"


def test_verify_takes_the_exact_body_the_time_window_and_the_secret() -> None:
    body = b'{"version":1}'
    header = webhook.signature(SECRET, NOW, body)
    assert webhook.verify(SECRET, header, body, now=NOW + 299)
    assert not webhook.verify(SECRET, header, body, now=NOW + 301)
    assert not webhook.verify(SECRET, header, body, now=NOW - 301)
    assert not webhook.verify(SECRET, header, b'{"version": 1}', now=NOW)
    assert not webhook.verify("ander", header, body, now=NOW)
    assert not webhook.verify(SECRET, "v1=" + VECTOR, body, now=NOW)
    assert not webhook.verify(SECRET, f"t={NOW}", body, now=NOW)


@override_settings(
    BRIEVIE_PUBLIC_URLS=["https://brievie.kantoor.lan:8443"],
    BRIEVIE_PUBLIC_WEB=False,
    BRIEVIE_PUBLIC_CERTIFICATE_URLS=[],
)
def test_the_body_holds_ids_a_link_and_the_time_only() -> None:
    sent = webhook.body(
        event="letter",
        delivery_id=DELIVERY,
        workspace_id=WORKSPACE,
        document_id=LETTER,
        sent_at=datetime.fromtimestamp(NOW, tz=UTC),
    )
    assert json.loads(sent) == {
        "version": 1,
        "event": "letter",
        "delivery": str(DELIVERY),
        "workspace": str(WORKSPACE),
        "letter": str(LETTER),
        "link": f"https://brievie.kantoor.lan:8443/w/{WORKSPACE}/post/{LETTER}",
        "sent_at": "2025-12-09T09:15:00+00:00",
    }
    # Compact and in a fixed order: the signed bytes are the sent bytes.
    assert sent.startswith(b'{"version":1,"event":"letter","delivery":')


@override_settings(
    BRIEVIE_PUBLIC_URLS=[], BRIEVIE_HOSTNAME="brievie.thuis.lan", BRIEVIE_HTTPS_PORT=8443
)
def test_without_listed_addresses_the_link_takes_the_home_name_and_port() -> None:
    assert webhook.letter_link(WORKSPACE, LETTER) == (
        f"https://brievie.thuis.lan:8443/w/{WORKSPACE}/post/{LETTER}"
    )


class Caller:
    """`outbound.call` as a fake: records what it was asked and answers `code`."""

    def __init__(self, code: str = "") -> None:
        self.code = code
        self.calls: list[tuple[str, str, Mapping[str, str], bytes, bool, str]] = []

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes = b"",
        allow_plain_http: bool = False,
        ca_pem: str = "",
    ) -> outbound.Answer:
        self.calls.append((method, url, dict(headers or {}), body, allow_plain_http, ca_pem))
        return outbound.Answer(self.code, 200 if not self.code else 500)


def _post(caller: Caller, *, document_id: UUID | None = LETTER) -> str:
    return webhook.post(
        address="https://n8n.kantoor.lan/webhook/brievie",
        secret=SECRET,
        event="letter" if document_id else "test",
        delivery_id=DELIVERY,
        workspace_id=WORKSPACE,
        document_id=document_id,
        plain_http=False,
        ca_pem="",
        caller=caller,
        clock=lambda: float(NOW),
    )


def test_a_post_is_signed_over_the_body_it_sends_with_the_delivery_id() -> None:
    caller = Caller()
    assert _post(caller) == ""
    [(method, url, headers, body, plain, ca)] = caller.calls
    assert (method, url, plain, ca) == (
        "POST",
        "https://n8n.kantoor.lan/webhook/brievie",
        False,
        "",
    )
    assert headers["Content-Type"] == "application/json"
    assert headers["Brievie-Delivery"] == str(DELIVERY)
    assert webhook.verify(SECRET, headers["Brievie-Signature"], body, now=NOW)
    assert headers["Brievie-Signature"].startswith(f"t={NOW},v1=")
    # The secret itself never travels.
    assert SECRET not in json.dumps(headers)
    assert SECRET.encode() not in body


def test_a_test_event_carries_no_letter_and_no_link() -> None:
    caller = Caller()
    _post(caller, document_id=None)
    sent = json.loads(caller.calls[0][3])
    assert sent["event"] == "test"
    assert "letter" not in sent
    assert "link" not in sent


@pytest.mark.parametrize("code", ["server_error", "unauthorized", "redirected", "timeout"])
def test_the_guards_code_is_the_outcome(code: str) -> None:
    assert _post(Caller(code)) == code


def test_the_sender_needs_a_secret() -> None:
    prepared = Prepared(
        delivery_id=DELIVERY,
        workspace_id=WORKSPACE,
        document_id=LETTER,
        kind="webhook",
        integration_id=uuid.uuid4(),
        origin="rule",
        address="https://n8n.kantoor.lan/",
        plain_http=False,
        ca_pem="",
        runs_as=uuid.uuid4(),
        attempts=1,
        secret="",
    )
    assert webhook.send(prepared).code == "secret_missing"


def test_the_webhook_sender_is_registered_in_every_process() -> None:
    assert deliveries.SENDERS[Integration.Kind.WEBHOOK] is webhook.send
    # Paperless joins with slice 5: until then it cannot be added.
    assert Integration.Kind.PAPERLESS not in deliveries.SENDERS
