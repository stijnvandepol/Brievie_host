"""The grant arm of `brievie_my_post_ids` on the real schema (spec 2026-12-09 S 5, plan
Task 3): active grants give the person's post, and the end is a predicate, so a grant whose
end passed is closed without any job. `brievie_own_post_ids` is the same without grants."""

from collections.abc import Iterator
from datetime import timedelta
from uuid import UUID

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from apps.documents import visibility
from apps.documents.models import Document
from apps.workspaces.context import SYSTEM, Actor
from apps.workspaces.models import Workspace
from tests.post_grants_support import (
    end_raw,
    expire_raw,
    grant_raw,
    piet_gives_hans,
    suspend_raw,
)
from tests.visibility_support import (
    Office,
    as_actor,
    home,
    office,
    private_letter,
    set_state,
)


def _ids(o: Office, function: str, user_id: UUID, *, actor: Actor | None = None) -> set[UUID]:
    with as_actor(o.workspace, actor or user_id), connection.cursor() as c:
        c.execute(f"SELECT public.{function}(%s)", [user_id])
        row = c.fetchone()
    assert row is not None
    return set(row[0])


def _signatures(name: str) -> int:
    with connection.cursor() as c:
        c.execute(
            "SELECT count(*) FROM pg_catalog.pg_proc p"
            " JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname = 'public' AND p.proname = %s",
            [name],
        )
        row = c.fetchone()
    assert row is not None
    return int(row[0])


def test_my_post_ids_has_one_signature() -> None:
    assert _signatures("brievie_my_post_ids") == 1
    assert _signatures("brievie_own_post_ids") == 1


def test_grant_arm_gives_person_ids_of_active_grant() -> None:
    o = office()
    piet = o.persons["Piet"].id
    assert piet not in _ids(o, "brievie_my_post_ids", o.hr.id)
    assert "own_piet" not in o.visible(o.hr.id)
    piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    assert piet in _ids(o, "brievie_my_post_ids", o.hr.id)
    # Asked as the system about Hans (viewers(), the preview): the same answer.
    assert piet in _ids(o, "brievie_my_post_ids", o.hr.id, actor=SYSTEM)
    assert "own_piet" in o.visible(o.hr.id)
    # Only Hans gains: a grant is between two people.
    assert piet not in _ids(o, "brievie_my_post_ids", o.finance.id)


def test_grant_without_end_is_active() -> None:
    o = office()
    piet_gives_hans(o)
    assert o.persons["Piet"].id in _ids(o, "brievie_my_post_ids", o.hr.id)


def test_ended_grant_gives_nothing() -> None:
    o = office()
    grant = piet_gives_hans(o)
    end_raw(o, grant)
    assert o.persons["Piet"].id not in _ids(o, "brievie_my_post_ids", o.hr.id)
    assert "own_piet" not in o.visible(o.hr.id)


def test_suspended_grant_gives_nothing() -> None:
    o = office()
    grant = piet_gives_hans(o)
    suspend_raw(o, grant)
    assert o.persons["Piet"].id not in _ids(o, "brievie_my_post_ids", o.hr.id)
    assert "own_piet" not in o.visible(o.hr.id)


def test_grant_past_ends_at_gives_nothing_without_job() -> None:
    """`ends_at` a day in the past, written as the system; the row is not ended and no job
    ran. `pg_catalog.now()` is the transaction's start, so no clock is mocked."""
    o = office()
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=3))
    assert "own_piet" in o.visible(o.hr.id)
    expire_raw(o, grant)
    with as_actor(o.workspace, SYSTEM):
        grant.refresh_from_db()
    assert grant.ended_at is None
    assert o.persons["Piet"].id not in _ids(o, "brievie_my_post_ids", o.hr.id)
    assert o.persons["Piet"].id not in _ids(o, "brievie_my_post_ids", o.hr.id, actor=SYSTEM)
    assert "own_piet" not in o.visible(o.hr.id)
    with as_actor(o.workspace, SYSTEM):
        assert (
            o.hr.id not in visibility.viewers([o.letters["own_piet"].id])[o.letters["own_piet"].id]
        )


def test_own_post_ids_has_no_grant_arm() -> None:
    o = office()
    piet_gives_hans(o)
    own = _ids(o, "brievie_own_post_ids", o.hr.id)
    assert o.persons["Piet"].id not in own
    assert own == _ids(o, "brievie_my_post_ids", o.hr.id) - {o.persons["Piet"].id}
    assert o.persons["HR"].id in own


def test_handle_post_ids_signature_single() -> None:
    assert _signatures("brievie_handle_post_ids") == 1


def test_handle_post_ids_text_differs_only_by_level() -> None:
    """The "may edit" function is the arm's own text with one more predicate: the end, the
    pause and the walls are never a second copy (plan Task 12)."""
    from apps.workspaces import visibility_sql

    mine = visibility_sql._MY_POST_IDS.replace("brievie_my_post_ids(", "X(", 1)
    handle = visibility_sql._HANDLE_POST_IDS.replace("brievie_handle_post_ids(", "X(", 1)
    assert handle.replace(" AND g.level = 'handle'", "", 1) == mine
    assert handle.count("g.level = 'handle'") == 1


