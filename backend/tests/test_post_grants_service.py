"""Give, change and end a post grant (spec 2026-12-09 S 4.5, S 6, S 7; plan Task 5). In
`office()` (E off, D on, A off) Piet gives Hans (HR) access to the post on his name."""

from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.codes import ALLOWED_VALUES, AuditCode
from apps.audit.models import WorkspaceAuditEvent
from apps.audit.services import AuditActor
from apps.common.errors import ApiError
from apps.people import post_grants
from apps.people.models import Person, PostGrant
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.visibility_support import Office, as_actor, office

IN_A_MONTH = timedelta(days=30)


def _actor(user: User) -> AuditActor:
    return AuditActor.for_user(user)


def _preview(
    o: Office,
    *,
    by: User,
    person: Person,
    grantee: User,
    ends_at: datetime | None = None,
    level: str = "see",
    includes_private: bool = False,
    preset: str = "",
) -> post_grants.GrantPreview:
    with as_actor(o.workspace, by.id):
        return post_grants.preview(
            workspace=o.workspace,
            person=person,
            grantee=grantee,
            level=level,
            ends_at=ends_at,
            includes_private=includes_private,
            actor=_actor(by),
            preset=preset,
        )


def _give(
    o: Office,
    *,
    by: User,
    person: Person,
    grantee: User,
    ends_at: datetime | None = None,
    level: str = "see",
    includes_private: bool = False,
    confirmed: bool = True,
    token: str | None = None,
    preset: str = "",
) -> PostGrant:
    if token is None:
        token = _preview(
            o,
            by=by,
            person=person,
            grantee=grantee,
            ends_at=ends_at,
            level=level,
            includes_private=includes_private,
            preset=preset,
        ).token
    with as_actor(o.workspace, by.id):
        return post_grants.give(
            workspace=o.workspace,
            person=person,
            grantee=grantee,
            level=level,
            ends_at=ends_at,
            includes_private=includes_private,
            confirmed=confirmed,
            preview_token=token,
            actor=_actor(by),
            request=None,
            preset=preset,
        )


def _piet_gives_hans(o: Office, ends_at: datetime | None = None) -> PostGrant:
    return _give(o, by=o.plain, person=o.persons["Piet"], grantee=o.hr, ends_at=ends_at)


def _code(caught: pytest.ExceptionInfo[ApiError]) -> tuple[int, str]:
    return caught.value.status, caught.value.code


def _rows(o: Office) -> list[WorkspaceAuditEvent]:
    with as_actor(o.workspace, SYSTEM):
        return list(
            WorkspaceAuditEvent.objects.filter(code__startswith="post_grant_").order_by(
                "created_at", "id"
            )
        )


def test_person_gives_see_grant() -> None:
    o = office()
    ends_at = timezone.now() + IN_A_MONTH
    shown = _preview(o, by=o.plain, person=o.persons["Piet"], grantee=o.hr, ends_at=ends_at)
    assert shown.categories == [f"person:{o.persons['Piet'].id}"]
    assert shown.letter_count >= 1  # own_piet
    assert shown.private_count == 0
    assert "own_piet" not in o.visible(o.hr.id)
    grant = _give(
        o, by=o.plain, person=o.persons["Piet"], grantee=o.hr, ends_at=ends_at, token=shown.token
    )
    assert (grant.level, grant.origin, grant.granted_by_id) == ("see", "person", o.plain.id)
    assert grant.ends_at == ends_at
    assert "own_piet" in o.visible(o.hr.id)
    with as_actor(o.workspace, o.plain.id):
        assert list(post_grants.active_for(o.persons["Piet"])) == [grant]


def test_private_post_waits_for_its_slice() -> None:
    """Ruling P10: `grant_level_unavailable` stays for private post only; `handle` came with
    slice V (plan Task 12), for either level."""
    o = office()
    for level in ("see", "handle"):
        with pytest.raises(ApiError) as caught:
            _give(
                o,
                by=o.plain,
                person=o.persons["Piet"],
                grantee=o.hr,
                level=level,
                includes_private=True,
                token="x",
            )
        assert _code(caught) == (422, "grant_level_unavailable")
    with as_actor(o.workspace, SYSTEM):
        assert not PostGrant.objects.exists()


def test_person_gives_handle_grant() -> None:
    o = office()
    grant = _give(
        o,
        by=o.plain,
        person=o.persons["Piet"],
        grantee=o.hr,
        level="handle",
        ends_at=timezone.now() + IN_A_MONTH,
    )
    assert grant.level == "handle"
    assert "own_piet" in o.visible(o.hr.id)
    created = [r for r in _rows(o) if r.code == AuditCode.POST_GRANT_CREATED]
    assert created[-1].values["level"] == "handle"


