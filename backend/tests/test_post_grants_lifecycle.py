"""A grant never outlives the giver's link or the receiver's membership (security review of
PR #124, I1), can always be ended (I2), and an expired grant does not block a new one (M4).

In `office()` (E off, D on, A off) Piet gives Hans (HR) a grant on his post (`own_piet`).
Two walls: the SQL arm itself (sight closes the moment the shape changes, whatever the
services did) and the services that end the row with an audit line (the books)."""

from datetime import timedelta

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.test import RequestFactory
from django.utils import timezone

from apps.audit.models import WorkspaceAuditEvent
from apps.audit.services import AuditActor
from apps.people import post_grants
from apps.people import services as people
from apps.people.models import Person, PostGrant
from apps.workspaces import members, visibility_settings
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.post_grants_support import piet_gives_hans
from tests.visibility_support import Office, as_actor, office


def _stored(o: Office, grant: PostGrant) -> PostGrant:
    with as_actor(o.workspace, SYSTEM):
        return PostGrant.objects.get(id=grant.id)


def _ended_rows(o: Office) -> list[dict[str, object]]:
    with as_actor(o.workspace, SYSTEM):
        return [
            dict(row.values)
            for row in WorkspaceAuditEvent.objects.filter(code="post_grant_ended").order_by(
                "created_at"
            )
        ]


def _remove(o: Office, user_id: object) -> None:
    request = RequestFactory().delete("/")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.user = AnonymousUser()
    members.remove_member(
        request=request,
        workspace=o.workspace,
        user_id=user_id,  # type: ignore[arg-type]
        actor=AuditActor.for_user(o.admin),
        left=False,
    )


# --- the SQL arm: the shape of the world, not only the row ------------------------------


def test_arm_closes_when_the_person_is_linked_to_someone_else() -> None:
    """Scenario A of I1, at the SQL wall: Piet's person goes to Femke without any service
    ending the grant; Hans no longer reads that post."""
    o = office()
    piet_gives_hans(o)
    assert "own_piet" in o.visible(o.hr.id)
    with as_actor(o.workspace, SYSTEM):
        Person.objects.filter(id=o.persons["Piet"].id).update(user=None)
    assert "own_piet" not in o.visible(o.hr.id)


def test_arm_needs_the_receivers_membership_from_before_the_grant() -> None:
    """Scenario B of I1, at the SQL wall: Hans's membership goes and comes back (a new
    invitation) while nothing ended the row: the old sight does not come back."""
    o = office()
    piet_gives_hans(o)
    Membership.objects.filter(workspace=o.workspace, user=o.hr).delete()
    assert "own_piet" not in o.visible(o.hr.id)
    Membership.objects.create(workspace=o.workspace, user=o.hr, role=Membership.Role.MEMBER)
    assert "own_piet" not in o.visible(o.hr.id)


def test_arm_ignores_a_grant_on_a_department() -> None:
    """A row written around the model's checks (M7): a department never comes through."""
    o = office()
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.bulk_create(
            [
                PostGrant(
                    workspace=o.workspace,
                    person=o.persons["Finance"],
                    grantee=o.plain,
                    granted_by=o.finance,
                    origin=PostGrant.Origin.PERSON,
                )
            ]
        )
    assert "finance_letter" not in o.visible(o.plain.id)


def _raw(o: Office, **fields: object) -> None:
    """A grant row of a shape no service writes, around the model's checks."""
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.bulk_create([PostGrant(workspace=o.workspace, grantee=o.hr, **fields)])


def test_arm_closes_an_admins_grant_on_a_linked_person() -> None:
    """Re-review N5: an admin's grant holds only while the person has no account. Piet is
    linked, so a row `origin = admin` on him gives Hans nothing, at the SQL wall alone."""
    o = office()
    _raw(o, person=o.persons["Piet"], granted_by=o.admin, origin=PostGrant.Origin.ADMIN)
    assert "own_piet" not in o.visible(o.hr.id)


def test_arm_closes_a_persons_grant_without_a_giver() -> None:
    """Re-review N5: a person's own grant whose giver is gone (`granted_by` NULL, the user
    deleted) gives nothing: NULL never equals the person's account."""
    o = office()
    _raw(o, person=o.persons["Piet"], granted_by=None, origin=PostGrant.Origin.PERSON)
    assert "own_piet" not in o.visible(o.hr.id)
    # The same row with its giver does open, so the test above is no accident.
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(person=o.persons["Piet"]).update(granted_by=o.plain)
    assert "own_piet" in o.visible(o.hr.id)


