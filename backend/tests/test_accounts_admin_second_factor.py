"""A server admin needs a second factor (security audit finding 2, owner decision of
2026-12-13): 14 days of grace from the later of the rule's start and the grant, a session
that can only set the factor up during them, the set-up path after them, the first admin
sets one up during the setup, and the recovery sheet and the account actions refuse an
admin without one."""

from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

import pytest
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.management import call_command
from django.http import HttpRequest, HttpResponse
from django.test import Client, RequestFactory
from django.utils import timezone
from pytest_django import Settings

from apps.accounts.auth import SETUP_ONLY_OPERATIONS
from apps.accounts.jobs import keep_second_factor_rules
from apps.accounts.models import (
    AccountNotice,
    AdminFactorRuleStart,
    SecondFactor,
    User,
    UserSession,
)
from apps.accounts.second_factor import grace_day
from apps.accounts.second_factor_policy import (
    ADMIN_FACTOR_MIN_AGE,
    admin_grace_until,
    check_admin_power,
    in_grace,
    requirement_for,
)
from apps.audit.codes import AuditCode
from apps.audit.models import ServerAuditEvent
from apps.backup.api import create_recovery_sheet
from apps.common.errors import ApiError
from apps.workspaces.models import Workspace
from tests.factories import TEST_PASSWORD, UserFactory
from tests.helpers import SETUP_TOKEN, post_json
from tests.second_factor_support import (
    Factor,
    give_factor,
    give_settled_factor,
    password_step,
    secret_of,
    signed_in_with_code,
)

if TYPE_CHECKING:
    from tests.visibility_support import Office

START = datetime(2026, 12, 1, 9, tzinfo=UTC)


@pytest.fixture(autouse=True)
def admin_rule(settings: Settings) -> None:
    settings.BRIEVIE_ADMINS_NEED_SECOND_FACTOR = True
    settings.BRIEVIE_REQUIRE_SECOND_FACTOR = "none"
    settings.PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]


def rule_started(moment: datetime) -> None:
    AdminFactorRuleStart.objects.update_or_create(singleton=True, defaults={"started_at": moment})


def admin(*, since: datetime | None = None) -> User:
    return UserFactory.create(name="Beheer", is_server_admin=True, server_admin_since=since)


def open_notices(user: User, code: str) -> list[AccountNotice]:
    return list(AccountNotice.objects.filter(user=user, code=code, seen_at__isnull=True))


# --- The grace period, a pure function ------------------------------------------------


def test_the_grace_counts_from_the_rule_start_for_an_admin_of_before() -> None:
    assert admin_grace_until(rule_started_at=START, admin_since=None, days=14) == START + timedelta(
        days=14
    )


def test_the_grace_counts_from_the_later_of_rule_start_and_grant() -> None:
    later = START + timedelta(days=5)
    earlier = START - timedelta(days=30)

    assert admin_grace_until(rule_started_at=START, admin_since=later, days=14) == later + (
        timedelta(days=14)
    )
    assert admin_grace_until(rule_started_at=START, admin_since=earlier, days=14) == START + (
        timedelta(days=14)
    )


# --- Who is asked, and until when -----------------------------------------------------


def test_an_admin_is_asked_whatever_the_server_rule_says() -> None:
    rule_started(START)
    user = admin()
    member = UserFactory.create()

    requirement = requirement_for(user, now=START + timedelta(days=1))

    assert requirement.required
    assert requirement.by_server
    assert requirement.grace_until == START + timedelta(days=14)
    assert not requirement_for(member, now=START).required


def test_with_a_factor_an_admin_is_never_in_grace() -> None:
    rule_started(START)
    user = admin()
    SecondFactor.objects.create(user=user, secret_sealed=b"x", confirmed_at=START)

    requirement = requirement_for(user, now=START)

    assert requirement.required
    assert requirement.grace_until is None


def test_the_earlier_end_wins_when_the_server_rule_asks_too(settings: Settings) -> None:
    settings.BRIEVIE_REQUIRE_SECOND_FACTOR = "everyone"
    settings.BRIEVIE_SECOND_FACTOR_GRACE_DAYS = 7
    rule_started(START)
    user = admin()
    User.objects.filter(pk=user.pk).update(second_factor_required_since=START)
    user.refresh_from_db()

    assert requirement_for(user, now=START).grace_until == START + timedelta(days=7)


def test_the_rule_off_in_the_test_run_asks_nothing(settings: Settings) -> None:
    settings.BRIEVIE_ADMINS_NEED_SECOND_FACTOR = False
    rule_started(START)

    assert not requirement_for(admin(), now=START).required


# --- Signing in during the grace: a session that can only set the factor up ----------


def in_grace_admin() -> User:
    rule_started(timezone.now() - timedelta(days=1))
    return admin()


def test_during_the_grace_an_admin_signs_in_to_a_setup_only_session() -> None:
    user = in_grace_admin()
    client = Client()

    assert password_step(client, user) == 200

    me = client.get("/api/v1/me").json()
    assert me["second_factor_setup_only"] is True
    assert me["second_factor_due"] is not None
    r = client.get("/api/v1/workspaces")
    assert (r.status_code, r.json()["code"]) == (403, "second_factor_setup_required")
    assert client.get("/api/v1/server/audit-events").status_code == 403
    assert client.get("/api/v1/me/second-factor").status_code == 200
    assert client.get("/api/v1/me/notices").status_code == 200


def test_the_grace_sign_in_leaves_a_notice_with_the_day() -> None:
    user = in_grace_admin()
    password_step(Client(), user)

    [notice] = open_notices(user, AccountNotice.Code.SECOND_FACTOR_REQUIRED)
    due = requirement_for(user, now=timezone.now()).grace_until
    assert due is not None
    assert notice.values == {"until": grace_day(due)}


def test_signing_out_works_in_a_setup_only_session() -> None:
    client = Client()
    password_step(client, in_grace_admin())

    assert post_json(client, "/auth/logout").status_code == 204
    assert client.get("/api/v1/me").status_code == 401


