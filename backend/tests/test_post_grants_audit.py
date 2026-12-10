"""The audit rows of "toegang tot je post", completed (spec 2026-12-09 S 7, S 11; plan Task 15).

Every start, change, end and pause of a grant is one row of the closed list, with the
person as the named target and the receiver as the value `member`: never a letter, sender,
subject or label. Each end reason of slice G is written by its own cascade; the reason
`person_activated` comes with the admin's grant (plan Task 23). In `office()` Piet gives
Hans (HR) access to the post on his name."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.codes import ALLOWED_VALUES, AuditCode, TargetKind
from apps.audit.models import WorkspaceAuditEvent
from apps.audit.services import AuditActor, AuditTarget, record
from apps.documents.models import Extraction
from apps.labels.models import Label
from apps.people import post_grants
from apps.people import services as people
from apps.people.models import Person, PostGrant
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from tests.post_grants_support import expire_raw, grant_raw, piet_gives_hans, suspend_raw
from tests.test_post_grants_lifecycle import _remove
from tests.test_post_grants_service import _change, _end, _piet_gives_hans
from tests.visibility_support import Office, as_actor, office

GRANT_CODES = frozenset(code for code in AuditCode if code.value.startswith("post_grant_"))


def _rows(o: Office) -> list[WorkspaceAuditEvent]:
    with as_actor(o.workspace, SYSTEM):
        return list(
            WorkspaceAuditEvent.objects.filter(code__startswith="post_grant_").order_by(
                "created_at", "id"
            )
        )


def _ended(o: Office) -> list[dict[str, object]]:
    return [dict(row.values) for row in _rows(o) if row.code == AuditCode.POST_GRANT_ENDED]


def _by_person(o: Office) -> None:
    _end(o, piet_gives_hans(o), o.plain)


def _by_grantee(o: Office) -> None:
    _end(o, piet_gives_hans(o), o.hr)


def _by_admin(o: Office) -> None:
    _end(o, piet_gives_hans(o), o.admin)


def _expired(o: Office) -> None:
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    expire_raw(o, grant)
    post_grants.record_ended(timezone.now())


def _receiver_removed(o: Office) -> None:
    piet_gives_hans(o)
    _remove(o, o.hr.id)


def _giver_removed(o: Office) -> None:
    piet_gives_hans(o)
    _remove(o, o.plain.id)


def _person_deleted(o: Office) -> None:
    with as_actor(o.workspace, SYSTEM):
        oma = Person.objects.create(workspace=o.workspace, display_name="Oma")
    grant_raw(o, person=oma, grantee=o.hr)
    with as_actor(o.workspace, o.admin.id):
        people.delete_person(
            workspace=o.workspace, person_id=oma.id, actor=AuditActor.for_user(o.admin)
        )


CASCADES: dict[str, Callable[[Office], None]] = {
    "person": _by_person,
    "grantee": _by_grantee,
    "admin": _by_admin,
    "expired": _expired,
    "member_removed": _receiver_removed,
    "person_unlinked": _giver_removed,
    "person_deleted": _person_deleted,
}


@pytest.mark.parametrize("reason", sorted(CASCADES))
def test_each_end_reason_written_by_its_cascade(reason: str) -> None:
    o = office()
    CASCADES[reason](o)
    assert _ended(o) == [{"member": "Hans", "reason": reason}]
    row = next(r for r in _rows(o) if r.code == AuditCode.POST_GRANT_ENDED)
    assert row.target_kind == TargetKind.PERSON
    # The people's own ends carry the actor; the cascades are the system's.
    if reason in ("person", "grantee", "admin"):
        assert row.actor_id is not None
    else:
        assert row.actor_id is None


def test_every_end_reason_of_the_model_is_tested_or_planned() -> None:
    """`person_activated` is written by `end_for_link_change` and tested with the admin's
    grant (plan Task 23); every other reason has its cascade above."""
    assert set(PostGrant.EndReason.values) == {*CASCADES, "person_activated"}


def test_allowed_values_closed() -> None:
    o = office()
    target = AuditTarget(TargetKind.PERSON, o.persons["Piet"].id, "Piet")
    for code in GRANT_CODES:
        with pytest.raises(ValueError, match="document"):
            record(
                code,
                actor=AuditActor.system(),
                target=target,
                workspace_id=o.workspace.id,
                values={"member": "Hans", "document": "x"},
            )
    with pytest.raises(ValueError, match="level"):
        record(
            AuditCode.POST_GRANT_SUSPENDED,
            actor=AuditActor.system(),
            target=target,
            workspace_id=o.workspace.id,
            values={"member": "Hans", "reason": "restore", "level": "see"},
        )
    assert _rows(o) == []
    assert ALLOWED_VALUES[AuditCode.POST_GRANT_SUSPENDED] == frozenset({"member", "reason"})


def test_no_grant_row_holds_sender_subject_label_or_letter_id() -> None:
    """Every grant code, written by its own path: given, changed, paused after a restore
    (recorded by the job), ended. No row names a letter, its sender, subject or label."""
    o = office()
    ends_at = timezone.now() + timedelta(days=30)
    grant = _piet_gives_hans(o, ends_at=ends_at)
    _change(o, grant, ends_at=ends_at - timedelta(days=10))
    paused = grant_raw(o, person=o.persons["Femke"], grantee=o.hr)
    suspend_raw(o, paused)
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=paused.id).update(suspension_recorded=False)
    post_grants.record_suspended()
    _end(o, grant, o.hr)

    rows = _rows(o)
    assert {row.code for row in rows} == set(GRANT_CODES)
    with as_actor(o.workspace, SYSTEM):
        letters = {str(d.id) for d in o.letters.values()}
        senders = set(Extraction.objects.values_list("value", flat=True))
        labels = set(Label.objects.values_list("name", flat=True))
        tasks = set(Task.objects.values_list("description", flat=True))
    forbidden = {*letters, *senders, *labels, *tasks, "kantoor"}
    for row in rows:
        assert set(row.values) <= ALLOWED_VALUES[AuditCode(row.code)], row.code
        assert row.target_kind == TargetKind.PERSON
        assert str(row.target_id) not in letters
        text = repr(row.values) + row.target_name
        for word in forbidden:
            assert word not in text, (row.code, word)
