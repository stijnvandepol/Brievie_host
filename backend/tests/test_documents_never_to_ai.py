"""A letter's "niet naar AI" (AI privacy, PR A): set at upload (app scan and browser file),
changed later through `updateDocumentDetails`: on by any member who may change the letter,
off only by whoever switched it on or an admin, from a web session. On, it stops later
readings and keeps what an earlier one proposed."""

import json
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.documents.models import Document, DocumentEvent, Extraction
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership, Workspace
from tests.documents_support import admin_of, bearer_for, jpeg, metadata_for, upload
from tests.factories import UserFactory
from tests.intake_fixtures import make_pdf
from tests.my_tasks_support import household
from tests.post_grants_support import piet_gives_hans
from tests.visibility_support import as_actor, letter, office

if TYPE_CHECKING:
    from tests.helpers import Response

JSON = "application/json"


def stored(document_id: uuid.UUID | str, workspace: Workspace) -> Document:
    with as_actor(workspace, SYSTEM):
        return Document.objects.get(id=document_id)


def patch(client: Client, document: Document, body: dict[str, object]) -> "Response":
    return client.patch(
        f"/api/v1/workspaces/{document.workspace_id}/documents/{document.id}/details",
        body,
        content_type=JSON,
    )


def history(document: Document) -> list[tuple[str, str]]:
    with as_actor(document.workspace, SYSTEM):
        return [
            (event.kind, event.note)
            for event in DocumentEvent.objects.filter(
                document=document, kind=DocumentEvent.Kind.DETAILS_CHANGED
            ).order_by("created_at")
        ]


def signed_in(user: object) -> Client:
    client = Client()
    client.force_login(user)  # type: ignore[arg-type]
    return client


# --- at upload --------------------------------------------------------------------------


def test_an_app_upload_can_keep_the_letter_from_the_ai(ws_a: Workspace) -> None:
    pages = [jpeg()]
    body = {**metadata_for(pages), "never_to_ai": True}

    response = upload(signed_in(admin_of(ws_a)), ws_a.id, pages, metadata=body)

    assert response.status_code == 201, response.json()
    assert response.json()["never_to_ai"] is True
    assert stored(response.json()["id"], ws_a).never_to_ai is True


def test_an_upload_without_the_field_may_go_to_the_ai(ws_a: Workspace) -> None:
    response = upload(signed_in(admin_of(ws_a)), ws_a.id, [jpeg()])

    assert response.status_code == 201
    assert response.json()["never_to_ai"] is False


def test_a_browser_file_upload_can_keep_the_letter_from_the_ai(ws_a: Workspace) -> None:
    metadata = {"client_id": str(uuid.uuid4()), "never_to_ai": True}

    response = signed_in(admin_of(ws_a)).post(
        f"/api/v1/workspaces/{ws_a.id}/documents/files",
        {
            "metadata": json.dumps(metadata),
            "file": SimpleUploadedFile("brief.pdf", make_pdf(["Een brief"]), "text/plain"),
        },
    )

    assert response.status_code == 201, response.json()
    assert stored(response.json()["id"], ws_a).never_to_ai is True


# --- later ------------------------------------------------------------------------------


def test_a_member_switches_it_on_and_off_with_one_history_line_each() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    client = signed_in(h.piet)

    on = patch(client, post, {"never_to_ai": True})
    again = patch(client, post, {"never_to_ai": True})
    off = patch(client, post, {"never_to_ai": False})

    assert on.status_code == 200, on.json()
    assert on.json()["never_to_ai"] is True
    assert again.status_code == 200
    assert off.status_code == 200, off.json()
    assert off.json()["never_to_ai"] is False
    assert history(post) == [
        ("details_changed", "never_to_ai_on"),
        ("details_changed", "never_to_ai_off"),
    ]
    assert stored(post.id, h.workspace).never_to_ai_by is None


def test_whoever_switched_it_on_is_remembered() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])

    patch(signed_in(h.piet), post, {"never_to_ai": True})

    assert stored(post.id, h.workspace).never_to_ai_by == h.piet.id


def test_another_member_cannot_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    patch(signed_in(h.piet), post, {"never_to_ai": True})
    other = UserFactory.create(name="Kees")
    Membership.objects.create(user=other, workspace=h.workspace, role=Membership.Role.MEMBER)

    response = patch(signed_in(other), post, {"never_to_ai": False})

    assert response.status_code == 403, response.json()
    assert response.json()["code"] == "forbidden"
    assert stored(post.id, h.workspace).never_to_ai is True
    assert history(post) == [("details_changed", "never_to_ai_on")]


def test_an_admin_may_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    patch(signed_in(h.piet), post, {"never_to_ai": True})

    response = patch(signed_in(h.anne), post, {"never_to_ai": False})

    assert response.status_code == 200, response.json()
    assert stored(post.id, h.workspace).never_to_ai is False


def test_an_upload_with_the_flag_remembers_the_uploader(ws_a: Workspace) -> None:
    pages = [jpeg()]
    admin = admin_of(ws_a)

    response = upload(
        signed_in(admin), ws_a.id, pages, metadata={**metadata_for(pages), "never_to_ai": True}
    )

    assert stored(response.json()["id"], ws_a).never_to_ai_by == admin.id


def test_sending_off_on_a_letter_that_is_off_needs_nobody() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    other = UserFactory.create(name="Kees")
    Membership.objects.create(user=other, workspace=h.workspace, role=Membership.Role.MEMBER)

    response = patch(signed_in(other), post, {"never_to_ai": False})

    assert response.status_code == 200, response.json()
    assert history(post) == []


