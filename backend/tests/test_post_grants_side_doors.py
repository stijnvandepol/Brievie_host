"""The side doors of helpen (review of PR #128): what a `handle` grant opens must not be
passed on, made final or kept by another way in than the never-actions themselves.

I1: a helper's confirm leaves addressee proposals open and the autopilot's addressee picks
undoable. I2: a helper who scanned the letter gets no scanner's rights back (no reopen
that restores them, no share, no reader row when the letter becomes private). M1: a
vervanger helps. M4: "namens" only where the grant alone opens the letter. M9: a letter a
rule makes private in a helper's confirm is left for the person, with a clear answer.
"""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.common.errors import ApiError
from apps.documents import visibility
from apps.documents.member_export import admin_document_ids
from apps.documents.models import (
    Document,
    DocumentAddressee,
    DocumentReader,
    DocumentShare,
    DocumentSuggestion,
)
from apps.labels.models import Label
from apps.people import post_grants
from apps.people.models import PostGrant
from apps.tasks.assignment import release_unseeing_assignees
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Workspace
from tests.post_grants_support import expire_raw, grant_raw
from tests.rules_support import make_rule, sender_contains
from tests.visibility_support import Office, as_actor, office

if TYPE_CHECKING:
    from tests.helpers import Response

JSON = "application/json"


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _code(response: "Response") -> tuple[int, str]:
    body = response.json() if response.content else {}
    return response.status_code, str(body.get("code", "")) if isinstance(body, dict) else ""


def _hans_helps(o: Office) -> PostGrant:
    return grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=o.hr,
        level=PostGrant.Level.HANDLE,
        ends_at=timezone.now() + timedelta(days=14),
    )


def _url(o: Office, letter: Document, tail: str = "") -> str:
    return f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}{tail}"


def _confirm(o: Office, letter: Document, user: User, **extra: object) -> "Response":
    body: dict[str, object] = {
        "sender": "Gemeente",
        "document_type": "",
        "summary": "",
        "summary_by_ai": False,
        "tasks": [],
        **extra,
    }
    return _client(user).post(_url(o, letter, "/confirm"), body, content_type=JSON)


def _nothing_kept_by_hans(o: Office, letter: Document) -> None:
    with as_actor(o.workspace, SYSTEM):
        assert not DocumentShare.objects.filter(document=letter, user=o.hr).exists()
        assert not DocumentReader.objects.filter(document=letter, user=o.hr).exists()


# --- I1 ------------------------------------------------------------------------------


def _automatic_piet_and_a_proposal_for_jan(o: Office) -> tuple[Document, DocumentSuggestion]:
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(status=Document.Status.NEEDS_REVIEW)
        DocumentAddressee.objects.filter(document=letter).update(automatic=True)
        proposal = DocumentSuggestion.objects.create(
            workspace=o.workspace,
            document=letter,
            action=DocumentSuggestion.Action.ADD_ADDRESSEE,
            person=o.persons["Jan"],
            origin="ai",
            confidence="0.700",
        )
    return letter, proposal


def test_helper_confirm_leaves_addressee_proposals_and_automatic_picks() -> None:
    o = office()
    _hans_helps(o)
    letter, proposal = _automatic_piet_and_a_proposal_for_jan(o)
    response = _confirm(
        o,
        letter,
        o.hr,
        sets_organisation=True,
        label_ids=[],
        addressee_ids=[str(o.persons["Piet"].id)],
    )
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).status == Document.Status.DONE
        proposal.refresh_from_db()
        assert proposal.state == DocumentSuggestion.State.OPEN
        link = DocumentAddressee.objects.get(document=letter, person=o.persons["Piet"])
        assert link.automatic
        assert Document.objects.get(id=letter.id).has_automatic_link


def test_the_persons_own_confirm_still_settles_the_addressees() -> None:
    """Unchanged for everyone else: Piet's own confirm says no to the open proposal and
    makes the pick his."""
    o = office()
    _hans_helps(o)
    letter, proposal = _automatic_piet_and_a_proposal_for_jan(o)
    response = _confirm(
        o,
        letter,
        o.plain,
        sets_organisation=True,
        label_ids=[],
        addressee_ids=[str(o.persons["Piet"].id)],
    )
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        proposal.refresh_from_db()
        assert proposal.state == DocumentSuggestion.State.DISMISSED
        link = DocumentAddressee.objects.get(document=letter, person=o.persons["Piet"])
        assert not link.automatic


