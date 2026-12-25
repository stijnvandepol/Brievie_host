"""Helpen (spec 2026-12-09 S 4.3, plan Task 12): a `handle` grant lets the receiver confirm
the review fields, set labels, work the tasks and scan for the person, never pass the letter
on (403 `grant_not_allowed`: addressees, private or public, sharing, trash, restore, purge, AI
retry, "Bewaren tot", duplicates). In `office()` (E off, D on, A off) Piet lets Hans (HR, a
full member) help with his post; Hans sees `own_piet` only through that grant. Every
operation on one letter is classified below, so a new one fails until someone decides it."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Final
from uuid import UUID

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.common import crypto
from apps.documents import services as document_services
from apps.documents import visibility
from apps.documents.models import (
    Document,
    DocumentAddressee,
    DocumentEvent,
    DocumentLabel,
    DocumentReader,
    DocumentShare,
    DuplicateCandidate,
)
from apps.labels.models import Label
from apps.people.models import PostGrant
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Workspace
from tests.post_grants_support import expire_raw, grant_raw
from tests.test_leak_document_operations import (
    DOCUMENT_OPERATION_CASES,
    _ids,
    _snapshot,
)
from tests.visibility_support import Office, as_actor, office

if TYPE_CHECKING:
    from tests.helpers import Response

JSON: Final = "application/json"

# What a helper may do on the letter: read it, and the writes of S 4.3.
READS: Final = (
    "getDocument",
    "getDocumentAccess",
    "getDocumentPage",
    "listDocumentEvents",
    "downloadDocumentOriginal",
    "markDocumentRead",
    "markDocumentUnread",
    # A reader sees where the letter went, but no button to send it (`targets` is empty).
    "listDocumentDeliveries",
    # "Wat ziet de AI?": what the AI service would get, for whoever may read the letter.
    "previewAiRequest",
    # When the letter went to the AI service, for whoever may read it.
    "listDocumentAiRequests",
)
ALLOWED: Final = (
    "confirmDocument",
    "reopenDocument",
    "handleDocument",
    "setDocumentLabels",
    # The fixture's proposal and event are about a label.
    "acceptSuggestion",
    "dismissSuggestion",
    "undoDocumentEvent",
)
# What decides who reads the letter, or is the person's: never through a grant.
NEVER: Final = (
    "retryDocumentProcessing",
    "setDocumentAddressees",
    "acceptNewPersonSuggestion",
    "dismissNewPersonSuggestion",
    "trashDocument",
    "updateDocumentDetails",
    "setDocumentVisibility",
    # Sending the letter out of Brievie is the person's, not a helper's.
    "sendDocument",
)
# Only on a letter in the trash (tested below on one).
IN_TRASH: Final = ("restoreDocument", "purgeDocument")

TASK_WRITES: Final[dict[str, dict[str, object]]] = {
    "complete": {},
    "reopen": {},
    "waiting": {"until": str(date.today() + timedelta(days=7))},
    "deadline": {"deadline": str(date.today() + timedelta(days=14))},
}


def _client(user: object) -> Client:
    client = Client()
    client.force_login(user)  # type: ignore[arg-type]
    return client


def _code(response: "Response") -> tuple[int, str]:
    is_json = response.headers.get("Content-Type", "").startswith("application/json")
    if not is_json or not response.content:
        return response.status_code, ""
    body = response.json()
    return response.status_code, str(body.get("code", "")) if isinstance(body, dict) else ""


def _helps(o: Office, grantee: User | None = None) -> PostGrant:
    return grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=grantee or o.hr,
        level=PostGrant.Level.HANDLE,
        ends_at=timezone.now() + timedelta(days=14),
    )


def _hans_helps() -> tuple[Office, PostGrant]:
    o = office()
    grant = _helps(o)
    assert "own_piet" in o.visible(o.hr.id)
    with as_actor(o.workspace, o.hr.id):
        assert visibility.only_through_grant(Document.objects.get(id=o.letters["own_piet"].id))
    return o, grant


def _nothing_kept(o: Office, user_id: UUID) -> None:
    """No share and no reader row: nothing would outlive the grant's end."""
    with as_actor(o.workspace, SYSTEM):
        assert not DocumentShare.objects.filter(user_id=user_id).exists()
        assert (
            not DocumentReader.objects.filter(user_id=user_id)
            .exclude(document_id=o.letters["private_femke"].id)
            .exists()
        )