def test_setting_the_factor_up_lifts_the_limit() -> None:
    from apps.accounts import totp

    user = in_grace_admin()
    client = Client()
    password_step(client, user)

    secret = secret_of(post_json(client, "/me/second-factor/setup").json()["secret"])
    code = totp.code_at(secret, totp.step_of(timezone.now()))
    assert post_json(client, "/me/second-factor/setup/confirm", {"code": code}).status_code == 200

    assert client.get("/api/v1/workspaces").status_code == 200
    me = client.get("/api/v1/me").json()
    assert (me["second_factor_setup_only"], me["second_factor_due"]) == (False, None)


def test_setting_the_factor_up_settles_the_reminder() -> None:
    # Browser test of 0.9.8, B7: "Zet tweestapsverificatie aan vóór ..." stayed after it was on.
    user = in_grace_admin()
    client = Client()
    password_step(client, user)
    assert len(open_notices(user, AccountNotice.Code.SECOND_FACTOR_REQUIRED)) == 1

    set_up_in_session(client)

    assert open_notices(user, AccountNotice.Code.SECOND_FACTOR_REQUIRED) == []
    codes = [notice["code"] for notice in client.get("/api/v1/me/notices").json()]
    assert "second_factor_required" not in codes


def test_the_reminder_keeps_the_day_as_a_date() -> None:
    assert grace_day(datetime(2027, 1, 3, 22, 30, tzinfo=UTC)) == "2027-01-03"
    # 23:30 UTC on 3 January is 4 January in the Netherlands.
    assert grace_day(datetime(2027, 1, 3, 23, 30, tzinfo=UTC)) == "2027-01-04"


def test_a_member_who_is_no_admin_is_not_limited() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    member = UserFactory.create()
    client = Client()
    password_step(client, member)

    assert client.get("/api/v1/workspaces").status_code == 200
    assert client.get("/api/v1/me").json()["second_factor_setup_only"] is False


def test_an_sso_session_counts_as_having_passed_the_second_step() -> None:
    from apps.accounts.second_factor_policy import session_setup_only

    user = in_grace_admin()
    UserSession.objects.create(
        user=user,
        session_key="sso-session",
        method="sso",
        last_used_at=timezone.now(),
        second_factor=True,
    )

    assert not session_setup_only(user, session_key="sso-session")
    assert session_setup_only(user, session_key="another-session")


def test_every_allowed_operation_exists() -> None:
    from apps.access.middleware import operations
    from brievie.api import api

    known = {operation.operation_id for operation in operations(api)}

    assert known >= SETUP_ONLY_OPERATIONS
    assert "createRecoverySheet" not in SETUP_ONLY_OPERATIONS
    assert "createPairingCode" not in SETUP_ONLY_OPERATIONS


# --- After the grace: the set-up path, as for any rule --------------------------------


def test_after_the_grace_the_sign_in_leads_to_setting_up() -> None:
    rule_started(timezone.now() - timedelta(days=15))
    user = admin()
    client = Client()

    r = post_json(client, "/auth/login", {"email": user.email, "password": TEST_PASSWORD})

    assert (r.status_code, r.json()["step"]) == (202, "setup")
    assert client.get("/api/v1/me").status_code == 401


def test_a_new_admin_has_fourteen_days_from_the_grant() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    user = admin(since=timezone.now() - timedelta(days=2))

    requirement = requirement_for(user, now=timezone.now())

    assert in_grace(requirement, now=timezone.now())
    assert password_step(Client(), user) == 200


def test_after_the_grace_the_job_ends_the_sessions_without_the_second_step() -> None:
    rule_started(timezone.now() - timedelta(days=15))
    user = admin()
    Client().force_login(user)
    assert UserSession.objects.filter(user=user).count() == 1

    keep_second_factor_rules(timezone.now())

    assert not UserSession.objects.filter(user=user).exists()
    row = ServerAuditEvent.objects.get(code=AuditCode.SESSION_ENDED)
    assert row.values == {"count": 1, "reason": "second_factor_required"}


def test_during_the_grace_the_job_reminds_once() -> None:
    user = in_grace_admin()

    keep_second_factor_rules(timezone.now())
    keep_second_factor_rules(timezone.now())

    assert len(open_notices(user, AccountNotice.Code.SECOND_FACTOR_REQUIRED)) == 1


# --- The first admin sets the factor up during the setup ------------------------------


def test_the_setup_asks_the_first_admin_to_set_up_a_factor(settings: Settings) -> None:
    settings.BRIEVIE_SETUP_TOKEN = SETUP_TOKEN
    client = Client()
    body = {
        "setup_token": SETUP_TOKEN,
        "email": "beheer@example.nl",
        "password": "een-lang-wachtwoord-2026",
        "name": "Anna",
        "workspace_name": "Thuis",
        "workspace_kind": "home",
    }

    r = post_json(client, "/setup", body)

    assert (r.status_code, r.json()["step"]) == (202, "setup")
    assert client.get("/api/v1/me").status_code == 401
    user = User.objects.get()
    assert user.is_server_admin
    assert user.server_admin_since is not None
    # The pending set-up is the way in, as after a grace period.
    assert client.get("/api/v1/me/second-factor").status_code == 200


# --- The recovery sheet and the account actions ---------------------------------------


def test_the_recovery_sheet_refuses_an_admin_without_a_factor(settings: Settings) -> None:
    settings.BRIEVIE_COMPOSE_INSTALL = True
    user = in_grace_admin()
    request = _request_with_session(user, second_factor=False)

    with pytest.raises(ApiError) as caught:
        create_recovery_sheet(request)

    assert (caught.value.status, caught.value.code) == (403, "second_factor_required")
    assert not ServerAuditEvent.objects.filter(code=AuditCode.RECOVERY_SHEET_VIEWED).exists()


def test_the_admin_power_check() -> None:
    user = admin()
    with pytest.raises(ApiError) as missing:
        check_admin_power(user, session_key=None)
    give_factor(user)
    with pytest.raises(ApiError) as too_new:
        check_admin_power(user, session_key=None)
    age_factor(user)
    with pytest.raises(ApiError) as not_passed:
        check_admin_power(user, session_key="no-such-session")

    assert (missing.value.status, missing.value.code) == (403, "second_factor_required")
    assert (too_new.value.status, too_new.value.code) == (403, "second_factor_too_new")
    assert (not_passed.value.status, not_passed.value.code) == (
        403,
        "second_factor_session_required",
    )