# --- I2 ------------------------------------------------------------------------------


def _hans_scanned_and_the_autopilot_confirmed(o: Office) -> Document:
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=o.hr, confirmed_by_ai=True, confirmed_at=timezone.now()
        )
    return letter


def test_helper_scan_autopilot_reopen_share_chain_ends_with_the_grant() -> None:
    """Scan as vervanger, the autopilot confirms, then: no reopen that gives the scanner
    back, no share, no addressees, no trash, nothing kept; the end closes it."""
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_the_autopilot_confirmed(o)
    hans = _client(o.hr)
    reopened = hans.post(_url(o, letter, "/reopen"), {}, content_type=JSON)
    assert _code(reopened) == (403, "grant_not_allowed"), reopened.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).status == Document.Status.DONE
    shared = hans.put(
        _url(o, letter, "/visibility"),
        {"visibility": "workspace", "shared_user_ids": [str(o.hr.id)]},
        content_type=JSON,
    )
    assert _code(shared) == (403, "grant_not_allowed"), shared.content
    addressees = hans.put(
        _url(o, letter, "/addressees"),
        {"person_ids": [str(o.persons["Hans"].id)]},
        content_type=JSON,
    )
    assert _code(addressees) == (403, "grant_not_allowed"), addressees.content
    trashed = hans.post(_url(o, letter, "/trash"), {}, content_type=JSON)
    assert _code(trashed) == (403, "grant_not_allowed"), trashed.content
    _nothing_kept_by_hans(o, letter)
    expire_raw(o, grant)
    assert "own_piet" not in o.visible(o.hr.id)


