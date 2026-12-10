"""`createWorkspace`: a server admin makes a workspace in the web interface (spec
2026-12-09 S 14 item 1, B12; plan Task 19). Session only, server admins only, behind the
second step where the admin has one, with the kind's values, key and start set, as setup
and `manage.py create_workspace` make it; one server audit row without content."""

import logging

import pytest
from django.contrib.sessions.middleware import SessionMiddleware
from django.db import connection
from django.http import HttpResponse
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pytest_django import Settings

from apps.accounts.models import User, UserSession
from apps.audit.models import ServerAuditEvent
from apps.common.errors import ApiError
from apps.labels.models import Label
from apps.people.models import Person
from apps.workspaces import services
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace, WorkspaceKey
from apps.workspaces.services import create_workspace
from tests.factories import UserFactory
from tests.helpers import post_json
from tests.members_support import as_user, bearer, paired
from tests.second_factor_support import give_factor, signed_in_with_code

URL = "/workspaces"
PUBLIC = {"X-Brievie-Route": "public"}
BODY = {"name": "Werk", "kind": "business"}


@pytest.fixture(autouse=True)
def _fast_hashing(settings: Settings) -> None:
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def server_admin() -> User:
    return UserFactory.create(name="Beheer", is_server_admin=True)


def created_rows() -> list[ServerAuditEvent]:
    return list(ServerAuditEvent.objects.filter(code="workspace_created"))


def test_server_admin_creates_workspace() -> None:
    admin = server_admin()
    r = post_json(as_user(admin), URL, BODY)

    assert r.status_code == 201, r.json()
    body = r.json()
    workspace = Workspace.objects.get(id=body["id"])
    assert body == {"id": str(workspace.id), "name": "Werk", "kind": "business", "role": "admin"}
    assert (workspace.name, workspace.kind) == ("Werk", "business")
    membership = Membership.objects.get(workspace=workspace)
    assert (membership.user_id, membership.role) == (admin.id, "admin")
    # The switcher's list has it at once.
    listed = as_user(admin).get("/api/v1/workspaces").json()
    assert str(workspace.id) in {w["id"] for w in listed}


def test_name_is_trimmed() -> None:
    r = post_json(as_user(server_admin()), URL, {"name": "  Werk  ", "kind": "home"})

    assert r.status_code == 201
    assert Workspace.objects.get(id=r.json()["id"]).name == "Werk"


def test_non_admin_403() -> None:
    # A workspace admin who is no server admin may not make a workspace either.
    own = create_workspace(name="Thuis", kind="home", admin=UserFactory.create())
    member = UserFactory.create()
    Membership.objects.create(user=member, workspace=own, role=Membership.Role.ADMIN)

    r = post_json(as_user(member), URL, BODY)

    assert (r.status_code, r.json()["code"]) == (403, "forbidden")
    assert r.json()["message"] == "Alleen een serverbeheerder mag dit doen."
    assert not Workspace.objects.filter(name="Werk").exists()
    assert created_rows() == []


def test_switched_off_server_admin_403() -> None:
    admin = server_admin()
    client = as_user(admin)
    User.objects.filter(pk=admin.pk).update(is_server_admin=False)

    r = post_json(client, URL, BODY)

    assert (r.status_code, r.json()["code"]) == (403, "forbidden")
    assert not Workspace.objects.filter(name="Werk").exists()


def test_the_right_is_read_under_the_server_admin_lock() -> None:
    client = as_user(server_admin())

    with CaptureQueriesContext(connection) as queries:
        assert post_json(client, URL, BODY).status_code == 201

    sql = [q["sql"] for q in queries.captured_queries]
    lock = next(i for i, q in enumerate(sql) if '"accounts_user"' in q and "FOR NO KEY UPDATE" in q)
    made = 'INSERT INTO "workspaces_workspace"'
    insert = next(i for i, q in enumerate(sql) if q.startswith(made))
    assert lock < insert


def test_no_session_401() -> None:
    r = post_json(Client(), URL, BODY)

    assert (r.status_code, r.json()["code"]) == (401, "not_authenticated")
    assert not Workspace.objects.exists()


def test_device_token_401() -> None:
    admin = server_admin()
    _device, token = paired(admin)

    r = post_json(Client(), URL, BODY, headers=bearer(token))

    assert r.status_code == 401
    assert not Workspace.objects.filter(name="Werk").exists()
    assert created_rows() == []


def test_audit_row_workspace_created() -> None:
    admin = server_admin()
    r = post_json(as_user(admin), URL, BODY)
    workspace_id = r.json()["id"]

    rows = created_rows()
    assert len(rows) == 1
    row = rows[0]
    assert (row.actor_kind, row.actor_id, row.actor_name) == ("user", admin.id, "Beheer")
    assert (row.target_kind, str(row.target_id), row.target_name) == (
        "workspace",
        workspace_id,
        "Werk",
    )
    assert row.values == {"kind": "business"}


