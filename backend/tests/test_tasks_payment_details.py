"""Payment details on a `pay` task ("From letter to done" S 8.2, S 8.3; plan Task 5):
confirmed only by a person, the IBAN sealed at rest, compared by digest under the
member's sight, never written by the autopilot and never in a log line."""

import copy
import logging
import uuid

import pytest
from django.test import Client

from apps.common import crypto
from apps.common.errors import ApiError
from apps.documents import review
from apps.documents.models import Document, DocumentEvent
from apps.documents.schemas import ConfirmIn, TaskIn
from apps.people.models import PostGrant
from apps.tasks import payment_details
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.keys import workspace_key
from apps.workspaces.models import Membership, Workspace
from tests.documents_support import admin_of, jpeg, upload
from tests.helpers import post_json
from tests.post_grants_support import grant_raw
from tests.test_autopilot_confirm import ANSWER, Answering, new_document, run, switch_on
from tests.test_documents_review_api import confirm, task
from tests.test_documents_review_api import review as review_body
from tests.visibility_support import (
    Home,
    as_actor,
    home,
    letter,
    office,
    private_letter,
    sees,
)

pytestmark = pytest.mark.usefixtures("without_preset_rules")

IBAN = "NL91ABNA0417164300"
OTHER_IBAN = "NL86INGB0002445588"
REFERENCE = "1036000012630001"
TEXT = (
    "Belastingdienst\nDatum 3 november 2026\nU moet € 1.234,56 betalen vóór 1 december 2026.\n"
    "Maak over op NL91 ABNA 0417 1643 00 t.n.v. Belastingdienst, "
    "betalingskenmerk 1036 0000 1263 0001."
)


@pytest.fixture
def client_a(client: Client, ws_a: Workspace) -> Client:
    client.force_login(admin_of(ws_a))
    return client


def _in_review(client: Client, workspace: Workspace) -> str:
    document_id = str(upload(client, workspace.id, [jpeg()], texts=[TEXT]).json()["id"])
    with workspace_context(workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document_id).update(status="needs_review")
    return document_id


def _paying(**changes: object) -> dict[str, object]:
    body = task(
        payee_name="Belastingdienst",
        iban="NL91 ABNA 0417 1643 00",
        payment_reference="1036 0000 1263 0001",
    )
    body.update(changes)
    return body


def _tasks(workspace: Workspace) -> list[Task]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(Task.objects.order_by("created_at", "id"))


def test_a_person_confirms_payment_details_and_the_iban_is_sealed(
    client_a: Client, ws_a: Workspace, caplog: pytest.LogCaptureFixture
) -> None:
    document_id = _in_review(client_a, ws_a)
    with caplog.at_level(logging.DEBUG):
        r = confirm(client_a, ws_a.id, document_id, review_body(tasks=[_paying()]))
    assert r.status_code == 200, r.json()
    (answered,) = r.json()["tasks"]
    assert answered["payee_name"] == "Belastingdienst"
    assert answered["iban"] == "NL91 ABNA 0417 1643 00"
    assert answered["payment_reference"] == REFERENCE
    # The confirm's answer does not compare; the letter read as the member does.
    detail = client_a.get(f"/api/v1/workspaces/{ws_a.id}/documents/{document_id}").json()
    assert detail["tasks"][0]["iban_check"] == "first"

    (stored,) = _tasks(ws_a)
    sealed = bytes(stored.iban_sealed or b"")
    assert sealed
    assert IBAN.encode() not in sealed
    assert b"0417164300" not in sealed
    assert len(stored.iban_digest) == 64
    assert IBAN not in stored.iban_digest
    with workspace_context(ws_a.id, actor=SYSTEM):
        key = workspace_key(ws_a.id)
        assert payment_details.open_iban(stored, key) == IBAN
        # Bound to its task: it opens for no other.
        with pytest.raises(crypto.DecryptionError):
            crypto.open_sealed(key, sealed, aad=payment_details.iban_aad(ws_a.id, uuid.uuid4()))
    # Never in a log line.
    for text in (IBAN, "0417 1643", REFERENCE, "1036 0000"):
        assert text not in caplog.text