def test_end_in_the_past_refused() -> None:
    o = office()
    with pytest.raises(ApiError) as caught:
        _preview(
            o,
            by=o.plain,
            person=o.persons["Piet"],
            grantee=o.hr,
            ends_at=timezone.now() - timedelta(days=1),
        )
    assert _code(caught) == (422, "validation_error")


def test_cannot_grant_self() -> None:
    o = office()
    with pytest.raises(ApiError) as caught:
        _give(o, by=o.plain, person=o.persons["Piet"], grantee=o.plain, token="x")
    assert _code(caught) == (409, "cannot_grant_self")


def test_grant_on_department_refused() -> None:
    o = office()
    with pytest.raises(ApiError) as caught:
        _give(o, by=o.finance, person=o.persons["Finance"], grantee=o.hr, token="x")
    assert _code(caught) == (409, "grant_on_department")


def test_only_the_person_gives() -> None:
    """Slice G: the person gives for their own name; nobody else, an admin neither."""
    o = office()
    for by, person in ((o.hr, o.persons["Piet"]), (o.admin, o.persons["Piet"])):
        with pytest.raises(ApiError) as caught:
            _preview(o, by=by, person=person, grantee=o.finance)
        assert _code(caught) == (403, "forbidden")
    with pytest.raises(ApiError) as caught:
        _preview(o, by=o.admin, person=o.persons["Jan"], grantee=o.hr)
    assert _code(caught) == (403, "forbidden")


def test_receiver_must_be_a_member() -> None:
    o = office()
    stranger = User.objects.create_user(email="vreemd@example.com", password=None, name="Vreemd")
    with pytest.raises(ApiError) as caught:
        _preview(o, by=o.plain, person=o.persons["Piet"], grantee=stranger)
    assert _code(caught) == (404, "member_not_found")


def test_second_grant_409_grant_exists() -> None:
    o = office()
    _piet_gives_hans(o)
    with pytest.raises(ApiError) as caught:
        _piet_gives_hans(o)
    assert _code(caught) == (409, "grant_exists")
    assert caught.value.message == "Hans heeft al toegang; wijzig die."


def test_preview_required_and_outdated() -> None:
    o = office()
    piet, hans = o.persons["Piet"], o.hr
    ends_at = timezone.now() + IN_A_MONTH
    token = _preview(o, by=o.plain, person=piet, grantee=hans, ends_at=ends_at).token

    with pytest.raises(ApiError) as caught:
        _give(
            o, by=o.plain, person=piet, grantee=hans, ends_at=ends_at, confirmed=False, token=token
        )
    assert _code(caught) == (409, "confirmation_required")

    with pytest.raises(ApiError) as caught:
        _give(o, by=o.plain, person=piet, grantee=hans, ends_at=ends_at, token="0" * 64)
    assert _code(caught) == (409, "preview_outdated")

    # A token for another grant (another end) confirms nothing else.
    later = ends_at + timedelta(days=10)
    with pytest.raises(ApiError) as caught:
        _give(o, by=o.plain, person=piet, grantee=hans, ends_at=later, token=token)
    assert _code(caught) == (409, "preview_outdated")

    # The rule of sight changed in between (Hans became a viewer): preview again.
    Membership.objects.filter(workspace=o.workspace, user=hans).update(role="viewer")
    with pytest.raises(ApiError) as caught:
        _give(o, by=o.plain, person=piet, grantee=hans, ends_at=ends_at, token=token)
    assert _code(caught) == (409, "preview_outdated")
    with as_actor(o.workspace, SYSTEM):
        assert not PostGrant.objects.exists()
    assert _rows(o) == []


def _change(
    o: Office,
    grant: PostGrant,
    *,
    ends_at: datetime | None,
    confirmed: bool = False,
    token: str = "",
    by: User | None = None,
) -> PostGrant:
    user = by or o.plain
    with as_actor(o.workspace, user.id):
        found = post_grants.find(o.workspace, grant.id)
        return post_grants.change(
            found,
            level=found.level,
            ends_at=ends_at,
            confirmed=confirmed,
            preview_token=token,
            actor=_actor(user),
        )


