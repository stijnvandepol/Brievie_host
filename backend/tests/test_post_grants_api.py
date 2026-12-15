"""The post grant API (spec 2026-12-09 S 6, plan Task 9). In `office()` (E off, D on, A
off) Piet gives Hans (HR) sight of his post, through the operations a client calls."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final
from zoneinfo import ZoneInfo

from django.test import Client
from django.utils import timezone

from apps.audit.models import WorkspaceAuditEvent
from apps.people.models import PostGrant
from apps.workspaces.context import SYSTEM
from tests.documents_support import bearer_for
from tests.post_grants_support import expire_raw, piet_gives_hans
from tests.visibility_support import Office, as_actor, office

if TYPE_CHECKING:
    from tests.helpers import Response

JSON: Final = "application/json"
OPENAPI: Final = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"


def _base(o: Office) -> str:
    return f"/api/v1/workspaces/{o.workspace.id}/post-grants"


def _as(user: object) -> Client:
    client = Client()
    client.force_login(user)  # type: ignore[arg-type]
    return client


def _preview(client: Client, o: Office, **body: object) -> "Response":
    return client.post(f"{_base(o)}/preview", body, content_type=JSON)


def _give(o: Office, *, ends_at: datetime | None = None) -> dict[str, object]:
    """Piet previews and gives Hans access through the API."""
    piet = _as(o.plain)
    body: dict[str, object] = {
        "person_id": str(o.persons["Piet"].id),
        "grantee_id": str(o.hr.id),
        "level": "see",
        "ends_at": ends_at.isoformat() if ends_at else None,
    }
    preview = _preview(piet, o, **body)
    assert preview.status_code == 200, preview.json()
    created = piet.post(
        _base(o),
        {**body, "confirmed": True, "preview_token": preview.json()["preview_token"]},
        content_type=JSON,
    )
    assert created.status_code == 201, created.json()
    result: dict[str, object] = created.json()
    return result


def test_operations_have_ids_and_auth() -> None:
    """Giving and changing are web-session only (a device token gets 401); the list and
    the end take a device too (S 6)."""
    schema = json.loads(OPENAPI.read_text(encoding="utf-8"))
    found = {
        op["operationId"]: op.get("security")
        for item in schema["paths"].values()
        for op in item.values()
        if isinstance(op, dict) and "operationId" in op
    }
    for operation in ("previewPostGrant", "createPostGrant", "updatePostGrant"):
        assert found[operation] == [{"SessionAuth": []}], operation
    for operation in ("listPostGrants", "endPostGrant"):
        assert found[operation] != [{"SessionAuth": []}], operation
    o = office()
    device = Client(headers=bearer_for(o.plain))
    body = {"person_id": str(o.persons["Piet"].id), "grantee_id": str(o.hr.id)}
    assert device.post(f"{_base(o)}/preview", body, content_type=JSON).status_code == 401
    assert device.post(_base(o), body, content_type=JSON).status_code == 401
    grant = piet_gives_hans(o)
    patched = device.patch(f"{_base(o)}/{grant.id}", {"level": "see"}, content_type=JSON)
    assert patched.status_code == 401
    assert device.get(_base(o)).status_code == 200


def test_give_list_and_end_through_the_api() -> None:
    o = office()
    created = _give(o)
    assert created["person_name"] == "Piet"
    assert created["grantee_name"] == "Hans"
    assert created["level"] == "see"
    assert created["ends_at"] is None
    assert created["origin"] == "person"
    assert created["suspended"] is False
    assert "own_piet" in o.visible(o.hr.id)
    # Both sides and the admin list it; another member does not.
    for user in (o.plain, o.hr, o.admin):
        listed = _as(user).get(_base(o)).json()
        assert [g["id"] for g in listed] == [created["id"]], user.name
    assert _as(o.finance).get(_base(o)).json() == []
    # Another member cannot end it.
    other = _as(o.finance).post(f"{_base(o)}/{created['id']}/end", content_type=JSON)
    assert (other.status_code, other.json()["code"]) == (404, "grant_not_found")
    # Hans stops helping.
    assert _as(o.hr).post(f"{_base(o)}/{created['id']}/end", content_type=JSON).status_code == 204
    assert "own_piet" not in o.visible(o.hr.id)
    with as_actor(o.workspace, SYSTEM):
        assert PostGrant.objects.get(id=str(created["id"])).end_reason == "grantee"


def test_end_from_device_works() -> None:
    o = office()
    grant = piet_gives_hans(o)
    device = Client(headers=bearer_for(o.hr))
    assert device.post(f"{_base(o)}/{grant.id}/end", content_type=JSON).status_code == 204
    assert "own_piet" not in o.visible(o.hr.id)


def test_an_admins_device_token_manages_only_the_admins_own_grants() -> None:
    """Security review of 0.9.0, K3: administering other people's grants is the web's. From
    a device an admin lists only grants given on her name or to her (no "Laatst geopend" of
    others), and ends someone else's grant only from a web session."""
    o = office()
    grant = piet_gives_hans(o)
    device = Client(headers=bearer_for(o.admin))
    assert device.get(_base(o)).json() == []
    refused = device.post(f"{_base(o)}/{grant.id}/end", content_type=JSON)
    assert (refused.status_code, refused.json()["code"]) == (401, "web_session_required")
    assert "own_piet" in o.visible(o.hr.id)
    # Her own grant (to her) she sees and ends from the app.
    with as_actor(o.workspace, SYSTEM):
        own = PostGrant.objects.create(
            workspace=o.workspace,
            person=o.persons["Piet"],
            grantee=o.admin,
            level=PostGrant.Level.SEE,
            granted_by_id=o.plain.id,
            origin=PostGrant.Origin.PERSON,
        )
    assert [g["id"] for g in device.get(_base(o)).json()] == [str(own.id)]
    assert device.post(f"{_base(o)}/{own.id}/end", content_type=JSON).status_code == 204
    # From the web the admin lists every grant and ends Hans's.
    web = _as(o.admin)
    assert [g["id"] for g in web.get(_base(o)).json()] == [str(grant.id)]
    assert web.post(f"{_base(o)}/{grant.id}/end", content_type=JSON).status_code == 204
    with as_actor(o.workspace, SYSTEM):
        assert PostGrant.objects.get(id=grant.id).end_reason == "admin"


