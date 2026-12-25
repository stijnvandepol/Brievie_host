"""An administrator chooses what never goes to the AI ("Nooit naar AI"): `listAiExclusions`,
`setAiExclusion`, the one flag members read, and what happens to a choice when its person is
deleted, archived or makes way for another (AI and privacy, part B)."""

import logging
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from decimal import Decimal
from types import ModuleType
from typing import TYPE_CHECKING, Final

import pytest
from django.db import DatabaseError, IntegrityError, connections
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.models import WorkspaceAuditEvent
from apps.common.errors import ApiError
from apps.common.text import normalise
from apps.documents.models import Document, NewPersonSuggestion
from apps.people import post_grants
from apps.people.models import Person
from apps.people.services import ensure_person_for_member
from apps.pipeline import api as pipeline_api
from apps.pipeline import exclusion_settings, settings_service
from apps.pipeline.exclusion_settings import MAX_KNOWN_SENDERS, MAX_SENDERS, Target
from apps.pipeline.models import AIExclusion, AISettings
from apps.pipeline.subjects import SUBJECTS, subject_words
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.ai_privacy_support import everything_stored, external_with_consent, keep_from_ai
from tests.documents_support import admin_of, bearer_for, make_person
from tests.factories import TEST_PASSWORD, UserFactory
from tests.members_support import as_user, join, workspace_rows
from tests.test_leak_ai_exclusions import SERVER_READS, WORKSPACE_READS
from tests.test_pipeline_exclusions import ai_on
from tests.test_pipeline_steps import make_document, run
from tests.visibility_support import as_actor, home, letter, office, restrict_raw, sees

if TYPE_CHECKING:
    from tests.helpers import Response

PERSON: Final = "Jan de Vries"
SENDER: Final = "Vattenfall"
KINDS: Final = ("person", "sender", "subject", "source")
type Body = dict[str, object]


def _url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/ai/exclusions"


def _put(client: Client, workspace: Workspace, body: Body) -> "Response":
    return client.put(_url(workspace), body, content_type="application/json")


def _target(workspace: Workspace, kind: str) -> Body:
    """A choice of `kind`; its person is made for it."""
    if kind == "person":
        return {"kind": kind, "person_id": str(make_person(workspace, PERSON).id)}
    if kind == "sender":
        return {"kind": kind, "sender": SENDER}
    return {"kind": kind, "code": "health" if kind == "subject" else "watch_folder"}


def _audit(workspace: Workspace) -> list[WorkspaceAuditEvent]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(
            WorkspaceAuditEvent.objects.filter(code="ai_exclusion_changed").order_by(
                "created_at", "id"
            )
        )


def _rows(workspace: Workspace) -> list[Body]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return [dict(row) for row in AIExclusion.objects.order_by("id").values()]


def _stands(body: Body, target: Body) -> bool:
    """Whether the answered list `body` has `target` on "Nooit"."""
    persons, senders, subjects = body["persons"], body["senders"], body["subjects"]
    assert isinstance(persons, list)
    assert isinstance(senders, list)
    assert isinstance(subjects, list)
    if target["kind"] == "person":
        return {"id": target["person_id"], "name": PERSON} in persons
    if target["kind"] == "sender":
        return target["sender"] in senders
    if target["kind"] == "subject":
        return target["code"] in [s["code"] for s in subjects if s["never"]]
    return body["scan_folder"] is True


# --- one choice, on and off ---------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_a_choice_goes_on_without_a_question_and_off_with_one(ws_a: Workspace, kind: str) -> None:
    client = as_user(admin_of(ws_a))
    target = _target(ws_a, kind)
    assert not _stands(client.get(_url(ws_a)).json(), target)

    on = _put(client, ws_a, {**target, "never": True})

    assert on.status_code == 200, on.json()
    assert _stands(on.json(), target)
    assert on.json() == client.get(_url(ws_a)).json()
    before = (_rows(ws_a), everything_stored(ws_a))
    assert len(before[0]) == 1

    refused = _put(client, ws_a, {**target, "never": False})

    assert (refused.status_code, refused.json()) == (
        409,
        {
            "code": "ai_exclusion_confirm_needed",
            "message": "Nieuwe brieven die hierdoor thuisbleven, gaan dan weer naar de AI.",
        },
    )
    assert (_rows(ws_a), everything_stored(ws_a)) == before

    off = _put(client, ws_a, {**target, "never": False, "confirmed": True})

    assert off.status_code == 200, off.json()
    assert not _stands(off.json(), target)
    assert _rows(ws_a) == []


