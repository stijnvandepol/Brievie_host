"""A grant past its end closes on every read path, with no job run (spec 2026-12-09 S 4.8,
plan Task 6). The end is a predicate of the letter policy (`brievie_my_post_ids`), so the
moment `ends_at` passes, every path that starts at `visible_documents` (or runs the policy's
own condition) answers as if the grant never was. Nothing here runs the expiry job.

In `office()` (E off, D on, A off) Piet gives Hans (HR) a grant; Hans reads `own_piet`
and a second letter on Piet's name (`twin`, a duplicate pair with it). Each path is asked
three times: before the grant (the baseline), during it, and after its end passed (or
after it was suspended). After must equal before; during must differ where the grant
shows a letter. Only membership is asserted, never a reason text.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import Final

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone

from apps.common import crypto
from apps.documents import duplicates, visibility
from apps.documents import services as document_services
from apps.documents.models import Document, DocumentAddressee, DuplicateCandidate
from apps.people.models import PostGrant
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.post_grants_support import expire_raw, piet_gives_hans, suspend_raw
from tests.visibility_support import Office, as_actor, office

JSON: Final = "application/json"


@dataclass(frozen=True)
class Scene:
    o: Office
    client: Client
    letter: Document
    twin: Document
    trashed: Document
    task: Task
    pair: DuplicateCandidate

    @property
    def base(self) -> str:
        return f"/api/v1/workspaces/{self.o.workspace.id}"


@pytest.fixture(autouse=True)
def pages(monkeypatch: pytest.MonkeyPatch) -> None:
    """A page store that answers every path (as tests/test_leak_pages.py)."""

    class _Store:
        def read(self, path: str) -> bytes:
            return b"sealed"

    monkeypatch.setattr(document_services, "default_storage", _Store)
    monkeypatch.setattr(crypto, "open_sealed", lambda *_args, **_kwargs: b"\xff\xd8")


def _scene() -> Scene:
    o = office()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        twin = Document.objects.create(
            workspace=o.workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            status=Document.Status.DONE,
            addressee_ids=[o.persons["Piet"].id],
        )
        DocumentAddressee.objects.create(
            workspace=o.workspace, document=twin, person=o.persons["Piet"]
        )
        first, second = sorted((letter, twin), key=lambda d: d.id)
        pair = DuplicateCandidate.objects.create(
            workspace=o.workspace,
            first=first,
            second=second,
            text_similarity=Decimal("0.990"),
            number_overlap=Decimal("1.000"),
        )
        task = Task.objects.get(document=letter)
        trashed = Document.objects.create(
            workspace=o.workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            status=Document.Status.DONE,
            addressee_ids=[o.persons["Piet"].id],
            trashed_at=timezone.now() - timedelta(hours=1),
            trashed_by=o.plain,
        )
        DocumentAddressee.objects.create(
            workspace=o.workspace, document=trashed, person=o.persons["Piet"]
        )
    client = Client()
    client.force_login(o.hr)
    return Scene(
        o=o, client=client, letter=letter, twin=twin, trashed=trashed, task=task, pair=pair
    )


def _ids(items: object) -> set[str]:
    assert isinstance(items, list)
    return {str(item["id"]) for item in items}


def _list(s: Scene) -> object:
    return str(s.letter.id) in _ids(s.client.get(f"{s.base}/documents").json())


def _counts(s: Scene) -> object:
    response = s.client.get(f"{s.base}/inbox/counts")
    assert response.status_code == 200
    return response.json()


def _letter(s: Scene) -> object:
    return s.client.get(f"{s.base}/documents/{s.letter.id}").status_code


def _pages(s: Scene) -> object:
    return s.client.get(f"{s.base}/documents/{s.letter.id}/pages/1").status_code


def _original(s: Scene) -> object:
    # The letter has no original: one Hans sees answers `original_not_found`, one he
    # does not `document_not_found` (both 404, so the code tells them apart).
    response = s.client.get(f"{s.base}/documents/{s.letter.id}/original")
    return response.status_code, response.json().get("code")


def _history(s: Scene) -> object:
    return s.client.get(f"{s.base}/documents/{s.letter.id}/events").status_code


def _search(s: Scene) -> object:
    response = s.client.post(f"{s.base}/documents/search", {"q": "Piet"}, content_type=JSON)
    assert response.status_code == 200, response.content
    return str(s.letter.id) in _ids(response.json()["items"])


def _my_post(s: Scene) -> object:
    response = s.client.get(f"{s.base}/documents", {"addressed_to_me": "true"})
    return str(s.letter.id) in _ids(response.json())


def _my_tasks(s: Scene) -> object:
    items = s.client.get(f"{s.base}/my-tasks", {"part": "all"}).json()["items"]
    counts = s.client.get(f"{s.base}/my-tasks/counts").json()
    return str(s.task.id) in _ids(items), counts


def _list_tasks(s: Scene) -> object:
    return str(s.task.id) in _ids(s.client.get(f"{s.base}/tasks", {"status": "all"}).json())


def _duplicates(s: Scene) -> object:
    membership = Membership.objects.select_related("workspace").get(
        workspace=s.o.workspace, user=s.o.hr
    )
    with as_actor(s.o.workspace, s.o.hr.id):
        return duplicates.visible_pairs(membership).filter(id=s.pair.id).exists()


def _viewers(s: Scene) -> object:
    with as_actor(s.o.workspace, SYSTEM):
        found = visibility.viewers([s.letter.id, s.twin.id])
    return s.o.hr.id in found[s.letter.id], s.o.hr.id in found[s.twin.id]


def _viewer_reasons(s: Scene) -> object:
    with as_actor(s.o.workspace, SYSTEM):
        return s.o.hr.id in visibility.viewer_reasons(s.letter)


def _trash(s: Scene) -> object:
    response = s.client.get(f"{s.base}/trash")
    assert response.status_code == 200, response.content
    return str(s.trashed.id) in _ids(response.json()["items"])


def _archive(s: Scene) -> object:
    response = s.client.post(f"{s.base}/documents/archive", {}, content_type=JSON)
    assert response.status_code == 200, response.content
    return str(s.letter.id) in _ids(response.json())


PATHS: Final[dict[str, Callable[[Scene], object]]] = {
    "list": _list,
    "counts": _counts,
    "letter": _letter,
    "pages": _pages,
    "original": _original,
    "history": _history,
    "search": _search,
    "my_post": _my_post,
    "my_tasks": _my_tasks,
    "list_tasks": _list_tasks,
    "duplicates": _duplicates,
    "viewers": _viewers,
    "viewer_reasons": _viewer_reasons,
    "trash": _trash,
    "archive": _archive,
}
# Every path opens during the grant: the answer differs from the one before it. Mijn post,
# Mijn taken and the counts read `brievie_my_post_ids` (through `member_facts`), so the
# grant adds Piet's letter and task there too (spec 2026-12-09 S 4.7, "Post van ...").
SHOWN_BY_THE_GRANT: Final = frozenset(PATHS)


def _close(s: Scene, grant: PostGrant, how: str) -> None:
    if how == "expired":
        expire_raw(s.o, grant)
    else:
        suspend_raw(s.o, grant)


def _closed_everywhere(path: str, how: str) -> None:
    s = _scene()
    before = PATHS[path](s)
    grant = piet_gives_hans(s.o, ends_at=timezone.now() + timedelta(days=30))
    during = PATHS[path](s)
    if path in SHOWN_BY_THE_GRANT:
        assert during != before, (path, before, during)
    _close(s, grant, how)
    # No job runs in between: the policy reads the end and the pause itself.
    after = PATHS[path](s)
    assert after == before, (path, how, before, after)
    with as_actor(s.o.workspace, SYSTEM):
        stored = PostGrant.objects.get(id=grant.id)
    assert stored.ended_at is None  # nothing ended it: the end date alone closed it


@pytest.mark.parametrize("path", sorted(PATHS))
def test_expired_grant_closed_everywhere_without_job(path: str) -> None:
    _closed_everywhere(path, "expired")


@pytest.mark.parametrize("path", sorted(PATHS))
def test_suspended_grant_closed_everywhere(path: str) -> None:
    _closed_everywhere(path, "suspended")


def test_a_grant_ending_now_is_closed() -> None:
    """The boundary: `ends_at` equal to `now()` (the transaction's start) is past; the arm
    asks `ends_at > now()`, strictly."""
    s = _scene()
    grant = piet_gives_hans(s.o, ends_at=timezone.now() + timedelta(days=30))
    assert _list(s)
    with as_actor(s.o.workspace, SYSTEM), connection.cursor() as c:
        c.execute(
            "UPDATE people_postgrant SET ends_at = pg_catalog.now() WHERE id = %s", [grant.id]
        )
    assert not _list(s)
    assert "own_piet" not in s.o.visible(s.o.hr.id)
