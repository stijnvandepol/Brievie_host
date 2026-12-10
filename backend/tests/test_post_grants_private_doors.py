"""Private post never reaches a helper, by any route (second re-review of PR #128).

I1: an upload for the person with the Zorg label sets the persons first, so the helper is
not kept. I2: a letter made private before its persons are known keeps no scanner who ever
got a grant (a), and a share the system kept for someone the newly named person once
helped goes when that person is set (b). I3: a helper who confirms, also one who sorts the
post, is never kept as the confirmer of the person's letter made private: 409
`grant_letter_private`, nothing stored. Minor 1: a helper's 403 does not depend on the order
of the addressees.
"""

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.documents import organise, visibility
from apps.documents.models import Document, DocumentEvent, DocumentReader, DocumentShare
from apps.labels.models import Label
from apps.people.models import Person, PostGrant
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Workspace
from tests.documents_support import jpeg, metadata_for, upload
from tests.post_grants_support import end_raw, expire_raw, grant_raw
from tests.rules_support import make_rule, sender_contains
from tests.visibility_support import Office, as_actor, office, readers, sees, set_state

if TYPE_CHECKING:
    from apps.rules.models import Rule
    from tests.helpers import Response

JSON = "application/json"


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _code(response: "Response") -> tuple[int, str]:
    body = response.json() if response.content else {}
    return response.status_code, str(body.get("code", "")) if isinstance(body, dict) else ""


def _helps(o: Office, person: str, grantee: User) -> PostGrant:
    return grant_raw(
        o,
        person=o.persons[person],
        grantee=grantee,
        level=PostGrant.Level.HANDLE,
        ends_at=timezone.now() + timedelta(days=14),
    )


def _care(o: Office) -> Label:
    """ "Zorg is privé" on, and the workspace's Zorg label."""
    with as_actor(o.workspace, SYSTEM):
        Workspace.objects.filter(id=o.workspace.id).update(care_is_private=True)
        zorg = Label.objects.filter(workspace=o.workspace, system_key="zorg").first()
        if zorg is None:
            zorg = Label.objects.create(workspace=o.workspace, name="Zorg", system_key="zorg")
    return zorg


def _private_rule(o: Office) -> "Rule":
    return make_rule(
        o.workspace,
        sender_contains("Gemeente"),
        actions=[("make_private", None, None)],
        mode="auto",
    )


def _letter(o: Office, name: str = "unassigned", *, scanned_by: User | None) -> Document:
    letter = o.letters[name]
    with as_actor(o.workspace, SYSTEM):
        Document.objects.filter(id=letter.id).update(
            scanned_by=scanned_by, status=Document.Status.NEEDS_REVIEW
        )
        return Document.objects.get(id=letter.id)


def _url(o: Office, letter: Document, tail: str = "") -> str:
    return f"/api/v1/workspaces/{o.workspace.id}/documents/{letter.id}{tail}"


def _confirm(o: Office, letter: Document, user: User, **extra: object) -> "Response":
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
    return _client(user).post(_url(o, letter, "/confirm"), body, content_type=JSON)


def _stored(o: Office, letter: Document) -> Document:
    with as_actor(o.workspace, SYSTEM):
        return Document.objects.get(id=letter.id)


def _share(o: Office, letter: Document, user: User) -> bool:
    with as_actor(o.workspace, SYSTEM):
        return DocumentShare.objects.filter(document=letter, user=user).exists()


def _keeps_nothing(o: Office, letter: Document, user: User) -> None:
    with as_actor(o.workspace, SYSTEM):
        assert not DocumentShare.objects.filter(document=letter, user=user).exists()
        assert not DocumentReader.objects.filter(document=letter, user=user).exists()


def _by_the_system(o: Office, letter: Document, person: str, origin: str = "name_match") -> None:
    """The autopilot or the name match puts `person` on the letter (no actor)."""
    with as_actor(o.workspace, SYSTEM):
        document = Document.objects.get(id=letter.id)
        with visibility.addressee_scope(document):
            organise.add_addressee(document, o.persons[person], actor=None, origin=origin)


# --- I1: an upload for the person ---------------------------------------------------


