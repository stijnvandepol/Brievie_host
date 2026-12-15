"""Read-only by default (spec 2026-12-09 S 4.3, plan Task 4, ruling P1): a letter seen only
through a `see` grant can be read, never changed (403 `grant_read_only`), and never passed on
(403 `grant_not_allowed`: sharing, private or public, addressees, trash, purge, AI retry, the
export). In `office()` (E off, D on, A off) Piet gives Hans (HR) a grant on his post; Hans
then reads `own_piet`, which he does not see otherwise."""

import uuid
from datetime import date, timedelta
from typing import TYPE_CHECKING, Final

import pytest
from django.db import DatabaseError
from django.test import Client
from django.utils import timezone

from apps.common import crypto
from apps.common.errors import ApiError
from apps.documents import services as document_services
from apps.documents import visibility
from apps.documents.member_export import admin_document_ids, member_document_ids
from apps.documents.models import Document, DocumentLabel
from apps.tasks import assignment
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership, Workspace
from tests.post_grants_support import grant_raw, piet_gives_hans
from tests.test_leak_document_operations import (
    DOCUMENT_OPERATION_CASES,
    _ids,
    _snapshot,
)
from tests.visibility_support import Office, as_actor, home, office, private_letter

if TYPE_CHECKING:
    from tests.helpers import Response

JSON: Final = "application/json"

# Writes a grant's receiver may not make: the letter is read-only for them.
WRITES: Final = (
    "confirmDocument",
    "reopenDocument",
    "handleDocument",
    "setDocumentLabels",
    "acceptSuggestion",
    "dismissSuggestion",
    "dismissNewPersonSuggestion",
    "undoDocumentEvent",
    "updateDocumentDetails",
)
TASK_WRITES: Final[dict[str, dict[str, object]]] = {
    "complete": {},
    "reopen": {},
    "waiting": {"until": str(date.today() + timedelta(days=7))},
    "deadline": {"deadline": str(date.today() + timedelta(days=14))},
}
# What decides who reads the letter: never through someone's grant.
NEVER: Final = (
    "setDocumentAddressees",
    "trashDocument",
    "retryDocumentProcessing",
    "acceptNewPersonSuggestion",
)
VISIBILITY_BODIES: Final = {
    "private": {"visibility": "restricted", "shared_user_ids": []},
    "share_with_self": {"visibility": "restricted", "shared_user_ids": ["<hans>"]},
    "share_open_letter": {"visibility": "workspace", "shared_user_ids": ["<hans>"]},
    "public": {"visibility": "workspace", "shared_user_ids": []},
}


def _client(user: object) -> Client:
    client = Client()
    client.force_login(user)  # type: ignore[arg-type]
    return client


def _code(response: "Response") -> tuple[int, str]:
    return response.status_code, str(response.json().get("code", ""))


def _hans_looks_along() -> Office:
    o = office()
    piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    assert "own_piet" in o.visible(o.hr.id)
    return o


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """A page store that answers every path (as tests/test_leak_pages.py)."""

    class _Store:
        def read(self, path: str) -> bytes:
            return b"sealed"

    monkeypatch.setattr(document_services, "default_storage", _Store)
    monkeypatch.setattr(crypto, "open_sealed", lambda *_args, **_kwargs: b"\xff\xd8")


@pytest.mark.usefixtures("pages")
def test_see_grant_reads_letter() -> None:
    o = _hans_looks_along()
    client = _client(o.hr)
    letter = o.letters["own_piet"]
    ids = _ids(o, letter)
    for operation in ("getDocument", "getDocumentPage", "listDocumentEvents"):
        response = DOCUMENT_OPERATION_CASES[operation](client, ids, letter.id)
        assert response.status_code == 200, (operation, response.content)
    # "Gelezen" is the receiver's own.
    assert DOCUMENT_OPERATION_CASES["markDocumentRead"](client, ids, letter.id).status_code in (
        200,
        204,
    )