def test_a_reset_link_needs_the_admins_own_factor() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    user = admin()
    factor = give_settled_factor(user)
    member = UserFactory.create()

    r = post_json(signed_in_with_code(user, factor), f"/users/{member.id}/password-reset")

    assert r.status_code == 201, r.json()


# --- The last factor, and clearing another admin's ------------------------------------


def with_code(user: User) -> tuple[Client, Factor]:
    factor = give_settled_factor(user)
    return signed_in_with_code(user, factor), factor


def test_an_admin_cannot_remove_its_own_last_factor() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    user = admin()
    client, factor = with_code(user)

    r = client.delete(
        "/api/v1/me/second-factor",
        {"password": TEST_PASSWORD, "code": factor.code(offset=1)},
        content_type="application/json",
    )

    assert (r.status_code, r.json()["code"]) == (409, "second_factor_required")
    assert SecondFactor.objects.filter(user=user, confirmed_at__isnull=False).exists()


def test_once_no_admin_the_factor_can_be_removed() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    admin()
    user = admin()
    client, factor = with_code(user)
    call_command("set_server_admin", "--email", user.email, "--remove", stdout=StringIO())

    r = client.delete(
        "/api/v1/me/second-factor",
        {"password": TEST_PASSWORD, "code": factor.code(offset=1)},
        content_type="application/json",
    )

    assert r.status_code == 204


def test_an_admin_clearing_another_admins_factor_starts_its_grace_again() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    actor = admin()
    client, _factor = with_code(actor)
    target = admin(since=timezone.now() - timedelta(days=60))
    give_factor(target)
    before = timezone.now()

    r = post_json(
        client,
        f"/users/{target.id}/second-factor/clear",
        {"password": TEST_PASSWORD, "revoke_devices": False},
    )

    assert r.status_code == 200, r.json()
    target.refresh_from_db()
    assert target.server_admin_since is not None
    assert target.server_admin_since >= before
    requirement = requirement_for(target, now=timezone.now())
    assert in_grace(requirement, now=timezone.now())
    assert ServerAuditEvent.objects.filter(
        code=AuditCode.SECOND_FACTOR_CLEARED, target_id=target.id
    ).exists()
    assert len(open_notices(target, AccountNotice.Code.SECOND_FACTOR_REQUIRED)) == 1


def test_the_command_clearing_a_factor_gives_no_new_grace() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    since = timezone.now() - timedelta(days=60)
    target = admin(since=since)
    give_factor(target)

    call_command("clear_second_factor", "--email", target.email, stdout=StringIO())

    target.refresh_from_db()
    assert target.server_admin_since == since


# --- Granting on the server's command line --------------------------------------------


def test_the_command_starts_the_grace_with_a_notice_and_a_log_row() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    admin()
    user = UserFactory.create(email="anne@example.nl")
    before = timezone.now()

    call_command("set_server_admin", "--email", user.email, stdout=StringIO())

    user.refresh_from_db()
    assert user.is_server_admin
    assert user.server_admin_since is not None
    assert user.server_admin_since >= before
    due = requirement_for(user, now=timezone.now()).grace_until
    assert due == user.server_admin_since + timedelta(days=14)
    [notice] = open_notices(user, AccountNotice.Code.SECOND_FACTOR_REQUIRED)
    assert notice.values == {"until": grace_day(due)}
    rows = ServerAuditEvent.objects.filter(code=AuditCode.SERVER_ADMIN_GRANTED, target_id=user.id)
    assert rows.count() == 1


def test_a_grant_to_an_account_with_a_factor_sends_no_reminder() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    user = UserFactory.create()
    give_factor(user)

    call_command("set_server_admin", "--email", user.email, stdout=StringIO())

    assert open_notices(user, AccountNotice.Code.SECOND_FACTOR_REQUIRED) == []


# --- A factor set up with the password alone is no key to the master key (review C1) --


def age_factor(user: User) -> None:
    """Move the factor's confirmation back past `ADMIN_FACTOR_MIN_AGE`."""
    SecondFactor.objects.filter(user=user).update(
        confirmed_at=timezone.now() - ADMIN_FACTOR_MIN_AGE - timedelta(hours=1)
    )


def set_up_in_session(client: Client) -> Factor:
    """As the set-up page does it: a secret for the app, then a code from it."""
    from apps.accounts import totp

    r = post_json(client, "/me/second-factor/setup")
    assert r.status_code == 200, r.json()
    secret = secret_of(r.json()["secret"])
    code = totp.code_at(secret, totp.step_of(timezone.now()))
    r = post_json(client, "/me/second-factor/setup/confirm", {"code": code})
    assert r.status_code == 200, r.json()
    return Factor(secret=secret, recovery_codes=r.json()["recovery_codes"])


def master_key_and_take_over(client: Client, member: User) -> list[tuple[int, str]]:
    """The sheet, a reset link and clearing a factor: status and code of each answer."""
    answers = [
        post_json(client, "/server/recovery-sheet"),
        post_json(client, f"/users/{member.id}/password-reset"),
        post_json(
            client,
            f"/users/{member.id}/second-factor/clear",
            {"password": TEST_PASSWORD, "revoke_devices": False},
        ),
    ]
    return [(r.status_code, r.json()["code"]) for r in answers]


def test_a_factor_set_up_in_the_grace_session_does_not_open_the_master_key(
    settings: Settings,
) -> None:
    # The review's attack: only the admin's password, the attacker's own app.
    settings.BRIEVIE_COMPOSE_INSTALL = True
    user = in_grace_admin()
    member = UserFactory.create()
    give_factor(member)
    client = Client()
    assert password_step(client, user) == 200
    set_up_in_session(client)

    assert master_key_and_take_over(client, member) == [(403, "second_factor_too_new")] * 3
    assert not ServerAuditEvent.objects.filter(code=AuditCode.RECOVERY_SHEET_VIEWED).exists()
    assert not ServerAuditEvent.objects.filter(code=AuditCode.SECOND_FACTOR_CLEARED).exists()


