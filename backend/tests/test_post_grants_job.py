"""The bookkeeping of "toegang tot je post" (spec 2026-12-09 S 4.8, S 10; plan Task 8).

The job `record_ended_grants` writes the books of grants whose end passed: `ended_at`, the
audit row, the releases, the receiver's exports. It never decides sight: the arm closed the
grant the second its end passed (Task 6). The cascades end a grant, recorded, when its
receiver leaves or its person is deleted. In `office()` Piet gives Hans (HR) a grant."""

import ast
import inspect
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest
from django.utils import timezone

from apps.audit.models import WorkspaceAuditEvent
from apps.audit.services import AuditActor
from apps.common.errors import ApiError
from apps.documents import jobs as document_jobs
from apps.documents.models import MemberExport
from apps.people import jobs, post_grants
from apps.people import services as people
from apps.people.models import Person, PostGrant
from apps.workspaces import members
from apps.workspaces.context import SYSTEM
from tests.post_grants_support import expire_raw, grant_raw, piet_gives_hans
from tests.test_post_grants_lifecycle import _remove
from tests.visibility_support import Office, as_actor, office

APPS: Final = Path(__file__).resolve().parent.parent / "apps"


def _ended(o: Office) -> list[dict[str, object]]:
    with as_actor(o.workspace, SYSTEM):
        return [
            dict(row.values)
            for row in WorkspaceAuditEvent.objects.filter(code="post_grant_ended").order_by(
                "created_at", "id"
            )
        ]


def _stored(o: Office, grant: PostGrant) -> PostGrant:
    with as_actor(o.workspace, SYSTEM):
        return PostGrant.objects.get(id=grant.id)


def _sight(o: Office) -> dict[str, set[str]]:
    return {name: o.visible(user.id) for name, user in o.users.items()}


def test_job_records_expired_once() -> None:
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    kept = grant_raw(o, person=o.persons["Femke"], grantee=o.hr)
    expire_raw(o, grant)
    assert post_grants.record_ended(timezone.now()) == 1
    stored = _stored(o, grant)
    assert stored.ended_at is not None
    assert stored.end_reason == PostGrant.EndReason.EXPIRED
    assert _ended(o) == [{"member": "Hans", "reason": "expired"}]
    with as_actor(o.workspace, SYSTEM):
        row = WorkspaceAuditEvent.objects.get(code="post_grant_ended")
    # As the system: nobody ended it.
    assert row.actor_id is None
    # A grant without an end, or with one still ahead, is left alone.
    assert _stored(o, kept).ended_at is None


def test_job_idempotent() -> None:
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, grant)
    jobs.record_ended_grants(0)
    jobs.record_ended_grants(0)
    assert post_grants.record_ended(timezone.now()) == 0
    assert len(_ended(o)) == 1


def test_job_does_not_change_sight() -> None:
    """The arm closed the grant already: the job changes nobody's sight."""
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    assert "own_piet" in o.visible(o.hr.id)
    expire_raw(o, grant)
    before = _sight(o)
    assert "own_piet" not in before["hr"]
    post_grants.record_ended(timezone.now())
    assert _sight(o) == before


def test_job_ends_running_member_export() -> None:
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    with as_actor(o.workspace, SYSTEM):
        for user in (o.hr, o.finance):
            MemberExport.objects.create(
                workspace=o.workspace,
                user=user,
                storage_path=f"exports/{o.workspace.id}/{uuid.uuid4()}.sealed",
            )
    expire_raw(o, grant)
    post_grants.record_ended(timezone.now())
    with as_actor(o.workspace, SYSTEM):
        assert not MemberExport.objects.filter(user=o.hr).exists()
        # Somebody else's export stays.
        assert MemberExport.objects.filter(user=o.finance).exists()


def test_nightly_check_records_ended_grants_too() -> None:
    """S 10: the job did not run; the nightly visibility check keeps the books as well."""
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, grant)
    document_jobs.verify_visibility_job(0)
    assert _stored(o, grant).end_reason == PostGrant.EndReason.EXPIRED


def test_job_runs_every_quarter_hour_as_one() -> None:
    source = inspect.getsource(jobs)
    assert '@app.periodic(cron="*/15 * * * *")' in source
    assert 'queueing_lock="record_ended_grants"' in source