@pytest.fixture
def pages(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Store:
        def read(self, path: str) -> bytes:
            return b"sealed"

    monkeypatch.setattr(document_services, "default_storage", _Store)
    monkeypatch.setattr(crypto, "open_sealed", lambda *_args, **_kwargs: b"\xff\xd8")


def test_every_letter_operation_is_classified() -> None:
    buckets = (*READS, *ALLOWED, *NEVER, *IN_TRASH)
    assert len(buckets) == len(set(buckets))
    assert set(buckets) == set(DOCUMENT_OPERATION_CASES)


@pytest.mark.usefixtures("pages")
@pytest.mark.parametrize("operation", READS + ALLOWED)
def test_handle_allows_reads_and_the_writes_of_helpen(operation: str) -> None:
    o, _grant = _hans_helps()
    letter = o.letters["own_piet"]
    if operation == "confirmDocument":
        with as_actor(o.workspace, SYSTEM):
            Document.objects.filter(id=letter.id).update(status=Document.Status.NEEDS_REVIEW)
    response = DOCUMENT_OPERATION_CASES[operation](_client(o.hr), _ids(o, letter), letter.id)
    status, code = _code(response)
    assert status != 403, (operation, response.content)
    assert not code.startswith("grant_"), (operation, response.content)
    if operation in ("confirmDocument", "setDocumentLabels"):
        assert status == 200, (operation, response.content)
    if operation == "handleDocument":
        # Past the grant check: the shared case sends no task ids, so the letter's open
        # tasks answer `tasks_changed` (the same answer an addressee gets).
        assert (status, code) in ((200, ""), (409, "tasks_changed")), response.content
    _nothing_kept(o, o.hr.id)


@pytest.mark.parametrize("operation", NEVER)
def test_handle_never_actions_403_grant_not_allowed_for_full_member(operation: str) -> None:
    """Review Focus 2: a full member with a `handle` grant (a vervanger) never shares the
    letter with themselves, makes it public or private, moves it or trashes it."""
    o, _grant = _hans_helps()
    letter = o.letters["own_piet"]
    if operation == "retryDocumentProcessing":
        with as_actor(o.workspace, SYSTEM):
            Document.objects.filter(id=letter.id).update(status=Document.Status.FAILED)
    ids = _ids(o, letter)
    before = _snapshot(o, letter)
    response = DOCUMENT_OPERATION_CASES[operation](_client(o.hr), ids, letter.id)
    assert _code(response) == (403, "grant_not_allowed"), (operation, response.content)
    assert _snapshot(o, letter) == before
    _nothing_kept(o, o.hr.id)


@pytest.mark.parametrize("body", ["share_with_self", "share_open", "public", "private"])
def test_handle_cannot_share_or_change_privacy(body: str) -> None:
    o, _grant = _hans_helps()
    letter = o.letters["own_piet"]
    payload = {
        "share_with_self": {"visibility": "restricted", "shared_user_ids": [str(o.hr.id)]},
        "share_open": {"visibility": "workspace", "shared_user_ids": [str(o.hr.id)]},
        "public": {"visibility": "workspace", "shared_user_ids": []},
        "private": {"visibility": "restricted", "shared_user_ids": []},
    }[body]
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/visibility",
        payload,
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).visibility == Document.Visibility.WORKSPACE
    _nothing_kept(o, o.hr.id)


def _trashed(o: Office) -> Document:
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            trashed_at=timezone.now() - timedelta(hours=1), trashed_by=o.plain
        )
    return letter


@pytest.mark.parametrize("operation", IN_TRASH)
def test_handle_cannot_restore_or_purge(operation: str) -> None:
    o, _grant = _hans_helps()
    letter = _trashed(o)
    response = DOCUMENT_OPERATION_CASES[operation](_client(o.hr), _ids(o, letter), letter.id)
    # Purging is an admin's (the role answers first, `forbidden`); restoring is refused by
    # the grant.
    expected = {"restoreDocument": "grant_not_allowed", "purgeDocument": "forbidden"}
    assert _code(response) == (403, expected[operation]), response.content
    with as_actor(o.workspace, SYSTEM):
        stored = Document.objects.get(id=letter.id)
        assert stored.trashed_at is not None
        assert stored.purge_started_at is None