def test_a_factor_set_up_at_the_pending_step_does_not_open_it_either(
    settings: Settings,
) -> None:
    settings.BRIEVIE_COMPOSE_INSTALL = True
    rule_started(timezone.now() - timedelta(days=15))
    user = admin()
    member = UserFactory.create()
    give_factor(member)
    client = Client()
    r = post_json(client, "/auth/login", {"email": user.email, "password": TEST_PASSWORD})
    assert (r.status_code, r.json()["step"]) == (202, "setup")
    set_up_in_session(client)

    assert master_key_and_take_over(client, member) == [(403, "second_factor_too_new")] * 3


def test_the_too_new_answer_says_from_when() -> None:
    user = admin()
    give_factor(user)
    confirmed = SecondFactor.objects.get(user=user).confirmed_at
    assert confirmed is not None

    with pytest.raises(ApiError) as caught:
        check_admin_power(user, session_key=None)

    when = timezone.localtime(confirmed + ADMIN_FACTOR_MIN_AGE)
    assert f"{when:%H:%M}" in caught.value.message
    assert str(when.day) in caught.value.message


def test_a_day_later_the_set_up_session_still_does_not_count(settings: Settings) -> None:
    # Setting the factor up marks the session for signing in, not for the master key.
    settings.BRIEVIE_COMPOSE_INSTALL = True
    user = in_grace_admin()
    client = Client()
    password_step(client, user)
    set_up_in_session(client)
    age_factor(user)

    r = post_json(client, "/server/recovery-sheet")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_session_required")


def test_a_day_later_a_new_sign_in_with_the_code_opens_it(settings: Settings) -> None:
    settings.BRIEVIE_COMPOSE_INSTALL = True
    user = in_grace_admin()
    client = Client()
    password_step(client, user)
    factor = set_up_in_session(client)
    age_factor(user)
    member = UserFactory.create()
    give_factor(member)

    fresh = signed_in_with_code(user, factor, offset=1)

    assert post_json(fresh, "/server/recovery-sheet").status_code == 200
    assert post_json(fresh, f"/users/{member.id}/password-reset").status_code == 201
    r = post_json(
        fresh,
        f"/users/{member.id}/second-factor/clear",
        {"password": TEST_PASSWORD, "revoke_devices": False},
    )
    assert r.status_code == 200, r.json()


def test_a_day_later_reauthenticating_with_the_code_opens_it(settings: Settings) -> None:
    settings.BRIEVIE_COMPOSE_INSTALL = True
    user = in_grace_admin()
    client = Client()
    password_step(client, user)
    factor = set_up_in_session(client)
    age_factor(user)

    r = post_json(
        client,
        "/auth/reauthenticate",
        {"password": TEST_PASSWORD, "code": factor.code(offset=1)},
    )
    assert r.status_code == 204, r.json()

    assert post_json(client, "/server/recovery-sheet").status_code == 200


def test_replacing_the_factor_starts_the_day_again(settings: Settings) -> None:
    from apps.accounts import totp

    settings.BRIEVIE_COMPOSE_INSTALL = True
    rule_started(timezone.now() - timedelta(days=60))
    user = admin()
    factor = give_settled_factor(user)
    client = signed_in_with_code(user, factor)
    assert post_json(client, "/server/recovery-sheet").status_code == 200

    r = post_json(client, "/me/second-factor/replacement", {"code": factor.code(offset=1)})
    assert r.status_code == 200, r.json()
    secret = secret_of(r.json()["secret"])
    code = totp.code_at(secret, totp.step_of(timezone.now()))
    r = post_json(client, "/me/second-factor/replacement/confirm", {"code": code})
    assert r.status_code == 200, r.json()

    r = post_json(client, "/server/recovery-sheet")
    assert (r.status_code, r.json()["code"]) == (403, "second_factor_too_new")


def test_setting_a_factor_up_tells_the_admin_and_every_other_admin() -> None:
    user = in_grace_admin()
    other = admin()
    gone = UserFactory.create(is_server_admin=True, is_active=False)
    member = UserFactory.create()
    client = Client()
    password_step(client, user)

    set_up_in_session(client)

    [own] = open_notices(user, AccountNotice.Code.SECOND_FACTOR_SET_UP)
    [told] = open_notices(other, AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP)
    assert told.actor_name == user.name
    assert own.values == told.values == {}
    assert open_notices(user, AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP) == []
    for nobody in (gone, member):
        assert not AccountNotice.objects.filter(
            user=nobody,
            code__in=[
                AccountNotice.Code.SECOND_FACTOR_SET_UP,
                AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP,
            ],
        ).exists()


def test_replacing_a_factor_tells_them_too() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    user = admin()
    other = admin()
    factor = give_settled_factor(user)
    AccountNotice.objects.all().delete()
    client = signed_in_with_code(user, factor)
    from apps.accounts import totp

    r = post_json(client, "/me/second-factor/replacement", {"code": factor.code(offset=1)})
    secret = secret_of(r.json()["secret"])
    code = totp.code_at(secret, totp.step_of(timezone.now()))
    assert (
        post_json(client, "/me/second-factor/replacement/confirm", {"code": code}).status_code
        == 200
    )

    assert len(open_notices(user, AccountNotice.Code.SECOND_FACTOR_SET_UP)) == 1
    assert len(open_notices(other, AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP)) == 1


def test_a_member_setting_a_factor_up_tells_nobody() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    admin()
    member = UserFactory.create()

    give_factor(member)

    assert not AccountNotice.objects.filter(
        code__in=[
            AccountNotice.Code.SECOND_FACTOR_SET_UP,
            AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP,
        ]
    ).exists()


# --- Round 2: the other admins, the sole admin, and getting the attacker out ----------


def two_admin_household() -> tuple[User, User, Workspace]:
    """A and B, both server admins and both admins of the one workspace."""
    from apps.workspaces.models import Membership
    from apps.workspaces.services import create_workspace

    a = admin()
    b = UserFactory.create(name="Bram", is_server_admin=True)
    workspace = create_workspace(name="Thuis", kind="home", admin=a)
    Membership.objects.create(user=b, workspace=workspace, role=Membership.Role.ADMIN)
    return a, b, workspace