def test_give_needs_the_preview_and_refuses_self() -> None:
    o = office()
    piet = _as(o.plain)
    body = {"person_id": str(o.persons["Piet"].id), "grantee_id": str(o.hr.id)}
    unconfirmed = piet.post(_base(o), body, content_type=JSON)
    assert (unconfirmed.status_code, unconfirmed.json()["code"]) == (409, "confirmation_required")
    stale = piet.post(
        _base(o), {**body, "confirmed": True, "preview_token": "x"}, content_type=JSON
    )
    assert (stale.status_code, stale.json()["code"]) == (409, "preview_outdated")
    self_grant = _preview(piet, o, person_id=str(o.persons["Piet"].id), grantee_id=str(o.plain.id))
    assert (self_grant.status_code, self_grant.json()["code"]) == (409, "cannot_grant_self")
    # Helpen is open since slice V (plan Task 12); private post still waits (P10).
    assert _preview(piet, o, **body, level="handle").status_code == 200
    private = _preview(piet, o, **body, includes_private=True)
    assert (private.status_code, private.json()["code"]) == (422, "grant_level_unavailable")
    # Only the person gives access to their post.
    admin = _preview(_as(o.admin), o, **body)
    assert admin.status_code == 403


def test_update_keeps_an_end_left_out_and_needs_a_preview_for_more() -> None:
    o = office()
    first = timezone.now() + timedelta(days=10)
    created = _give(o, ends_at=first)
    piet = _as(o.plain)
    url = f"{_base(o)}/{created['id']}"
    # Only the level sent, or the end sent as null: the end stays. "No end" is said with
    # `no_end` (review of PR #126, M6: a generated client cannot tell left out from null).
    for body in ({"level": ""}, {"ends_at": None}):
        kept = piet.patch(url, body, content_type=JSON)
        assert kept.status_code == 200, kept.json()
        assert kept.json()["ends_at"] is not None
    # A shorter end needs nothing.
    shorter = (first - timedelta(days=5)).isoformat()
    assert piet.patch(url, {"ends_at": shorter}, content_type=JSON).status_code == 200
    # Both at once is no question.
    both = piet.patch(url, {"ends_at": shorter, "no_end": True}, content_type=JSON)
    assert (both.status_code, both.json()["code"]) == (422, "validation_error")
    # No end is more: the preview of the change first.
    more = piet.patch(url, {"no_end": True}, content_type=JSON)
    assert (more.status_code, more.json()["code"]) == (409, "confirmation_required")
    preview = _preview(piet, o, grant_id=created["id"], ends_at=None)
    assert preview.status_code == 200, preview.json()
    done = piet.patch(
        url,
        {"no_end": True, "confirmed": True, "preview_token": preview.json()["preview_token"]},
        content_type=JSON,
    )
    assert done.status_code == 200, done.json()
    assert done.json()["ends_at"] is None
    with as_actor(o.workspace, SYSTEM):
        assert WorkspaceAuditEvent.objects.filter(code="post_grant_changed").count() == 2


