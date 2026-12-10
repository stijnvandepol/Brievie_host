"""Private post never reaches a helper, in Thuis too (third re-review of PR #128).

In a Thuis workspace everyone sees all post, care is private and emergency access is off.
Every member there "owns" every visible letter by the sees-all arm, so `only_through_grant`
is never true: a non-admin whom a person on the letter ever gave a grant counts as a helper
by that grant itself. Bob helps Carla (an account); Oma has no account; Anne is the admin.

- No door keeps a helper as a reader of the person's letter made private: by hand it is
  refused (403, or 409 in a request that makes it the person's), by the label, a rule or
  the confirm's retry the helper is not kept (409 when he is not the scanner).
- The scanner stays the reader of a letter he scanned when it becomes private before its
  persons are known; a confirm that names the person hands it over (the person reads, the
  helper's keep goes), for an admin who once helped as well.
- A letter on a person without an account does not become unreadable: the admins read it.
"""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.documents import organise, visibility
from apps.documents.models import (
    Document,
    DocumentEvent,
    DocumentLabel,
    DocumentReader,
    DocumentShare,
    DocumentSuggestion,
)
from apps.labels.models import Label
from apps.people.models import PostGrant
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Workspace
from tests.documents_support import jpeg, metadata_for, upload
from tests.rules_support import make_rule, sender_contains
from tests.visibility_support import Home, as_actor, home, letter, readers, sees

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


def _thuis() -> Home:
    h = home()
    with as_actor(h.workspace, SYSTEM):
        stored = Workspace.objects.get(id=h.workspace.id)
    assert stored.everyone_sees_all
    assert stored.care_is_private
    assert not stored.emergency_access
    return h


def _grant(h: Home, person: str, grantee: User, *, ended: bool = False) -> PostGrant:
    """As the services would give it: by the person when linked, else by Anne."""
    target = h.persons[person]
    with as_actor(h.workspace, SYSTEM):
        grant = PostGrant.objects.create(
            workspace=h.workspace,
            person=target,
            grantee=grantee,
            level=PostGrant.Level.HANDLE,
            ends_at=timezone.now() + timedelta(days=14),
            granted_by_id=target.user_id or h.anne.id,
            origin=PostGrant.Origin.PERSON if target.user_id else PostGrant.Origin.ADMIN,
        )
        if ended:
            PostGrant.objects.filter(id=grant.id).update(
                ended_at=timezone.now(), end_reason=PostGrant.EndReason.PERSON
            )
    return grant


def _zorg(h: Home) -> Label:
    with as_actor(h.workspace, SYSTEM):
        return Label.objects.get(workspace=h.workspace, system_key="zorg")


def _private_rule(h: Home) -> None:
    make_rule(
        h.workspace,
        sender_contains("Gemeente"),
        actions=[("make_private", None, None)],
        mode="auto",
    )


def _url(h: Home, doc: Document, tail: str = "") -> str:
    return f"/api/v1/workspaces/{h.workspace.id}/documents/{doc.id}{tail}"


def _confirm(h: Home, doc: Document, user: User, **extra: object) -> "Response":
    body: dict[str, object] = {
        "sender": "Gemeente",
        "document_type": "",
        "summary": "",
        "summary_by_ai": False,
        "tasks": [],
        "sets_organisation": True,
        "label_ids": [],
        **extra,
    }
    return _client(user).post(_url(h, doc, "/confirm"), body, content_type=JSON)


def _stored(h: Home, doc: Document) -> Document:
    with as_actor(h.workspace, SYSTEM):
        return Document.objects.get(id=doc.id)


def _keeps_nothing(h: Home, doc: Document, user: User) -> None:
    with as_actor(h.workspace, SYSTEM):
        assert not DocumentShare.objects.filter(document=doc, user=user).exists()
        assert not DocumentReader.objects.filter(document=doc, user=user).exists()


def _visible_and_untouched(h: Home, doc: Document) -> None:
    stored = _stored(h, doc)
    assert stored.visibility == Document.Visibility.WORKSPACE
    _keeps_nothing(h, doc, h.bob)


def _carlas_letter(h: Home, *, scanned_by: User | None = None) -> Document:
    return letter(
        h.workspace, on=[h.persons["Carla"]], scanned_by=scanned_by, status="needs_review"
    )


# --- By hand: refused --------------------------------------------------------------


