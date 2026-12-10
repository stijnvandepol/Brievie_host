"""Grants pause after a restore (spec 2026-12-09 B13, S 9; plan Task 17, ruling P4).

A restored back-up may hold a grant that was ended or removed since. So the restore step
(`apps.backup.restore.close_interrupted_runs`, raw SQL right after `pg_restore`, before any
service starts) pauses every open grant: the arm reads `suspended_at`, so sight closes at
once. The audit row `post_grant_suspended` and the notices come afterwards from the
bookkeeping job, as only `record()` writes audit rows. Renewing is a change through the
preview (P8). In `office()` Piet gives Hans (HR) access to the post on his name."""

from datetime import timedelta

import psycopg
import pytest
from django.utils import timezone

from apps.accounts.models import AccountNotice
from apps.accounts.notices import notice_message
from apps.audit.models import WorkspaceAuditEvent
from apps.audit.services import AuditActor
from apps.backup.restore import close_interrupted_runs, suspend_restored_grants
from apps.common.errors import ApiError
from apps.documents import jobs as document_jobs
from apps.people import jobs, post_grants
from apps.people.models import PostGrant
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.post_grants_support import (
    end_raw,
    expire_raw,
    grant_raw,
    piet_gives_hans,
    suspend_raw,
)
from tests.test_post_grants_service import _change, _piet_gives_hans
from tests.visibility_support import Office, as_actor, office

STOPPED_AFTER_BACKUP = "Had je die toegang gestopt nadat de back-up gemaakt was?"


def _stored(o: Office, grant: PostGrant) -> PostGrant:
    with as_actor(o.workspace, SYSTEM):
        return PostGrant.objects.get(id=grant.id)


def _paused_rows(o: Office) -> list[WorkspaceAuditEvent]:
    with as_actor(o.workspace, SYSTEM):
        return list(
            WorkspaceAuditEvent.objects.filter(code="post_grant_suspended").order_by(
                "created_at", "id"
            )
        )


def _restored(o: Office, grant: PostGrant) -> None:
    """As the restore step leaves it: paused, the books not written yet."""
    suspend_raw(o, grant)
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(suspension_recorded=False)


# --- the restore step (raw SQL, before any service) -------------------------------------


@pytest.mark.django_db(transaction=True)
def test_restore_suspends_every_open_grant(owner_conninfo: str) -> None:
    o = office()
    other = office()
    open_grant = piet_gives_hans(o)
    with_end = grant_raw(
        o, person=o.persons["Femke"], grantee=o.hr, ends_at=timezone.now() + timedelta(days=9)
    )
    ended = grant_raw(o, person=o.persons["Sandra"], grantee=o.hr)
    end_raw(o, ended)
    elsewhere = piet_gives_hans(other)

    # The runs closed are what it returns, as before: there were none.
    assert close_interrupted_runs(owner_conninfo) == 0

    for office_, grant in ((o, open_grant), (o, with_end), (other, elsewhere)):
        stored = _stored(office_, grant)
        assert stored.suspended_at is not None
        assert stored.suspended_reason == PostGrant.SuspendedReason.RESTORE
        assert stored.suspension_recorded is False
        assert stored.ended_at is None
    untouched = _stored(o, ended)
    assert untouched.suspended_at is None
    assert untouched.suspension_recorded is True


@pytest.mark.django_db(transaction=True)
def test_the_restore_step_counts_the_grants_it_paused(owner_conninfo: str) -> None:
    o = office()
    piet_gives_hans(o)
    grant_raw(o, person=o.persons["Femke"], grantee=o.hr)
    with psycopg.connect(owner_conninfo) as conn:
        assert suspend_restored_grants(conn) == 2


@pytest.mark.django_db(transaction=True)
def test_suspended_closed_before_services_start(owner_conninfo: str) -> None:
    """No job, no service: the arm itself closes the paused grant."""
    o = office()
    grant = piet_gives_hans(o)
    assert "own_piet" in o.visible(o.hr.id)
    close_interrupted_runs(owner_conninfo)
    assert "own_piet" not in o.visible(o.hr.id)
    # The books wait for the job: the restore step writes no audit row and no notice.
    assert _paused_rows(o) == []
    assert not AccountNotice.objects.filter(code="post_grant_suspended").exists()
    # The person's list shows it paused.
    with as_actor(o.workspace, o.plain.id):
        membership = Membership.objects.get(workspace=o.workspace, user=o.plain)
        [view] = post_grants.listing(membership)
    assert view.id == grant.id
    assert view.suspended is True