def test_a_helper_who_scanned_a_letter_back_in_review_has_no_scanner_rights() -> None:
    """Back in review (the person reopened it), the helper who scanned it is still only a
    helper: the never-actions answer 403 and nothing is kept."""
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_the_autopilot_confirmed(o)
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(status=Document.Status.NEEDS_REVIEW)
    with as_actor(o.workspace, o.hr.id):
        assert visibility.only_through_grant(Document.objects.get(id=letter.id))
    shared = _client(o.hr).put(
        _url(o, letter, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": [str(o.hr.id)]},
        content_type=JSON,
    )
    assert _code(shared) == (403, "grant_not_allowed"), shared.content
    _nothing_kept_by_hans(o, letter)
    # Also once the grant ended (re-review of PR #128, I1): a helper is a helper for good.
    expire_raw(o, grant)
    with as_actor(o.workspace, o.hr.id):
        assert visibility.only_through_grant(Document.objects.get(id=letter.id))
    _never_actions_refused(o, letter, o.hr)


def test_the_person_making_it_private_keeps_no_helper_scanner() -> None:
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_the_autopilot_confirmed(o)
    response = _client(o.plain).put(
        _url(o, letter, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content
    _nothing_kept_by_hans(o, letter)
    assert "own_piet" not in o.visible(o.hr.id)
    expire_raw(o, grant)
    assert "own_piet" not in o.visible(o.hr.id)


def test_a_rule_making_it_private_after_the_end_keeps_no_former_helper() -> None:
    """The grant ended; a rule makes the letter Hans scanned as Piet's helper private: he
    is not made its reader (the grant once given is enough)."""
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_the_autopilot_confirmed(o)
    expire_raw(o, grant)
    with as_actor(o.workspace, o.plain.id):
        document = Document.objects.get(id=letter.id)
        visibility.make_private(document, actor=AuditActor.system(), origin="rule")
    _nothing_kept_by_hans(o, letter)
    assert "own_piet" not in o.visible(o.hr.id)


def test_an_ordinary_scanner_keeps_a_done_letter_made_private() -> None:
    """Pinned (fix wave of PR #128): a scanner without any grant keeps the letter when it
    becomes private, also once it is done and confirmed."""
    o = office()
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=o.sorter, status=Document.Status.DONE, confirmed_at=timezone.now()
        )
    with as_actor(o.workspace, o.plain.id):
        document = Document.objects.get(id=letter.id)
        visibility.make_private(document, actor=AuditActor.system(), origin="rule")
    with as_actor(o.workspace, SYSTEM):
        assert DocumentReader.objects.filter(
            document=letter, user=o.sorter, reason=DocumentReader.Reason.SHARE
        ).exists()
    assert "own_piet" in o.visible(o.sorter.id)


# --- M1 ------------------------------------------------------------------------------


def test_a_substitute_helps() -> None:
    o = office()
    ends_at = timezone.now() + timedelta(days=14)
    actor = AuditActor.for_user(o.plain)
    with as_actor(o.workspace, o.plain.id), pytest.raises(ApiError) as caught:
        post_grants.preview(
            workspace=o.workspace,
            person=o.persons["Piet"],
            grantee=o.hr,
            level=PostGrant.Level.SEE,
            ends_at=ends_at,
            includes_private=False,
            actor=actor,
            preset=PostGrant.Preset.SUBSTITUTE,
        )
    assert (caught.value.status, caught.value.code) == (422, "validation_error")
    grant = grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=o.hr,
        level=PostGrant.Level.HANDLE,
        ends_at=ends_at,
    )
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(preset=PostGrant.Preset.SUBSTITUTE)
        grant.refresh_from_db()
    with as_actor(o.workspace, o.plain.id), pytest.raises(ApiError) as lowered:
        post_grants.change(
            grant,
            level=PostGrant.Level.SEE,
            ends_at=grant.ends_at,
            confirmed=False,
            preview_token="",
            actor=actor,
        )
    assert (lowered.value.status, lowered.value.code) == (422, "validation_error")
    with as_actor(o.workspace, SYSTEM):
        assert PostGrant.objects.get(id=grant.id).level == PostGrant.Level.HANDLE


# --- M4 ------------------------------------------------------------------------------


def test_namens_only_where_the_grant_alone_opens_the_letter() -> None:
    """A private letter Hans reads through a share, on Piet who gave him a grant: his line
    is his own, never "namens Piet"."""
    o = office()
    _hans_helps(o)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        DocumentShare.objects.create(workspace=o.workspace, document=letter, user=o.hr)
    with as_actor(o.workspace, o.plain.id):
        visibility.make_private(
            Document.objects.get(id=letter.id), actor=AuditActor.system(), origin="rule"
        )
    with as_actor(o.workspace, SYSTEM):
        document = Document.objects.get(id=letter.id)
        assert document.visibility == Document.Visibility.RESTRICTED
    with as_actor(o.workspace, o.hr.id):
        assert visibility.opened_by_grant(document, o.hr.id) is None


# --- M9 ------------------------------------------------------------------------------


def test_a_helpers_confirm_of_a_letter_a_rule_makes_private_is_left_for_the_person() -> None:
    o = office()
    _hans_helps(o)
    make_rule(
        o.workspace,
        sender_contains("Gemeente"),
        actions=[("make_private", None, None)],
        mode="auto",
    )
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(status=Document.Status.NEEDS_REVIEW)
    response = _confirm(o, letter, o.hr)
    assert _code(response) == (409, "grant_letter_private"), response.content
    with as_actor(o.workspace, SYSTEM):
        stored = Document.objects.get(id=letter.id)
        assert stored.status == Document.Status.NEEDS_REVIEW
        assert stored.visibility == Document.Visibility.WORKSPACE
    _nothing_kept_by_hans(o, letter)
    # Piet confirms it himself: it becomes private and stays his.
    mine = _confirm(o, letter, o.plain)
    assert mine.status_code == 200, mine.content
    with as_actor(o.workspace, SYSTEM):
        assert Document.objects.get(id=letter.id).visibility == Document.Visibility.RESTRICTED


# --- Second fix wave (re-review of PR #128) ------------------------------------------
#
# I1: a helper is a helper for good. One definition everywhere: one of the letter's
# persons ever gave this user a grant (open, paused or ended, any level). I2: that is read
# from the addressee links as well, so a confirm that sets the addressees in the same
# request does not miss the helper.


def _hans_scanned_and_left_in_review(o: Office) -> Document:
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=o.hr, status=Document.Status.NEEDS_REVIEW
        )
    return letter