def test_thuis_the_labels_endpoint_with_zorg_is_refused_for_a_helper() -> None:
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _carlas_letter(h)
    response = _client(h.bob).put(
        _url(h, doc, "/labels"), {"label_ids": [str(_zorg(h).id)]}, content_type=JSON
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    _visible_and_untouched(h, doc)
    with as_actor(h.workspace, SYSTEM):
        assert not DocumentLabel.objects.filter(document=doc).exists()


def test_thuis_an_accepted_zorg_proposal_is_refused_for_a_helper() -> None:
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _carlas_letter(h)
    with as_actor(h.workspace, SYSTEM):
        proposal = DocumentSuggestion.objects.create(
            workspace=h.workspace,
            document=doc,
            action=DocumentSuggestion.Action.ADD_LABEL,
            label=_zorg(h),
            origin="ai",
            confidence="0.900",
        )
    response = _client(h.bob).post(
        _url(h, doc, f"/suggestions/{proposal.id}/accept"), {}, content_type=JSON
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    _visible_and_untouched(h, doc)


def test_thuis_private_by_hand_is_refused_for_a_helper() -> None:
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _carlas_letter(h)
    response = _client(h.bob).put(
        _url(h, doc, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": []},
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    _visible_and_untouched(h, doc)


@pytest.fixture(params=["chosen", "zorg", "rule", "retry"])
def way(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def _make_private_in_the_confirm(h: Home, doc: Document, way: str) -> dict[str, object]:
    if way == "chosen":
        return {"visibility": "restricted"}
    if way == "zorg":
        return {"label_ids": [str(_zorg(h).id)]}
    if way == "rule":
        _private_rule(h)
        return {}
    # The Zorg label came before anyone could read it (skipped); the confirm retries.
    with as_actor(h.workspace, SYSTEM):
        DocumentLabel.objects.create(workspace=h.workspace, document=doc, label=_zorg(h))
        DocumentEvent.objects.create(
            workspace=h.workspace,
            document=doc,
            kind=DocumentEvent.Kind.PRIVATE_SKIPPED,
            origin=DocumentEvent.Origin.AI,
        )
    return {"label_ids": [str(_zorg(h).id)]}


def test_thuis_a_helpers_confirm_of_the_persons_letter_never_keeps_him(way: str) -> None:
    """The letter is Carla's already; Bob (not its scanner) confirms it with the same
    addressee and it becomes private: left for Carla, 409, nothing stored."""
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _carlas_letter(h, scanned_by=h.anne)
    extra = _make_private_in_the_confirm(h, doc, way)
    response = _confirm(h, doc, h.bob, addressee_ids=[str(h.persons["Carla"].id)], **extra)
    assert _code(response) == (409, "grant_letter_private"), response.content
    stored = _stored(h, doc)
    assert stored.status == Document.Status.NEEDS_REVIEW
    _visible_and_untouched(h, doc)


def _upload_for_carla(h: Home, **fields: object) -> "Response":
    page = jpeg()
    return upload(
        _client(h.bob),
        h.workspace.id,
        [page],
        metadata={
            **metadata_for([page]),
            "kind": "document",
            "title": "Verwijsbrief",
            "document_type": "diploma",
            "person_ids": [str(h.persons["Carla"].id)],
            **fields,
        },
    )


@pytest.mark.parametrize("how", ["private", "zorg"])
def test_thuis_a_helpers_upload_for_the_person_made_private_is_refused(how: str) -> None:
    h = _thuis()
    _grant(h, "Carla", h.bob)
    fields: dict[str, object] = (
        {"private": True} if how == "private" else {"label_ids": [str(_zorg(h).id)]}
    )
    response = _upload_for_carla(h, **fields)
    assert _code(response) == (409, "grant_letter_private"), response.content
    with as_actor(h.workspace, SYSTEM):
        assert not Document.objects.filter(title="Verwijsbrief").exists()
        assert not DocumentShare.objects.filter(user=h.bob).exists()


# --- The scanner keeps it until the person is named ------------------------------


def _scanned_and_zorg_before_anyone(h: Home, scanner: User) -> Document:
    """The scanner scanned a care letter; the autopilot put Zorg on before any person."""
    doc = letter(h.workspace, scanned_by=scanner, status="needs_review")
    with as_actor(h.workspace, SYSTEM):
        organise.add_label(_stored(h, doc), _zorg(h), actor=None, origin="ai")
    return _stored(h, doc)


def test_thuis_a_care_letter_a_helper_scanned_stays_private_to_him() -> None:
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _scanned_and_zorg_before_anyone(h, h.bob)
    assert doc.visibility == Document.Visibility.RESTRICTED
    assert readers(doc) == {("Bob", "share")}
    assert not sees(h.anne, doc)
    assert not sees(h.carla, doc)


def _hands_over(h: Home, doc: Document, scanner: User, person: str) -> None:
    response = _confirm(
        h, doc, scanner, label_ids=[str(_zorg(h).id)], addressee_ids=[str(h.persons[person].id)]
    )
    assert response.status_code == 200, response.content
    assert response.json()["can_read"] is False
    stored = _stored(h, doc)
    assert stored.status == Document.Status.DONE
    assert stored.visibility == Document.Visibility.RESTRICTED
    _keeps_nothing(h, doc, scanner)
    assert not sees(scanner, stored)


def test_thuis_the_helpers_confirm_naming_the_person_hands_it_over() -> None:
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _scanned_and_zorg_before_anyone(h, h.bob)
    _hands_over(h, doc, h.bob, "Carla")
    assert sees(h.carla, _stored(h, doc))
    assert not sees(h.anne, _stored(h, doc))


def test_thuis_an_admin_who_once_helped_hands_it_over_too() -> None:
    h = _thuis()
    _grant(h, "Carla", h.anne, ended=True)
    doc = _scanned_and_zorg_before_anyone(h, h.anne)
    assert readers(doc) == {("Anne", "share")}
    _hands_over(h, doc, h.anne, "Carla")
    assert sees(h.carla, _stored(h, doc))


def test_thuis_naming_a_person_without_an_account_leaves_it_to_the_admins() -> None:
    """Oma has no account and emergency access is off: when Bob's keep goes, the admins
    read the letter (never nobody, never the household)."""
    h = _thuis()
    _grant(h, "Oma", h.bob)
    doc = _scanned_and_zorg_before_anyone(h, h.bob)
    _hands_over(h, doc, h.bob, "Oma")
    stored = _stored(h, doc)
    assert sees(h.anne, stored)
    assert not sees(h.carla, stored)


def test_thuis_the_order_of_the_requests_does_not_change_the_outcome() -> None:
    """Bob first accepts the Carla chip, then confirms with the same addressees and Zorg:
    the same hand-over as naming Carla in the confirm itself."""
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = letter(h.workspace, scanned_by=h.bob, status="needs_review")
    with as_actor(h.workspace, SYSTEM):
        chip = DocumentSuggestion.objects.create(
            workspace=h.workspace,
            document=doc,
            action=DocumentSuggestion.Action.ADD_ADDRESSEE,
            person=h.persons["Carla"],
            origin="ai",
            confidence="0.900",
        )
    accepted = _client(h.bob).post(
        _url(h, doc, f"/suggestions/{chip.id}/accept"), {}, content_type=JSON
    )
    assert accepted.status_code == 200, accepted.content
    _hands_over(h, doc, h.bob, "Carla")
    assert sees(h.carla, _stored(h, doc))


def test_thuis_a_kept_share_sent_again_stays_a_keep() -> None:
    """Re-review 4, I1: the share dialog sends every current share back, so a share that
    is only sent again keeps its `kept_as`; only a newly added share is chosen."""
    h = _thuis()
    doc = letter(h.workspace, on=[h.persons["Oma"]], scanned_by=h.bob)
    with as_actor(h.workspace, SYSTEM):
        visibility.make_private(
            _stored(h, doc), actor=AuditActor.system(), origin="rule", share_user_ids=[h.anne.id]
        )
        assert DocumentShare.objects.get(document=doc, user=h.bob).kept_as == "scanner"
    shares = {
        "visibility": "restricted",
        "shared_user_ids": [str(h.bob.id), str(h.anne.id), str(h.carla.id)],
    }
    response = _client(h.anne).put(_url(h, doc, "/visibility"), shares, content_type=JSON)
    assert response.status_code == 200, response.content
    with as_actor(h.workspace, SYSTEM):
        assert DocumentShare.objects.get(document=doc, user=h.bob).kept_as == "scanner"
        assert DocumentShare.objects.get(document=doc, user=h.carla).kept_as == ""


def test_thuis_a_share_saved_again_by_another_reader_does_not_launder_the_keep() -> None:
    """Bob scanned Carla's care letter (private to him); he shares it with Anne, Anne saves
    "Delen met" again, then Bob's confirm naming Carla hands it over all the same."""
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _scanned_and_zorg_before_anyone(h, h.bob)
    added = _client(h.bob).put(
        _url(h, doc, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": [str(h.bob.id), str(h.anne.id)]},
        content_type=JSON,
    )
    assert added.status_code == 200, added.content
    again = _client(h.anne).put(
        _url(h, doc, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": [str(h.bob.id), str(h.anne.id)]},
        content_type=JSON,
    )
    assert again.status_code == 200, again.content
    _hands_over(h, doc, h.bob, "Carla")
    assert sees(h.carla, _stored(h, doc))


def test_thuis_the_only_admin_who_once_helped_keeps_the_letter_readable() -> None:
    """Re-review 4, I2: Anne is the only admin and once helped Oma (no account, no manager;
    emergency access off). Her confirm naming Oma drops her scanner keep, and she reads it
    again as the admin: the letter never has no reader."""
    h = _thuis()
    _grant(h, "Oma", h.anne, ended=True)
    doc = _scanned_and_zorg_before_anyone(h, h.anne)
    response = _confirm(
        h, doc, h.anne, label_ids=[str(_zorg(h).id)], addressee_ids=[str(h.persons["Oma"].id)]
    )
    assert response.status_code == 200, response.content
    stored = _stored(h, doc)
    assert stored.visibility == Document.Visibility.RESTRICTED
    assert readers(stored) == {("Anne", "share")}
    with as_actor(h.workspace, SYSTEM):
        assert DocumentShare.objects.get(document=doc, user=h.anne).kept_as == "admin"
    assert sees(h.anne, stored)
    assert not sees(h.bob, stored)


def _skipped_care_letter_for_oma(h: Home) -> Document:
    """A care letter without a scanner: the autopilot's Zorg found nobody to read it."""
    doc = letter(h.workspace, status="needs_review")
    with as_actor(h.workspace, SYSTEM):
        organise.add_label(_stored(h, doc), _zorg(h), actor=None, origin="ai")
    assert _stored(h, doc).visibility == Document.Visibility.WORKSPACE
    return doc


def test_thuis_the_confirm_makes_a_skipped_care_letter_private() -> None:
    """The positive path of the confirm's retry: Carla names Oma; the letter becomes
    private and Carla, who confirmed it, reads it."""
    h = _thuis()
    doc = _skipped_care_letter_for_oma(h)
    response = _confirm(
        h, doc, h.carla, label_ids=[str(_zorg(h).id)], addressee_ids=[str(h.persons["Oma"].id)]
    )
    assert response.status_code == 200, response.content
    stored = _stored(h, doc)
    assert stored.visibility == Document.Visibility.RESTRICTED
    assert sees(h.carla, stored)
    assert not sees(h.bob, stored)


def test_thuis_a_helpers_confirm_of_a_skipped_care_letter_is_left_for_the_person() -> None:
    """Re-review 4, minor 1: Bob once helped Oma and confirms the skipped care letter
    naming her. The retry is not skipped for him: he is not kept, so the letter is left
    for the person (409) instead of staying visible."""
    h = _thuis()
    _grant(h, "Oma", h.bob, ended=True)
    doc = _skipped_care_letter_for_oma(h)
    response = _confirm(
        h, doc, h.bob, label_ids=[str(_zorg(h).id)], addressee_ids=[str(h.persons["Oma"].id)]
    )
    assert _code(response) == (409, "grant_letter_private"), response.content
    assert _stored(h, doc).status == Document.Status.NEEDS_REVIEW


def test_thuis_a_helper_does_not_share_the_persons_letter_with_himself() -> None:
    """Re-review 4, minor 2: on a visible letter of Carla, Bob (her helper) may not add
    himself as a share; the share would outlive his grant."""
    h = _thuis()
    _grant(h, "Carla", h.bob)
    doc = _carlas_letter(h)
    response = _client(h.bob).put(
        _url(h, doc, "/visibility"),
        {"visibility": "workspace", "shared_user_ids": [str(h.bob.id)]},
        content_type=JSON,
    )
    assert _code(response) == (403, "grant_not_allowed"), response.content
    _visible_and_untouched(h, doc)