@pytest.mark.django_db(transaction=True)
def test_dump_without_postgrant_table_restores(owner_conninfo: str) -> None:
    """A 0.7.0 dump has no grant table (the migration adds it after the restore): the step
    pauses nothing and does not fail. The one-restore CI job restores such a dump for real."""
    with psycopg.connect(owner_conninfo) as conn:
        # A lock that waits fails in seconds, never the shard's whole run.
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("ALTER TABLE people_postgrant RENAME TO people_postgrant_hidden")
        try:
            assert suspend_restored_grants(conn) == 0
        finally:
            conn.rollback()
    o = office()
    piet_gives_hans(o)
    with psycopg.connect(owner_conninfo) as conn:
        assert suspend_restored_grants(conn) == 1


@pytest.mark.django_db(transaction=True)
def test_a_second_restore_pauses_and_tells_nothing_again(owner_conninfo: str) -> None:
    """Review of PR #130, minor 4: a grant already paused (and recorded) keeps its pause
    as it is, so the books and the notices are written once."""
    o = office()
    grant = piet_gives_hans(o)
    close_interrupted_runs(owner_conninfo)
    jobs.record_ended_grants(0)
    first = _stored(o, grant).suspended_at
    with psycopg.connect(owner_conninfo) as conn:
        assert suspend_restored_grants(conn) == 0
    jobs.record_ended_grants(0)
    stored = _stored(o, grant)
    assert (stored.suspended_at, stored.suspension_recorded) == (first, True)
    assert len(_paused_rows(o)) == 1
    assert AccountNotice.objects.filter(code="post_grant_suspended").count() == 2


# --- the books afterwards (the job) -----------------------------------------------------


def test_job_records_suspension_once() -> None:
    o = office()
    grant = piet_gives_hans(o)
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=o.letters["own_piet"])
        Task.objects.filter(id=task.id).update(assigned_to=o.hr, assigned_by=o.plain)
    _restored(o, grant)

    jobs.record_ended_grants(0)
    jobs.record_ended_grants(0)
    assert post_grants.record_suspended() == 0

    [row] = _paused_rows(o)
    assert row.values == {"member": "Hans", "reason": "restore"}
    assert row.actor_id is None
    assert (row.target_kind, row.target_id) == ("person", o.persons["Piet"].id)
    assert _stored(o, grant).suspension_recorded is True
    # Paused, not ended.
    assert _stored(o, grant).ended_at is None
    # Sight narrowed: the receiver's assignment on the letter went.
    with as_actor(o.workspace, SYSTEM):
        assert Task.objects.get(id=task.id).assigned_to_id is None
    # Both sides are told, once.
    [to_hans] = AccountNotice.objects.filter(user=o.hr, code="post_grant_suspended")
    [to_piet] = AccountNotice.objects.filter(user=o.plain, code="post_grant_suspended")
    assert to_hans.workspace_id == o.workspace.id
    assert to_hans.values == {"person": "Piet", "level": "see", "until": ""}
    assert to_piet.values == {"member": "Hans", "level": "see", "until": ""}
    assert "Piet" in notice_message(to_hans)
    assert "Hans" in notice_message(to_piet)
    # B13 (review of PR #130, I1): the person is asked first whether they had stopped it.
    assert STOPPED_AFTER_BACKUP in notice_message(to_piet)


def test_nightly_check_records_suspension_too() -> None:
    o = office()
    grant = piet_gives_hans(o)
    _restored(o, grant)
    document_jobs.verify_visibility_job(0)
    assert len(_paused_rows(o)) == 1


def test_a_paused_grant_whose_end_passed_records_the_pause_then_the_end() -> None:
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    _restored(o, grant)
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(ends_at=timezone.now() - timedelta(days=1))
    jobs.record_ended_grants(0)
    with as_actor(o.workspace, SYSTEM):
        codes = list(
            WorkspaceAuditEvent.objects.filter(code__startswith="post_grant_")
            .order_by("created_at", "id")
            .values_list("code", flat=True)
        )
    assert codes == ["post_grant_suspended", "post_grant_ended"]
    # Told it ended, not asked to confirm a grant that is over.
    assert not AccountNotice.objects.filter(code="post_grant_suspended").exists()
    assert _stored(o, grant).end_reason == PostGrant.EndReason.EXPIRED


def test_ending_a_paused_grant_before_the_job_keeps_the_pause_in_the_books() -> None:
    o = office()
    grant = piet_gives_hans(o)
    _restored(o, grant)
    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        post_grants.end(found, reason="person", actor=AuditActor.for_user(o.plain))
    jobs.record_ended_grants(0)
    with as_actor(o.workspace, SYSTEM):
        codes = list(
            WorkspaceAuditEvent.objects.filter(code__startswith="post_grant_")
            .order_by("created_at", "id")
            .values_list("code", flat=True)
        )
    assert codes == ["post_grant_suspended", "post_grant_ended"]