def test_an_invitation_preview_keeps_no_grant_books() -> None:
    """Re-review N5: previewing an invitation for Jan (no account) runs the accept's own
    step, which ends an admin's grant on Jan (`person_activated`) and audits it; the preview
    rolls all of it back: the grant stays open, no audit row stays, Hans keeps the sight."""
    o = office()
    _raw(o, person=o.persons["Jan"], granted_by=o.admin, origin=PostGrant.Origin.ADMIN)
    assert "person_without_account" in o.visible(o.hr.id)
    with as_actor(o.workspace, SYSTEM):
        audit_before = WorkspaceAuditEvent.objects.count()
    with as_actor(o.workspace, o.admin.id):
        visibility_settings.preview_request(
            workspace=o.workspace,
            proposal=visibility_settings.Proposal(),
            member_change=visibility_settings.invitation_change(
                role=Membership.Role.MEMBER, person_id=o.persons["Jan"].id
            ),
            actor=AuditActor.for_user(o.admin),
        )
    with as_actor(o.workspace, SYSTEM):
        assert WorkspaceAuditEvent.objects.count() == audit_before
        assert not PostGrant.objects.filter(ended_at__isnull=False).exists()
    assert "person_without_account" in o.visible(o.hr.id)


# --- the services: the books ------------------------------------------------------------


def test_removing_the_receiver_ends_the_grant_and_a_reinvite_keeps_it_closed() -> None:
    o = office()
    grant = piet_gives_hans(o)
    _remove(o, o.hr.id)
    stored = _stored(o, grant)
    assert stored.ended_at is not None
    assert stored.end_reason == PostGrant.EndReason.MEMBER_REMOVED
    assert _ended_rows(o) == [{"member": "Hans", "reason": "member_removed"}]
    Membership.objects.create(workspace=o.workspace, user=o.hr, role=Membership.Role.MEMBER)
    assert "own_piet" not in o.visible(o.hr.id)


def test_removing_the_giver_ends_the_grant() -> None:
    o = office()
    grant = piet_gives_hans(o)
    _remove(o, o.plain.id)
    stored = _stored(o, grant)
    assert stored.end_reason == PostGrant.EndReason.PERSON_UNLINKED
    assert "own_piet" not in o.visible(o.hr.id)


def test_unlinking_the_giver_ends_the_grant_and_a_new_link_brings_nothing_back() -> None:
    o = office()
    grant = piet_gives_hans(o)
    with as_actor(o.workspace, SYSTEM):
        people.link_member(
            workspace=o.workspace,
            person_id=o.persons["Piet"].id,
            user_id=None,
            actor=AuditActor.system(),
            actor_role=people.ACTING_AS_SYSTEM,
        )
    stored = _stored(o, grant)
    assert stored.end_reason == PostGrant.EndReason.PERSON_UNLINKED
    assert _ended_rows(o) == [{"member": "Hans", "reason": "person_unlinked"}]
    # Piet links himself again later (written directly): the ended grant stays ended.
    with as_actor(o.workspace, SYSTEM):
        Person.objects.filter(user=o.plain).update(user=None)
        Person.objects.filter(id=o.persons["Piet"].id).update(user=o.plain)
    assert "own_piet" not in o.visible(o.hr.id)


def test_end_works_when_the_receiver_is_no_member_any_more() -> None:
    """I2: ending never re-checks the rules of a new grant."""
    o = office()
    grant = piet_gives_hans(o)
    Membership.objects.filter(workspace=o.workspace, user=o.hr).delete()
    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        post_grants.end(found, reason="person", actor=AuditActor.for_user(o.plain))
    assert _stored(o, grant).end_reason == "person"


def test_end_works_when_the_person_is_linked_to_the_receiver() -> None:
    o = office()
    grant = piet_gives_hans(o)
    with as_actor(o.workspace, SYSTEM):
        Person.objects.filter(id=o.persons["Hans"].id).update(user=None)
        Person.objects.filter(id=o.persons["Piet"].id).update(user=o.hr)
        found = PostGrant.objects.get(id=grant.id)
    post_grants_end_as_system(o, found)
    assert _stored(o, grant).end_reason == "expired"


def post_grants_end_as_system(o: Office, grant: PostGrant) -> None:
    with as_actor(o.workspace, SYSTEM):
        post_grants.end(grant, reason="expired", actor=AuditActor.system())


def test_an_expired_grant_does_not_block_a_new_one() -> None:
    """M4: the end date passed and no job ran; giving again closes the old row (audited
    `expired`) and gives the new one, instead of "Hans heeft al toegang"."""
    o = office()
    old = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=old.id).update(ends_at=timezone.now() - timedelta(days=1))
    ends_at = timezone.now() + timedelta(days=30)
    actor = AuditActor.for_user(o.plain)
    with as_actor(o.workspace, o.plain.id):
        token = post_grants.preview(
            workspace=o.workspace,
            person=o.persons["Piet"],
            grantee=o.hr,
            level="see",
            ends_at=ends_at,
            includes_private=False,
            actor=actor,
        ).token
        new = post_grants.give(
            workspace=o.workspace,
            person=o.persons["Piet"],
            grantee=o.hr,
            level="see",
            ends_at=ends_at,
            includes_private=False,
            confirmed=True,
            preview_token=token,
            actor=actor,
            request=None,
        )
    assert new.id != old.id
    assert _stored(o, old).end_reason == PostGrant.EndReason.EXPIRED
    assert _ended_rows(o) == [{"member": "Hans", "reason": "expired"}]
    assert "own_piet" in o.visible(o.hr.id)