def test_admin_helping_cannot_purge() -> None:
    """An admin who sees the letter only through a `handle` grant may not purge it."""
    o = office()
    _helps(o, o.admin)
    letter = _trashed(o)
    response = DOCUMENT_OPERATION_CASES["purgeDocument"](
        _client(o.admin), _ids(o, letter), letter.id
    )
    assert _code(response) in ((403, "grant_not_allowed"), (404, "document_not_found"))
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).purge_started_at is None


def test_admin_helping_empty_trash_leaves_the_letter() -> None:
    """ "Prullenbak legen" by an admin who sees the letter only through a `handle` grant
    leaves it: a grant never purges."""
    o = office()
    _helps(o, o.admin)
    letter = _trashed(o)
    response = _client(o.admin).post(
        f"/api/v1/workspaces/{o.workspace.id}/trash/empty", {}, content_type=JSON
    )
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).purge_started_at is None


def _confirm(o: Office, letter: Document, **extra: object) -> "Response":
    body: dict[str, object] = {
        "sender": "Gemeente",
        "document_type": "",
        "summary": "",
        "summary_by_ai": False,
        "tasks": [],
        **extra,
    }
    return _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/confirm",
        body,
        content_type=JSON,
    )


def _in_review(o: Office, name: str = "own_piet") -> Document:
    letter = o.letters[name]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(status=Document.Status.NEEDS_REVIEW)
    return letter


def test_handle_confirm_keeps_the_addressees_and_privacy() -> None:
    o, _grant = _hans_helps()
    letter = _in_review(o)
    piet, jan = o.persons["Piet"].id, o.persons["Jan"].id
    for extra in (
        {"sets_organisation": True, "label_ids": [], "addressee_ids": [str(piet), str(jan)]},
        {"sets_organisation": True, "label_ids": [], "addressee_ids": []},
        {"visibility": "restricted"},
        {"visibility": "workspace"},
    ):
        before = _snapshot(o, letter)
        response = _confirm(o, letter, **extra)
        assert _code(response) == (403, "grant_not_allowed"), (extra, response.content)
        assert _snapshot(o, letter) == before
    # The same addressees again: the review fields and labels are the helper's to confirm.
    response = _confirm(o, letter, sets_organisation=True, label_ids=[], addressee_ids=[str(piet)])
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        stored = Document.objects.get(id=letter.id)
        assert stored.status == Document.Status.DONE
        assert stored.sender == "Gemeente"
        assert list(stored.addressee_ids) == [piet]
    _nothing_kept(o, o.hr.id)


@pytest.mark.parametrize("action", sorted(TASK_WRITES))
def test_handle_works_the_tasks(action: str) -> None:
    o, _grant = _hans_helps()
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=o.letters["own_piet"])
        if action == "reopen":
            Task.objects.filter(id=task.id).update(status="done", completed_at=timezone.now())
    response = _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/{action}",
        TASK_WRITES[action],
        content_type=JSON,
    )
    assert response.status_code == 200, response.content


def _assign(o: Office, task: Task, user_id: UUID) -> "Response":
    return _client(o.hr).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/assign",
        {"user_id": str(user_id)},
        content_type=JSON,
    )