def test_switching_it_on_keeps_what_was_proposed() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Anne"]], status="needs_review")
    with as_actor(h.workspace, SYSTEM):
        Extraction.objects.create(
            workspace=h.workspace,
            document=post,
            field="sender",
            value="Belastingdienst",
            quote="Belastingdienst",
            confidence=Decimal("0.970"),
            provider="api.mistral.ai",
        )

    response = patch(signed_in(h.anne), post, {"never_to_ai": True})

    assert response.status_code == 200
    with as_actor(h.workspace, SYSTEM):
        assert list(Extraction.objects.filter(document=post).values_list("value", flat=True)) == [
            "Belastingdienst"
        ]


def test_a_letter_takes_the_flag_with_bewaren_tot() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Anne"]])

    response = patch(signed_in(h.anne), post, {"never_to_ai": True, "retain_until": "2033-01-01"})

    assert response.status_code == 200, response.json()
    assert (response.json()["never_to_ai"], response.json()["retain_until"]) == (
        True,
        "2033-01-01",
    )


def test_a_read_only_member_cannot_change_it() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Anne"]])
    viewer = UserFactory.create(name="Lezer")
    Membership.objects.create(user=viewer, workspace=h.workspace, role=Membership.Role.VIEWER)

    response = patch(signed_in(viewer), post, {"never_to_ai": True})

    assert response.status_code == 403
    assert stored(post.id, h.workspace).never_to_ai is False


def test_the_app_may_switch_it_on() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Anne"]])

    response = Client().patch(
        f"/api/v1/workspaces/{h.workspace.id}/documents/{post.id}/details",
        {"never_to_ai": True},
        content_type=JSON,
        headers=bearer_for(h.anne),
    )

    assert response.status_code == 200, response.json()
    assert stored(post.id, h.workspace).never_to_ai is True


def test_the_app_cannot_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Anne"]])
    patch(signed_in(h.anne), post, {"never_to_ai": True})

    response = Client().patch(
        f"/api/v1/workspaces/{h.workspace.id}/documents/{post.id}/details",
        {"never_to_ai": False},
        content_type=JSON,
        headers=bearer_for(h.anne),
    )

    assert response.status_code == 401, response.json()
    assert response.json()["code"] == "web_session_required"
    assert stored(post.id, h.workspace).never_to_ai is True


# --- who may switch it off, as the letter says ------------------------------------------


def may_switch_off(
    client: Client, document: Document, headers: dict[str, str] | None = None
) -> object:
    response = client.get(
        f"/api/v1/workspaces/{document.workspace_id}/documents/{document.id}",
        headers=headers or {},
    )
    assert response.status_code == 200, response.json()
    return response.json()["can_switch_off_never_to_ai"]


def flag_as(document: Document, by: uuid.UUID | None) -> None:
    """Switch "niet naar AI" on as if `by` did (None: at intake, by nobody), as the system."""
    with as_actor(document.workspace, SYSTEM):
        Document.objects.filter(id=document.id).update(never_to_ai=True, never_to_ai_by=by)


def test_the_letter_says_who_may_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    other = UserFactory.create(name="Kees")
    Membership.objects.create(user=other, workspace=h.workspace, role=Membership.Role.MEMBER)
    patch(signed_in(h.piet), post, {"never_to_ai": True})

    assert may_switch_off(signed_in(h.piet), post) is True
    assert may_switch_off(signed_in(h.anne), post) is True
    assert may_switch_off(signed_in(other), post) is False


def test_nobody_switches_off_what_is_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])

    assert may_switch_off(signed_in(h.piet), post) is False
    assert may_switch_off(signed_in(h.anne), post) is False


def test_the_answer_after_switching_it_on_says_so_too() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])

    response = patch(signed_in(h.piet), post, {"never_to_ai": True})

    assert response.json()["can_switch_off_never_to_ai"] is True


def test_a_member_made_read_only_since_may_not_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    patch(signed_in(h.piet), post, {"never_to_ai": True})
    Membership.objects.filter(workspace=h.workspace, user=h.piet).update(
        role=Membership.Role.VIEWER
    )

    assert may_switch_off(signed_in(h.piet), post) is False
    assert patch(signed_in(h.piet), post, {"never_to_ai": False}).status_code == 403


def test_set_at_intake_by_nobody_only_an_admin_may_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Piet"]])
    flag_as(post, None)

    assert may_switch_off(signed_in(h.piet), post) is False
    assert may_switch_off(signed_in(h.anne), post) is True


def test_an_app_may_never_switch_it_off() -> None:
    h = household()
    post = letter(h.workspace, on=[h.persons["Anne"]])
    patch(signed_in(h.anne), post, {"never_to_ai": True})

    assert may_switch_off(Client(), post, headers=bearer_for(h.anne)) is False


def test_a_reader_through_a_grant_may_not_switch_it_off() -> None:
    o = office()
    piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    post = o.letters["own_piet"]
    # Even had Hans switched it on himself: what a grant opens is never changed through it.
    flag_as(post, o.hr.id)

    assert may_switch_off(signed_in(o.hr), post) is False
    response = patch(signed_in(o.hr), post, {"never_to_ai": False})
    assert response.status_code == 403
    assert may_switch_off(signed_in(o.plain), post) is False
