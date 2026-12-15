"""'Namens' in the history (spec 2026-12-09 S 4.4, plan Task 13): a write a member makes on a
letter that a grant opened for them is recorded with the person ("Hans namens Piet"). The
actor stays the member; `on_behalf_of` is a mention, never an actor, an audit value or a
right. In `office()` (E off, D on, A off) Piet lets Hans (HR) help with his post."""

import ast
from datetime import timedelta
from pathlib import Path
from typing import Final

from django.conf import settings
from django.db import connection
from django.test import Client
from django.utils import timezone

from apps.audit.models import WorkspaceAuditEvent
from apps.documents import visibility
from apps.documents.models import Document, DocumentAddressee, DocumentEvent
from apps.people.models import PostGrant
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from tests.post_grants_support import expire_raw, grant_raw
from tests.visibility_support import Office, as_actor, office

JSON: Final = "application/json"
APPS: Final = Path(settings.BASE_DIR) / "apps"


def _client(user: object) -> Client:
    client = Client()
    client.force_login(user)  # type: ignore[arg-type]
    return client


def _helps(o: Office, person: str = "Piet") -> PostGrant:
    return grant_raw(
        o,
        person=o.persons[person],
        grantee=o.hr,
        level=PostGrant.Level.HANDLE,
        ends_at=timezone.now() + timedelta(days=14),
    )


def _labels(o: Office, user: object, letter: Document) -> None:
    response = _client(user).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content


def _newest(o: Office, letter: Document, kind: str) -> DocumentEvent:
    with as_actor(o.workspace, SYSTEM):
        event = (
            DocumentEvent.objects.filter(document=letter, kind=kind)
            .order_by("-created_at", "-id")
            .first()
        )
    assert event is not None
    return event


def test_write_through_grant_sets_on_behalf_of() -> None:
    o = office()
    _helps(o)
    letter = o.letters["own_piet"]
    _labels(o, o.hr, letter)
    event = _newest(o, letter, DocumentEvent.Kind.LABEL_REMOVED)
    assert event.on_behalf_of_id == o.persons["Piet"].id
    assert event.on_behalf_of_name == "Piet"


def test_actor_stays_the_member() -> None:
    o = office()
    _helps(o)
    letter = o.letters["own_piet"]
    _labels(o, o.hr, letter)
    event = _newest(o, letter, DocumentEvent.Kind.LABEL_REMOVED)
    assert event.actor_id == o.hr.id
    assert event.origin == DocumentEvent.Origin.USER


def test_addressee_actor_gets_no_on_behalf_of() -> None:
    o = office()
    _helps(o)
    letter = o.letters["own_piet"]
    _labels(o, o.plain, letter)
    event = _newest(o, letter, DocumentEvent.Kind.LABEL_REMOVED)
    assert event.actor_id == o.plain.id
    assert event.on_behalf_of_id is None
    assert event.on_behalf_of_name == ""


def test_a_member_who_sees_it_by_switches_without_grant_gets_none() -> None:
    """Femke reads `finance_letter` through her department, no grant: no mention."""
    o = office()
    _helps(o)
    letter = o.letters["finance_letter"]
    _labels(o, o.finance, letter)
    assert _newest(o, letter, DocumentEvent.Kind.LABEL_REMOVED).on_behalf_of_id is None


def test_two_granted_persons_first_by_name() -> None:
    """A letter on Piet and Femke, both of whom let Hans help: Femke is named (F < P)."""
    o = office()
    _helps(o, "Piet")
    _helps(o, "Femke")
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        DocumentAddressee.objects.create(
            workspace=o.workspace, document=letter, person=o.persons["Femke"]
        )
        Document.objects.filter(id=letter.id).update(
            addressee_ids=sorted([o.persons["Piet"].id, o.persons["Femke"].id])
        )
    _labels(o, o.hr, letter)
    event = _newest(o, letter, DocumentEvent.Kind.LABEL_REMOVED)
    assert (event.on_behalf_of_id, event.on_behalf_of_name) == (o.persons["Femke"].id, "Femke")