def actions_on_the_other_admin(client: Client, b: User, ws: Workspace) -> list[tuple[int, str]]:
    from apps.devices.services import create_pairing_code, pair_device

    _, code = create_pairing_code(b)
    device, _token = pair_device(code=code, device_name="iPhone")
    answers = [
        client.put(
            f"/api/v1/workspaces/{ws.id}/members/{b.id}/role",
            {"role": "member", "confirmed": True},
            content_type="application/json",
        ),
        client.delete(f"/api/v1/users/{b.id}/sessions"),
        client.delete(f"/api/v1/users/{b.id}/devices/{device.id}"),
        client.delete(f"/api/v1/workspaces/{ws.id}/members/{b.id}"),
    ]
    return [(r.status_code, r.json()["code"]) for r in answers]


def test_a_fresh_factor_cannot_lock_the_other_admin_out() -> None:
    # Review I-A: only A's password, an own factor, then at once against B.
    rule_started(timezone.now() - timedelta(days=1))
    a, b, workspace = two_admin_household()
    Client().force_login(b)
    UserSession.objects.filter(user=b).update(second_factor=True)
    attacker = Client()
    assert password_step(attacker, a) == 200
    set_up_in_session(attacker)

    assert (
        actions_on_the_other_admin(attacker, b, workspace) == [(403, "second_factor_too_new")] * 4
    )
    b.refresh_from_db()
    assert b.is_active
    assert UserSession.objects.filter(user=b).exists()
    assert open_notices(b, AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP) != []


def test_a_day_later_the_set_up_session_still_cannot_remove_the_other_admin() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    a, b, workspace = two_admin_household()
    attacker = Client()
    password_step(attacker, a)
    set_up_in_session(attacker)
    age_factor(a)

    r = attacker.delete(f"/api/v1/workspaces/{workspace.id}/members/{b.id}")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_session_required")


def test_with_a_settled_factor_and_the_code_an_admin_removes_another() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    a, b, workspace = two_admin_household()
    client = signed_in_with_code(a, give_settled_factor(a))

    r = client.delete(f"/api/v1/workspaces/{workspace.id}/members/{b.id}")

    assert r.status_code == 204, r.content
    b.refresh_from_db()
    assert not b.is_active


def test_a_member_is_not_held_up_by_the_admin_rule() -> None:
    from apps.workspaces.models import Membership

    rule_started(timezone.now() - timedelta(days=60))
    a, _b, workspace = two_admin_household()
    member = UserFactory.create()
    Membership.objects.create(user=member, workspace=workspace, role=Membership.Role.MEMBER)
    client = signed_in_with_code(a, give_factor(a))

    assert client.delete(f"/api/v1/users/{member.id}/sessions").status_code == 204


def test_a_fresh_factor_pairs_no_phone() -> None:
    # Review M-d: a phone of a server admin waits for the day and the code too.
    user = in_grace_admin()
    client = Client()
    password_step(client, user)
    set_up_in_session(client)

    r = post_json(client, "/devices/pairing-codes")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_too_new")


def test_the_set_up_notice_stays_for_seven_days() -> None:
    # Review I-B: with one admin the notice goes to the account itself.
    user = in_grace_admin()
    client = Client()
    password_step(client, user)
    set_up_in_session(client)
    [notice] = open_notices(user, AccountNotice.Code.SECOND_FACTOR_SET_UP)

    [shown] = [n for n in client.get("/api/v1/me/notices").json() if n["id"] == str(notice.id)]
    assert shown["can_dismiss"] is False
    post_json(client, "/me/notices/seen", {"notice_ids": [str(notice.id)]})
    assert open_notices(user, AccountNotice.Code.SECOND_FACTOR_SET_UP) == [notice]

    AccountNotice.objects.filter(pk=notice.pk).update(
        created_at=timezone.now() - timedelta(days=7, minutes=1)
    )
    post_json(client, "/me/notices/seen", {"notice_ids": [str(notice.id)]})
    assert open_notices(user, AccountNotice.Code.SECOND_FACTOR_SET_UP) == []


def test_the_owners_paired_phone_reads_the_alert() -> None:
    from apps.devices.services import create_pairing_code, pair_device

    user = in_grace_admin()
    _, code = create_pairing_code(user)
    _device, token = pair_device(code=code, device_name="iPhone")
    phone = {"Authorization": f"Bearer {token}"}
    assert Client().get("/api/v1/me", headers=phone).json()["security_alert"] is None
    attacker = Client()
    password_step(attacker, user)
    set_up_in_session(attacker)

    alert = Client().get("/api/v1/me", headers=phone).json()["security_alert"]

    assert "tweestapsverificatie" in alert
    assert "nieuw wachtwoord" in alert


def test_the_first_admin_gets_no_warning_for_the_setups_own_factor(settings: Settings) -> None:
    # Review M-a.
    settings.BRIEVIE_SETUP_TOKEN = SETUP_TOKEN
    client = Client()
    body = {
        "setup_token": SETUP_TOKEN,
        "email": "beheer@example.nl",
        "password": "een-lang-wachtwoord-2026",
        "name": "Anna",
        "workspace_name": "Thuis",
        "workspace_kind": "home",
    }
    assert post_json(client, "/setup", body).status_code == 202

    set_up_in_session(client)

    assert not AccountNotice.objects.filter(code=AccountNotice.Code.SECOND_FACTOR_SET_UP).exists()


def test_an_admin_who_never_signed_in_is_still_warned() -> None:
    # Security review of round 2: only the server's own setup skips the warning, not any
    # account without a sign-in (an admin made on the command line, the password known).
    rule_started(timezone.now() - timedelta(days=15))
    user = admin()
    assert user.last_login is None
    other = admin()
    client = Client()
    r = post_json(client, "/auth/login", {"email": user.email, "password": TEST_PASSWORD})
    assert (r.status_code, r.json()["step"]) == (202, "setup")

    set_up_in_session(client)

    assert len(open_notices(user, AccountNotice.Code.SECOND_FACTOR_SET_UP)) == 1
    assert len(open_notices(other, AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP)) == 1