def test_member_removal_ends_grants() -> None:
    """`forget_member`'s seam ends the receiver's grants in the removal's transaction, one
    audit row `member_removed`, as the system."""
    o = office()
    grant = piet_gives_hans(o)
    _remove(o, o.hr.id)
    assert _stored(o, grant).end_reason == PostGrant.EndReason.MEMBER_REMOVED
    assert _ended(o) == [{"member": "Hans", "reason": "member_removed"}]


def test_member_removal_ends_grants_before_it_touches_tasks() -> None:
    """Re-review N2: the removal takes the grant rows before the task rows, as
    `post_grants.end` does, so a removal and an end never wait on each other."""
    tree = ast.parse(inspect.getsource(members._unlink_and_unassign))
    calls = [
        n.func.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]
    assert calls.index("on_member_removed") < calls.index("release_member")


def test_person_delete_ends_grants_before_delete() -> None:
    o = office()
    with as_actor(o.workspace, SYSTEM):
        oma = Person.objects.create(workspace=o.workspace, display_name="Oma")
    grant = grant_raw(o, person=oma, grantee=o.hr)
    with as_actor(o.workspace, o.admin.id):
        people.delete_person(
            workspace=o.workspace, person_id=oma.id, actor=AuditActor.for_user(o.admin)
        )
    with as_actor(o.workspace, SYSTEM):
        assert not PostGrant.objects.filter(id=grant.id).exists()
        codes = list(
            WorkspaceAuditEvent.objects.filter(target_id=oma.id)
            .order_by("created_at", "id")
            .values_list("code", flat=True)
        )
    assert codes == ["post_grant_ended", "person_deleted"]
    assert _ended(o) == [{"member": "Hans", "reason": "person_deleted"}]


def test_release_callers_lists_job() -> None:
    """The job is a narrowing writer of `tests/test_task_release_callers.py`: its work in
    `post_grants.record_ended` releases, and the job calls nothing else."""
    tree = ast.parse((APPS / "people" / "post_grants.py").read_text(encoding="utf-8"))
    functions = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    calls = {
        n.func.id
        for n in ast.walk(functions["record_ended"])
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert "release_unseeing_assignees" in calls
    assert "post_grants.record_ended" in inspect.getsource(jobs)


def test_give_asks_the_giver_again_on_the_locked_person() -> None:
    """Re-review N1: the person was unlinked from Piet after his request read it; `give`
    asks again on the locked row and refuses, writing nothing."""
    o = office()
    with as_actor(o.workspace, SYSTEM):
        stale = Person.objects.get(id=o.persons["Piet"].id)
        Person.objects.filter(id=stale.id).update(user=None)
    with as_actor(o.workspace, o.plain.id), pytest.raises(ApiError) as raised:
        post_grants.give(
            workspace=o.workspace,
            person=stale,
            grantee=o.hr,
            level=PostGrant.Level.SEE,
            ends_at=None,
            includes_private=False,
            confirmed=True,
            preview_token="x",
            actor=AuditActor.for_user(o.plain),
        )
    assert raised.value.status == 403
    with as_actor(o.workspace, SYSTEM):
        assert not PostGrant.objects.exists()


def test_job_keeps_a_finished_member_export() -> None:
    """Review M1: only a running export ends with the grant (S 4.8); a finished one holds
    no grant letter and stays, with its file."""
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    with as_actor(o.workspace, SYSTEM):
        ready = MemberExport.objects.create(
            workspace=o.workspace,
            user=o.hr,
            status=MemberExport.Status.READY,
            storage_path=f"exports/{o.workspace.id}/{uuid.uuid4()}.sealed",
        )
    expire_raw(o, grant)
    post_grants.record_ended(timezone.now())
    with as_actor(o.workspace, SYSTEM):
        assert MemberExport.objects.filter(id=ready.id).exists()


def test_member_removal_locks_all_its_grants_in_one_ordered_statement() -> None:
    """Review M2: the grants the member received and gave are locked together, in id
    order, before any is ended, as the job locks them: no two lock sets meet crosswise."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    o = office()
    piet_gives_hans(o)
    grant_raw(o, person=o.persons["Hans"], grantee=o.finance)
    with as_actor(o.workspace, SYSTEM), CaptureQueriesContext(connection) as captured:
        post_grants.end_for_member(o.workspace.id, o.hr.id)
    locks = [q["sql"] for q in captured.captured_queries if "FOR UPDATE" in q["sql"]]
    assert locks
    first = locks[0]
    assert '"grantee_id"' in first
    assert '"granted_by_id"' in first
    assert "ORDER BY" in first