@pytest.mark.parametrize(
    ("kind", "values"),
    [
        # Thuis: E on, D off, A on, care private, no emergency access, own export.
        ("home", (True, False, True, True, False, True)),
        # Organisatie: E off, D on, A off, care not private, emergency access, no export.
        ("business", (False, True, False, False, True, False)),
    ],
)
def test_preset_applied(kind: str, values: tuple[bool, ...]) -> None:
    admin = server_admin()
    r = post_json(as_user(admin), URL, {"name": "Nieuw", "kind": kind})
    workspace = Workspace.objects.get(id=r.json()["id"])

    assert (
        workspace.everyone_sees_all,
        workspace.departments_enabled,
        workspace.admins_read_all,
        workspace.care_is_private,
        workspace.emergency_access,
        workspace.allow_member_export,
    ) == values
    assert workspace.lingering_enabled is (kind == "business")
    with workspace_context(workspace.id, actor=SYSTEM):
        # Its own data key, the admin as a person and the start set of labels.
        assert WorkspaceKey.objects.filter(workspace_id=workspace.id).count() == 1
        assert Person.objects.filter(workspace_id=workspace.id, user=admin).exists()
        assert Label.objects.filter(workspace_id=workspace.id).exists()


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "kind": "home"},
        {"name": "   ", "kind": "home"},
        {"kind": "home"},
        {"name": "x" * 151, "kind": "home"},
        {"name": "Werk", "kind": "school"},
        {"name": "Werk"},
        {"name": "We\x00rk", "kind": "home"},
    ],
)
def test_name_required_422(body: dict[str, str]) -> None:
    r = post_json(as_user(server_admin()), URL, body)

    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    assert not Workspace.objects.exists()
    assert created_rows() == []


def test_a_server_admin_with_a_factor_needs_a_session_that_passed_it() -> None:
    admin = server_admin()
    factor = give_factor(admin)
    # A session without the second step: the middleware signs it out, and the service
    # refuses it on its own as well.
    request = RequestFactory().post(f"/api/v1{URL}")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.session.save()
    request.user = admin
    key = request.session.session_key
    assert key is not None
    UserSession.objects.create(
        user=admin, session_key=key, method="password", last_used_at=timezone.now()
    )

    with pytest.raises(ApiError) as caught:
        services.create_workspace_as_server_admin(request, name="Werk", kind="home")

    assert (caught.value.status, caught.value.code) == (403, "second_factor_session_required")
    assert not Workspace.objects.filter(name="Werk").exists()
    assert created_rows() == []
    r = post_json(signed_in_with_code(admin, factor), URL, BODY)
    assert r.status_code == 201