@pytest.mark.parametrize("operation", WRITES)
def test_see_grant_every_write_403_grant_read_only(operation: str) -> None:
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    if operation == "confirmDocument":
        with as_actor(o.workspace, SYSTEM):
            Document.objects.filter(id=letter.id).update(status=Document.Status.NEEDS_REVIEW)
    ids = _ids(o, letter)
    before = _snapshot(o, letter)
    response = DOCUMENT_OPERATION_CASES[operation](_client(o.hr), ids, letter.id)
    assert _code(response) == (403, "grant_read_only"), response.content
    assert _snapshot(o, letter) == before


@pytest.mark.parametrize("action", sorted(TASK_WRITES))
def test_see_grant_task_writes_403_grant_read_only(action: str) -> None:
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=letter)
        if action == "reopen":
            Task.objects.filter(id=task.id).update(status="done", completed_at=timezone.now())
    before = _snapshot(o, letter)
    response = _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/{action}",
        TASK_WRITES[action],
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_read_only"), response.content
    assert _snapshot(o, letter) == before


def test_see_grant_cannot_take_the_task() -> None:
    o = _hans_looks_along()
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=o.letters["own_piet"])
    response = _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/assign",
        {"user_id": str(o.hr.id)},
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_read_only"), response.content
    with as_actor(o.workspace, SYSTEM):
        assert Task.objects.get(id=task.id).assigned_to_id is None


@pytest.mark.parametrize("operation", NEVER)
def test_see_grant_never_actions_403_grant_not_allowed(operation: str) -> None:
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    if operation == "retryDocumentProcessing":
        with as_actor(o.workspace, SYSTEM):
            Document.objects.filter(id=letter.id).update(status=Document.Status.FAILED)
    ids = _ids(o, letter)
    before = _snapshot(o, letter)
    response = DOCUMENT_OPERATION_CASES[operation](_client(o.hr), ids, letter.id)
    assert _code(response) == (403, "grant_not_allowed"), response.content
    assert _snapshot(o, letter) == before


@pytest.mark.parametrize("body", sorted(VISIBILITY_BODIES))
def test_see_grant_cannot_share_make_private_or_public(body: str) -> None:
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    payload = {
        **VISIBILITY_BODIES[body],
        "shared_user_ids": [
            str(o.hr.id) if u == "<hans>" else u for u in VISIBILITY_BODIES[body]["shared_user_ids"]
        ],
    }
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/visibility",
        payload,
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    with as_actor(o.workspace, SYSTEM):
        stored = Document.objects.get(id=letter.id)
        assert stored.visibility == Document.Visibility.WORKSPACE
        assert not stored.shares.exists()


def _piet_gives_anne_and_trashes(o: Office) -> Document:
    """Anne (admin, A off) sees Piet's post only through his grant; Piet trashed it."""
    grant_raw(o, person=o.persons["Piet"], grantee=o.admin)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            trashed_at=timezone.now() - timedelta(hours=1), trashed_by=o.plain
        )
    return letter


def test_see_grant_cannot_purge() -> None:
    o = office()
    letter = _piet_gives_anne_and_trashes(o)
    response = _client(o.admin).delete(f"/api/v1/workspaces/{o.workspace.id}/trash/{letter.id}")
    assert _code(response) == (403, "grant_not_allowed"), response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).purge_started_at is None


def test_see_grant_empty_trash_leaves_the_letter() -> None:
    o = office()
    letter = _piet_gives_anne_and_trashes(o)
    response = _client(o.admin).post(
        f"/api/v1/workspaces/{o.workspace.id}/trash/empty", {}, content_type=JSON
    )
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).purge_started_at is None


def test_see_grant_not_in_the_member_export() -> None:
    o = _hans_looks_along()
    assert o.letters["own_piet"].id not in member_document_ids(o.workspace.id, o.hr.id)
    assert o.letters["own_piet"].id in member_document_ids(o.workspace.id, o.plain.id)