@pytest.mark.parametrize("kind", KINDS)
def test_one_audit_row_per_change_that_names_nobody(ws_a: Workspace, kind: str) -> None:
    admin = admin_of(ws_a)
    client = as_user(admin)
    target = _target(ws_a, kind)
    # What is so already changes nothing, so it asks nothing and leaves no row.
    for never in (False, True, True):
        assert _put(client, ws_a, {**target, "never": never}).status_code == 200
    for _again in range(2):
        body = {**target, "never": False, "confirmed": True}
        assert _put(client, ws_a, body).status_code == 200

    on, off = _audit(ws_a)

    code = {"code": target["code"]} if "code" in target else {}
    assert on.values == {"kind": kind, "on": True, **code}
    assert off.values == {"kind": kind, "on": False, **code}
    for row in (on, off):
        assert (row.actor_id, row.target_kind, row.target_id, row.target_name) == (
            admin.id,
            "workspace",
            ws_a.id,
            "",
        )


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "brief", "code": "health"},
        {"kind": "", "code": "health"},
        {"kind": "person"},
        {"kind": "person", "person_id": str(uuid.uuid4()), "sender": SENDER},
        {"kind": "person", "person_id": str(uuid.uuid4()), "code": "health"},
        {"kind": "sender", "sender": SENDER, "person_id": str(uuid.uuid4())},
        {"kind": "sender", "sender": SENDER, "code": "health"},
        {"kind": "sender"},
        {"kind": "sender", "sender": " V "},
        {"kind": "sender", "sender": "V B.V."},
        {"kind": "sender", "sender": "V" * 201},
        # 200 characters, but every one of them folds to two.
        {"kind": "sender", "sender": "ß" * 200},
        {"kind": "sender", "sender": "-- ... --"},
        {"kind": "sender", "sender": "Klant 123456782"},
        {"kind": "sender", "sender": "Klant [BSN]"},
        # Nothing left without what nobody sees; a control character; half a character, which
        # the database cannot store.
        {"kind": "sender", "sender": "\u200b\u00ad\u202e"},
        {"kind": "sender", "sender": "Klant 1234\u200b56782"},
        {"kind": "sender", "sender": "Vatten\x07fall"},
        {"kind": "sender", "sender": "Vatten\ud800fall"},
        {"kind": "subject"},
        {"kind": "subject", "code": "watch_folder"},
        {"kind": "subject", "code": "religion"},
        {"kind": "subject", "code": "health", "sender": SENDER},
        {"kind": "subject", "code": "health", "person_id": str(uuid.uuid4())},
        {"kind": "source"},
        {"kind": "source", "code": "health"},
        {"kind": "source", "code": "watch_folder", "sender": SENDER},
    ],
)
@pytest.mark.parametrize("never", [True, False])
def test_a_choice_that_does_not_fit_its_kind_is_refused(
    ws_a: Workspace, caplog: pytest.LogCaptureFixture, body: Body, never: bool
) -> None:
    before = everything_stored(ws_a)

    with caplog.at_level(logging.DEBUG):
        response = _put(as_user(admin_of(ws_a)), ws_a, {**body, "never": never, "confirmed": True})

    assert (response.status_code, response.json()["code"]) == (422, "ai_exclusion_invalid")
    sent = [
        str(value) for name, value in body.items() if name != "kind" and len(str(value).strip()) > 1
    ]
    for told in (response.json()["message"], *caplog.messages):
        assert not any(value in told for value in sent)
    assert (_rows(ws_a), everything_stored(ws_a)) == ([], before)