def test_handle_gives_a_task_only_to_themselves_or_the_person() -> None:
    o, _grant = _hans_helps()
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=o.letters["own_piet"])
    # Neither Sandra (sorts post) nor Anne (admin, "Beheerders lezen alle post" off) is
    # Hans or Piet.
    for other in (o.sorter, o.admin):
        assert _code(_assign(o, task, other.id))[0] in (403, 422)
    assert _assign(o, task, o.plain.id).status_code == 200
    with as_actor(o.workspace, SYSTEM):
        Task.objects.filter(id=task.id).update(assigned_to=None, assigned_by=None)
    assert _assign(o, task, o.hr.id).status_code == 200
    with as_actor(o.workspace, SYSTEM):
        assert Task.objects.get(id=task.id).assigned_to_id == o.hr.id
    listed = _client(o.hr).get(f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/assignees")
    assert listed.status_code == 200, listed.content
    assert {UUID(a["user_id"]) for a in listed.json()} <= {o.hr.id, o.plain.id}


def test_a_helper_is_an_assignee_for_the_person() -> None:
    """Piet may give his task to Hans, who helps; a `see` receiver is no assignee (I4)."""
    o, _grant = _hans_helps()
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=o.letters["own_piet"])
    response = _client(o.plain).post(
        f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/assign",
        {"user_id": str(o.hr.id)},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content


def test_handle_allows_scanning_for_the_person() -> None:
    """Hans scans a letter for Piet: while not done he reads it as its scanner and confirms
    it on Piet's name; once done he still handles it, through the grant."""
    o, _grant = _hans_helps()
    letter = o.letters["scanned_in_review"]
    piet = o.persons["Piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(scanned_by=o.hr)
    response = _confirm(
        o, letter, sets_organisation=True, label_ids=[], addressee_ids=[str(piet.id)]
    )
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        assert list(Document.objects.get(id=letter.id).addressee_ids) == [piet.id]
    with as_actor(o.workspace, o.hr.id):
        assert visibility.only_through_grant(Document.objects.get(id=letter.id))
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content
    _nothing_kept(o, o.hr.id)


def test_handle_allows_confirm_labels_tasks_and_scan() -> None:
    """Every allowed write of S 4.3 succeeds through a `handle` grant, "Brief afhandelen"
    with the letter's real open tasks included; each line names the person ("namens")."""
    o, _grant = _hans_helps()
    base = f"/api/v1/workspaces/{o.workspace.id}"
    hans = _client(o.hr)
    letter = o.letters["own_piet"]
    labels = hans.put(f"{base}/documents/{letter.id}/labels", {"label_ids": []}, content_type=JSON)
    assert labels.status_code == 200, labels.content
    with as_actor(o.workspace, SYSTEM):
        open_ids = [
            str(t)
            for t in Task.objects.filter(document_id=letter.id)
            .exclude(status="done")
            .values_list("id", flat=True)
        ]
    assert open_ids
    handled = hans.post(
        f"{base}/documents/{letter.id}/handle",
        {"task_ids": open_ids, "payments_confirmed": True},
        content_type=JSON,
    )
    assert handled.status_code == 200, handled.content
    with as_actor(o.workspace, SYSTEM):
        assert not Task.objects.filter(document_id=letter.id).exclude(status="done").exists()
        # Each task is completed through the one completion path, as Hans for Piet. (The
        # fixture writes no task counts, so no `letter_handled` line is asserted here.)
        lines = list(
            DocumentEvent.objects.filter(document_id=letter.id, kind="task_completed").values_list(
                "actor_id", "on_behalf_of_name"
            )
        )
    assert lines
    assert set(lines) == {(o.hr.id, "Piet")}
    piet = o.persons["Piet"]
    confirmed = _confirm(o, _in_review(o), label_ids=[], addressee_ids=[str(piet.id)])
    assert confirmed.status_code == 200, confirmed.content
    _nothing_kept(o, o.hr.id)


def _zorg(o: Office) -> Label:
    Workspace.objects.filter(id=o.workspace.id).update(care_is_private=True)
    with as_actor(o.workspace, SYSTEM):
        label, _made = Label.objects.get_or_create(
            workspace=o.workspace, system_key="zorg", defaults={"name": "Zorg"}
        )
    return label


def test_handle_zorg_label_by_hand_refused_and_nothing_kept() -> None:
    """The Zorg label with "Zorg is privé" makes a letter private with its actor as a reader:
    through a grant that is a never-action, so the label change is refused whole."""
    o, _grant = _hans_helps()
    zorg = _zorg(o)
    letter = o.letters["own_piet"]
    before = _snapshot(o, letter)
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": [str(zorg.id)]},
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    assert _snapshot(o, letter) == before
    _nothing_kept(o, o.hr.id)


def test_a_rule_making_private_in_a_helpers_request_keeps_no_reader() -> None:
    """A rule or the Zorg label that makes the letter private during the helper's request
    (actor: the system) never makes the helper its reader: the letter closes for them."""
    o, _grant = _hans_helps()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, o.hr.id):
        document = Document.objects.get(id=letter.id)
        result = visibility.make_private(document, actor=AuditActor.system(), origin="rule")
    assert result == "made_private"
    _nothing_kept(o, o.hr.id)
    assert "own_piet" not in o.visible(o.hr.id)
    assert "own_piet" in o.visible(o.plain.id)


def test_handle_cannot_merge_or_dismiss_duplicates() -> None:
    o, _grant = _hans_helps()
    first = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        second = Document.objects.create(
            workspace=o.workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            status=Document.Status.DONE,
            addressee_ids=[o.persons["Piet"].id],
        )
        DocumentAddressee.objects.create(
            workspace=o.workspace, document=second, person=o.persons["Piet"]
        )
        low, high = sorted([first, second], key=lambda d: d.id)
        pair = DuplicateCandidate.objects.create(
            workspace=o.workspace,
            first=low,
            second=high,
            text_similarity=Decimal("0.990"),
            number_overlap=Decimal("1.000"),
        )
    assert "own_piet" in o.visible(o.hr.id)
    base = f"/api/v1/workspaces/{o.workspace.id}/duplicates/{pair.id}"
    client = _client(o.hr)
    merged = client.post(f"{base}/merge", {"keep_document_id": str(first.id)}, content_type=JSON)
    dismissed = client.post(f"{base}/dismiss", content_type=JSON)
    for response in (merged, dismissed):
        assert _code(response) == (403, "grant_not_allowed"), response.content
    with as_actor(o.workspace, SYSTEM):
        assert DuplicateCandidate.objects.get(id=pair.id).state == DuplicateCandidate.State.OPEN
        assert Document.objects.get(id=second.id).trashed_at is None


def test_viewer_with_handle_reads_only() -> None:
    """The role still caps: Vera (viewer) with a `handle` grant reads Piet's letter and can
    change nothing on it."""
    o = office()
    _helps(o, o.viewer)
    letter = _in_review(o)
    assert "own_piet" in o.visible(o.viewer.id)
    client = _client(o.viewer)
    ids = _ids(o, letter)
    before = _snapshot(o, letter)
    for operation in ALLOWED:
        response = DOCUMENT_OPERATION_CASES[operation](client, ids, letter.id)
        assert response.status_code in (403, 409), (operation, response.content)
    assert _snapshot(o, letter) == before
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=letter)
    for action, body in TASK_WRITES.items():
        response = client.post(
            f"/api/v1/workspaces/{o.workspace.id}/tasks/{task.id}/{action}",
            body,
            content_type=JSON,
        )
        assert response.status_code == 403, (action, response.content)
    with as_actor(o.workspace, o.viewer.id):
        assert not visibility.can_edit(Document.objects.get(id=letter.id), o.viewer)