def test_a_helpers_upload_for_the_person_with_the_zorg_label_keeps_him_out() -> None:
    """Hans (Piet's vervanger) uploads Piet's care paper with the Zorg label: the persons
    come first, so the label's private flip sees Piet and the upload is left for him."""
    o = office()
    _helps(o, "Piet", o.hr)
    zorg = _care(o)
    page = jpeg()
    response = upload(
        _client(o.hr),
        o.workspace.id,
        [page],
        metadata={
            **metadata_for([page]),
            "kind": "document",
            "title": "Verwijsbrief",
            "document_type": "diploma",
            "person_ids": [str(o.persons["Piet"].id)],
            "label_ids": [str(zorg.id)],
        },
    )
    assert _code(response) == (409, "grant_letter_private"), response.content
    with as_actor(o.workspace, SYSTEM):
        assert not Document.objects.filter(title="Verwijsbrief").exists()
        assert not DocumentShare.objects.filter(user=o.hr).exists()


def test_the_persons_own_upload_with_the_zorg_label_is_private_and_his() -> None:
    o = office()
    _helps(o, "Piet", o.hr)
    zorg = _care(o)
    page = jpeg()
    response = upload(
        _client(o.plain),
        o.workspace.id,
        [page],
        metadata={
            **metadata_for([page]),
            "kind": "document",
            "title": "Verwijsbrief",
            "document_type": "diploma",
            "person_ids": [str(o.persons["Piet"].id)],
            "label_ids": [str(zorg.id)],
        },
    )
    assert response.status_code == 201, response.content
    assert response.json()["visibility"] == "restricted"
    with as_actor(o.workspace, SYSTEM):
        document = Document.objects.get(id=response.json()["id"])
    assert sees(o.plain, document)
    assert not sees(o.hr, document)


# --- I2 (a): made private before its persons are known ------------------------------


def _hans_hands_it_over(o: Office, letter: Document, **extra: object) -> None:
    """Hans, the scanner and Piet's helper, confirms naming Piet: the letter goes to Piet
    (re-review 3 of PR #128: the hand-over), Hans keeps nothing."""
    response = _confirm(o, letter, o.hr, addressee_ids=[str(o.persons["Piet"].id)], **extra)
    assert response.status_code == 200, response.content
    assert response.json()["can_read"] is False
    stored = _stored(o, letter)
    assert stored.status == Document.Status.DONE
    assert stored.visibility == Document.Visibility.RESTRICTED
    assert ("Piet", "addressee") in readers(stored)
    _keeps_nothing(o, letter, o.hr)
    assert not sees(o.hr, stored)


def test_the_autopilots_zorg_keeps_the_scanner_until_the_person_is_named() -> None:
    """Hans scanned Piet's care letter; the autopilot puts Zorg on before any person: the
    letter is private to Hans alone (nobody else sees it). His confirm naming Piet hands it
    over (ruling of re-review 3, replacing the earlier "never kept" (a))."""
    o = office()
    grant = _helps(o, "Piet", o.hr)
    zorg = _care(o)
    letter = _letter(o, scanned_by=o.hr)
    with as_actor(o.workspace, SYSTEM):
        organise.add_label(_stored(o, letter), zorg, actor=None, origin="ai")
    stored = _stored(o, letter)
    assert stored.visibility == Document.Visibility.RESTRICTED
    assert readers(stored) == {("Hans", "share")}
    _hans_hands_it_over(o, letter, label_ids=[str(zorg.id)])
    expire_raw(o, grant)
    assert not sees(o.hr, _stored(o, letter))


def test_a_private_rule_before_the_persons_keeps_the_scanner_until_the_person_is_named() -> None:
    o = office()
    _helps(o, "Piet", o.hr)
    rule = _private_rule(o)
    letter = _letter(o, scanned_by=o.hr)
    with as_actor(o.workspace, SYSTEM):
        result = visibility.make_private(
            _stored(o, letter), actor=AuditActor.system(), origin="rule", rule=rule
        )
    assert result == "made_private"
    assert readers(_stored(o, letter)) == {("Hans", "share")}
    _hans_hands_it_over(o, letter)


