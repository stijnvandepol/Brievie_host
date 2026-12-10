""" "Laatst geopend" per grant (review of PR #126, I1): the receiver's latest opening of a
letter they see only through this grant. One moment per grant, never which letter, never
in an audit row; "Markeer als ongelezen" does not erase it, a re-read moves it, an opening
by any other right does not count, and a grant starts without one."""

from datetime import datetime, timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.common.errors import ApiError
from apps.documents import reading
from apps.documents.models import Document, DocumentReadMark
from apps.people.models import PostGrant
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.post_grants_support import piet_gives_hans
from tests.visibility_support import Office, as_actor, letter, office


def _hans_opens(o: Office, document: Document) -> None:
    membership = Membership.objects.get(workspace=o.workspace, user=o.hr)
    with as_actor(o.workspace, o.hr.id):
        reading.mark_read(membership, document.id)


def _hans_marks_unread(o: Office, document: Document) -> None:
    membership = Membership.objects.get(workspace=o.workspace, user=o.hr)
    with as_actor(o.workspace, o.hr.id):
        reading.mark_unread(membership, document.id)


def _opened(o: Office, grant: PostGrant) -> datetime | None:
    with as_actor(o.workspace, SYSTEM):
        return PostGrant.objects.get(id=grant.id).last_opened_through_at


def _set_opened(o: Office, grant: PostGrant, moment: datetime) -> None:
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(last_opened_through_at=moment)


def test_an_opening_through_the_grant_is_kept_per_grant() -> None:
    o = office()
    grant = piet_gives_hans(o)
    assert _opened(o, grant) is None
    before = timezone.now()
    _hans_opens(o, o.letters["own_piet"])
    opened = _opened(o, grant)
    assert opened is not None
    assert opened >= before


def test_a_re_read_moves_the_date() -> None:
    o = office()
    grant = piet_gives_hans(o)
    _hans_opens(o, o.letters["own_piet"])
    old = timezone.now() - timedelta(days=5)
    _set_opened(o, grant, old)
    _hans_opens(o, o.letters["own_piet"])
    opened = _opened(o, grant)
    assert opened is not None
    assert opened > old


def test_mark_unread_does_not_erase_it() -> None:
    o = office()
    grant = piet_gives_hans(o)
    _hans_opens(o, o.letters["own_piet"])
    opened = _opened(o, grant)
    _hans_marks_unread(o, o.letters["own_piet"])
    assert _opened(o, grant) == opened


def test_a_co_addressed_letter_is_no_opening_through_the_grant() -> None:
    """A letter on Piet and Hans is Hans's own post: his opening is no trace of the grant."""
    o = office()
    grant = piet_gives_hans(o)
    both = letter(o.workspace, on=[o.persons["Piet"], o.persons["Hans"]])
    _hans_opens(o, both)
    assert _opened(o, grant) is None


def test_an_opening_by_another_right_does_not_count() -> None:
    """With "Iedereen ziet alle post" Hans reads Piet's letter by his own right."""
    o = office()
    grant = piet_gives_hans(o)
    o.state(e=True, d=True, a=False)
    _hans_opens(o, o.letters["own_piet"])
    assert _opened(o, grant) is None


def test_an_opening_before_the_grant_does_not_count() -> None:
    o = office()
    earlier = timezone.now() - timedelta(days=2)
    with as_actor(o.workspace, SYSTEM):
        DocumentReadMark.objects.create(
            workspace=o.workspace,
            document=o.letters["own_piet"],
            user=o.hr,
            read_at=earlier,
            opened_at=earlier,
        )
    grant = piet_gives_hans(o)
    assert _opened(o, grant) is None
    ws = f"/api/v1/workspaces/{o.workspace.id}/post-grants"
    client = Client()
    client.force_login(o.plain)
    assert client.get(ws).json()[0]["last_opened_at"] is None


def test_a_letter_in_the_trash_is_no_opening() -> None:
    o = office()
    grant = piet_gives_hans(o)
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=o.letters["own_piet"].id).update(trashed_at=timezone.now())
    # The trash answers as a missing letter.
    with pytest.raises(ApiError) as refused:
        _hans_opens(o, o.letters["own_piet"])
    assert refused.value.status == 404
    assert _opened(o, grant) is None


def test_the_person_and_an_admin_see_it_the_receiver_does_not() -> None:
    o = office()
    piet_gives_hans(o)
    _hans_opens(o, o.letters["own_piet"])
    ws = f"/api/v1/workspaces/{o.workspace.id}/post-grants"
    for user, shown in ((o.plain, True), (o.admin, True), (o.hr, False)):
        client = Client()
        client.force_login(user)
        [row] = client.get(ws).json()
        assert (row["last_opened_at"] is not None) is shown, user.name