def test_member_who_sees_by_switches_keeps_rights() -> None:
    """With "Iedereen ziet alle post" on, Hans reads Piet's post by the switches: the grant
    changes nothing for him."""
    o = _hans_looks_along()
    o.state(e=True, d=True, a=False)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, o.hr.id):
        document = Document.objects.get(id=letter.id)
        assert not visibility.only_through_grant(document)
        assert visibility.can_edit(document, o.hr)
        visibility.require_editable(document)
        visibility.require_not_through_grant(document)
        label_ids = list(
            DocumentLabel.objects.filter(document=letter).values_list("label_id", flat=True)
        )
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": [str(i) for i in label_ids]},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content


def test_owner_and_grantee_answers() -> None:
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, o.hr.id):
        document = Document.objects.get(id=letter.id)
        assert visibility.only_through_grant(document)
        assert not visibility.can_edit(document, o.hr)
    with as_actor(o.workspace, o.plain.id):
        document = Document.objects.get(id=letter.id)
        assert not visibility.only_through_grant(document)
        assert visibility.can_edit(document, o.plain)
    with as_actor(o.workspace, SYSTEM):
        document = Document.objects.get(id=letter.id)
        assert not visibility.only_through_grant(document)
        # The viewer role still caps: Vera reads her own post, never edits it.
        assert not visibility.can_edit(document, o.viewer)


def test_can_edit_fails_closed_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    monkeypatch.setattr(visibility, "_EDITABLE", "(1 / 0 = 1)")
    monkeypatch.setattr(visibility, "_SEEN_AS_OWN", "(1 / 0 = 1)")
    # The own question of `only_through_grant` (review of PR #128, I2) fails the same way.
    monkeypatch.setattr(visibility, "_OWNS", "(1 / 0 = 1)")
    with as_actor(o.workspace, o.plain.id):
        document = Document.objects.get(id=letter.id)
        assert not visibility.can_edit(document, o.plain)
        # Refused, not let through, and the transaction still answers.
        assert visibility.only_through_grant(document)
        with pytest.raises(ApiError) as refused:
            visibility.require_editable(document)
        assert refused.value.code == "grant_read_only"
        assert Document.objects.filter(id=letter.id).exists()


def test_only_through_emergency_unchanged() -> None:
    """A letter read only through emergency access keeps its own answer,
    `emergency_read_only`, also for the never-actions (they ask the grant question first)."""
    h = home()
    Workspace.objects.filter(id=h.workspace.id).update(emergency_access=True)
    doc = private_letter(h.workspace, addressees=[h.persons["Bob"]])
    client = _client(h.anne)
    r = client.post(
        f"/api/v1/workspaces/{h.workspace.id}/persons/{h.persons['Bob'].id}/emergency-access",
        {"reason": "Bob ligt in het ziekenhuis, de rekening moet betaald"},
        content_type=JSON,
    )
    assert r.status_code == 200, r.content
    with as_actor(h.workspace, h.anne.id):
        document = Document.objects.get(id=doc.id)
        assert visibility.only_through_emergency(document)
        assert not visibility.only_through_grant(document)
    url = f"/api/v1/workspaces/{h.workspace.id}/documents/{doc.id}"
    assert _code(client.post(f"{url}/trash", content_type=JSON)) == (403, "emergency_read_only")
    assert _code(
        client.put(
            f"{url}/visibility",
            {"visibility": "workspace", "shared_user_ids": []},
            content_type=JSON,
        )
    ) == (403, "emergency_read_only")
    assert _code(client.put(f"{url}/labels", {"label_ids": []}, content_type=JSON)) == (
        403,
        "emergency_read_only",
    )


def test_a_grantee_opening_is_not_an_addressee_opening() -> None:
    """Hans opening Piet's letter marks it read for Hans only: Piet's letter is not "opened
    by an addressee" (spec S 4.3: "Gelezen" for themselves)."""
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(addressee_opened_at=None)
    response = _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/read", content_type=JSON
    )
    assert response.status_code in (200, 204), response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).addressee_opened_at is None
    response = _client(o.plain).post(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/read", content_type=JSON
    )
    assert response.status_code in (200, 204), response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).addressee_opened_at is not None


