"""The setup checklist: server admins only, web session only, derived from the server's
state, booleans and counts and nothing else."""

import json
from datetime import timedelta

from django.test import Client
from django.utils import timezone
from pytest_django import Settings

from apps.accounts import setup_checklist
from apps.accounts.models import User
from apps.audit.codes import AuditCode
from apps.audit.services import AuditActor, record
from apps.backup.models import BackupRun
from apps.devices.models import Device
from apps.intake.models import ScanFolderSettings
from apps.people.models import Person
from apps.pipeline.models import AISettings
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Invitation, Membership, Workspace
from apps.workspaces.services import create_workspace
from tests.documents_support import bearer_for, make_document, trashed
from tests.factories import TEST_PASSWORD, UserFactory
from tests.helpers import post_json
from tests.visibility_support import restrict_raw

URL = "/api/v1/server/setup-checklist"
EMPTY = {
    "recovery_sheet": False,
    "backup": False,
    "device_paired": False,
    "people": 0,
    "first_letter": False,
    "scan_folder_mounted": False,
    "scan_folder_on": False,
    "ai_mode": "off",
    "ai_paused": False,
    "sso_enabled": False,
}


def sign_in(user: User) -> Client:
    client = Client()
    r = post_json(client, "/auth/login", {"email": user.email, "password": TEST_PASSWORD})
    assert r.status_code == 200
    return client


def admin_with_workspace() -> tuple[User, Workspace]:
    user = UserFactory.create(is_server_admin=True)
    return user, create_workspace(name="Thuis", kind="home", admin=user)


def answer(user: User) -> dict[str, object]:
    r = sign_in(user).get(URL)
    assert r.status_code == 200
    assert r["Cache-Control"] == "no-store"
    body: dict[str, object] = r.json()
    return body


def test_a_fresh_server_has_nothing_done() -> None:
    user, _ = admin_with_workspace()
    assert answer(user) == EMPTY


def test_a_server_admin_without_a_workspace_gets_the_server_lines_only() -> None:
    user = UserFactory.create(is_server_admin=True)
    record(AuditCode.RECOVERY_SHEET_VIEWED, actor=AuditActor.for_user(user))
    assert answer(user) == {**EMPTY, "recovery_sheet": True}


def test_a_member_who_is_no_server_admin_gets_403() -> None:
    user = UserFactory.create()
    create_workspace(name="Thuis", kind="home", admin=user)
    r = sign_in(user).get(URL)
    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"


def test_no_session_and_a_device_token_get_401() -> None:
    assert Client().get(URL).status_code == 401
    user, _ = admin_with_workspace()
    r = Client().get(URL, headers=bearer_for(user))
    assert r.status_code == 401


def test_the_recovery_sheet_line_follows_the_audit_row() -> None:
    user, _ = admin_with_workspace()
    assert setup_checklist.recovery_sheet_viewed() is False
    record(AuditCode.RECOVERY_SHEET_VIEWED, actor=AuditActor.for_user(user))
    assert setup_checklist.recovery_sheet_viewed() is True
    assert answer(user)["recovery_sheet"] is True


def test_the_backup_line_needs_a_succeeded_backup_not_a_failed_one() -> None:
    user, _ = admin_with_workspace()
    BackupRun.objects.create(
        kind="backup",
        status=BackupRun.Status.FAILED,
        finished_at=timezone.now(),
        destination_kind="folder",
    )
    assert answer(user)["backup"] is False
    BackupRun.objects.create(
        kind="backup",
        status=BackupRun.Status.SUCCEEDED,
        finished_at=timezone.now() - timedelta(hours=2),
        destination_kind="folder",
        size_bytes=10,
    )
    assert answer(user)["backup"] is True


def test_the_app_line_counts_the_callers_own_unrevoked_devices_only() -> None:
    user, _ = admin_with_workspace()
    other = UserFactory.create()
    Device.objects.create(user=other, name="Van een ander", token_hash="a" * 64)
    revoked = Device.objects.create(
        user=user, name="Oud", token_hash="b" * 64, revoked_at=timezone.now()
    )
    assert answer(user)["device_paired"] is False
    revoked.revoked_at = None
    revoked.save()
    assert answer(user)["device_paired"] is True