def test_made_private_by_hand_before_the_persons_keeps_the_scanner_until_named() -> None:
    """Sandra (sorts the post) makes the letter Hans scanned private: both keep it until
    Piet, who once helped Hans, is named; then Hans's keep goes, Sandra's stays."""
    o = office()
    _helps(o, "Piet", o.hr)
    letter = _letter(o, scanned_by=o.hr)
    response = _client(o.sorter).put(
        _url(o, letter, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content
    assert _stored(o, letter).visibility == Document.Visibility.RESTRICTED
    assert _share(o, letter, o.sorter)
    assert _share(o, letter, o.hr)
    _by_the_system(o, letter, "Piet")
    _keeps_nothing(o, letter, o.hr)
    assert _share(o, letter, o.sorter)
    assert ("Piet", "addressee") in readers(_stored(o, letter))


def test_a_delen_met_save_by_another_reader_does_not_launder_the_helpers_keep() -> None:
    """Re-review 4, I1 (office): Sandra makes the letter Hans scanned private (Hans kept
    as scanner), adds Femke through "Delen met" (the dialog sends Hans back too), then
    confirms naming Piet: Hans's keep still goes."""
    o = office()
    _helps(o, "Piet", o.hr)
    letter = _letter(o, scanned_by=o.hr)
    sorter = _client(o.sorter)
    made = sorter.put(
        _url(o, letter, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": []},
        content_type=JSON,
    )
    assert made.status_code == 200, made.content
    assert _share(o, letter, o.hr)
    resent = sorter.put(
        _url(o, letter, "/visibility"),
        {
            "visibility": "restricted",
            "shared_user_ids": [str(o.hr.id), str(o.sorter.id), str(o.finance.id)],
        },
        content_type=JSON,
    )
    assert resent.status_code == 200, resent.content
    assert _share(o, letter, o.finance)
    confirmed = _confirm(o, letter, o.sorter, addressee_ids=[str(o.persons["Piet"].id)])
    assert confirmed.status_code == 200, confirmed.content
    _keeps_nothing(o, letter, o.hr)
    assert not sees(o.hr, _stored(o, letter))
    assert ("Piet", "addressee") in readers(_stored(o, letter))


# --- I2 (b): a kept share goes when the person is named ----------------------------


def test_a_kept_scanner_share_goes_when_a_person_who_helped_is_named() -> None:
    """The letter is on Jan (no grant) when a rule makes it private: Hans, its scanner, is
    kept. The name match adds Piet, who gave Hans a grant: Hans's kept share goes."""
    o = office()
    _helps(o, "Piet", o.hr)
    rule = _private_rule(o)
    letter = _letter(o, "only_directie", scanned_by=o.hr)
    with as_actor(o.workspace, SYSTEM):
        result = visibility.make_private(
            _stored(o, letter), actor=AuditActor.system(), origin="rule", rule=rule
        )
    assert result == "made_private"
    assert _share(o, letter, o.hr)
    _by_the_system(o, letter, "Piet")
    stored = _stored(o, letter)
    assert stored.visibility == Document.Visibility.RESTRICTED
    _keeps_nothing(o, letter, o.hr)
    assert ("Piet", "addressee") in readers(stored)
    with as_actor(o.workspace, SYSTEM):
        assert DocumentEvent.objects.filter(
            document=letter, kind=DocumentEvent.Kind.SHARE_REMOVED, actor__isnull=True
        ).exists()


def test_a_chosen_share_stays_when_the_person_is_named() -> None:
    """A share somebody chose ("Delen met") is not the system's keep: it stays."""
    o = office()
    _helps(o, "Piet", o.hr)
    letter = _letter(o, "only_directie", scanned_by=o.sorter)
    response = _client(o.sorter).put(
        _url(o, letter, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": [str(o.hr.id)]},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content
    _by_the_system(o, letter, "Piet")
    assert _share(o, letter, o.hr)


def test_an_admin_who_once_helped_loses_only_the_scanner_keep() -> None:
    """Anne (admin, "Beheerders lezen alle post" off) once helped Piet. A letter she scanned
    that a rule made private keeps her as scanner (an admin, so not left out); naming Piet
    takes that keep away."""
    o = office()
    end_raw(o, _helps(o, "Piet", o.admin))
    rule = _private_rule(o)
    letter = _letter(o, scanned_by=o.admin)
    with as_actor(o.workspace, SYSTEM):
        result = visibility.make_private(
            _stored(o, letter), actor=AuditActor.system(), origin="rule", rule=rule
        )
    assert result == "made_private"
    assert _share(o, letter, o.admin)
    _by_the_system(o, letter, "Piet")
    _keeps_nothing(o, letter, o.admin)
    assert ("Piet", "addressee") in readers(_stored(o, letter))


def test_an_admin_who_once_helped_keeps_what_she_made_private() -> None:
    o = office()
    end_raw(o, _helps(o, "Piet", o.admin))
    letter = _letter(o, scanned_by=o.sorter)
    o.state(e=False, d=True, a=True)
    response = _client(o.admin).put(
        _url(o, letter, "/visibility"),
        {"visibility": "restricted", "shared_user_ids": []},
        content_type=JSON,
    )
    assert response.status_code == 200, response.content
    o.state(e=False, d=True, a=False)
    _by_the_system(o, letter, "Piet")
    assert _share(o, letter, o.admin)
    assert sees(o.admin, _stored(o, letter))


def test_a_person_without_an_account_leaves_the_letter_private_without_the_helper() -> None:
    """Jan has no account; an admin gave Hans a grant on Jan's post. Naming Jan takes
    Hans's kept share away; nobody else reads it, so the admins read it: never visible,
    never unreadable, never Hans's."""
    o = office()
    _helps(o, "Jan", o.hr)
    rule = _private_rule(o)
    letter = _letter(o, "only_directie", scanned_by=o.hr)
    with as_actor(o.workspace, SYSTEM):
        visibility.make_private(
            _stored(o, letter), actor=AuditActor.system(), origin="rule", rule=rule
        )
    assert _share(o, letter, o.hr)
    _by_the_system(o, letter, "Jan")
    stored = _stored(o, letter)
    assert stored.visibility == Document.Visibility.RESTRICTED
    _keeps_nothing(o, letter, o.hr)
    assert not sees(o.hr, stored)
    # Nobody else reads it: the admins do (re-review 3, minor 2), never nobody.
    assert sees(o.admin, stored)


# --- I3: a helper confirms the person's letter and it becomes private ---------------


@pytest.fixture(params=["chosen", "zorg", "rule"])
def way(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def _private_extra(o: Office, way: str) -> dict[str, object]:
    if way == "chosen":
        return {"visibility": "restricted"}
    if way == "zorg":
        return {"label_ids": [str(_care(o).id)]}
    _private_rule(o)
    return {}


def _nothing_stored(o: Office, letter: Document, user: User) -> None:
    stored = _stored(o, letter)
    assert stored.status == Document.Status.NEEDS_REVIEW
    assert stored.visibility == Document.Visibility.WORKSPACE
    assert stored.addressee_ids == []
    _keeps_nothing(o, letter, user)


def test_a_helper_who_sorts_the_post_is_not_kept_on_the_persons_private_letter(way: str) -> None:
    o = office()
    _helps(o, "Piet", o.hr)
    with as_actor(o.workspace, SYSTEM):
        set_state(o.workspace, e=False, d=True, a=False, sorters=[o.hr])
    letter = _letter(o, scanned_by=None)
    response = _confirm(
        o, letter, o.hr, addressee_ids=[str(o.persons["Piet"].id)], **_private_extra(o, way)
    )
    assert _code(response) == (409, "grant_letter_private"), response.content
    _nothing_stored(o, letter, o.hr)


def test_a_helper_who_confirms_his_own_scan_hands_it_over(way: str) -> None:
    """Minor 2 of re-review 2, ruled again in re-review 3: the scanner's confirm that makes
    the letter Piet's and private hands it over to Piet."""
    o = office()
    _helps(o, "Piet", o.hr)
    letter = _letter(o, scanned_by=o.hr)
    _hans_hands_it_over(o, letter, **_private_extra(o, way))


# --- Minor 1: the order of the addressees ------------------------------------------


@pytest.mark.parametrize("names", [("Piet", "Jan"), ("Jan", "Piet")])
def test_a_helpers_confirm_does_not_depend_on_the_order_of_the_addressees(
    names: tuple[str, str],
) -> None:
    o = office()
    _helps(o, "Piet", o.hr)
    letter = _letter(o, scanned_by=o.hr)
    response = _confirm(o, letter, o.hr, addressee_ids=[str(o.persons[n].id) for n in names])
    assert response.status_code == 200, response.content
    with as_actor(o.workspace, SYSTEM):
        assert set(_stored(o, letter).addressee_ids) == {
            Person.objects.get(id=o.persons[n].id).id for n in names
        }


def test_kept_as_has_a_database_default() -> None:
    """Minor 6 of re-review 3: a raw INSERT that leaves `kept_as` out keeps working."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_name = 'documents_documentshare' AND column_name = 'kept_as'"
        )
        row = cursor.fetchone()
    assert row is not None
    assert row[0] == "''::character varying"