def test_shorten_end_needs_no_preview() -> None:
    o = office()
    ends_at = timezone.now() + IN_A_MONTH
    grant = _piet_gives_hans(o, ends_at=ends_at)
    shorter = ends_at - timedelta(days=20)
    changed = _change(o, grant, ends_at=shorter)
    assert changed.ends_at == shorter
    # An end added to a grant without one is shorter too.
    other = _give(o, by=o.plain, person=o.persons["Piet"], grantee=o.finance)
    assert _change(o, other, ends_at=shorter).ends_at == shorter


def test_longer_end_needs_preview() -> None:
    o = office()
    ends_at = timezone.now() + IN_A_MONTH
    grant = _piet_gives_hans(o, ends_at=ends_at)
    later = ends_at + timedelta(days=30)
    for wanted in (later, None):
        with pytest.raises(ApiError) as caught:
            _change(o, grant, ends_at=wanted)
        assert _code(caught) == (409, "confirmation_required")
        with pytest.raises(ApiError) as caught:
            _change(o, grant, ends_at=wanted, confirmed=True, token="0" * 64)
        assert _code(caught) == (409, "preview_outdated")
    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        token = post_grants.preview_change(
            found, level="see", ends_at=later, actor=_actor(o.plain)
        ).token
    assert _change(o, grant, ends_at=later, confirmed=True, token=token).ends_at == later


def test_only_the_person_changes() -> None:
    o = office()
    grant = _piet_gives_hans(o, ends_at=timezone.now() + IN_A_MONTH)
    for user in (o.hr, o.admin):
        with pytest.raises(ApiError) as caught:
            _change(o, grant, ends_at=timezone.now() + timedelta(days=2), by=user)
        assert _code(caught) == (403, "forbidden")


def _end(o: Office, grant: PostGrant, user: User) -> None:
    with as_actor(o.workspace, user.id):
        found = post_grants.find(o.workspace, grant.id)
        reason = post_grants.end_reason_for(found, user.id)
        post_grants.end(found, reason=reason, actor=_actor(user))


@pytest.mark.parametrize("who", ["person", "grantee", "admin"])
def test_person_receiver_and_admin_may_end(who: str) -> None:
    o = office()
    grant = _piet_gives_hans(o)
    user = {"person": o.plain, "grantee": o.hr, "admin": o.admin}[who]
    _end(o, grant, user)
    with as_actor(o.workspace, SYSTEM):
        stored = PostGrant.objects.get(id=grant.id)
    assert stored.ended_at is not None
    assert stored.end_reason == who
    assert "own_piet" not in o.visible(o.hr.id)
    # A new grant to the same member may follow.
    _piet_gives_hans(o)


def test_other_member_404_grant_not_found() -> None:
    o = office()
    grant = _piet_gives_hans(o)
    with as_actor(o.workspace, o.sorter.id), pytest.raises(ApiError) as caught:
        post_grants.find(o.workspace, grant.id)
    assert _code(caught) == (404, "grant_not_found")
    # The receiver cannot end it as if they were the person.
    with as_actor(o.workspace, o.hr.id):
        found = post_grants.find(o.workspace, grant.id)
        with pytest.raises(ApiError) as caught:
            post_grants.end(found, reason="person", actor=_actor(o.hr))
    assert _code(caught) == (404, "grant_not_found")
    # An ended grant is not found either.
    _end(o, grant, o.plain)
    with as_actor(o.workspace, o.plain.id), pytest.raises(ApiError) as caught:
        post_grants.find(o.workspace, grant.id)
    assert _code(caught) == (404, "grant_not_found")


@pytest.mark.parametrize("who", ["person", "grantee", "admin"])
def test_end_releases_assignees(who: str) -> None:
    """Whoever ends it, the release runs as the system: also the receiver or an admin who
    no longer sees the letter themselves (A off) leave no assignment behind."""
    o = office()
    grant = _piet_gives_hans(o)
    with as_actor(o.workspace, SYSTEM):
        task = Task.objects.get(document=o.letters["own_piet"])
        Task.objects.filter(id=task.id).update(assigned_to=o.hr, assigned_by=o.plain)
    _end(o, grant, {"person": o.plain, "grantee": o.hr, "admin": o.admin}[who])
    with as_actor(o.workspace, SYSTEM):
        assert Task.objects.get(id=task.id).assigned_to_id is None