def test_people_counts_others_and_open_invitations_not_the_caller_or_departments() -> None:
    user, workspace = admin_with_workspace()
    with workspace_context(workspace.id, actor=SYSTEM):
        Person.objects.create(workspace=workspace, display_name="Jan")
        Person.objects.create(workspace=workspace, display_name="Oud", archived_at=timezone.now())
        Person.objects.create(
            workspace=workspace, display_name="Financien", kind=Person.Kind.DEPARTMENT
        )
    assert answer(user)["people"] == 1
    soon = timezone.now() + timedelta(days=1)
    for n, (expires, revoked) in enumerate(
        [(soon, None), (timezone.now() - timedelta(days=1), None), (soon, timezone.now())]
    ):
        Invitation.objects.create(
            workspace=workspace,
            token_hash=str(n) * 64,
            expires_at=expires,
            revoked_at=revoked,
            created_by=user,
            created_by_name="Beheer",
        )
    # Only the open one counts.
    assert answer(user)["people"] == 2


def test_an_invitation_for_a_person_is_counted_once() -> None:
    user, workspace = admin_with_workspace()
    with workspace_context(workspace.id, actor=SYSTEM):
        jan = Person.objects.create(workspace=workspace, display_name="Jan")
    Invitation.objects.create(
        workspace=workspace,
        person=jan,
        token_hash="c" * 64,
        expires_at=timezone.now() + timedelta(days=1),
        created_by=user,
        created_by_name="Beheer",
    )
    assert answer(user)["people"] == 1


def test_the_letter_line_reads_the_first_workspace_only_and_not_the_trash() -> None:
    user, first = admin_with_workspace()
    second = create_workspace(name="Tweede", kind="home", admin=user)
    make_document(second)
    assert answer(user)["first_letter"] is False
    trashed(make_document(first))
    assert answer(user)["first_letter"] is False
    make_document(first)
    assert answer(user)["first_letter"] is True


def test_a_letter_only_another_member_may_see_does_not_tick_the_letter_line() -> None:
    user, workspace = admin_with_workspace()
    other = UserFactory.create()
    Membership.objects.create(user=other, workspace=workspace, role=Membership.Role.MEMBER)
    restrict_raw(make_document(workspace), [other])
    assert answer(user)["first_letter"] is False
    make_document(workspace)
    assert answer(user)["first_letter"] is True


def test_the_scan_folder_lines(settings: Settings) -> None:
    user, workspace = admin_with_workspace()
    settings.BRIEVIE_SCAN_DIR_SET = False
    assert answer(user)["scan_folder_mounted"] is False
    settings.BRIEVIE_SCAN_DIR_SET = True
    with workspace_context(workspace.id, actor=SYSTEM):
        ScanFolderSettings.objects.create(workspace=workspace, enabled=False, folder_name="x")
    found = answer(user)
    assert (found["scan_folder_mounted"], found["scan_folder_on"]) == (True, False)
    with workspace_context(workspace.id, actor=SYSTEM):
        ScanFolderSettings.objects.filter(workspace=workspace).update(enabled=True)
    assert answer(user)["scan_folder_on"] is True


def test_the_ai_line_is_the_mode_word() -> None:
    user, workspace = admin_with_workspace()
    assert answer(user)["ai_mode"] == "off"
    with workspace_context(workspace.id, actor=SYSTEM):
        AISettings.objects.update_or_create(
            workspace=workspace, defaults={"mode": AISettings.Mode.LOCAL}
        )
    assert answer(user)["ai_mode"] == "local"
    assert answer(user)["ai_paused"] is False
    with workspace_context(workspace.id, actor=SYSTEM):
        AISettings.objects.update(paused=True)
    assert (answer(user)["ai_mode"], answer(user)["ai_paused"]) == ("local", True)


def test_the_answer_holds_only_booleans_one_count_and_the_mode() -> None:
    user, workspace = admin_with_workspace()
    with workspace_context(workspace.id, actor=SYSTEM):
        Person.objects.create(workspace=workspace, display_name="Geheime Naam")
    body = sign_in(user).get(URL).content.decode()
    assert "Geheime Naam" not in body
    assert user.email not in body
    assert set(json.loads(body)) == set(EMPTY)
    assert all(isinstance(v, bool | int | str) for v in json.loads(body).values())
