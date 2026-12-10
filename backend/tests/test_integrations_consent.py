"""Consent per address and write-only secrets of integrations (export-integration spec S 5.3,
S 5.4): `settings_service.configure` is the only writer, the history is append-only for the
application's role, and a secret opens only for its workspace, integration and address."""

import hashlib
import importlib
import logging
import re
from pathlib import Path

import pytest
from django.db import connection

from apps.common import crypto
from apps.integrations import settings_service
from apps.integrations.models import Integration, OutboundConsentEvent
from apps.integrations.settings_service import (
    Actor,
    ConsentRequiredError,
    IntegrationError,
    configure,
)
from apps.workspaces.context import workspace_context
from apps.workspaces.keys import workspace_key
from apps.workspaces.models import Workspace
from tests.members_support import admin_of

APPS = Path(__file__).resolve().parent.parent / "apps"
APP_ROLE = "brievie_app"
ADDRESS = "https://paperless.thuis.lan/"
TOKEN = "token-1"


def make(
    ws: Workspace,
    *,
    address: str = ADDRESS,
    secret: str | None = TOKEN,
    kind: str = Integration.Kind.PAPERLESS,
    consent: bool = True,
) -> Integration:
    admin = admin_of(ws)
    with workspace_context(ws.id, actor=admin.id):
        return configure(
            workspace_id=ws.id,
            kind=kind,
            name="Paperless thuis",
            address=address,
            secret=secret,
            actor=Actor(user_id=admin.id, label="Anne"),
            consent_address=address if consent else None,
        )


def events(ws: Workspace) -> list[OutboundConsentEvent]:
    with workspace_context(ws.id, actor=admin_of(ws).id):
        return list(OutboundConsentEvent.objects.order_by("created_at"))


def test_a_new_integration_needs_consent_for_its_address(ws_a: Workspace) -> None:
    with pytest.raises(ConsentRequiredError):
        make(ws_a, consent=False)
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id), pytest.raises(ConsentRequiredError):
        configure(
            workspace_id=ws_a.id,
            kind="paperless",
            name="Paperless",
            address=ADDRESS,
            secret="t",
            actor=Actor(user_id=admin.id),
            consent_address="https://paperless.thuis.lan/other",
        )
    with workspace_context(ws_a.id, actor=admin.id):
        assert not Integration.objects.exists()
    assert events(ws_a) == []


def test_consent_is_recorded_without_the_full_address(ws_a: Workspace) -> None:
    secret_path = "https://hooks.example.com/T000/B000/secret-part"
    row = make(ws_a, address=secret_path, kind=Integration.Kind.WEBHOOK)
    assert row.consented_address == secret_path
    assert settings_service.consent_in_force(row)
    assert row.owner_id == admin_of(ws_a).id
    [event] = events(ws_a)
    assert (event.granted, event.kind, event.host, event.port) == (
        True,
        "webhook",
        "hooks.example.com",
        443,
    )
    assert event.integration_id == row.id
    assert event.address_sha256 == hashlib.sha256(secret_path.encode()).hexdigest()
    assert event.notice_version == settings_service.NOTICE_VERSION
    assert event.actor_id == admin_of(ws_a).id
    stored = " ".join(str(v) for v in event.__dict__.values())
    assert "secret-part" not in stored


def test_the_same_address_asks_nothing_and_another_asks_again(ws_a: Workspace) -> None:
    row = make(ws_a)
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id):
        same = configure(
            workspace_id=ws_a.id,
            integration_id=row.id,
            kind="paperless",
            name="Andere naam",
            address=ADDRESS,
            secret=None,
            actor=Actor(user_id=admin.id),
        )
        assert same.name == "Andere naam"
        for other in (
            "https://paperless.thuis.lan:8443/",
            "https://paperless.thuis.lan/api",
            "https://other.thuis.lan/",
        ):
            with pytest.raises(ConsentRequiredError):
                configure(
                    workspace_id=ws_a.id,
                    integration_id=row.id,
                    kind="paperless",
                    name="P",
                    address=other,
                    secret="t",
                    actor=Actor(user_id=admin.id),
                )
    assert len(events(ws_a)) == 1