def test_a_database_error_never_tells_the_name(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The text of a constraint error holds the row's values."""

    def refused(self: AIExclusion, **_options: object) -> None:
        raise IntegrityError(f"DETAIL: Failing row contains ({self.sender}).")

    monkeypatch.setattr(AIExclusion, "save", refused)
    target = Target("sender", sender=SENDER)

    with (
        caplog.at_level(logging.DEBUG),
        workspace_context(ws_a.id, actor=admin_of(ws_a).id),
        pytest.raises(ApiError) as error,
    ):
        exclusion_settings.set_exclusion(
            workspace_id=ws_a.id,
            target=target,
            never=True,
            confirmed=False,
            actor=settings_service.Actor(),
        )

    assert (error.value.status, error.value.code) == (409, "try_again")
    assert (error.value.__context__, error.value.__cause__) == (None, None)
    assert SENDER not in "".join(traceback.format_exception(error.value))
    assert SENDER not in caplog.text
    assert SENDER not in repr(target)


# --- senders ------------------------------------------------------------------------------


def test_a_sender_with_and_without_its_legal_form_is_one(ws_a: Workspace) -> None:
    client = as_user(admin_of(ws_a))
    for sender in ("Vattenfall", "Vattenfall N.V.", "VATTENFALL"):
        body: Body = {"kind": "sender", "sender": sender, "never": True}
        assert _put(client, ws_a, body).json()["senders"] == ["Vattenfall"]
    assert len(_audit(ws_a)) == 1

    off: Body = {
        "kind": "sender",
        "sender": "vattenfall n.v.",
        "never": False,
        "confirmed": True,
    }
    assert _put(client, ws_a, off).json()["senders"] == []


def test_a_sender_keeps_its_spelling(ws_a: Workspace) -> None:
    """A short name counts only as it was typed or in capitals."""
    client = as_user(admin_of(ws_a))

    for sender in ("  Ns ", "ING  Bank\nN.V."):
        body: Body = {"kind": "sender", "sender": sender, "never": True}
        assert _put(client, ws_a, body).status_code == 200

    assert client.get(_url(ws_a)).json()["senders"] == ["ING Bank N.V.", "Ns"]


@pytest.mark.usefixtures("without_preset_rules")
@pytest.mark.parametrize(
    ("pasted", "stored"),
    [
        ("Vatten\u00adfall", "Vattenfall"),
        ("\u200bVattenfall\u200b N.V.\ufeff", "Vattenfall N.V."),
        ("\u202aVattenfall\u202c", "Vattenfall"),
        # A short name counts only in its own spelling, so what is stored must be clean.
        ("N\u200bs", "Ns"),
    ],
)
def test_a_pasted_sender_is_stored_without_what_nobody_sees_and_found(
    ws_a: Workspace, pasted: str, stored: str
) -> None:
    provider = ai_on(ws_a, "external")
    client = as_user(admin_of(ws_a))

    response = _put(client, ws_a, {"kind": "sender", "sender": pasted, "never": True})

    assert response.status_code == 200, response.json()
    assert response.json()["senders"] == [stored]
    document = make_document(ws_a, text=f"{stored}\nPostbus 1\nUw meterstand is verwerkt.")
    run(ws_a, document, provider)
    assert provider.requests == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Document.objects.get(id=document.id).ai_kept_reason == "sender"


def test_the_list_of_senders_has_an_end(ws_a: Workspace) -> None:
    for number in range(MAX_SENDERS):
        keep_from_ai(ws_a, "sender", sender=f"Afzender {number}")
    client = as_user(admin_of(ws_a))
    before = _rows(ws_a)

    full = _put(client, ws_a, {"kind": "sender", "sender": SENDER, "never": True})

    assert (full.status_code, full.json()["code"]) == (409, "ai_exclusions_full")
    assert SENDER not in full.json()["message"]
    assert _rows(ws_a) == before
    # One that is on it already, and a choice of another kind, still work.
    again: Body = {"kind": "sender", "sender": "Afzender 7 B.V.", "never": True}
    assert _put(client, ws_a, again).status_code == 200
    subject: Body = {"kind": "subject", "code": "debt", "never": True}
    assert _put(client, ws_a, subject).status_code == 200


def test_known_senders_tells_nothing_of_letters_the_admin_may_not_read() -> None:
    o = office()
    own, listed, private = (letter(o.workspace, on=[o.persons["Anne"]]) for _ in range(3))
    restrict_raw(private, [o.admin])
    # Also a private letter the administrator does read stays out.
    assert sees(o.admin, private)
    assert not sees(o.admin, o.letters["hr_letter"])
    now = timezone.now()
    senders = {
        own.id: "Stroomlijn Energie",
        listed.id: "Vattenfall N.V.",
        private.id: "Stille Praktijk",
        o.letters["hr_letter"].id: "Verborgen Kliniek",
        o.letters["private_femke"].id: "Bureau Schuldhulp",
    }
    with as_actor(o.workspace, SYSTEM):
        for document_id, sender in senders.items():
            Document.objects.filter(id=document_id).update(sender=sender, confirmed_at=now)
    client = as_user(o.admin)
    assert set(client.get(_url(o.workspace)).json()["known_senders"]) == {
        "Stroomlijn Energie",
        "Vattenfall N.V.",
    }

    answer = _put(client, o.workspace, {"kind": "sender", "sender": SENDER, "never": True})

    assert answer.json()["known_senders"] == ["Stroomlijn Energie"]


def test_known_senders_is_cut_after_what_cannot_be_chosen(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep_from_ai(ws_a, "sender", sender="Afzender 0")
    names = [f"Afzender {number}" for number in range(MAX_KNOWN_SENDERS + 5)]
    monkeypatch.setattr(
        exclusion_settings, "known_senders", lambda *_args, **_options: ["?", *names]
    )

    known = as_user(admin_of(ws_a)).get(_url(ws_a)).json()["known_senders"]

    assert known == names[1 : MAX_KNOWN_SENDERS + 1]


# --- who may ------------------------------------------------------------------------------


def test_the_list_as_an_administrator_reads_it(ws_a: Workspace) -> None:
    client = as_user(admin_of(ws_a))

    response = client.get(_url(ws_a))
    saved = _put(client, ws_a, {"kind": "subject", "code": "justice", "never": True})

    assert (response["Cache-Control"], saved["Cache-Control"]) == ("no-store", "no-store")
    subjects = []
    for code in SUBJECTS:
        words = subject_words(code)
        subjects.append(
            {
                "code": code,
                "never": False,
                "words": list(words.alone),
                "together": list(words.together),
                "ignored": list(words.ignored),
            }
        )
    assert response.json() == {
        "persons": [],
        "senders": [],
        "subjects": subjects,
        "scan_folder": False,
        "known_senders": [],
    }
    assert [s["code"] for s in saved.json()["subjects"] if s["never"]] == ["justice"]


def test_a_person_of_another_workspace_does_not_exist(ws_a: Workspace, ws_b: Workspace) -> None:
    stranger = make_person(ws_b, PERSON)
    client = as_user(admin_of(ws_a))

    for person_id in (stranger.id, uuid.uuid4()):
        response = _put(
            client, ws_a, {"kind": "person", "person_id": str(person_id), "never": True}
        )
        assert (response.status_code, response.json()["code"]) == (404, "person_not_found")
        assert PERSON not in response.json()["message"]
    assert (_rows(ws_a), _audit(ws_a)) == ([], [])


@pytest.mark.parametrize("role", [Membership.Role.MEMBER, Membership.Role.VIEWER])
def test_only_an_administrator_in_the_web_reads_or_sets_them(ws_a: Workspace, role: str) -> None:
    keep_from_ai(ws_a, "sender", sender=SENDER)
    member = as_user(join(ws_a, role))
    off: Body = {"kind": "sender", "sender": SENDER, "never": False, "confirmed": True}

    for response in (member.get(_url(ws_a)), _put(member, ws_a, off)):
        assert (response.status_code, response.json()["code"]) == (403, "forbidden")
        assert SENDER not in response.content.decode()
    token = bearer_for(admin_of(ws_a))
    device = Client()
    assert device.get(_url(ws_a), headers=token).status_code == 401
    refused = device.put(_url(ws_a), off, content_type="application/json", headers=token)
    assert refused.status_code == 401
    assert len(_rows(ws_a)) == 1


def test_the_choices_have_a_rate_limit_per_administrator(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    throttle = pipeline_api.EXCLUSIONS_THROTTLE
    assert (throttle.num_requests, throttle.duration) == (60, 600)
    monkeypatch.setattr(throttle, "num_requests", 2)
    client = as_user(admin_of(ws_a))
    body: Body = {"kind": "subject", "code": "debt", "never": True}

    answers = [_put(client, ws_a, body) for _ in range(3)]

    assert [answer.status_code for answer in answers] == [200, 200, 429]
    assert answers[-1].json()["code"] == "too_many_attempts"
    assert client.get(_url(ws_a)).status_code == 200
    assert _put(as_user(_second_admin(ws_a)), ws_a, body).status_code == 200


@pytest.mark.parametrize("kind", KINDS)
def test_a_member_learns_only_that_there_are_exceptions(kind: str) -> None:
    """Every answer a member gets is the same with a choice and without, but for one flag."""
    o = office()
    external_with_consent(o.workspace)
    target = _target(o.workspace, kind)
    member, admin = as_user(o.plain), as_user(o.admin)
    base = f"/api/v1/workspaces/{o.workspace.id}"
    paths = [*(f"{base}/{path}" for path in WORKSPACE_READS)]
    paths += [f"/api/v1/{path}" for path in SERVER_READS]

    def answers() -> dict[str, tuple[int, object]]:
        found = {path: member.get(path) for path in paths}
        return {path: (answer.status_code, answer.json()) for path, answer in found.items()}

    before = answers()
    assert _put(admin, o.workspace, {**target, "never": True}).status_code == 200
    after = answers()

    choices = f"{base}/ai/choices"
    status, body = before.pop(choices)
    assert status == 200
    assert isinstance(body, dict)
    assert body["exceptions"] is False
    assert after.pop(choices) == (200, {**body, "exceptions": True})
    assert after == before


def test_every_answer_with_the_choices_tells_of_exceptions(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    keep_from_ai(ws_a, "source", code="watch_folder")
    client = as_user(admin_of(ws_a))
    base = f"/api/v1/workspaces/{ws_a.id}/ai"

    switched = client.put(f"{base}/choices", {"summary": False}, content_type="application/json")
    paused = client.put(f"{base}/pause", {"paused": True}, content_type="application/json")

    assert (switched.json()["exceptions"], paused.json()["exceptions"]) == (True, True)


# --- the person goes, or stays --------------------------------------------------------------


def test_deleting_a_person_removes_the_choice_with_an_audit_row(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    client = as_user(admin)
    person, other = make_person(ws_a, PERSON), make_person(ws_a, "Eva Bakker")
    for chosen in (person, other):
        body: Body = {"kind": "person", "person_id": str(chosen.id), "never": True}
        assert _put(client, ws_a, body).status_code == 200

    response = client.delete(f"/api/v1/workspaces/{ws_a.id}/persons/{person.id}")

    assert response.status_code == 204, response.content
    assert [row["person_id"] for row in _rows(ws_a)] == [other.id]
    last = _audit(ws_a)[-1]
    assert len(_audit(ws_a)) == 3
    assert (last.values, last.actor_id) == ({"kind": "person", "on": False}, admin.id)
    assert (last.target_kind, last.target_id, last.target_name) == ("workspace", ws_a.id, "")


def test_deleting_a_person_without_a_choice_records_none(ws_a: Workspace) -> None:
    person = make_person(ws_a, PERSON)

    response = as_user(admin_of(ws_a)).delete(f"/api/v1/workspaces/{ws_a.id}/persons/{person.id}")

    assert response.status_code == 204, response.content
    assert _audit(ws_a) == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AISettings.objects.exists()


@pytest.mark.usefixtures("without_preset_rules")
def test_archiving_a_person_keeps_the_choice(ws_a: Workspace) -> None:
    provider = ai_on(ws_a, "external")
    client = as_user(admin_of(ws_a))
    person = make_person(ws_a, PERSON)
    target: Body = {"kind": "person", "person_id": str(person.id)}
    assert _put(client, ws_a, {**target, "never": True}).status_code == 200

    archived = client.put(
        f"/api/v1/workspaces/{ws_a.id}/persons/{person.id}",
        {"display_name": PERSON, "archived": True},
        content_type="application/json",
    )

    assert archived.status_code == 200, archived.json()
    assert archived.json()["archived"] is True
    assert _stands(client.get(_url(ws_a)).json(), target)
    document = make_document(ws_a, text=f"Geachte {PERSON},\nUw meterstand is verwerkt.")
    run(ws_a, document, provider)
    assert provider.requests == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Document.objects.get(id=document.id).ai_kept_reason == "person"


def test_a_choice_on_a_members_own_person_says_what_stops_the_link() -> None:
    """Linking a member to another person takes their own unused one away, and the choice with
    it. Only an administrator can link, so only an administrator is told."""
    h = home()
    bob = h.persons["Bob"]
    keep_from_ai(h.workspace, "person", person=bob)
    url = f"/api/v1/workspaces/{h.workspace.id}/persons/{h.persons['Oma'].id}/member"
    body = {"user_id": str(h.bob.id)}

    refused = as_user(h.anne).put(url, body, content_type="application/json")
    member = as_user(h.carla).put(url, body, content_type="application/json")

    assert (refused.status_code, refused.json()["code"]) == (409, "member_person_never_to_ai")
    assert '"AI en privacy"' in refused.json()["message"]
    assert (member.status_code, member.json()["code"]) == (403, "forbidden")
    assert "AI" not in member.json()["message"]
    with as_actor(h.workspace, SYSTEM):
        assert Person.objects.get(id=bob.id).user_id == h.bob.id
    assert len(_rows(h.workspace)) == 1


# --- what counts changes without a choice --------------------------------------------------


def _persons(workspace: Workspace, person: Person | None = None) -> str:
    base = f"/api/v1/workspaces/{workspace.id}/persons"
    return base if person is None else f"{base}/{person.id}"


def _noted(workspace: Workspace) -> list[tuple[object, uuid.UUID | None]]:
    """Why, and by whom, of every row that says that names changed; none tells whose."""
    rows = workspace_rows(workspace, "ai_exclusion_names_changed")
    for row in rows:
        assert set(row.values) == {"reason"}
        assert (row.target_kind, row.target_id, row.target_name) == ("workspace", workspace.id, "")
    return [(row.values["reason"], row.actor_id) for row in rows]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"display_name": "Johan de Vries"}, "renamed"),
        ({"display_name": PERSON, "name_variants": []}, "renamed"),
        ({"display_name": PERSON, "name_variants": ["J. Vries", "Jantje"]}, "renamed"),
        ({"display_name": PERSON}, ""),
        ({"display_name": PERSON, "name_variants": ["J. Vries"]}, ""),
        # Archived persons count as before.
        ({"display_name": PERSON, "archived": True}, ""),
    ],
)
def test_other_names_for_a_listed_person_leave_a_row(
    ws_a: Workspace, change: Body, reason: str
) -> None:
    person = make_person(ws_a, PERSON)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Person.objects.filter(id=person.id).update(name_variants=["J. Vries"])
    keep_from_ai(ws_a, "person", person=person)
    member = join(ws_a)

    answer = as_user(member).put(_persons(ws_a, person), change, content_type="application/json")

    assert answer.status_code == 200, answer.json()
    assert _noted(ws_a) == ([(reason, member.id)] if reason else [])


@pytest.mark.parametrize(
    ("name", "reason"),
    [("Eva de Vries", "namesake"), ("Jan Smit", "namesake"), ("Piet Bakker", "")],
)
@pytest.mark.parametrize("route", ["new", "renamed", "from a letter"])
def test_a_namesake_of_a_listed_person_leaves_a_row(
    ws_a: Workspace, route: str, name: str, reason: str
) -> None:
    keep_from_ai(ws_a, "person", person=make_person(ws_a, PERSON))
    other = make_person(ws_a, "Klaas Mulder")
    member = join(ws_a)
    client = as_user(member)

    if route == "new":
        body: Body = {"display_name": name, "name_variants": []}
        answer = client.post(_persons(ws_a), body, content_type="application/json")
    elif route == "renamed":
        body = {"display_name": name}
        answer = client.put(_persons(ws_a, other), body, content_type="application/json")
    else:
        document = make_document(ws_a, text=f"Aan {name}", status="needs_review")
        with workspace_context(ws_a.id, actor=SYSTEM):
            proposal = NewPersonSuggestion.objects.create(
                workspace=ws_a,
                document=document,
                name=name,
                name_key=normalise(name),
                quote="",
                confidence=Decimal("0.9"),
            )
        base = f"/api/v1/workspaces/{ws_a.id}/documents/{document.id}"
        url = f"{base}/new-person-suggestions/{proposal.id}/accept"
        answer = client.post(url, {}, content_type="application/json")

    assert answer.status_code in (200, 201), answer.json()
    assert _noted(ws_a) == ([(reason, member.id)] if reason else [])


def test_a_namesake_who_was_known_already_leaves_no_row(ws_a: Workspace) -> None:
    """Only a change of names counts; with nobody on the list there is nothing to tell."""
    eva = make_person(ws_a, "Eva de Vries")
    client = as_user(join(ws_a))
    before = client.post(
        _persons(ws_a), {"display_name": "Jo de Vries"}, content_type="application/json"
    )
    keep_from_ai(ws_a, "person", person=make_person(ws_a, PERSON))
    same = client.put(
        _persons(ws_a, eva),
        {"display_name": "Eva de Vries", "archived": True},
        content_type="application/json",
    )

    assert (before.status_code, same.status_code) == (201, 200)
    assert _noted(ws_a) == []


def test_who_makes_a_namesake_learns_nothing(ws_a: Workspace, ws_b: Workspace) -> None:
    """The same answers with a listed person and without, and no more to read afterwards."""
    answers = []
    for workspace in (ws_a, ws_b):
        listed = make_person(workspace, PERSON)
        if workspace == ws_a:
            keep_from_ai(workspace, "person", person=listed)
        client = as_user(join(workspace))
        made = client.post(
            _persons(workspace), {"display_name": "Eva de Vries"}, content_type="application/json"
        )
        renamed = client.put(
            _persons(workspace, listed),
            {"display_name": "Johan de Vries"},
            content_type="application/json",
        )
        log = client.get(f"/api/v1/workspaces/{workspace.id}/audit-events")
        bodies = [{**answer.json(), "id": None} for answer in (made, renamed)]
        answers.append((made.status_code, renamed.status_code, bodies, log.status_code))
    assert answers[0] == answers[1]
    assert answers[0][3] == 403
    assert _noted(ws_b) == []
    assert [reason for reason, _who in _noted(ws_a)] == ["namesake", "renamed"]


def test_a_member_who_joins_as_a_namesake_leaves_a_row(ws_a: Workspace) -> None:
    keep_from_ai(ws_a, "person", person=make_person(ws_a, PERSON))
    invited = as_user(admin_of(ws_a)).post(
        f"/api/v1/workspaces/{ws_a.id}/invitations",
        {"role": "member"},
        content_type="application/json",
    )
    assert invited.status_code == 201, invited.json()
    body = {
        "token": invited.json()["link"].rpartition("#")[2],
        "account": "new",
        "name": "Eva de Vries",
        "email": "eva@example.nl",
        "password": TEST_PASSWORD,
    }

    accepted = Client().post("/api/v1/invitations/accept", body, content_type="application/json")

    assert accepted.status_code == 200, accepted.json()
    assert _noted(ws_a) == [("namesake", User.objects.get(email="eva@example.nl").id)]


def test_a_new_person_for_an_unlinked_member_leaves_a_row(ws_a: Workspace) -> None:
    """Whoever lets go of their person gets a new one with their name: a namesake of the old."""
    member = join(ws_a, user=UserFactory.create(name=PERSON))
    with workspace_context(ws_a.id, actor=SYSTEM):
        own = ensure_person_for_member(workspace=ws_a, user=member)
    keep_from_ai(ws_a, "person", person=own)

    answer = as_user(member).put(
        f"{_persons(ws_a, own)}/member", {}, content_type="application/json"
    )

    assert answer.status_code == 200, answer.json()
    assert _noted(ws_a) == [("namesake", member.id)]


# --- two at once ----------------------------------------------------------------------------


def _held(monkeypatch: pytest.MonkeyPatch, owner: ModuleType, name: str) -> "_Pause":
    """The first call of `owner.name` waits right after it, with the locks it has by then."""
    pause = _Pause()
    original = getattr(owner, name)

    def held(*args: object) -> object:
        result = original(*args)
        if not pause.inside.is_set():
            pause.inside.set()
            pause.go.wait(10)
        return result

    monkeypatch.setattr(owner, name, held)
    return pause


class _Pause:
    def __init__(self) -> None:
        self.inside = threading.Event()
        self.go = threading.Event()

    def run(
        self, first: Callable[[], "Response"], second: Callable[[], "Response"]
    ) -> tuple[object, object]:
        """The statuses of `first`, which gets as far as the pause, and `second`, which must
        wait for it to end."""
        results: dict[str, object] = {}

        def call(name: str, request: Callable[[], "Response"]) -> None:
            try:
                results[name] = request().status_code
            except DatabaseError as exc:  # recorded for the assertion: a deadlock must show
                results[name] = type(exc).__name__
            finally:
                connections.close_all()

        one = threading.Thread(target=call, args=("first", first))
        two = threading.Thread(target=call, args=("second", second))
        one.start()
        assert self.inside.wait(10)
        two.start()
        time.sleep(0.5)
        waits = two.is_alive()
        self.go.set()
        one.join(20)
        two.join(20)
        assert waits
        return results.get("first"), results.get("second")


def _second_admin(workspace: Workspace) -> User:
    user = UserFactory.create()
    Membership.objects.create(user=user, workspace=workspace, role=Membership.Role.ADMIN)
    return user


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["person", "sender"])
def test_two_administrators_set_the_same_at_once(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """The first change of the workspace's AI at all: there is no settings row to lock yet."""
    h = home()
    body: Body = {**_target(h.workspace, kind), "never": True}
    one, two = as_user(h.anne), as_user(_second_admin(h.workspace))
    pause = _held(monkeypatch, settings_service, "locked_row")

    statuses = pause.run(lambda: _put(one, h.workspace, body), lambda: _put(two, h.workspace, body))

    assert statuses == (200, 200)
    assert (len(_rows(h.workspace)), len(_audit(h.workspace))) == (1, 1)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("deleted_first", [True, False])
def test_a_choice_and_the_delete_of_its_person_at_once(
    monkeypatch: pytest.MonkeyPatch, deleted_first: bool
) -> None:
    """Both lock the person first and the settings after it, so one waits for the other."""
    h = home()
    target = _target(h.workspace, "person")
    one, two = as_user(h.anne), as_user(_second_admin(h.workspace))
    person_url = f"/api/v1/workspaces/{h.workspace.id}/persons/{target['person_id']}"

    def choose() -> "Response":
        return _put(one, h.workspace, {**target, "never": True})

    def delete() -> "Response":
        return two.delete(person_url)

    if deleted_first:
        pause = _held(monkeypatch, post_grants, "end_for_person")
        assert pause.run(delete, choose) == (204, 404)
    else:
        pause = _held(monkeypatch, settings_service, "locked_row")
        assert pause.run(choose, delete) == (200, 204)

    assert _rows(h.workspace) == []
    assert [row.values["on"] for row in _audit(h.workspace)] == (
        [] if deleted_first else [True, False]
    )


@pytest.mark.django_db(transaction=True)
def test_taking_a_choice_off_and_the_delete_of_its_person_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The person stands on "Nooit", so the delete needs the settings row too. Whoever took
    that row before the person would now wait for the delete, and the delete for them."""
    h = home()
    target = _target(h.workspace, "person")
    one, two = as_user(h.anne), as_user(_second_admin(h.workspace))
    assert _put(one, h.workspace, {**target, "never": True}).status_code == 200
    pause = _held(monkeypatch, post_grants, "end_for_person")

    statuses = pause.run(
        lambda: two.delete(f"/api/v1/workspaces/{h.workspace.id}/persons/{target['person_id']}"),
        lambda: _put(one, h.workspace, {**target, "never": False, "confirmed": True}),
    )

    assert statuses == (204, 404)
    assert _rows(h.workspace) == []
    assert [row.values["on"] for row in _audit(h.workspace)] == [True, False]