def test_the_digest_depends_on_the_workspace(ws_a: Workspace, ws_b: Workspace) -> None:
    assert payment_details.iban_digest(ws_a.id, IBAN) != payment_details.iban_digest(ws_b.id, IBAN)
    assert payment_details.iban_digest(ws_a.id, IBAN) == payment_details.iban_digest(ws_a.id, IBAN)


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"iban": "NL91 ABNA 0417 1643 01"}, "iban_invalid"),
        ({"iban": "US64SVBKUS6S3300958879"}, "iban_invalid"),
        ({"payment_reference": "1036 0000 1263 0002"}, "payment_reference_invalid"),
        ({"payment_reference": "111222333"}, "payment_reference_invalid"),
        ({"type": "respond"}, "payment_not_on_pay_task"),
    ],
)
def test_details_that_do_not_hold_are_refused(
    client_a: Client, ws_a: Workspace, changes: dict[str, object], code: str
) -> None:
    document_id = _in_review(client_a, ws_a)
    r = confirm(client_a, ws_a.id, document_id, review_body(tasks=[_paying(**changes)]))
    assert r.status_code == 422, r.json()
    assert r.json()["code"] == code
    assert "0417" not in r.json()["message"]
    assert _tasks(ws_a) == []


def test_an_older_client_confirms_without_details(client_a: Client, ws_a: Workspace) -> None:
    document_id = _in_review(client_a, ws_a)
    r = confirm(client_a, ws_a.id, document_id, review_body())
    assert r.status_code == 200
    (answered,) = r.json()["tasks"]
    assert answered["iban"] == answered["payee_name"] == answered["payment_reference"] == ""
    assert answered["iban_check"] == ""
    (stored,) = _tasks(ws_a)
    assert stored.iban_sealed is None
    assert stored.iban_digest == ""


def test_a_repeated_review_with_details_is_a_repeat(client_a: Client, ws_a: Workspace) -> None:
    document_id = _in_review(client_a, ws_a)
    body = review_body(tasks=[_paying()])
    assert confirm(client_a, ws_a.id, document_id, body).status_code == 200
    assert confirm(client_a, ws_a.id, document_id, body).status_code == 200
    assert len(_tasks(ws_a)) == 1
    other = review_body(tasks=[_paying(iban=OTHER_IBAN)])
    assert confirm(client_a, ws_a.id, document_id, other).status_code == 409


def _autopilot_review(**payment: str) -> ConfirmIn:
    return ConfirmIn(
        sender="Belastingdienst",
        document_type="assessment",
        letter_date=None,
        summary="",
        summary_by_ai=True,
        tasks=[
            TaskIn.model_validate(
                {"type": "pay", "description": "Betaal", "deadline_source": "manual", **payment}
            )
        ],
    )


@pytest.mark.parametrize(
    "payment",
    [
        {"iban": IBAN},
        {"payee_name": "Belastingdienst"},
        {"payment_reference": REFERENCE},
    ],
)
def test_the_autopilot_path_writes_no_payment_details(
    ws_a: Workspace, payment: dict[str, str]
) -> None:
    document = new_document(ws_a, TEXT)
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ApiError):
        review.confirm_automatically(document, _autopilot_review(**payment))
    assert _tasks(ws_a) == []


def test_the_autopilot_confirm_without_details_leaves_the_fields_empty(ws_a: Workspace) -> None:
    document = new_document(ws_a, TEXT)
    with workspace_context(ws_a.id, actor=SYSTEM):
        review.confirm_automatically(document, _autopilot_review())
    (stored,) = _tasks(ws_a)
    assert stored.created_by_ai
    assert (stored.payee_name, stored.payment_reference, stored.iban_digest) == ("", "", "")
    assert stored.iban_sealed is None