class TestPublicRoute:
    @pytest.fixture(autouse=True)
    def _behind_caddy(self, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.common import net

        monkeypatch.setattr(net, "caddy_addresses", lambda **_kwargs: frozenset({"127.0.0.1"}))
        settings.BRIEVIE_BEHIND_CADDY = True
        settings.BRIEVIE_PUBLIC_WEB = True

    def test_only_a_session_that_passed_the_second_step(self) -> None:
        admin = server_admin()
        client = as_user(admin)

        r = post_json(client, URL, BODY, headers=PUBLIC)
        assert r.status_code == 401
        assert not Workspace.objects.filter(name="Werk").exists()

        UserSession.objects.filter(user=admin).update(second_factor=True)
        assert post_json(client, URL, BODY, headers=PUBLIC).status_code == 201


def test_csrf_is_checked_for_a_browser_session() -> None:
    client = Client(enforce_csrf_checks=True)
    client.force_login(server_admin())

    r = client.post(f"/api/v1{URL}", BODY, content_type="application/json")

    assert (r.status_code, r.json()["code"]) == (403, "csrf_failed")
    assert not Workspace.objects.filter(name="Werk").exists()


def test_the_name_reaches_no_log(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        post_json(as_user(server_admin()), URL, {"name": "Geheime Werkruimte", "kind": "home"})

    assert "Geheime Werkruimte" not in caplog.text


# Fix wave after the review of PR #132.


def test_the_eleventh_workspace_within_the_hour_is_429() -> None:
    client = as_user(server_admin())
    for number in range(10):
        r = post_json(client, URL, {"name": f"Werk {number}", "kind": "home"})
        assert r.status_code == 201, r.json()

    r = post_json(client, URL, {"name": "Werk 10", "kind": "home"})

    assert r.status_code == 429
    assert set(r.json()) == {"code", "message"}
    assert r.json()["code"] == "too_many_attempts"
    assert not Workspace.objects.filter(name="Werk 10").exists()


def test_the_count_is_per_caller() -> None:
    first = as_user(server_admin())
    for number in range(10):
        post_json(first, URL, {"name": f"Werk {number}", "kind": "home"})

    other = UserFactory.create(name="Ander", is_server_admin=True)
    assert post_json(as_user(other), URL, {"name": "Werk 10", "kind": "home"}).status_code == 201


INVISIBLE = "Gebruik in de naam geen onzichtbare tekens en geen nieuwe regel."


@pytest.mark.parametrize(
    "name",
    [
        "Werk\nThuis",  # a new line
        "Werk\r",  # a carriage return
        "Werk\tThuis",  # a tab
        "Werk\x07",  # another control character
        "\u200b",  # only a zero-width space
        "Werk\u200b",  # a zero-width space
        "Werk\u200d",  # a zero-width joiner
        "Werk\ufeff",  # a byte-order mark
        "\u202eWerk",  # a right-to-left override
        "Werk\u2066",  # a left-to-right isolate
        "Werk\u2028Thuis",  # a line separator
        "Werk\u2029",  # a paragraph separator
    ],
)
def test_invisible_characters_and_new_lines_are_refused(name: str) -> None:
    r = post_json(as_user(server_admin()), URL, {"name": name, "kind": "home"})

    assert (r.status_code, r.json()["code"]) == (422, "validation_error")
    assert r.json()["message"] == INVISIBLE
    assert not Workspace.objects.exists()
    assert created_rows() == []


def test_spaces_are_collapsed() -> None:
    r = post_json(as_user(server_admin()), URL, {"name": " Werk \xa0  Thuis ", "kind": "home"})

    assert r.status_code == 201
    assert Workspace.objects.get(id=r.json()["id"]).name == "Werk Thuis"


def test_a_name_with_accents_and_emoji_is_kept() -> None:
    r = post_json(as_user(server_admin()), URL, {"name": "Café Zoë 📬", "kind": "home"})

    assert r.status_code == 201
    assert Workspace.objects.get(id=r.json()["id"]).name == "Café Zoë 📬"


def test_the_same_name_twice_is_409_for_the_same_admin() -> None:
    admin = server_admin()
    client = as_user(admin)
    assert post_json(client, URL, BODY).status_code == 201

    # A retry after a time-out, also with other capitals or spaces.
    r = post_json(client, URL, {"name": " werk ", "kind": "home"})

    assert (r.status_code, r.json()["code"]) == (409, "workspace_name_taken")
    assert r.json()["message"] == "Je hebt al een werkruimte met deze naam. Kies een andere naam."
    assert Workspace.objects.filter(name__iexact="werk").count() == 1
    assert len(created_rows()) == 1


def test_another_admin_may_use_the_same_name() -> None:
    assert post_json(as_user(server_admin()), URL, BODY).status_code == 201
    other = UserFactory.create(name="Ander", is_server_admin=True)

    assert post_json(as_user(other), URL, BODY).status_code == 201
    assert Workspace.objects.filter(name="Werk").count() == 2


def test_a_second_workspace_has_its_own_key_and_leaves_the_first_alone() -> None:
    admin = server_admin()
    client = as_user(admin)
    first = Workspace.objects.get(id=post_json(client, URL, BODY).json()["id"])
    with workspace_context(first.id, actor=SYSTEM):
        key_before = WorkspaceKey.objects.get(workspace_id=first.id).wrapped_key
        labels_before = set(Label.objects.filter(workspace_id=first.id).values_list("id", "name"))
    members_before = set(Membership.objects.filter(workspace=first).values_list("user_id", "role"))

    second_id = post_json(client, URL, {"name": "Thuis", "kind": "home"}).json()["id"]

    second = Workspace.objects.get(id=second_id)
    with workspace_context(first.id, actor=SYSTEM):
        assert WorkspaceKey.objects.get(workspace_id=first.id).wrapped_key == key_before
        assert (
            set(Label.objects.filter(workspace_id=first.id).values_list("id", "name"))
            == labels_before
        )
        # Under the first workspace's context, nothing of the second is visible.
        assert not WorkspaceKey.objects.filter(workspace_id=second.id).exists()
    with workspace_context(second.id, actor=SYSTEM):
        assert WorkspaceKey.objects.get(workspace_id=second.id).wrapped_key != key_before
    assert set(Membership.objects.filter(workspace=first).values_list("user_id", "role")) == (
        members_before
    )
    assert (first.name, first.kind) == ("Werk", "business")
    assert Workspace.objects.get(id=first.id).kind == "business"


def test_an_inactive_server_admin_is_403() -> None:
    admin = server_admin()
    client = as_user(admin)
    User.objects.filter(pk=admin.pk).update(is_active=False)

    r = post_json(client, URL, BODY)

    # Django signs a switched-off account out (401); the service refuses it as well.
    assert r.status_code in {401, 403}
    assert not Workspace.objects.filter(name="Werk").exists()
    request = RequestFactory().post(f"/api/v1{URL}")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.session.save()
    request.user = User.objects.get(pk=admin.pk)
    with pytest.raises(ApiError) as caught:
        services.create_workspace_as_server_admin(request, name="Werk", kind="home")
    assert (caught.value.status, caught.value.code) == (403, "forbidden")
    assert not Workspace.objects.filter(name="Werk").exists()