def _never_actions_refused(o: Office, letter: Document, user: User) -> None:
    client = _client(user)
    shared = client.put(
        _url(o, letter, "/visibility"),
        {"visibility": "workspace", "shared_user_ids": [str(user.id)]},
        content_type=JSON,
    )
    assert _code(shared) == (403, "grant_not_allowed"), shared.content
    addressees = client.put(
        _url(o, letter, "/addressees"),
        {"person_ids": [str(o.persons["Hans"].id)]},
        content_type=JSON,
    )
    assert _code(addressees) == (403, "grant_not_allowed"), addressees.content
    trashed = client.post(_url(o, letter, "/trash"), {}, content_type=JSON)
    assert _code(trashed) == (403, "grant_not_allowed"), trashed.content
    with as_actor(o.workspace, SYSTEM):
        stored = Document.objects.get(id=letter.id)
        assert stored.trashed_at is None
        assert stored.addressee_ids == [o.persons["Piet"].id]
        assert not DocumentShare.objects.filter(document=letter, user=user).exists()
        assert not DocumentReader.objects.filter(document=letter, user=user).exists()


def test_a_former_helper_with_a_letter_left_in_review_has_no_scanner_rights() -> None:
    """The grant ended while the letter Hans scanned for Piet waits for review: he still
    sees it (the scanner arm, slice H), but shares, addressees and trash answer 403."""
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_left_in_review(o)
    expire_raw(o, grant)
    assert "own_piet" in o.visible(o.hr.id)
    with as_actor(o.workspace, o.hr.id):
        assert visibility.only_through_grant(Document.objects.get(id=letter.id))
    _never_actions_refused(o, letter, o.hr)


def test_a_former_helper_may_no_longer_edit_the_letter_left_in_review() -> None:
    """Security review of 0.9.0, K2: he still sees what he scanned (the scanner arm), but
    no longer confirms it, labels it or keeps its tasks once the grant ended."""
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_left_in_review(o)
    with as_actor(o.workspace, SYSTEM):
        Task.objects.filter(document=letter).update(assigned_to=o.hr)
        assert visibility.editable_by(letter.id, o.hr.id)
        assert o.hr.id in visibility.editors([letter.id])[letter.id]
    expire_raw(o, grant)

    assert "own_piet" in o.visible(o.hr.id)
    with as_actor(o.workspace, SYSTEM):
        assert not visibility.editable_by(letter.id, o.hr.id)
        assert o.hr.id not in visibility.editors([letter.id])[letter.id]
    assert _code(_confirm(o, letter, o.hr)) == (403, "grant_read_only")
    with as_actor(o.workspace, SYSTEM):
        assert release_unseeing_assignees(workspace_id=o.workspace.id) >= 1
        assert Task.objects.get(document=letter).assigned_to_id is None
        assert Document.objects.get(id=letter.id).status == Document.Status.NEEDS_REVIEW


@pytest.mark.parametrize("level", [PostGrant.Level.SEE, PostGrant.Level.HANDLE])
def test_a_helper_with_an_open_grant_still_reviews_their_own_scan(level: str) -> None:
    """The other side of K2: while the grant is open, the review of their own scan stays
    theirs (spec 2026-12-09 S 4.3 and S 4.7), whatever the level."""
    o = office()
    grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=o.hr,
        level=level,
        ends_at=timezone.now() + timedelta(days=14),
    )
    letter = _hans_scanned_and_left_in_review(o)
    with as_actor(o.workspace, SYSTEM):
        assert visibility.editable_by(letter.id, o.hr.id)
        assert o.hr.id in visibility.editors([letter.id])[letter.id]


def test_a_scanner_who_never_helped_keeps_the_review_of_their_scan() -> None:
    """Unchanged by K2: Piet scanned Femke's letter and nobody ever gave him a grant."""
    o = office()
    letter = o.letters["scanned_in_review"]
    with as_actor(o.workspace, SYSTEM):
        assert visibility.editable_by(letter.id, o.plain.id)
        assert o.plain.id in visibility.editors([letter.id])[letter.id]


def test_a_letter_reopened_long_after_the_end_gives_the_former_helper_no_rights() -> None:
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_and_the_autopilot_confirmed(o)
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(
            ends_at=timezone.now() - timedelta(days=120),
            ended_at=timezone.now() - timedelta(days=120),
            end_reason=PostGrant.EndReason.EXPIRED,
        )
    reopened = _client(o.plain).post(_url(o, letter, "/reopen"), {}, content_type=JSON)
    assert reopened.status_code == 200, reopened.content
    _never_actions_refused(o, letter, o.hr)