def test_the_autopilot_leaves_the_ais_details_as_a_proposal_for_klopt(
    client_a: Client, ws_a: Workspace
) -> None:
    # End to end (spec S 8.2): the AI reads the details, the autopilot confirms the letter
    # without them, the letter still carries them as proposals, and "Klopt" stores them.
    switch_on(ws_a)
    document = new_document(ws_a, TEXT)
    answer = copy.deepcopy(ANSWER)
    answer["factuur"] = {
        "nummer": None,
        "vervaldatum": None,
        "bedrag_incl": "1234.56",
        "bron": "U moet € 1.234,56 betalen",
        "zekerheid": 0.9,
        "iban": {"waarde": IBAN, "bron": "Maak over op NL91 ABNA 0417 1643 00"},
        "begunstigde": {"waarde": "Belastingdienst", "bron": "t.n.v. Belastingdienst"},
        "betalingskenmerk": {
            "waarde": REFERENCE,
            "bron": "betalingskenmerk 1036 0000 1263 0001",
        },
    }
    run(ws_a, document, Answering(answer))

    (made,) = _tasks(ws_a)
    assert made.created_by_ai
    assert (made.payee_name, made.payment_reference, made.iban_digest) == ("", "", "")
    assert made.iban_sealed is None
    detail = client_a.get(f"/api/v1/workspaces/{ws_a.id}/documents/{document.id}").json()
    assert detail["status"] == "done"
    assert detail["confirmed_by_ai"] is True
    proposed = {p["field"]: p["value"] for p in detail["proposals"]}
    assert proposed["invoice_iban"] == IBAN
    assert proposed["invoice_payee"] == "Belastingdienst"
    assert proposed["invoice_payment_reference"] == REFERENCE
    assert detail["tasks"][0]["iban"] == ""

    body = {"payee_name": "Belastingdienst", "iban": IBAN, "payment_reference": REFERENCE}
    assert post_json(client_a, _pay_url(ws_a, made.id), body).status_code == 200
    detail = client_a.get(f"/api/v1/workspaces/{ws_a.id}/documents/{document.id}").json()
    assert detail["tasks"][0]["iban"] == "NL91 ABNA 0417 1643 00"


def test_klopt_needs_a_member_who_may_edit(client: Client) -> None:
    h = home()
    hidden = _paid_letter(h, "Eneco", IBAN, private=True)
    with as_actor(h.workspace, SYSTEM):
        hidden_task = Task.objects.get(document=hidden)
    client.force_login(h.bob)
    # A letter Bob does not see answers as a missing task.
    r = post_json(client, _pay_url(h.workspace, hidden_task.id), {"iban": IBAN})
    assert r.status_code == 404


def _pay_url(workspace: Workspace, task_id: object) -> str:
    return f"/workspaces/{workspace.id}/tasks/{task_id}/payment"


def _ai_payment(workspace: Workspace) -> Task:
    """A `pay` task of a letter the AI confirmed: no details yet."""
    with workspace_context(workspace.id, actor=SYSTEM):
        document = Document.objects.create(
            workspace=workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            status="done",
            sender="Belastingdienst",
            confirmed_by_ai=True,
        )
        return Task.objects.create(
            workspace=workspace,
            document=document,
            type="pay",
            description="Betaal",
            created_by_ai=True,
        )