def test_the_setup_skips_the_warning_only_without_another_admin() -> None:
    from apps.accounts.second_factor import tell_admins_of_a_new_factor

    first = admin()
    tell_admins_of_a_new_factor(first, first_server_setup=True)
    assert open_notices(first, AccountNotice.Code.SECOND_FACTOR_SET_UP) == []

    other = admin()
    tell_admins_of_a_new_factor(first, first_server_setup=True)
    assert len(open_notices(first, AccountNotice.Code.SECOND_FACTOR_SET_UP)) == 1
    assert len(open_notices(other, AccountNotice.Code.ADMIN_SECOND_FACTOR_SET_UP)) == 1


def test_clearing_an_admins_factor_stops_its_password_too() -> None:
    # Review I-C: the attacker with the password cannot set a factor up again.
    rule_started(timezone.now() - timedelta(days=60))
    a, b, _workspace = two_admin_household()
    give_factor(a)
    Client().force_login(a)
    client = signed_in_with_code(b, give_settled_factor(b))

    r = post_json(
        client,
        f"/users/{a.id}/second-factor/clear",
        {"password": TEST_PASSWORD, "revoke_devices": True},
    )

    assert r.status_code == 200, r.json()
    assert r.json()["new_password_needed"] is True
    a.refresh_from_db()
    assert not a.has_usable_password()
    assert not UserSession.objects.filter(user=a).exists()
    login = post_json(Client(), "/auth/login", {"email": a.email, "password": TEST_PASSWORD})
    assert login.status_code == 401
    # The other admin makes the reset link that brings the real owner back.
    assert post_json(client, f"/users/{a.id}/password-reset").status_code == 201


def test_the_command_clearing_an_admins_factor_stops_its_password_too() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    target = admin()
    give_factor(target)
    out = StringIO()

    call_command("clear_second_factor", "--email", target.email, stdout=out)

    target.refresh_from_db()
    assert not target.has_usable_password()
    assert "reset_password --email" in out.getvalue()


def test_clearing_a_members_factor_keeps_the_password() -> None:
    from apps.workspaces.models import Membership

    rule_started(timezone.now() - timedelta(days=60))
    a, _b, workspace = two_admin_household()
    member = UserFactory.create()
    Membership.objects.create(user=member, workspace=workspace, role=Membership.Role.MEMBER)
    give_factor(member)
    client = signed_in_with_code(a, give_settled_factor(a))

    r = post_json(
        client,
        f"/users/{member.id}/second-factor/clear",
        {"password": TEST_PASSWORD, "revoke_devices": True},
    )

    assert r.json() == {"devices_revoked": 0, "new_password_needed": False}
    member.refresh_from_db()
    assert member.has_usable_password()


# --- Round 2: the gaps of review M-e ----------------------------------------------------


def test_a_day_after_a_replacement_the_replacing_session_still_does_not_count(
    settings: Settings,
) -> None:
    from apps.accounts import totp

    settings.BRIEVIE_COMPOSE_INSTALL = True
    rule_started(timezone.now() - timedelta(days=60))
    user = admin()
    factor = give_settled_factor(user)
    client = signed_in_with_code(user, factor)
    r = post_json(client, "/me/second-factor/replacement", {"code": factor.code(offset=1)})
    secret = secret_of(r.json()["secret"])
    code = totp.code_at(secret, totp.step_of(timezone.now()))
    assert (
        post_json(client, "/me/second-factor/replacement/confirm", {"code": code}).status_code
        == 200
    )
    age_factor(user)

    r = post_json(client, "/server/recovery-sheet")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_session_required")


def test_a_session_from_before_the_update_does_not_count() -> None:
    user = admin()
    give_settled_factor(user)
    request = _request_with_session(user, second_factor=True)

    with pytest.raises(ApiError) as caught:
        check_admin_power(user, session_key=request.session.session_key)

    assert caught.value.code == "second_factor_session_required"


def test_an_sso_session_does_not_count() -> None:
    user = admin()
    give_settled_factor(user)
    UserSession.objects.create(
        user=user,
        session_key="sso-admin",
        method="sso",
        last_used_at=timezone.now(),
        second_factor=True,
    )

    with pytest.raises(ApiError) as caught:
        check_admin_power(user, session_key="sso-admin")

    assert caught.value.code == "second_factor_session_required"


def test_a_recovery_code_at_sign_in_counts(settings: Settings) -> None:
    settings.BRIEVIE_COMPOSE_INSTALL = True
    rule_started(timezone.now() - timedelta(days=60))
    user = admin()
    factor = give_settled_factor(user)
    client = Client()
    assert password_step(client, user) == 202
    r = post_json(client, "/auth/login/code", {"recovery_code": factor.recovery_codes[0]})
    assert r.status_code == 200, r.json()

    assert UserSession.objects.get(user=user).code_passed_at is not None
    assert post_json(client, "/server/recovery-sheet").status_code == 200


# --- Round 3: re-review 2 of PR #145 -----------------------------------------------------


def _server_admin_office() -> "Office":
    """An office whose admin Anne and plain member Piet are both server admins, with
    admins reading all post on: promoting Piet needs the preview (S 4.4)."""
    from tests.visibility_support import office

    o = office()
    User.objects.filter(pk__in=[o.admin.pk, o.plain.pk]).update(is_server_admin=True)
    o.admin.refresh_from_db()
    o.plain.refresh_from_db()
    o.state(e=False, d=True, a=True)
    return o


def test_promoting_another_server_admin_goes_through_its_preview() -> None:
    # Re-review 2 R2-I1: the preview judged the role change without the session and
    # answered 403 for ever.
    rule_started(timezone.now() - timedelta(days=60))
    o = _server_admin_office()
    client = signed_in_with_code(o.admin, give_settled_factor(o.admin))
    url = f"/api/v1/workspaces/{o.workspace.id}/members/{o.plain.id}/role"

    first = client.put(url, {"role": "admin"}, content_type="application/json")
    assert (first.status_code, first.json()["code"]) == (409, "confirmation_required")
    preview = post_json(
        client,
        f"/workspaces/{o.workspace.id}/visibility/preview",
        {"member_change": "role", "member_user_id": str(o.plain.id), "member_role": "admin"},
    )
    assert preview.status_code == 200, preview.json()
    r = client.put(
        url,
        {"role": "admin", "confirmed": True, "preview_token": preview.json()["preview_token"]},
        content_type="application/json",
    )

    assert r.status_code == 200, r.json()
    assert r.json()["role"] == "admin"


