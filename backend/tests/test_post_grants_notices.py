"""The notices of "toegang tot je post" (spec 2026-12-09 S 4.8, S 7; plan Task 16).

Content-free, with the workspace set: `post_grant_received` to the receiver,
`post_grant_ending` to both sides three days before the end (once per grant and end date),
`post_grant_ended` to both sides. Values `person`, `member`, `level`, `until` only. The
notice `post_grant_given` (the person told when an admin gives or changes) has no sender
until the admin's grant (plan Task 23): today only the person gives and changes. In
`office()` Piet gives Hans (HR) access to the post on his name."""

from datetime import timedelta

from django.utils import formats, timezone

from apps.accounts.models import AccountNotice, User
from apps.accounts.notices import NOTICE_ZONE, WORKSPACE_CODES, notice_message, notify
from apps.audit.services import AuditActor
from apps.documents.models import Extraction
from apps.labels.models import Label
from apps.people import jobs, post_grants
from apps.people.models import PostGrant
from apps.workspaces.context import SYSTEM
from apps.workspaces.services import create_workspace
from tests.post_grants_support import expire_raw
from tests.test_post_grants_service import _change, _end, _piet_gives_hans
from tests.visibility_support import as_actor, office

GRANT_NOTICES = frozenset(
    {
        "post_grant_received",
        "post_grant_given",
        "post_grant_ending",
        "post_grant_ended",
        "post_grant_suspended",
    }
)
GRANT_VALUES = frozenset({"person", "member", "level", "until"})


def _notices(user: User, code: str | None = None) -> list[AccountNotice]:
    found = AccountNotice.objects.filter(user=user, code__startswith="post_grant_")
    if code is not None:
        found = found.filter(code=code)
    return list(found.order_by("created_at", "id"))


def _day(grant: PostGrant) -> str:
    assert grant.ends_at is not None
    return formats.date_format(timezone.localtime(grant.ends_at, NOTICE_ZONE), "j F")


def _iso(grant: PostGrant) -> str:
    assert grant.ends_at is not None
    return timezone.localtime(grant.ends_at, NOTICE_ZONE).date().isoformat()


def test_received_notice_to_grantee() -> None:
    o = office()
    grant = _piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    [notice] = _notices(o.hr)
    assert notice.code == "post_grant_received"
    assert notice.workspace_id == o.workspace.id
    assert notice.values == {"person": "Piet", "level": "see", "until": _iso(grant)}
    until = _day(grant)
    assert notice_message(notice) == f"Je kunt nu meekijken met de post van Piet, tot {until}."
    # The giver knows what they did: no notice for Piet.
    assert _notices(o.plain) == []


def test_received_notice_without_an_end_and_for_helping() -> None:
    o = office()
    grant = _piet_gives_hans(o)
    [notice] = _notices(o.hr)
    assert notice_message(notice) == "Je kunt nu meekijken met de post van Piet."
    _end(o, grant, o.plain)
    AccountNotice.objects.all().delete()
    with as_actor(o.workspace, o.plain.id):
        token = post_grants.preview(
            workspace=o.workspace,
            person=o.persons["Piet"],
            grantee=o.hr,
            level="handle",
            ends_at=None,
            includes_private=False,
            actor=AuditActor.for_user(o.plain),
        ).token
        post_grants.give(
            workspace=o.workspace,
            person=o.persons["Piet"],
            grantee=o.hr,
            level="handle",
            ends_at=None,
            includes_private=False,
            confirmed=True,
            preview_token=token,
            actor=AuditActor.for_user(o.plain),
        )
    [notice] = _notices(o.hr)
    assert notice.values == {"person": "Piet", "level": "handle", "until": ""}
    assert notice_message(notice) == "Je kunt nu helpen met de post van Piet."


def test_a_later_end_tells_the_receiver_again() -> None:
    o = office()
    ends_at = timezone.now() + timedelta(days=10)
    grant = _piet_gives_hans(o, ends_at=ends_at)
    later = ends_at + timedelta(days=10)
    with as_actor(o.workspace, o.plain.id):
        found = post_grants.find(o.workspace, grant.id)
        token = post_grants.preview_change(
            found, level="see", ends_at=later, actor=AuditActor.for_user(o.plain)
        ).token
    _change(o, grant, ends_at=later, confirmed=True, token=token)
    assert [n.code for n in _notices(o.hr)] == ["post_grant_received", "post_grant_received"]
    # A shorter end gives nothing more: no notice.
    _change(o, grant, ends_at=later - timedelta(days=5))
    assert len(_notices(o.hr)) == 2


def test_person_told_when_admin_ends() -> None:
    """An admin may always end a grant (S 4.8: "the person is told"); both sides learn it,
    with the admin's name. The admin who did it gets nothing."""
    o = office()
    _end(o, _piet_gives_hans(o), o.admin)
    [to_piet] = _notices(o.plain, "post_grant_ended")
    [to_hans] = _notices(o.hr, "post_grant_ended")
    assert to_piet.actor_name == "Anne"
    assert notice_message(to_piet) == "Anne heeft de toegang van Hans tot je post gestopt."
    assert notice_message(to_hans) == "Anne heeft je toegang tot de post van Piet gestopt."
    assert _notices(o.admin) == []