def test_klopt_confirms_the_details_of_an_ai_confirmed_payment(
    client_a: Client, ws_a: Workspace
) -> None:
    made = _ai_payment(ws_a)
    body = {"payee_name": "Belastingdienst", "iban": IBAN, "payment_reference": REFERENCE}
    r = post_json(client_a, _pay_url(ws_a, made.id), body)
    assert r.status_code == 200, r.json()
    assert r.json()["has_payment_details"] is True
    assert "iban" not in r.json()
    (stored,) = _tasks(ws_a)
    assert stored.payee_name == "Belastingdienst"
    assert stored.iban_digest == payment_details.iban_digest(ws_a.id, IBAN)
    # The same details again change nothing.
    before = stored.updated_at
    assert post_json(client_a, _pay_url(ws_a, made.id), body).status_code == 200
    assert _tasks(ws_a)[0].updated_at == before
    detail = client_a.get(f"/api/v1/workspaces/{ws_a.id}/documents/{stored.document_id}").json()
    assert detail["tasks"][0]["iban"] == "NL91 ABNA 0417 1643 00"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"iban": "NL91ABNA0417164301"}, "iban_invalid"),
        ({"payment_reference": "1036000012630002"}, "payment_reference_invalid"),
    ],
)
def test_klopt_refuses_details_that_do_not_hold(
    client_a: Client, ws_a: Workspace, body: dict[str, str], code: str
) -> None:
    made = _ai_payment(ws_a)
    r = post_json(client_a, _pay_url(ws_a, made.id), body)
    assert r.status_code == 422
    assert r.json()["code"] == code
    assert _tasks(ws_a)[0].iban_digest == ""