def test_see_grant_still_read_only() -> None:
    o = office()
    grant_raw(o, person=o.persons["Piet"], grantee=o.hr, level=PostGrant.Level.SEE)
    letter = o.letters["own_piet"]
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": []},
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_read_only"), response.content
    with as_actor(o.workspace, o.hr.id):
        assert not visibility.can_edit(Document.objects.get(id=letter.id), o.hr)
    with as_actor(o.workspace, SYSTEM):
        editors = visibility.editors([letter.id])[letter.id]
    assert o.hr.id not in editors
    assert o.plain.id in editors


def test_handle_ends_with_its_end() -> None:
    """After the end (no job ran) the helper reads and changes nothing, and nothing of
    theirs is left on the letter."""
    o, grant = _hans_helps()
    letter = o.letters["own_piet"]
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content
    expire_raw(o, grant)
    assert "own_piet" not in o.visible(o.hr.id)
    response = _client(o.hr).put(
        f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}/labels",
        {"label_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 404, response.content
    with as_actor(o.workspace, SYSTEM):
        assert o.hr.id not in visibility.editors([letter.id])[letter.id]
        assert not DocumentLabel.objects.filter(document=letter).exists()
    _nothing_kept(o, o.hr.id)


def test_editable_columns_match_the_one_letter_question() -> None:
    """`editors` (the batch) and `editable_by` (one letter) answer alike with grants."""
    o, _grant = _hans_helps()
    grant_raw(o, person=o.persons["Piet"], grantee=o.finance, level=PostGrant.Level.SEE)
    ids = [d.id for d in o.letters.values()]
    with as_actor(o.workspace, SYSTEM):
        batch = visibility.editors(ids)
        for document_id in ids:
            for user in (o.hr, o.finance, o.plain, o.admin):
                assert (user.id in batch[document_id]) == visibility.editable_by(
                    document_id, user.id
                ), (document_id, user.name)