def test_the_export_of_a_former_helper_leaves_out_a_letter_scanned_for_the_person() -> None:
    """Anne (admin, "Beheerders lezen alle post" off) scanned Piet's letter as his helper;
    after the end her "Alles exporteren" still leaves it out."""
    o = office()
    grant = grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=o.admin,
        level=PostGrant.Level.HANDLE,
        ends_at=timezone.now() + timedelta(days=14),
    )
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=o.admin, status=Document.Status.NEEDS_REVIEW
        )
    expire_raw(o, grant)
    assert "own_piet" in o.visible(o.admin.id)
    assert letter.id not in admin_document_ids(o.workspace.id, o.admin.id)


def test_a_colleague_who_once_had_a_see_grant_is_a_former_helper_too() -> None:
    """Ruling (re-review of PR #128, minor 3): any grant ever given counts, also `see`."""
    o = office()
    grant = grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=o.hr,
        level=PostGrant.Level.SEE,
        ends_at=timezone.now() + timedelta(days=14),
    )
    letter = _hans_scanned_and_left_in_review(o)
    expire_raw(o, grant)
    _never_actions_refused(o, letter, o.hr)


def test_reopen_refused_for_a_third_partys_scan_says_why() -> None:
    o = office()
    _hans_helps(o)
    letter = o.letters["own_piet"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=o.finance, confirmed_by_ai=True, confirmed_at=timezone.now()
        )
    reopened = _client(o.hr).post(_url(o, letter, "/reopen"), {}, content_type=JSON)
    assert _code(reopened) == (403, "grant_not_allowed"), reopened.content
    assert "gescand" in reopened.json()["message"]


def _hans_scanned_a_letter_on_nobody(o: Office) -> Document:
    """Hans scans a letter for Piet whose name match failed; Anne reads all post."""
    letter = o.letters["unassigned"]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=o.hr, status=Document.Status.NEEDS_REVIEW
        )
    o.state(e=False, d=True, a=True)
    return letter


def _nothing_kept_on_the_unassigned_letter(o: Office, letter: Document, grant: PostGrant) -> None:
    with as_actor(o.workspace, SYSTEM):
        stored = Document.objects.get(id=letter.id)
        assert stored.visibility == Document.Visibility.RESTRICTED
        assert stored.addressee_ids == [o.persons["Piet"].id]
    _nothing_kept_by_hans(o, letter)
    assert "unassigned" not in o.visible(o.hr.id)
    expire_raw(o, grant)
    assert "unassigned" not in o.visible(o.hr.id)


def test_a_confirm_that_names_the_person_and_chooses_private_keeps_no_helper() -> None:
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_a_letter_on_nobody(o)
    response = _confirm(
        o,
        letter,
        o.admin,
        sets_organisation=True,
        label_ids=[],
        addressee_ids=[str(o.persons["Piet"].id)],
        visibility="restricted",
    )
    assert response.status_code == 200, response.content
    _nothing_kept_on_the_unassigned_letter(o, letter, grant)


def test_a_confirm_that_names_the_person_with_the_zorg_label_keeps_no_helper() -> None:
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_a_letter_on_nobody(o)
    with as_actor(o.workspace, SYSTEM):
        Workspace.objects.filter(id=o.workspace.id).update(care_is_private=True)
        zorg = Label.objects.filter(workspace=o.workspace, system_key="zorg").first()
        if zorg is None:
            zorg = Label.objects.create(workspace=o.workspace, name="Zorg", system_key="zorg")
    response = _confirm(
        o,
        letter,
        o.admin,
        sets_organisation=True,
        label_ids=[str(zorg.id)],
        addressee_ids=[str(o.persons["Piet"].id)],
    )
    assert response.status_code == 200, response.content
    _nothing_kept_on_the_unassigned_letter(o, letter, grant)


def test_a_confirm_that_names_the_person_under_a_private_rule_keeps_no_helper() -> None:
    o = office()
    grant = _hans_helps(o)
    letter = _hans_scanned_a_letter_on_nobody(o)
    make_rule(
        o.workspace,
        sender_contains("Gemeente"),
        actions=[("make_private", None, None)],
        mode="auto",
    )
    response = _confirm(
        o,
        letter,
        o.admin,
        sets_organisation=True,
        label_ids=[],
        addressee_ids=[str(o.persons["Piet"].id)],
    )
    assert response.status_code == 200, response.content
    _nothing_kept_on_the_unassigned_letter(o, letter, grant)
