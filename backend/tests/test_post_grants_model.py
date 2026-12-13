"""`PostGrant` (spec 2026-12-09 S 5, plan Task 2): a workspace table under forced RLS that
the system, the receiver, the person and the admins read, and only the system writes."""

from datetime import timedelta
from uuid import UUID

import pytest
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from apps.common.models import WorkspaceModel
from apps.people.models import Person, PostGrant
from apps.workspaces.context import SYSTEM, Actor
from tests.post_grants_support import end_raw, grant_raw, piet_gives_hans
from tests.visibility_support import Office, as_actor, office


def _sqlstate(error: BaseException) -> str | None:
    cause = error.__cause__
    return getattr(cause, "sqlstate", None)


def _seen_by(o: Office, actor: Actor) -> set[UUID]:
    with as_actor(o.workspace, actor):
        return set(PostGrant.objects.values_list("id", flat=True))


def test_postgrant_has_base_fields_and_workspace() -> None:
    assert issubclass(PostGrant, WorkspaceModel)
    names = {f.name for f in PostGrant._meta.get_fields()}
    for field in (
        "id",
        "created_at",
        "updated_at",
        "workspace",
        "person",
        "grantee",
        "level",
        "includes_private",
        "ends_at",
        "granted_by",
        "granted_by_name",
        "origin",
        "ended_at",
        "end_reason",
        "suspended_at",
        "suspended_reason",
        "suspension_recorded",
        "last_opened_through_at",
    ):
        assert field in names, field
    assert PostGrant._meta.get_field("includes_private").default is False
    assert PostGrant._meta.get_field("suspension_recorded").default is True


def test_rls_forced_on_postgrant() -> None:
    with connection.cursor() as c:
        c.execute(
            "SELECT relrowsecurity, relforcerowsecurity FROM pg_class"
            " WHERE oid = 'people_postgrant'::regclass"
        )
        assert c.fetchone() == (True, True)
    o = office()
    piet_gives_hans(o)
    # No workspace context: nothing at all, also for the table's owner (FORCE).
    assert PostGrant.objects.count() == 0


def test_grantee_reads_own_rows_only() -> None:
    o = office()
    own = piet_gives_hans(o)
    other = grant_raw(o, person=o.persons["Piet"], grantee=o.finance)
    seen = _seen_by(o, o.hr.id)
    assert own.id in seen
    assert other.id not in seen


def test_person_reads_grants_on_own_name() -> None:
    o = office()
    first = piet_gives_hans(o)
    second = grant_raw(o, person=o.persons["Piet"], grantee=o.finance)
    third = grant_raw(o, person=o.persons["Femke"], grantee=o.hr)
    seen = _seen_by(o, o.plain.id)
    assert {first.id, second.id} <= seen
    assert third.id not in seen


def test_admin_reads_all_grants() -> None:
    o = office()
    first = piet_gives_hans(o)
    second = grant_raw(o, person=o.persons["Femke"], grantee=o.plain)
    assert {first.id, second.id} <= _seen_by(o, o.admin.id)


def test_other_member_reads_none() -> None:
    o = office()
    piet_gives_hans(o)
    grant_raw(o, person=o.persons["Femke"], grantee=o.plain)
    assert _seen_by(o, o.sorter.id) == set()
    assert _seen_by(o, o.viewer.id) == set()


def test_second_open_grant_same_pair_refused() -> None:
    o = office()
    piet_gives_hans(o)
    with pytest.raises(IntegrityError), transaction.atomic():
        piet_gives_hans(o)


def test_ended_grant_allows_new_one() -> None:
    o = office()
    first = piet_gives_hans(o)
    end_raw(o, first)
    second = piet_gives_hans(o)
    assert second.id != first.id


def test_ended_grant_needs_a_reason() -> None:
    o = office()
    grant = piet_gives_hans(o)
    with pytest.raises(IntegrityError), transaction.atomic(), as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(ended_at=timezone.now())


def test_level_is_see_or_handle() -> None:
    o = office()
    grant = piet_gives_hans(o)
    with pytest.raises(IntegrityError), transaction.atomic(), as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(level="namens")


def test_no_grant_on_a_department_or_to_oneself() -> None:
    o = office()
    with pytest.raises(ValueError, match="department"):
        grant_raw(o, person=o.persons["Finance"], grantee=o.hr)
    with pytest.raises(ValueError, match="themselves"):
        grant_raw(o, person=o.persons["Piet"], grantee=o.plain)


def test_app_role_cannot_write_postgrant_directly() -> None:
    """As a user (also the receiver and the person), an insert fails at the policy, and an
    update or delete reaches no row: only the system writes a grant."""
    o = office()
    grant = piet_gives_hans(o)
    for actor in (o.plain.id, o.hr.id, o.admin.id):
        with (
            pytest.raises(DatabaseError) as caught,
            transaction.atomic(),
            as_actor(o.workspace, actor),
        ):
            PostGrant.objects.create(
                workspace=o.workspace, person=o.persons["Piet"], grantee=o.finance
            )
        assert _sqlstate(caught.value) == "42501"
        with as_actor(o.workspace, actor):
            assert PostGrant.objects.filter(id=grant.id).exists()
            assert (
                PostGrant.objects.filter(id=grant.id).update(
                    ends_at=timezone.now() + timedelta(days=400)
                )
                == 0
            )
            assert PostGrant.objects.filter(id=grant.id).delete()[0] == 0
    with as_actor(o.workspace, SYSTEM):
        stored = PostGrant.objects.get(id=grant.id)
    assert stored.ends_at is None


def test_person_delete_takes_the_grant_along_as_the_system() -> None:
    o = office()
    with as_actor(o.workspace, SYSTEM):
        oma = Person.objects.create(workspace=o.workspace, display_name="Oma")
    grant = grant_raw(o, person=oma, grantee=o.hr)
    with as_actor(o.workspace, SYSTEM):
        Person.objects.filter(id=oma.id).delete()
        assert not PostGrant.objects.filter(id=grant.id).exists()