def test_klopt_only_on_a_payment(client_a: Client, ws_a: Workspace) -> None:
    made = _ai_payment(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Task.objects.filter(id=made.id).update(type="respond")
    r = post_json(client_a, _pay_url(ws_a, made.id), {"iban": IBAN})
    assert r.status_code == 422
    assert r.json()["code"] == "payment_not_on_pay_task"


def test_klopt_on_an_unknown_task_is_not_found(client_a: Client, ws_a: Workspace) -> None:
    r = post_json(client_a, _pay_url(ws_a, uuid.uuid4()), {"iban": IBAN})
    assert r.status_code == 404


# The IBAN check (S 8.3) as Bob sees it in a Thuis workspace.


def _paid_letter(h: Home, sender: str, iban: str, *, private: bool = False) -> Document:
    document = private_letter(h.workspace, scanned_by=h.anne) if private else letter(h.workspace)
    with as_actor(h.workspace, SYSTEM):
        Document.objects.filter(id=document.id).update(sender=sender)
        task_row = Task.objects.get(document=document)
        task_row.save(
            update_fields=payment_details.apply(
                task_row, payment_details.PaymentDetails(payee_name=sender, iban=iban)
            )
        )
    return document


def _check(client: Client, h: Home, document: Document) -> str:
    r = client.get(f"/api/v1/workspaces/{h.workspace.id}/documents/{document.id}")
    assert r.status_code == 200, r.json()
    return str(r.json()["tasks"][0]["iban_check"])


def test_the_iban_check_compares_with_the_senders_earlier_letters(client: Client) -> None:
    h = home()
    first = _paid_letter(h, "Eneco", IBAN)
    same = _paid_letter(h, "ENECO", IBAN)
    other = _paid_letter(h, "eneco", OTHER_IBAN)
    elsewhere = _paid_letter(h, "Vattenfall", OTHER_IBAN)
    client.force_login(h.bob)
    # Only letters that came before count: a later (perhaps forged) letter never puts a
    # warning on the genuine first one.
    assert _check(client, h, first) == "first"
    assert _check(client, h, same) == "seen"
    assert _check(client, h, other) == "differs"
    assert _check(client, h, elsewhere) == "first"


def test_a_letter_the_member_cannot_see_does_not_count(client: Client) -> None:
    h = home()
    hidden = _paid_letter(h, "Eneco", OTHER_IBAN, private=True)
    shown = _paid_letter(h, "Eneco", IBAN)
    assert not sees(h.bob, hidden)
    client.force_login(h.bob)
    # Only the hidden letter used another account: Bob learns nothing of it.
    assert _check(client, h, shown) == "first"
    client.force_login(h.anne)
    assert _check(client, h, shown) == "differs"


def test_a_letter_in_the_trash_does_not_count(client: Client) -> None:
    h = home()
    trashed = _paid_letter(h, "Eneco", OTHER_IBAN)
    shown = _paid_letter(h, "Eneco", IBAN)
    client.force_login(h.anne)
    assert _check(client, h, shown) == "differs"
    r = post_json(client, f"/workspaces/{h.workspace.id}/documents/{trashed.id}/trash")
    assert r.status_code == 200, r.content
    assert _check(client, h, shown) == "first"


# "Klopt" never wipes or redirects silently (review of PR #133, I1).


def _events(workspace: Workspace) -> list[DocumentEvent]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(
            DocumentEvent.objects.filter(kind=DocumentEvent.Kind.TASK_PAYMENT_CHANGED).order_by(
                "created_at", "id"
            )
        )


def _confirmed(client: Client, workspace: Workspace) -> Task:
    made = _ai_payment(workspace)
    body = {"payee_name": "Belastingdienst", "iban": IBAN, "payment_reference": REFERENCE}
    assert post_json(client, _pay_url(workspace, made.id), body).status_code == 200
    (stored,) = _tasks(workspace)
    return stored


def test_klopt_writes_a_history_line_with_the_fields_and_no_values(
    client_a: Client, ws_a: Workspace
) -> None:
    stored = _confirmed(client_a, ws_a)
    (event,) = _events(ws_a)
    assert event.document_id == stored.document_id
    assert event.actor_id == admin_of(ws_a).id
    assert event.origin == DocumentEvent.Origin.USER
    assert event.note == "payee_name,iban,payment_reference"
    for value in (IBAN, "0417", REFERENCE, "Belastingdienst"):
        assert value not in event.note
        assert value not in event.person_name
    # The history answer names the kind.
    listed = client_a.get(
        f"/api/v1/workspaces/{ws_a.id}/documents/{stored.document_id}/events"
    ).json()
    assert "task_payment_changed" in [row["kind"] for row in listed]


@pytest.mark.parametrize("body", [{}, {"payee_name": "", "iban": "", "payment_reference": ""}])
def test_an_empty_klopt_wipes_nothing(
    client_a: Client, ws_a: Workspace, body: dict[str, str]
) -> None:
    stored = _confirmed(client_a, ws_a)
    r = post_json(client_a, _pay_url(ws_a, stored.id), body)
    assert r.status_code == 200, r.json()
    (after,) = _tasks(ws_a)
    assert (after.payee_name, after.payment_reference, after.iban_digest) == (
        "Belastingdienst",
        REFERENCE,
        stored.iban_digest,
    )
    assert bytes(after.iban_sealed or b"") == bytes(stored.iban_sealed or b"")
    assert after.updated_at == stored.updated_at
    assert len(_events(ws_a)) == 1


def test_a_partial_klopt_changes_only_what_it_names(client_a: Client, ws_a: Workspace) -> None:
    stored = _confirmed(client_a, ws_a)
    r = post_json(client_a, _pay_url(ws_a, stored.id), {"iban": OTHER_IBAN})
    assert r.status_code == 200, r.json()
    (after,) = _tasks(ws_a)
    assert after.payee_name == "Belastingdienst"
    assert after.payment_reference == REFERENCE
    assert after.iban_digest == payment_details.iban_digest(ws_a.id, OTHER_IBAN)
    assert [e.note for e in _events(ws_a)] == ["payee_name,iban,payment_reference", "iban"]


def _assigned_payment(h: Home, to: object) -> Task:
    document = letter(h.workspace)
    with as_actor(h.workspace, SYSTEM):
        Task.objects.filter(document=document).update(assigned_to=to)
        return Task.objects.get(document=document)


@pytest.mark.parametrize(("who", "status"), [("bob", 403), ("carla", 200), ("anne", 200)])
def test_klopt_on_a_given_task_is_for_its_member_or_an_admin(
    client: Client, who: str, status: int
) -> None:
    h = home()
    given = _assigned_payment(h, h.carla)
    client.force_login(getattr(h, who))
    r = post_json(client, _pay_url(h.workspace, given.id), {"iban": IBAN})
    assert r.status_code == status, r.json()
    if status == 403:
        assert r.json()["code"] == "forbidden"
        with as_actor(h.workspace, SYSTEM):
            assert Task.objects.get(id=given.id).iban_digest == ""


def test_klopt_on_a_task_given_to_nobody_is_for_every_editor(client: Client) -> None:
    h = home()
    free = _assigned_payment(h, None)
    client.force_login(h.bob)
    assert post_json(client, _pay_url(h.workspace, free.id), {"iban": IBAN}).status_code == 200


def test_klopt_is_refused_to_a_viewer(client: Client) -> None:
    h = home()
    free = _assigned_payment(h, None)
    with as_actor(h.workspace, SYSTEM):
        Membership.objects.filter(workspace=h.workspace, user=h.bob).update(role="viewer")
    client.force_login(h.bob)
    r = post_json(client, _pay_url(h.workspace, free.id), {"iban": IBAN})
    assert r.status_code == 403


def test_klopt_on_a_trashed_letter_is_not_found(client: Client) -> None:
    h = home()
    free = _assigned_payment(h, None)
    client.force_login(h.anne)
    trashed = post_json(client, f"/workspaces/{h.workspace.id}/documents/{free.document_id}/trash")
    assert trashed.status_code == 200
    r = post_json(client, _pay_url(h.workspace, free.id), {"iban": IBAN})
    assert r.status_code == 404
    assert r.json()["code"] == "task_not_found"


def test_klopt_on_a_private_letter_of_another_is_not_found(client: Client) -> None:
    h = home()
    hidden = private_letter(h.workspace, scanned_by=h.anne)
    with as_actor(h.workspace, SYSTEM):
        task_row = Task.objects.get(document=hidden)
    client.force_login(h.carla)
    r = post_json(client, _pay_url(h.workspace, task_row.id), {"iban": IBAN})
    assert r.status_code == 404
    assert r.json()["code"] == "task_not_found"


def test_the_iban_check_folds_the_case_of_the_sender_only(client: Client) -> None:
    h = home()
    _paid_letter(h, "ENECO", IBAN)
    _paid_letter(h, "Eneco Zakelijk", OTHER_IBAN)
    later = _paid_letter(h, "eneco", OTHER_IBAN)
    client.force_login(h.anne)
    # "ENECO" counts for "eneco"; "Eneco Zakelijk" is another sender.
    assert _check(client, h, later) == "differs"


# Minors of the second review of PR #133.


def test_a_task_made_at_review_with_payment_data_writes_no_change_line(
    client_a: Client, ws_a: Workspace
) -> None:
    # The details come with the confirm that makes the task: nobody changed anything, so
    # the history says only who confirmed the letter (browser test of 0.9.8, B8).
    document_id = _in_review(client_a, ws_a)
    r = confirm(client_a, ws_a.id, document_id, review_body(tasks=[_paying()]))
    assert r.status_code == 200, r.json()
    assert _events(ws_a) == []
    (stored,) = _tasks(ws_a)
    assert stored.payee_name == "Belastingdienst"
    assert stored.iban_digest
    kinds = client_a.get(f"/api/v1/workspaces/{ws_a.id}/documents/{document_id}/events").json()
    assert "confirmed" in [row["kind"] for row in kinds]


def test_a_task_made_at_review_without_payment_data_writes_no_such_line(
    client_a: Client, ws_a: Workspace
) -> None:
    document_id = _in_review(client_a, ws_a)
    r = confirm(client_a, ws_a.id, document_id, review_body(tasks=[task()]))
    assert r.status_code == 200, r.json()
    assert _events(ws_a) == []


def test_klopt_can_clear_a_detail_that_was_set(client_a: Client, ws_a: Workspace) -> None:
    stored = _confirmed(client_a, ws_a)
    r = post_json(client_a, _pay_url(ws_a, stored.id), {"clear": ["iban"]})
    assert r.status_code == 200, r.json()
    (after,) = _tasks(ws_a)
    assert after.iban_sealed is None
    assert after.iban_digest == ""
    assert after.payee_name == "Belastingdienst"
    assert after.payment_reference == REFERENCE
    assert r.json()["has_payment_details"] is True
    assert [e.note for e in _events(ws_a)] == ["payee_name,iban,payment_reference", "iban"]
    # Clearing what is not there changes nothing and writes nothing.
    again = post_json(client_a, _pay_url(ws_a, stored.id), {"clear": ["iban"]})
    assert again.status_code == 200
    assert len(_events(ws_a)) == 2


def test_klopt_can_clear_everything_and_replace_in_one_go(
    client_a: Client, ws_a: Workspace
) -> None:
    stored = _confirmed(client_a, ws_a)
    body = {"clear": ["payee_name", "payment_reference"], "iban": OTHER_IBAN}
    r = post_json(client_a, _pay_url(ws_a, stored.id), body)
    assert r.status_code == 200, r.json()
    (after,) = _tasks(ws_a)
    assert (after.payee_name, after.payment_reference) == ("", "")
    assert after.iban_digest == payment_details.iban_digest(ws_a.id, OTHER_IBAN)
    r = post_json(
        client_a, _pay_url(ws_a, stored.id), {"clear": ["iban", "payee_name", "payment_reference"]}
    )
    assert r.json()["has_payment_details"] is False
    (gone,) = _tasks(ws_a)
    assert (gone.payee_name, gone.payment_reference, gone.iban_digest) == ("", "", "")
    assert gone.iban_sealed is None
    # Only what the task still held changed in the last call: the other two were gone.
    assert [e.note for e in _events(ws_a)][-2:] == ["payee_name,iban,payment_reference", "iban"]


@pytest.mark.parametrize(
    "body",
    [
        {"clear": ["nonsense"]},
        {"clear": ["iban"], "iban": IBAN},
        {"clear": ["payee_name"], "payee_name": "X"},
    ],
)
def test_klopt_refuses_an_unknown_or_contradicting_clear(
    client_a: Client, ws_a: Workspace, body: dict[str, object]
) -> None:
    stored = _confirmed(client_a, ws_a)
    r = post_json(client_a, _pay_url(ws_a, stored.id), body)
    assert r.status_code == 422
    assert r.json()["code"] == "validation_error"
    (after,) = _tasks(ws_a)
    assert after.iban_digest == stored.iban_digest


def test_clearing_follows_the_same_rights_as_an_edit(client: Client) -> None:
    h = home()
    given = _assigned_payment(h, h.carla)
    client.force_login(h.bob)
    r = post_json(client, _pay_url(h.workspace, given.id), {"clear": ["iban"]})
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


@pytest.mark.parametrize(("admins_read_all", "status"), [(False, 403), (True, 200)])
def test_an_admin_who_helps_through_a_grant_cannot_change_the_persons_payment(
    client: Client, admins_read_all: bool, status: int
) -> None:
    """Security review of 0.9.0, B3: Piet gave Anne (admin) a `handle` grant and took his
    payment himself. Through the grant alone Anne may not put another IBAN on it (as in
    `assign`, the admin's right over another's task does not come with a grant); an admin
    who reads Piet's post by her own right still may."""
    o = office()
    o.state(e=False, d=True, a=admins_read_all)
    grant_raw(o, person=o.persons["Piet"], grantee=o.admin, level=PostGrant.Level.HANDLE)
    with as_actor(o.workspace, SYSTEM):
        Task.objects.filter(document=o.letters["own_piet"]).update(assigned_to=o.plain)
        given = Task.objects.get(document=o.letters["own_piet"])
    client.force_login(o.admin)
    r = post_json(client, _pay_url(o.workspace, given.id), {"iban": OTHER_IBAN})
    assert r.status_code == status, r.json()
    with as_actor(o.workspace, SYSTEM):
        stored = Task.objects.get(id=given.id).iban_digest
    if status == 403:
        assert r.json()["code"] == "forbidden"
        assert stored == ""
    else:
        assert stored != ""