def test_a_changed_address_drops_the_secret(ws_a: Workspace) -> None:
    row = make(ws_a)
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id):
        assert settings_service.open_secret(row) == "token-1"
        moved = configure(
            workspace_id=ws_a.id,
            integration_id=row.id,
            kind="paperless",
            name="P",
            address="https://paperless2.thuis.lan/",
            secret=None,
            actor=Actor(user_id=admin.id),
            consent_address="https://paperless2.thuis.lan/",
        )
        assert moved.sealed_secret is None
        assert settings_service.open_secret(moved) is None
    assert [e.granted for e in events(ws_a)] == [True, True]


def test_a_secret_opens_only_for_its_workspace_integration_and_address(ws_a: Workspace) -> None:
    row = make(ws_a)
    with workspace_context(ws_a.id, actor=admin_of(ws_a).id):
        # Changed behind Brievie's back: the address in the table no longer matches the AAD.
        Integration.objects.filter(id=row.id).update(address="https://evil.example/")
        moved = Integration.objects.get(id=row.id)
        assert settings_service.open_secret(moved) is None
        sealed = bytes(row.sealed_secret or b"")
        key = workspace_key(ws_a.id)
        good = settings_service.secret_aad("paperless", ws_a.id, row.id, ADDRESS)
        assert crypto.open_sealed(key, sealed, aad=good) == b"token-1"
        for aad in (
            settings_service.secret_aad("webhook", ws_a.id, row.id, ADDRESS),
            settings_service.secret_aad("paperless", ws_a.id, ws_a.id, ADDRESS),
            settings_service.secret_aad("paperless", row.id, row.id, ADDRESS),
        ):
            with pytest.raises(crypto.DecryptionError):
                crypto.open_sealed(key, sealed, aad=aad)
    assert good.startswith(b"paperless-secret-v1|")


def test_withdraw_stops_the_consent_and_is_recorded(ws_a: Workspace) -> None:
    row = make(ws_a)
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id):
        assert settings_service.withdraw(
            workspace_id=ws_a.id, integration_id=row.id, actor=Actor(user_id=admin.id)
        )
        row.refresh_from_db()
        assert not settings_service.consent_in_force(row)
        assert not settings_service.withdraw(
            workspace_id=ws_a.id, integration_id=row.id, actor=Actor(user_id=admin.id)
        )
    assert [e.granted for e in events(ws_a)] == [True, False]


@pytest.mark.parametrize(
    ("address", "plain_http", "code"),
    [
        ("paperless.thuis.lan", False, "address_invalid"),
        ("https://user:pw@paperless.thuis.lan/", False, "address_invalid"),
        ("http://paperless.thuis.lan/", False, "address_refused"),
        ("https://2130706433/", False, "address_refused"),
    ],
)
def test_the_address_is_checked_before_anything_is_stored(
    ws_a: Workspace, address: str, plain_http: bool, code: str
) -> None:
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id):
        with pytest.raises(IntegrationError) as caught:
            configure(
                workspace_id=ws_a.id,
                kind="paperless",
                name="P",
                address=address,
                secret="t",
                plain_http=plain_http,
                actor=Actor(user_id=admin.id),
                consent_address=address,
            )
        assert caught.value.code == code
        assert not Integration.objects.exists()


def test_plain_http_needs_the_tick(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id):
        row = configure(
            workspace_id=ws_a.id,
            kind="paperless",
            name="P",
            address="http://paperless.thuis.lan:8000/",
            secret="t",
            plain_http=True,
            actor=Actor(user_id=admin.id),
            consent_address="http://paperless.thuis.lan:8000/",
        )
    assert row.plain_http


def test_the_name_is_masked_and_at_most_ten_integrations(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=admin.id):
        first = configure(
            workspace_id=ws_a.id,
            kind="webhook",
            name="Ticket 111222333",
            address="https://n8n.example.com/hook/0",
            secret=None,
            actor=Actor(user_id=admin.id),
            consent_address="https://n8n.example.com/hook/0",
        )
        assert "111222333" not in first.name
        for number in range(1, settings_service.MAX_INTEGRATIONS):
            address = f"https://n8n.example.com/hook/{number}"
            configure(
                workspace_id=ws_a.id,
                kind="webhook",
                name=f"Hook {number}",
                address=address,
                secret=None,
                actor=Actor(user_id=admin.id),
                consent_address=address,
            )
        with pytest.raises(IntegrationError) as caught:
            configure(
                workspace_id=ws_a.id,
                kind="webhook",
                name="Te veel",
                address="https://n8n.example.com/hook/x",
                secret=None,
                actor=Actor(user_id=admin.id),
                consent_address="https://n8n.example.com/hook/x",
            )
        assert caught.value.code == "integrations_max"