def test_ender_not_told_the_other_side_is() -> None:
    o = office()
    _end(o, _piet_gives_hans(o), o.hr)
    assert _notices(o.hr, "post_grant_ended") == []
    [to_piet] = _notices(o.plain, "post_grant_ended")
    # The receiver ended it themselves: the sentence names them once.
    assert to_piet.actor_name == ""
    assert notice_message(to_piet) == "De toegang van Hans tot je post is gestopt."


def test_expired_tells_both_sides() -> None:
    o = office()
    grant = _piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=30))
    expire_raw(o, grant)
    jobs.record_ended_grants(0)
    [to_piet] = _notices(o.plain, "post_grant_ended")
    [to_hans] = _notices(o.hr, "post_grant_ended")
    assert to_piet.actor_name == ""
    assert notice_message(to_piet) == (
        "De toegang van Hans tot je post is gestopt: de einddatum is voorbij."
    )
    assert notice_message(to_hans) == (
        "Je toegang tot de post van Piet is gestopt: de einddatum is voorbij."
    )


def test_ending_notice_three_days_before_once() -> None:
    o = office()
    far = _piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=10))
    jobs.record_ended_grants(0)
    assert _notices(o.hr, "post_grant_ending") == []
    assert _notices(o.plain, "post_grant_ending") == []

    # Shortened to two days from now: inside the three days, told once.
    soon = timezone.now() + timedelta(days=2)
    grant = _change(o, far, ends_at=soon)
    jobs.record_ended_grants(0)
    jobs.record_ended_grants(0)
    [to_hans] = _notices(o.hr, "post_grant_ending")
    [to_piet] = _notices(o.plain, "post_grant_ending")
    assert to_hans.values == {"person": "Piet", "level": "see", "until": _iso(grant)}
    assert to_piet.values == {"member": "Hans", "level": "see", "until": _iso(grant)}
    assert notice_message(to_hans) == f"Je toegang tot de post van Piet stopt op {_day(grant)}."
    assert notice_message(to_piet) == f"De toegang van Hans tot je post stopt op {_day(grant)}."

    # A new end date sends a new one, once again.
    sooner = _change(o, grant, ends_at=soon - timedelta(days=1))
    jobs.record_ended_grants(0)
    jobs.record_ended_grants(0)
    assert len(_notices(o.hr, "post_grant_ending")) == 2
    assert len(_notices(o.plain, "post_grant_ending")) == 2
    assert _notices(o.hr, "post_grant_ending")[-1].values["until"] == _iso(sooner)


def test_a_paused_grant_gets_no_ending_notice() -> None:
    o = office()
    grant = _piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=2))
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(
            suspended_at=timezone.now(), suspended_reason="restore"
        )
    post_grants.send_ending_notices(timezone.now())
    assert _notices(o.hr, "post_grant_ending") == []


def test_notices_content_free() -> None:
    o = office()
    ends_at = timezone.now() + timedelta(days=2)
    grant = _piet_gives_hans(o, ends_at=ends_at)
    jobs.record_ended_grants(0)
    # A restore pauses it (review of PR #130, minor 1): the pause's notices are checked too.
    with as_actor(o.workspace, SYSTEM):
        PostGrant.objects.filter(id=grant.id).update(
            suspended_at=timezone.now(), suspended_reason="restore", suspension_recorded=False
        )
    jobs.record_ended_grants(0)
    _end(o, grant, o.admin)
    notices = list(AccountNotice.objects.filter(code__in=GRANT_NOTICES))
    assert {n.code for n in notices} == {
        "post_grant_received",
        "post_grant_ending",
        "post_grant_suspended",
        "post_grant_ended",
    }
    with as_actor(o.workspace, SYSTEM):
        letters = {str(d.id) for d in o.letters.values()}
        senders = set(Extraction.objects.values_list("value", flat=True))
        labels = set(Label.objects.values_list("name", flat=True))
    for notice in notices:
        assert set(notice.values) <= GRANT_VALUES, notice.code
        text = repr(notice.values) + notice_message(notice)
        for word in (*letters, *senders, *labels, "Betalen", "kantoor"):
            assert word not in text, (notice.code, word)


def test_notice_only_in_its_workspace() -> None:
    """Every grant notice is about one workspace and carries it (navigation S 8): shown
    only there, never in another workspace of the same account."""
    o = office()
    other = create_workspace(name="Thuis", kind="home", admin=o.hr)
    _piet_gives_hans(o, ends_at=timezone.now() + timedelta(days=2))
    jobs.record_ended_grants(0)
    assert GRANT_NOTICES <= WORKSPACE_CODES
    notices = _notices(o.hr)
    assert notices
    for notice in notices:
        assert notice.workspace_id == o.workspace.id
        assert notice.workspace_id != other.id


def test_the_person_side_is_read_from_the_key_not_from_an_empty_name() -> None:
    """Review of PR #130, minor 3: a member without a person and without an account name
    leaves `member` empty; the person's own notice still reads as the person's."""
    o = office()
    for code in ("post_grant_suspended", "post_grant_ended", "post_grant_ending"):
        notify(
            o.plain,
            code,
            actor_name="",
            values={"member": "", "level": "see", "until": ""},
            workspace_id=o.workspace.id,
        )
    for notice in _notices(o.plain):
        text = notice_message(notice)
        assert "je post" in text, (notice.code, text)
        assert "de post van" not in text, (notice.code, text)
