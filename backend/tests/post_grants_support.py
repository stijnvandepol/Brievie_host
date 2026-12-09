"""Grants written directly, as the system (no service), for the tests of "toegang tot je
post" (spec 2026-12-09). In `office()` (E off, D on, A off), Piet's own post is the letter
`own_piet`; Hans (HR) does not see it until Piet gives him a grant."""

from datetime import datetime, timedelta

from django.utils import timezone

from apps.accounts.models import User
from apps.people.models import Person, PostGrant
from apps.workspaces.context import SYSTEM
from tests.visibility_support import Office, as_actor


def grant_raw(
    o: Office,
    *,
    person: Person,
    grantee: User,
    level: str = PostGrant.Level.SEE,
    ends_at: datetime | None = None,
) -> PostGrant:
    """As the services would give it: by the person themselves when linked, else by an
    admin (Anne). The arm holds a grant only in that shape (security review of PR #124,
    I1): a person's own grant while linked to its giver, an admin's while unlinked."""
    with as_actor(o.workspace, SYSTEM):
        linked = person.user_id is not None
        return PostGrant.objects.create(
            workspace=o.workspace,
            person=person,
            grantee=grantee,
            level=level,
            ends_at=ends_at,
            granted_by_id=person.user_id if linked else o.admin.id,
            origin=PostGrant.Origin.PERSON if linked else PostGrant.Origin.ADMIN,
        )


def piet_gives_hans(o: Office, *, ends_at: datetime | None = None) -> PostGrant:
    """Piet lets Hans look along with his post."""
    return grant_raw(o, person=o.persons["Piet"], grantee=o.hr, ends_at=ends_at)


def expire_raw(o: Office, grant: PostGrant) -> None:
    """The end date passed a day ago, written as the system; no job runs. A day, not
    seconds: `pg_catalog.now()` is the transaction's start."""
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(ends_at=timezone.now() - timedelta(days=1))


def suspend_raw(o: Office, grant: PostGrant) -> None:
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(
            suspended_at=timezone.now(), suspended_reason=PostGrant.SuspendedReason.RESTORE
        )


def end_raw(o: Office, grant: PostGrant, reason: str = PostGrant.EndReason.PERSON) -> None:
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(ended_at=timezone.now(), end_reason=reason)