def test_the_preview_refuses_a_fresh_factor_as_the_change_does() -> None:
    rule_started(timezone.now() - timedelta(days=1))
    o = _server_admin_office()
    client = Client()
    assert password_step(client, o.admin) == 200
    set_up_in_session(client)

    preview = post_json(
        client,
        f"/workspaces/{o.workspace.id}/visibility/preview",
        {"member_change": "role", "member_user_id": str(o.plain.id), "member_role": "admin"},
    )

    assert (preview.status_code, preview.json()["code"]) == (403, "second_factor_too_new")


def test_a_workspace_admin_who_is_no_server_admin_keeps_the_old_rule() -> None:
    # Re-review 2 R2-M1: the server-admin conditions are for server admins only.
    from apps.workspaces.models import Membership
    from apps.workspaces.services import create_workspace

    rule_started(timezone.now() - timedelta(days=60))
    keeper = UserFactory.create(name="Wim")
    workspace = create_workspace(name="Club", kind="business", admin=keeper)
    b = UserFactory.create(name="Bram", is_server_admin=True)
    give_settled_factor(b)
    create_workspace(name="Thuis", kind="home", admin=b)
    Membership.objects.create(user=b, workspace=workspace, role=Membership.Role.MEMBER)
    client = Client()
    assert password_step(client, keeper) == 200

    r = client.delete(f"/api/v1/workspaces/{workspace.id}/members/{b.id}")

    assert r.status_code == 204, r.content
    b.refresh_from_db()
    assert b.is_active


def _paired_phone(user: User) -> tuple[UUID, str]:
    from apps.devices.services import create_pairing_code, pair_device

    _, code = create_pairing_code(user)
    device, token = pair_device(code=code, device_name="iPhone")
    return device.id, token


def test_a_fresh_factor_cannot_unpair_the_owners_phones() -> None:
    # Re-review 2 R2-I2: the phone is the channel that shows the owner the warning.
    user = in_grace_admin()
    device_id, token = _paired_phone(user)
    attacker = Client()
    password_step(attacker, user)
    set_up_in_session(attacker)

    r = attacker.delete(f"/api/v1/devices/{device_id}")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_too_new")
    phone = Client().get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert phone.status_code == 200
    assert phone.json()["security_alert"] is not None


def test_a_phone_signs_itself_off_and_a_settled_admin_unpairs_one() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    user = admin()
    client, _factor = with_code(user)
    itself, token = _paired_phone(user)
    other, _token = _paired_phone(user)

    own = Client().delete(f"/api/v1/devices/{itself}", headers={"Authorization": f"Bearer {token}"})
    by_web = client.delete(f"/api/v1/devices/{other}")

    assert own.status_code == 204, own.content
    assert by_web.status_code == 204, by_web.content


def test_a_phone_of_an_admin_unpairs_no_other_phone_without_the_web() -> None:
    rule_started(timezone.now() - timedelta(days=60))
    user = admin()
    give_settled_factor(user)
    _itself, token = _paired_phone(user)
    other, _token = _paired_phone(user)

    r = Client().delete(f"/api/v1/devices/{other}", headers={"Authorization": f"Bearer {token}"})

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_session_required")


def _set_up_server(settings: Settings) -> tuple[Client, User]:
    """`setupServer` with the factor set up at its pending step, as a first install does."""
    settings.BRIEVIE_SETUP_TOKEN = SETUP_TOKEN
    settings.BRIEVIE_COMPOSE_INSTALL = True
    settings.BRIEVIE_HOSTNAME = "mijnnas.local"
    client = Client()
    body = {
        "setup_token": SETUP_TOKEN,
        "email": "beheer@example.nl",
        "password": "een-lang-wachtwoord-2026",
        "name": "Anna",
        "workspace_name": "Thuis",
        "workspace_kind": "home",
    }
    assert post_json(client, "/setup", body).status_code == 202
    set_up_in_session(client)
    session = UserSession.objects.get()
    assert (session.created_via, session.second_factor) == (UserSession.Via.SETUP, True)
    return client, User.objects.get()


def _phone_and_sheet(client: Client) -> list[int]:
    return [
        post_json(client, "/devices/pairing-codes").status_code,
        post_json(client, "/server/recovery-sheet").status_code,
    ]


def test_the_servers_own_setup_pairs_a_phone_and_shows_the_sheet_at_once(
    settings: Settings,
) -> None:
    # Re-review 2 R2-M6: no day's wait on a first install.
    client, _user = _set_up_server(settings)

    assert _phone_and_sheet(client) == [201, 200]


def test_the_setup_session_does_not_count_against_another_account(settings: Settings) -> None:
    from apps.workspaces.models import Membership, Workspace

    client, _user = _set_up_server(settings)
    member = UserFactory.create()
    Membership.objects.create(
        user=member, workspace=Workspace.objects.get(), role=Membership.Role.MEMBER
    )

    r = post_json(client, f"/users/{member.id}/password-reset")

    assert (r.status_code, r.json()["code"]) == (403, "second_factor_too_new")


def test_the_setup_exemption_ends_with_another_server_admin(settings: Settings) -> None:
    client, _user = _set_up_server(settings)
    admin()

    assert post_json(client, "/devices/pairing-codes").json()["code"] == "second_factor_too_new"
    assert post_json(client, "/server/recovery-sheet").json()["code"] == "second_factor_too_new"


def test_the_setup_exemption_needs_the_factor_within_the_hour(settings: Settings) -> None:
    client, user = _set_up_server(settings)
    User.objects.filter(pk=user.pk).update(created_at=user.created_at - timedelta(hours=2))

    assert post_json(client, "/devices/pairing-codes").json()["code"] == "second_factor_too_new"
    assert post_json(client, "/server/recovery-sheet").json()["code"] == "second_factor_too_new"