def test_task_change_line_carries_on_behalf_of() -> None:
    o = office()
    _helps(o)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=letter)
    response = _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/complete", {}, content_type=JSON
    )
    assert response.status_code == 200, response.content
    event = _newest(o, letter, DocumentEvent.Kind.TASK_COMPLETED)
    assert (event.actor_id, event.on_behalf_of_name) == (o.hr.id, "Piet")


def test_history_api_names_on_behalf_of() -> None:
    o = office()
    _helps(o)
    letter = o.letters["own_piet"]
    _labels(o, o.hr, letter)
    response = _client(o.plain).get(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/events"
    )
    assert response.status_code == 200, response.content
    lines = [e for e in response.json() if e["kind"] == "label_removed"]
    assert lines
    assert lines[0]["actor_name"] == "Hans"
    assert lines[0]["on_behalf_of_name"] == "Piet"
    # Every other line has the default.
    others = [e for e in response.json() if e["kind"] != "label_removed"]
    assert all(e["on_behalf_of_name"] == "" for e in others)


def test_opened_by_grant_follows_the_arm() -> None:
    o = office()
    grant = _helps(o)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, o.hr.id):
        person = visibility.opened_by_grant(letter, o.hr.id)
        assert person is not None
        assert person.id == o.persons["Piet"].id
        assert visibility.opened_by_grant(letter, o.plain.id) is None
        assert visibility.opened_by_grant(o.letters["hr_letter"], o.hr.id) is None
    expire_raw(o, grant)
    with as_actor(o.workspace, o.hr.id):
        assert visibility.opened_by_grant(letter, o.hr.id) is None


def test_a_system_line_names_nobody() -> None:
    """What the server did on nobody's behalf has no actor and no mention."""
    o = office()
    _helps(o)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, o.hr.id):
        visibility.new_event(
            letter, kind=DocumentEvent.Kind.LETTER_REOPENED, origin=DocumentEvent.Origin.SYSTEM
        )
    event = _newest(o, letter, DocumentEvent.Kind.LETTER_REOPENED)
    assert (event.actor_id, event.on_behalf_of_id, event.on_behalf_of_name) == (None, None, "")


def test_on_behalf_of_is_never_in_the_audit_log() -> None:
    o = office()
    _helps(o)
    _labels(o, o.hr, o.letters["own_piet"])
    with as_actor(o.workspace, SYSTEM):
        for row in WorkspaceAuditEvent.objects.all():
            assert "on_behalf_of" not in row.values
            assert "namens" not in str(row.values).lower()


def test_on_behalf_of_name_has_a_database_default() -> None:
    """A raw INSERT that leaves the column out (the perf data, a seed) keeps working."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_default, is_nullable FROM information_schema.columns"
            " WHERE table_name = 'documents_documentevent' AND column_name = %s",
            ["on_behalf_of_name"],
        )
        row = cursor.fetchone()
    assert row is not None
    assert row[0] == "''::text"
    assert row[1] == "NO"


def _calls(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr in ("create", "bulk_create")
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "objects"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == "DocumentEvent"
        ):
            found.append(func.attr)
    return found


def test_one_writer_of_history_lines() -> None:
    """Every history line goes through `visibility.new_event`, which adds the mention: only it
    calls `DocumentEvent.objects.create`. The one bulk insert is a label's deletion by an
    admin across letters, never a write through a grant."""
    found: dict[str, list[str]] = {}
    for path in sorted(APPS.rglob("*.py")):
        if "migrations" in path.parts:
            continue
        calls = _calls(ast.parse(path.read_text(encoding="utf-8")))
        if calls:
            found[str(path.relative_to(APPS))] = calls
    assert found == {
        "documents/visibility.py": ["create"],
        "documents/organise.py": ["bulk_create"],
    }