def test_an_integration_is_seen_only_in_its_own_workspace(ws_a: Workspace, ws_b: Workspace) -> None:
    make(ws_a)
    with workspace_context(ws_b.id, actor=admin_of(ws_b).id):
        assert not Integration.objects.exists()
        assert not OutboundConsentEvent.objects.exists()


# --- the only writer ---------------------------------------------------------------------

# Writing the consent: the field and the history, outside migrations and the models.
_WRITES = re.compile(r"consented_address\s*=|OutboundConsentEvent\.objects\.(create|bulk_create)")


def test_settings_service_is_the_only_writer_of_the_consent() -> None:
    writers = set()
    for path in sorted(APPS.rglob("*.py")):
        relative = str(path.relative_to(APPS.parent))
        if "/migrations/" in relative or relative == "apps/integrations/models.py":
            continue
        if _WRITES.search(path.read_text()):
            writers.add(relative)
    assert writers == {"apps/integrations/settings_service.py"}


# --- append-only for the application's role ---------------------------------------------

TABLE = "integrations_outboundconsentevent"


def has_table_privilege(privilege: str) -> bool:
    with connection.cursor() as c:
        c.execute("SELECT has_table_privilege(%s, %s, %s)", [APP_ROLE, TABLE, privilege])
        row = c.fetchone()
    assert row is not None
    return bool(row[0])


def test_the_app_role_may_add_and_read_consent_but_not_change_it() -> None:
    assert has_table_privilege("SELECT")
    assert has_table_privilege("INSERT")
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not has_table_privilege(privilege), privilege


def test_the_migration_revokes_what_default_privileges_grant() -> None:
    """Production's default privileges give the app role UPDATE and DELETE on every new
    table; grant them here as production would, run the migration's statement again: it
    must take them away."""
    migration = importlib.import_module("apps.integrations.migrations.0001_initial")
    with connection.cursor() as c:
        c.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON "{TABLE}" TO {APP_ROLE}')
        assert has_table_privilege("UPDATE")
        c.execute(migration.APPEND_ONLY)
    for privilege in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not has_table_privilege(privilege), privilege


def test_the_consent_history_has_no_foreign_key_but_its_workspace() -> None:
    """A delete elsewhere (an integration, a user) would have to change the history, which
    the app role may not: only the workspace, as the AI consent history."""
    with connection.cursor() as c:
        c.execute(
            "SELECT confrelid::regclass::text FROM pg_constraint"
            " WHERE contype = 'f' AND conrelid = %s::regclass",
            [TABLE],
        )
        assert [row[0] for row in c.fetchall()] == ["workspaces_workspace"]


def test_no_secret_leaves(ws_a: Workspace, caplog: pytest.LogCaptureFixture) -> None:
    """The review's case 4 for this slice (no endpoint yet): the secret is in no log line,
    no stored field in the clear and no consent row; the address's path is in no row either."""
    address = "https://paperless.thuis.lan/api/?token=pad-geheim"
    with caplog.at_level(logging.DEBUG):
        integration = make(ws_a, address=address)
    assert TOKEN not in caplog.text
    assert "pad-geheim" not in caplog.text
    assert integration.sealed_secret is not None
    assert TOKEN.encode() not in bytes(integration.sealed_secret)
    stored = [
        str(getattr(integration, field.attname))
        for field in Integration._meta.concrete_fields
        if field.attname != "sealed_secret"
    ]
    assert not any(TOKEN in value for value in stored)
    assert TOKEN not in repr(integration)
    for event in events(ws_a):
        values = [
            str(getattr(event, f.attname)) for f in OutboundConsentEvent._meta.concrete_fields
        ]
        assert not any(TOKEN in value or "pad-geheim" in value for value in values)