def test_an_end_is_a_moment_shown_as_its_day() -> None:
    """Review M10: `ends_at` is the moment access ends; a client that picks 12 January
    sends 23:59:59 that day in the Netherlands, and that day is what every line shows."""
    o = office()
    end = datetime(2099, 1, 12, 23, 59, 59, tzinfo=ZoneInfo("Europe/Amsterdam"))
    created = _give(o, ends_at=end)
    assert datetime.fromisoformat(str(created["ends_at"])) == end
    with as_actor(o.workspace, SYSTEM):
        row = WorkspaceAuditEvent.objects.get(code="post_grant_created")
    assert row.values["until"] == "2099-01-12"


def test_list_leaves_out_a_grant_whose_end_passed() -> None:
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, grant)
    assert _as(o.plain).get(_base(o)).json() == []


def test_end_or_change_of_a_grant_whose_end_passed_is_not_found() -> None:
    """Review M4/M5: before the job recorded it, a grant whose end passed is no stop and no
    change (they would book the wrong reason); a new grant records the expiry first."""
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, grant)
    end = _as(o.plain).post(f"{_base(o)}/{grant.id}/end", content_type=JSON)
    assert (end.status_code, end.json()["code"]) == (404, "grant_not_found")
    later = (timezone.now() + timedelta(days=9)).isoformat()
    change = _as(o.plain).patch(f"{_base(o)}/{grant.id}", {"ends_at": later}, content_type=JSON)
    assert (change.status_code, change.json()["code"]) == (404, "grant_not_found")


def test_contract_additive() -> None:
    """The grant API only adds (against the released 1b and 1c contracts): new operations,
    new schemas, and `through_grant` on the task schemas with a default; no `anyOf`."""
    current = json.loads(OPENAPI.read_text(encoding="utf-8"))
    fixtures = Path(__file__).parent / "fixtures"
    schemas = current["components"]["schemas"]
    for released_name in ("openapi_1b.json", "openapi_1c.json"):
        released = json.loads((fixtures / released_name).read_text(encoding="utf-8"))
        for path in released["paths"]:
            assert "post-grants" not in path
        for name, schema in released["components"]["schemas"].items():
            now = schemas[name]
            assert set(now.get("required", [])) <= set(schema.get("required", [])) | set(
                schema.get("properties", {})
            ), name
    for name in ("TaskItemOut", "TaskOut"):
        assert schemas[name]["properties"]["through_grant"]["default"] is False
        assert "through_grant" not in schemas[name].get("required", [])
    grant_schemas = [name for name in schemas if name.startswith("PostGrant")]
    assert len(grant_schemas) == 5
    for name in grant_schemas:
        assert "anyOf" not in json.dumps(schemas[name]), name
    out = schemas["PostGrantOut"]
    for field in ("includes_private", "suspended"):
        assert out["properties"][field]["default"] is False
    for field in ("ends_at", "last_opened_at"):
        assert field not in out["required"]
        assert out["properties"][field]["type"] == ["string", "null"]


def test_a_substitute_is_given_and_listed_with_its_preset() -> None:
    """Task 14: the dialog's preset "Vervanger" is stored and listed; its end is capped at
    90 days from now, also when renewed."""
    o = office()
    piet = _as(o.plain)
    end = (timezone.now() + timedelta(days=14)).isoformat()
    body: dict[str, object] = {
        "person_id": str(o.persons["Piet"].id),
        "grantee_id": str(o.hr.id),
        "level": "handle",
        "ends_at": end,
        "preset": "substitute",
    }
    preview = _preview(piet, o, **body)
    assert preview.status_code == 200, preview.json()
    created = piet.post(
        _base(o),
        {**body, "confirmed": True, "preview_token": preview.json()["preview_token"]},
        content_type=JSON,
    )
    assert created.status_code == 201, created.json()
    assert (created.json()["preset"], created.json()["level"]) == ("substitute", "handle")
    listed = piet.get(_base(o)).json()
    assert [g["preset"] for g in listed] == ["substitute"]
    url = f"{_base(o)}/{created.json()['id']}"
    longer = (timezone.now() + timedelta(days=120)).isoformat()
    too_long = piet.patch(url, {"ends_at": longer}, content_type=JSON)
    assert (too_long.status_code, too_long.json()["code"]) == (422, "grant_too_long")
    no_end = piet.patch(url, {"no_end": True}, content_type=JSON)
    assert (no_end.status_code, no_end.json()["code"]) == (422, "grant_end_required")


def test_a_grant_without_preset_lists_an_empty_one() -> None:
    o = office()
    _give(o, ends_at=timezone.now() + timedelta(days=10))
    assert [g["preset"] for g in _as(o.plain).get(_base(o)).json()] == [""]