def test_unknown_id_still_404() -> None:
    o = _hans_looks_along()
    ids = _ids(o, o.letters["own_piet"])
    response = DOCUMENT_OPERATION_CASES["trashDocument"](_client(o.hr), ids, uuid.uuid4())
    assert response.status_code == 404


@pytest.mark.parametrize("status", ["processing", "needs_review", "failed"])
def test_only_through_grant_on_a_letter_not_done(status: str) -> None:
    """A letter not `done` without a scanner makes the scanner arm NULL (SQL's third
    value): the answer is still "only through a grant", never NULL read as no."""
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(status=status, scanned_by=None)
    with as_actor(o.workspace, o.hr.id):
        document = Document.objects.get(id=letter.id)
        assert visibility.only_through_grant(document)
        assert not visibility.can_edit(document, o.hr)
    with as_actor(o.workspace, o.plain.id):
        document = Document.objects.get(id=letter.id)
        assert not visibility.only_through_grant(document)
        assert visibility.can_edit(document, o.plain)


def test_admin_export_leaves_out_grant_only_letters() -> None:
    """I3 and the export choice of plan Task 4: Anne (admin, "Beheerders lezen alle post"
    off) reads Piet's post only through his grant; her "Alles exporteren" leaves it out,
    as it leaves out emergency access. With the switch on she reads it by her own right."""
    o = office()
    grant_raw(o, person=o.persons["Piet"], grantee=o.admin)
    letter = o.letters["own_piet"]
    assert "own_piet" in o.visible(o.admin.id)
    assert letter.id not in admin_document_ids(o.workspace.id, o.admin.id)
    o.state(e=False, d=True, a=True)
    assert letter.id in admin_document_ids(o.workspace.id, o.admin.id)


def _piet_task(o: Office) -> Task:
    with as_actor(o.workspace, SYSTEM):
        return Task.objects.get(document=o.letters["own_piet"])


def test_see_receiver_is_no_assignee() -> None:
    """I4: someone who may only look is never offered a task to do."""
    o = _hans_looks_along()
    task = _piet_task(o)
    piet = Membership.objects.select_related("workspace").get(workspace=o.workspace, user=o.plain)
    with as_actor(o.workspace, o.plain.id):
        names = {a.user_id for a in assignment.assignees(piet, task.id)}
    assert o.plain.id in names
    assert o.hr.id not in names
    response = _client(o.plain).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/assign",
        {"user_id": str(o.hr.id)},
        content_type=JSON,
    )
    assert _code(response) == (422, "assignee_cannot_read"), response.content


def test_assignment_to_a_see_receiver_is_released() -> None:
    o = _hans_looks_along()
    task = _piet_task(o)
    with as_actor(o.workspace, SYSTEM):
        Task.objects.filter(id=task.id).update(assigned_to=o.hr, assigned_by=o.plain)
    with as_actor(o.workspace, SYSTEM):
        assert assignment.release_unseeing_assignees(workspace_id=o.workspace.id) == 1
        assert Task.objects.get(id=task.id).assigned_to_id is None


def test_a_try_again_error_is_not_read_as_no(monkeypatch: pytest.MonkeyPatch) -> None:
    """M5: two changes that met are "try again" (409 `try_again`), not "toegang van een
    ander": the error is raised, never answered closed as a refusal."""
    o = _hans_looks_along()
    letter = o.letters["own_piet"]
    monkeypatch.setattr(visibility, "_EDITABLE", "(1 / 0 = 1)")
    monkeypatch.setattr(visibility, "is_try_again", lambda _error: True)
    with as_actor(o.workspace, o.plain.id), pytest.raises(DatabaseError):
        visibility.editable_by(letter.id, o.plain.id)
