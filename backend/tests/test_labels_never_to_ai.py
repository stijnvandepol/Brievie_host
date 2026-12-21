"""A label's "nooit naar AI" (AI privacy, PR A): on for the sensitive preset label of a new
workspace, never switched on for an existing one. Whoever edits a label may switch it on;
off only an admin from a web session. Every change is in the audit log."""

import uuid

import pytest
from django.db import connection
from django.test import Client

from apps.labels import presets
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.documents_support import admin_of, bearer_for
from tests.factories import UserFactory
from tests.helpers import post_json
from tests.members_support import workspace_rows

JSON = "application/json"
CODE = "label_ai_exclusion_changed"


def labels_url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/labels"


def flags(workspace: Workspace) -> dict[str, bool]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return dict(Label.objects.values_list("system_key", "never_to_ai"))


def label_id(workspace: Workspace, key: str) -> uuid.UUID:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Label.objects.get(system_key=key).id


def member_client(workspace: Workspace) -> Client:
    member = UserFactory.create()
    Membership.objects.create(user=member, workspace=workspace, role=Membership.Role.MEMBER)
    client = Client()
    client.force_login(member)
    return client


def test_a_new_home_workspace_gets_zorg_marked_and_nothing_else(ws_a: Workspace) -> None:
    marked = {key for key, never_to_ai in flags(ws_a).items() if never_to_ai}

    assert marked == {"zorg"}


def test_a_new_business_workspace_has_no_sensitive_preset(ws_b: Workspace) -> None:
    assert not any(flags(ws_b).values())


def test_applying_the_preset_again_never_changes_an_existing_label(ws_a: Workspace) -> None:
    """An existing workspace's Zorg (made before the flag existed) stays as it is."""
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.filter(system_key="zorg").update(never_to_ai=False)
        presets.apply_preset(ws_a)

    assert flags(ws_a)["zorg"] is False


def test_a_missing_sensitive_label_comes_back_marked(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.filter(system_key="zorg").delete()
        presets.apply_preset(ws_a)

    assert flags(ws_a)["zorg"] is True


def test_a_member_creates_a_marked_label_and_switches_the_flag_on(ws_a: Workspace) -> None:
    """On only narrows what is sent: open to whoever may edit the label."""
    client = member_client(ws_a)

    created = post_json(
        client, f"/workspaces/{ws_a.id}/labels", {"name": "Schulden", "never_to_ai": True}
    )
    assert created.status_code == 201, created.json()
    assert created.json()["never_to_ai"] is True
    label_url = f"{labels_url(ws_a)}/{created.json()['id']}"

    kept = client.put(label_url, {"name": "Schuldhulp"}, content_type=JSON)
    assert kept.status_code == 200
    assert kept.json()["never_to_ai"] is True

    bank = label_id(ws_a, "bank")
    on = client.put(
        f"{labels_url(ws_a)}/{bank}", {"name": "Bank", "never_to_ai": True}, content_type=JSON
    )
    assert on.status_code == 200, on.json()
    assert flags(ws_a)["bank"] is True
    assert [row.values for row in workspace_rows(ws_a, CODE)] == [{"on": True}, {"on": True}]


def test_a_member_cannot_switch_the_flag_off(ws_a: Workspace) -> None:
    zorg = label_id(ws_a, "zorg")

    response = member_client(ws_a).put(
        f"{labels_url(ws_a)}/{zorg}", {"name": "Zorg", "never_to_ai": False}, content_type=JSON
    )

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
    assert flags(ws_a)["zorg"] is True
    assert workspace_rows(ws_a, CODE) == []


def test_sending_the_flag_unchanged_needs_no_admin(ws_a: Workspace) -> None:
    bank = label_id(ws_a, "bank")

    response = member_client(ws_a).put(
        f"{labels_url(ws_a)}/{bank}", {"name": "Bank", "never_to_ai": False}, content_type=JSON
    )

    assert response.status_code == 200, response.json()
    assert workspace_rows(ws_a, CODE) == []


def test_the_app_cannot_switch_the_flag_off(ws_a: Workspace) -> None:
    zorg = label_id(ws_a, "zorg")

    response = Client().put(
        f"{labels_url(ws_a)}/{zorg}",
        {"name": "Zorg", "never_to_ai": False},
        content_type=JSON,
        headers=bearer_for(admin_of(ws_a)),
    )

    assert response.status_code == 401
    assert response.json()["code"] == "web_session_required"
    assert flags(ws_a)["zorg"] is True


def test_an_admin_switches_the_flag_off_from_the_web_and_it_is_logged(ws_a: Workspace) -> None:
    zorg = label_id(ws_a, "zorg")
    client = Client()
    client.force_login(admin_of(ws_a))

    response = client.put(
        f"{labels_url(ws_a)}/{zorg}", {"name": "Zorg", "never_to_ai": False}, content_type=JSON
    )

    assert response.status_code == 200, response.json()
    assert flags(ws_a)["zorg"] is False
    (row,) = workspace_rows(ws_a, CODE)
    assert (row.values, row.target_kind, row.target_id, row.target_name) == (
        {"on": False},
        "label",
        zorg,
        "",
    )


def test_a_new_label_is_not_marked_by_default(ws_a: Workspace) -> None:
    client = Client()
    client.force_login(admin_of(ws_a))

    created = post_json(client, f"/workspaces/{ws_a.id}/labels", {"name": "Hobby"})

    assert created.json()["never_to_ai"] is False
    assert workspace_rows(ws_a, CODE) == []


def test_the_app_may_switch_the_flag_on(ws_a: Workspace) -> None:
    bank = label_id(ws_a, "bank")

    response = Client().put(
        f"{labels_url(ws_a)}/{bank}",
        {"name": "Bank", "never_to_ai": True},
        content_type=JSON,
        headers=bearer_for(admin_of(ws_a)),
    )

    assert response.status_code == 200, response.json()
    assert flags(ws_a)["bank"] is True


@pytest.mark.parametrize("table", ["labels_label", "documents_document"])
def test_the_flag_defaults_to_false_in_the_database(table: str) -> None:
    """A raw INSERT that leaves the column out (the performance seed) keeps working."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_default FROM information_schema.columns"
            " WHERE table_name = %s AND column_name = 'never_to_ai'",
            [table],
        )
        assert cursor.fetchone() == ("false",)