def test_handle_post_ids_gives_handle_grants_only() -> None:
    o = office()
    piet = o.persons["Piet"].id
    grant = piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    own = _ids(o, "brievie_own_post_ids", o.hr.id)
    # `see`: in my post, not in "may edit".
    assert piet in _ids(o, "brievie_my_post_ids", o.hr.id)
    assert _ids(o, "brievie_handle_post_ids", o.hr.id) == own
    end_raw(o, grant)
    handle = grant_raw(
        o,
        person=o.persons["Piet"],
        grantee=o.hr,
        level="handle",
        ends_at=timezone.now() + timedelta(days=30),
    )
    assert _ids(o, "brievie_handle_post_ids", o.hr.id) == own | {piet}
    assert _ids(o, "brievie_handle_post_ids", o.hr.id, actor=SYSTEM) == own | {piet}
    # The end is a predicate here too: no job runs.
    expire_raw(o, handle)
    assert _ids(o, "brievie_handle_post_ids", o.hr.id) == own


def test_handle_post_ids_pause_closes() -> None:
    o = office()
    grant = grant_raw(o, person=o.persons["Piet"], grantee=o.hr, level="handle")
    suspend_raw(o, grant)
    assert o.persons["Piet"].id not in _ids(o, "brievie_handle_post_ids", o.hr.id)


def test_grant_never_covers_person() -> None:
    """A grant on Jan (no account) adds Hans; the sorter keeps Jan's post (arm 4)."""
    o = office()
    with as_actor(o.workspace, SYSTEM), connection.cursor() as c:
        c.execute("SELECT public.brievie_covered_post_ids()")
        row = c.fetchone()
    assert row is not None
    before = set(row[0])
    grant_raw(o, person=o.persons["Jan"], grantee=o.hr)
    with as_actor(o.workspace, SYSTEM), connection.cursor() as c:
        c.execute("SELECT public.brievie_covered_post_ids()")
        row = c.fetchone()
    assert row is not None
    assert set(row[0]) == before
    assert o.persons["Jan"].id not in before
    assert "person_without_account" in o.visible(o.sorter.id)
    assert "person_without_account" in o.visible(o.hr.id)


def test_grantee_reads_no_other_grant_through_the_arm() -> None:
    """Run for Hans as Hans, the arm reads only the grants the table's policy shows him:
    a grant to Femke never reaches him."""
    o = office()
    grant_raw(o, person=o.persons["Piet"], grantee=o.finance)
    assert o.persons["Piet"].id not in _ids(o, "brievie_my_post_ids", o.hr.id)
    assert o.persons["Piet"].id in _ids(o, "brievie_my_post_ids", o.finance.id)


# --- the migration changes nobody's sight (S 12) ---------------------------------------

STATES = [(False, False), (False, True), (True, False), (True, True)]
Seen = dict[tuple[UUID, bool, bool], dict[UUID, frozenset[UUID]]]


def _migrate(targets: list[tuple[str, str]]) -> None:
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)


def _leaves() -> list[tuple[str, str]]:
    executor = MigrationExecutor(connection)
    leaves: list[tuple[str, str]] = executor.loader.graph.leaf_nodes()
    return leaves


@pytest.fixture
def migrated_forward_afterwards() -> Iterator[None]:
    yield
    _migrate(_leaves())


def _seed() -> list[Workspace]:
    o = office()
    h = home()
    private_letter(o.workspace, addressees=[o.persons["Piet"]], shared_with=[o.hr])
    private_letter(o.workspace, addressees=[o.persons["Jan"]], scanned_by=o.sorter)
    private_letter(h.workspace, addressees=[h.persons["Oma"]], scanned_by=h.bob)
    return [o.workspace, h.workspace]


def _seen(workspaces: list[Workspace]) -> Seen:
    result: Seen = {}
    for workspace in workspaces:
        for e, d in STATES:
            set_state(workspace, e=e, d=d, a=False)
            with as_actor(workspace, SYSTEM):
                ids = list(Document.objects.values_list("id", flat=True))
                result[(workspace.id, e, d)] = visibility.viewers(ids)
    return result


@pytest.mark.django_db(transaction=True)
def test_migration_changes_no_sight(migrated_forward_afterwards: None) -> None:
    """workspaces/0011 replaces `brievie_my_post_ids`; with no grant every letter keeps its
    viewers, back to 0010 and forward again."""
    workspaces = _seed()
    before = _seen(workspaces)
    assert any(viewers for answer in before.values() for viewers in answer.values())

    _migrate([("workspaces", "0010_unread_and_lingering")])
    back = _seen(workspaces)
    _migrate(_leaves())
    after = _seen(workspaces)

    assert back == before
    assert after == before
    assert _signatures("brievie_my_post_ids") == 1