def test_the_setup_exemption_ends_with_a_factor_confirmed_later(settings: Settings) -> None:
    # A factor moved to a new phone in the setup session, or set up anew elsewhere.
    client, user = _set_up_server(settings)
    SecondFactor.objects.filter(user=user).update(
        confirmed_at=timezone.now() + timedelta(seconds=1)
    )

    assert post_json(client, "/devices/pairing-codes").json()["code"] == "second_factor_too_new"
    assert post_json(client, "/server/recovery-sheet").json()["code"] == "second_factor_too_new"


def test_the_setup_exemption_needs_the_setup_session(settings: Settings) -> None:
    client, user = _set_up_server(settings)
    UserSession.objects.filter(user=user).update(created_via=UserSession.Via.PASSWORD)

    assert post_json(client, "/devices/pairing-codes").json()["code"] == "second_factor_too_new"
    assert post_json(client, "/server/recovery-sheet").json()["code"] == "second_factor_too_new"


def test_a_user_out_validated_again_keeps_its_values() -> None:
    # Re-review 2 R2-M3: `PairOut` validates the made `UserOut` again, resolvers included.
    from apps.accounts.schemas import UserOut
    from apps.devices.schemas import PairOut

    user = in_grace_admin()
    made = UserOut.model_validate(user, from_attributes=True)
    assert made.second_factor_due is not None

    again = PairOut(device_id=uuid4(), token="t", user=made).user

    assert again.model_dump() == made.model_dump()


def test_clearing_an_admins_factor_stops_what_it_handed_out_since() -> None:
    # Re-review 2 R2-M4: a second account invited for the attacker stops with the factor.
    from apps.accounts.models import PasswordReset
    from apps.workspaces.models import Invitation

    rule_started(timezone.now() - timedelta(days=60))
    a, b, workspace = two_admin_household()

    def invitation(token: str) -> Invitation:
        return Invitation.objects.create(
            workspace=workspace,
            role="admin",
            token_hash=token * 64,
            expires_at=timezone.now() + timedelta(days=7),
            created_by=a,
            created_by_name=a.name,
        )

    older = invitation("a")
    Invitation.objects.filter(pk=older.pk).update(created_at=timezone.now() - timedelta(days=3))
    give_factor(a)
    newer = invitation("b")
    reset = PasswordReset.objects.create(
        user=UserFactory.create(),
        token_hash="c" * 64,
        expires_at=timezone.now() + timedelta(days=1),
        created_by=a,
        created_by_name=a.name,
    )
    client = signed_in_with_code(b, give_settled_factor(b))

    r = post_json(
        client,
        f"/users/{a.id}/second-factor/clear",
        {"password": TEST_PASSWORD, "revoke_devices": False},
    )

    assert r.status_code == 200, r.json()
    older.refresh_from_db()
    newer.refresh_from_db()
    reset.refresh_from_db()
    assert older.revoked_at is None
    assert newer.revoked_at is not None
    assert reset.revoked_at is not None


def test_the_pairing_answer_keeps_the_admins_values() -> None:
    # Re-review 3 M4: through the real endpoint, where Ninja validates the made `UserOut`
    # again. Without the resolvers' `isinstance(obj, UserOut)` the second pass reads
    # `is_active` off a `UserOut` and the due date is lost (or the answer is a 500).
    from apps.devices.services import create_pairing_code

    user = in_grace_admin()
    _, code = create_pairing_code(user)

    r = post_json(Client(), "/devices/pair", {"code": code, "device_name": "iPhone"})

    assert r.status_code == 201, r.json()
    paired = r.json()["user"]
    assert paired["second_factor_due"] is not None
    me = Client().get("/api/v1/me", headers={"Authorization": f"Bearer {r.json()['token']}"})
    assert paired["second_factor_due"] == me.json()["second_factor_due"]
    assert paired["is_server_admin"] is True


def _lock_order(queries: list[str], target: User) -> tuple[int, int]:
    """The index of the first lock of `target`'s invitations and of its user row."""

    def names_target(query: str) -> bool:
        return str(target.id) in query or target.id.hex in query

    invitation = next(
        i
        for i, q in enumerate(queries)
        if '"workspaces_invitation"' in q and "FOR UPDATE" in q and names_target(q)
    )
    user_row = next(
        i
        for i, q in enumerate(queries)
        if '"accounts_user"' in q and "FOR NO KEY UPDATE" in q and names_target(q)
    )
    return invitation, user_row


def test_clearing_takes_the_invitations_before_the_user_row() -> None:
    # Re-review 3 I1: the lock order of `apps.workspaces.members` (invitations before the
    # server admins and the user row), as an accept (invitation -> user) takes them.
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    rule_started(timezone.now() - timedelta(days=60))
    a, b, _workspace = two_admin_household()
    give_factor(a)
    client = signed_in_with_code(b, give_settled_factor(b))

    with CaptureQueriesContext(connection) as captured:
        r = post_json(
            client,
            f"/users/{a.id}/second-factor/clear",
            {"password": TEST_PASSWORD, "revoke_devices": False},
        )

    assert r.status_code == 200, r.json()
    invitation, user_row = _lock_order([q["sql"] for q in captured.captured_queries], a)
    assert invitation < user_row


def test_the_command_takes_the_invitations_before_the_user_row() -> None:
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    rule_started(timezone.now() - timedelta(days=60))
    target = admin()
    give_factor(target)

    with CaptureQueriesContext(connection) as captured:
        call_command("clear_second_factor", "--email", target.email, stdout=StringIO())

    invitation, user_row = _lock_order([q["sql"] for q in captured.captured_queries], target)
    assert invitation < user_row


# --- Helpers ----------------------------------------------------------------------------


def _request_with_session(user: User, *, second_factor: bool) -> HttpRequest:

    request = RequestFactory().post("/api/v1/server/recovery-sheet")
    SessionMiddleware(lambda r: HttpResponse()).process_request(request)
    request.session.save()
    request.user = user
    key = request.session.session_key
    assert key is not None
    UserSession.objects.create(
        user=user,
        session_key=key,
        method="password",
        last_used_at=timezone.now(),
        second_factor=second_factor,
    )
    return request