def test_a_failing_pause_books_do_not_hold_up_the_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review of PR #130, minor 5: the quarter-hour job and the nightly check record the
    ends whatever the pause's books do; the failure is raised afterwards."""
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, grant)

    def broken() -> int:
        raise RuntimeError("the pause's books failed")

    monkeypatch.setattr(post_grants, "record_suspended", broken)
    with pytest.raises(RuntimeError):
        jobs.record_ended_grants(0)
    assert _stored(o, grant).end_reason == PostGrant.EndReason.EXPIRED

    other = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, other)
    with pytest.raises(RuntimeError):
        document_jobs.verify_visibility_job(0)
    assert _stored(o, other).end_reason == PostGrant.EndReason.EXPIRED


# --- renewing (P8) ----------------------------------------------------------------------


def test_renew_needs_preview_and_restores_sight() -> None:
    o = office()
    ends_at = timezone.now() + timedelta(days=30)
    grant = _piet_gives_hans(o, ends_at=ends_at)
    # A token from before the restore confirms nothing after it.
    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        old_token = post_grants.preview_change(
            found, level="see", ends_at=ends_at, actor=AuditActor.for_user(o.plain)
        ).token
    _restored(o, grant)
    assert "own_piet" not in o.visible(o.hr.id)
    AccountNotice.objects.all().delete()

    # The same level and end: still a gain, so the preview is asked.
    with pytest.raises(ApiError) as caught:
        _change(o, grant, ends_at=ends_at)
    assert (caught.value.status, caught.value.code) == (409, "confirmation_required")
    with pytest.raises(ApiError) as caught:
        _change(o, grant, ends_at=ends_at, confirmed=True, token=old_token)
    assert (caught.value.status, caught.value.code) == (409, "preview_outdated")
    assert _stored(o, grant).suspended_at is not None

    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        token = post_grants.preview_change(
            found, level="see", ends_at=ends_at, actor=AuditActor.for_user(o.plain)
        ).token
    renewed = _change(o, grant, ends_at=ends_at, confirmed=True, token=token)
    assert renewed.suspended_at is None
    stored = _stored(o, grant)
    assert (stored.suspended_at, stored.suspended_reason) == (None, "")
    assert stored.suspension_recorded is True
    assert "own_piet" in o.visible(o.hr.id)
    # The pause the job had not recorded yet is in the books before the renewal.
    with as_actor(o.workspace, SYSTEM):
        codes = list(
            WorkspaceAuditEvent.objects.filter(code__startswith="post_grant_")
            .order_by("created_at", "id")
            .values_list("code", flat=True)
        )
    assert codes == ["post_grant_created", "post_grant_suspended", "post_grant_changed"]
    # The receiver is told they see again; the job records nothing more.
    assert AccountNotice.objects.filter(user=o.hr, code="post_grant_received").count() == 1
    jobs.record_ended_grants(0)
    assert len(_paused_rows(o)) == 1


def test_a_confirmed_shorter_end_of_a_paused_grant_also_brings_it_back() -> None:
    """Decided (review of PR #130, I1): any confirmed change of a paused grant brings it
    back, a shorter end too; it always needs the preview, and the web asks the restore
    question first on both ways in."""
    o = office()
    grant = _piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    _restored(o, grant)
    shorter = timezone.now() + timedelta(days=5)
    with pytest.raises(ApiError) as caught:
        _change(o, grant, ends_at=shorter)
    assert (caught.value.status, caught.value.code) == (409, "confirmation_required")
    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        token = post_grants.preview_change(
            found, level="see", ends_at=shorter, actor=AuditActor.for_user(o.plain)
        ).token
    _change(o, grant, ends_at=shorter, confirmed=True, token=token)
    stored = _stored(o, grant)
    assert stored.suspended_at is None
    assert "own_piet" in o.visible(o.hr.id)


def test_only_the_person_renews() -> None:
    """An admin never brings a person's paused grant back (B13): only the person renews."""
    o = office()
    grant = _piet_gives_hans(o)
    _restored(o, grant)
    with pytest.raises(ApiError) as caught:
        _change(o, grant, ends_at=None, by=o.admin)
    assert (caught.value.status, caught.value.code) == (403, "forbidden")
    assert _stored(o, grant).suspended_at is not None


def test_the_restore_checklist_names_paused_access() -> None:
    """Plan Task 18: SELFHOST's "After a restore" (R28) says what to do with paused access."""
    from pathlib import Path

    selfhost = (Path(__file__).resolve().parents[2] / "docs" / "SELFHOST.md").read_text()
    after = selfhost[selfhost.index("## 8. After a restore") : selfhost.index("## 9.")]
    assert "Toegang tot post staat op pauze; laat elke persoon of een beheerder" in after
    assert "Controleer de hulpen in Mensen." in after
    assert "Opnieuw bevestigen" in after