def test_each_step_one_audit_row_with_allowed_keys() -> None:
    o = office()
    ends_at = timezone.now() + IN_A_MONTH
    grant = _piet_gives_hans(o, ends_at=ends_at)
    _change(o, grant, ends_at=ends_at - timedelta(days=10))
    _end(o, grant, o.hr)
    rows = _rows(o)
    assert [r.code for r in rows] == [
        "post_grant_created",
        "post_grant_changed",
        "post_grant_ended",
    ]
    for row in rows:
        assert set(row.values) <= ALLOWED_VALUES[AuditCode(row.code)], row.code
        assert (row.target_kind, row.target_id, row.target_name) == (
            "person",
            o.persons["Piet"].id,
            "Piet",
        )
        assert row.values["member"] == "Hans"
    created, changed, ended = rows
    assert created.values == {
        "member": "Hans",
        "level": "see",
        "until": timezone.localtime(ends_at, post_grants._ZONE).date().isoformat(),
        "private": False,
        "by": "person",
    }
    assert (created.actor_id, changed.actor_id, ended.actor_id) == (o.plain.id, o.plain.id, o.hr.id)
    assert changed.values["level"] == "see"
    assert ended.values == {"member": "Hans", "reason": "grantee"}


def test_audit_row_holds_no_letter_data() -> None:
    o = office()
    grant = _piet_gives_hans(o, ends_at=timezone.now() + IN_A_MONTH)
    _end(o, grant, o.plain)
    letters = {str(d.id) for d in o.letters.values()}
    for row in _rows(o):
        text = repr(row.values) + row.target_name
        for forbidden in ("Afzender", "Betalen", "Post", "kantoor", *letters):
            assert forbidden not in text, (row.code, forbidden)


# --- the vervanger (plan Task 14, B5) ---------------------------------------------------


def _substitute(o: Office, ends_at: datetime | None) -> PostGrant:
    return _give(
        o,
        by=o.plain,
        person=o.persons["Piet"],
        grantee=o.hr,
        level="handle",
        ends_at=ends_at,
        preset="substitute",
    )


def test_substitute_requires_end_at_most_90_days() -> None:
    o = office()
    for ends_at, code in (
        (None, "grant_end_required"),
        (timezone.now() + timedelta(days=91), "grant_too_long"),
    ):
        with pytest.raises(ApiError) as caught:
            _substitute(o, ends_at)
        assert _code(caught) == (422, code)
    with as_actor(o.workspace, SYSTEM):
        assert not PostGrant.objects.exists()
    grant = _substitute(o, timezone.now() + timedelta(days=89))
    assert (grant.preset, grant.level) == ("substitute", "handle")
    # The audit row keeps the keys of S 7 only: the preset is no audit value.
    created = [r for r in _rows(o) if r.code == AuditCode.POST_GRANT_CREATED][-1]
    assert "preset" not in created.values


def test_substitute_renewal_is_capped_from_now() -> None:
    o = office()
    grant = _substitute(o, timezone.now() + timedelta(days=30))
    for ends_at, code in (
        (None, "grant_end_required"),
        (timezone.now() + timedelta(days=100), "grant_too_long"),
    ):
        with as_actor(o.workspace, o.plain.id), pytest.raises(ApiError) as caught:
            post_grants.change(
                grant,
                level="handle",
                ends_at=ends_at,
                confirmed=True,
                preview_token="x",
                actor=_actor(o.plain),
            )
        assert _code(caught) == (422, code)
    with as_actor(o.workspace, SYSTEM):
        grant.refresh_from_db()
    assert grant.preset == "substitute"


def test_unknown_preset_refused() -> None:
    o = office()
    with pytest.raises(ApiError) as caught:
        _preview(o, by=o.plain, person=o.persons["Piet"], grantee=o.hr, preset="boss")
    assert _code(caught) == (422, "validation_error")


def test_the_preset_is_part_of_the_confirmation() -> None:
    o = office()
    ends_at = timezone.now() + timedelta(days=14)
    token = _preview(
        o, by=o.plain, person=o.persons["Piet"], grantee=o.hr, level="handle", ends_at=ends_at
    ).token
    with pytest.raises(ApiError) as caught:
        _give(
            o,
            by=o.plain,
            person=o.persons["Piet"],
            grantee=o.hr,
            level="handle",
            ends_at=ends_at,
            preset="substitute",
            token=token,
        )
    assert _code(caught) == (409, "preview_outdated")


def test_a_grant_between_members_may_have_no_end() -> None:
    """Thuis: "Meekijken" without an end date between full members (B5)."""
    o = office()
    grant = _give(o, by=o.plain, person=o.persons["Piet"], grantee=o.hr)
    assert (grant.preset, grant.ends_at) == ("", None)
