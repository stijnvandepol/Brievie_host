"""Who has a second factor, and who must (two-step sign-in, S 5).

A second factor belongs to the account, which belongs to the whole server. A rule asks it
of an account: the server-wide `BRIEVIE_REQUIRE_SECOND_FACTOR` (`server_admins` or
`everyone`), and later a workspace's own switch (`_workspace_requirements`, plan Task 15).
The strictest wins: any rule that asks it makes it required.

From the moment a rule first asks it of an account (`second_factor_required_since`, kept
for good) the account has `BRIEVIE_SECOND_FACTOR_GRACE_DAYS` to add one; signing in during that time
works with a notice, after it only through setting one up. An account that has a factor
is never "in grace".

A server admin always needs one (`BRIEVIE_ADMINS_NEED_SECOND_FACTOR`, security audit
finding 2), whatever the server's rule says. The admin's grace ends 14 days after the later
of the rule's start on this server (`AdminFactorRuleStart`) and the moment the account
became a server admin (`User.server_admin_since`, also set again when another admin clears
its factor). During that grace a web session of the admin that did not pass a second step
can only set the factor up (`session_setup_only`); after it the sign-in leads straight to
setting it up, as for any rule. When both rules ask, the earlier end counts.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from apps.accounts.models import AdminFactorRuleStart, SecondFactor, User, UserSession
from apps.common.errors import ApiError


@dataclass(frozen=True)
class Requirement:
    required: bool
    by_server: bool
    # The names of the workspaces that ask it (none until plan Task 15).
    by_workspaces: tuple[str, ...]
    # The end of the grace period; None when not required or the account has a factor.
    grace_until: datetime | None


def has_factor(user: User) -> bool:
    """Whether the account has a confirmed second factor (an unfinished set-up is none)."""
    return SecondFactor.objects.filter(user_id=user.id, confirmed_at__isnull=False).exists()


def admin_rule_applies(user: User) -> bool:
    """Whether the server-admin rule asks `user` for a factor: it is an active server admin."""
    return bool(
        settings.BRIEVIE_ADMINS_NEED_SECOND_FACTOR and user.is_server_admin and user.is_active
    )


def _env_rule_requires(user: User) -> bool:
    rule: str = settings.BRIEVIE_REQUIRE_SECOND_FACTOR
    return rule == "everyone" or (rule == "server_admins" and user.is_server_admin)


def _server_requires(user: User) -> bool:
    return _env_rule_requires(user) or admin_rule_applies(user)


def admin_grace_until(
    *, rule_started_at: datetime, admin_since: datetime | None, days: int
) -> datetime:
    """The end of a server admin's grace period: `days` after the later of the rule's start
    on this server and the moment the account became a server admin (None: before the
    rule). Pure."""
    start = rule_started_at if admin_since is None else max(rule_started_at, admin_since)
    return start + timedelta(days=days)


def admin_rule_started_at(*, now: datetime) -> datetime:
    """When the server first ran with the server-admin rule (the migration writes it). A
    missing row (never on a migrated database) is written now, once."""
    found = AdminFactorRuleStart.objects.order_by("started_at").values_list(
        "started_at", flat=True
    )[:1]
    for started_at in found:
        return started_at
    with transaction.atomic():
        row, _created = AdminFactorRuleStart.objects.get_or_create(
            singleton=True, defaults={"started_at": now}
        )
    return row.started_at


def _admin_grace_until(user: User, *, now: datetime) -> datetime:
    return admin_grace_until(
        rule_started_at=admin_rule_started_at(now=now),
        admin_since=user.server_admin_since,
        days=settings.BRIEVIE_ADMIN_SECOND_FACTOR_GRACE_DAYS,
    )


def _workspace_requirements(user: User) -> tuple[str, ...]:
    """The workspaces of `user` that require a second factor: none yet (plan Task 15
    adds the per-workspace switch)."""
    return ()


def _grace() -> timedelta:
    return timedelta(days=settings.BRIEVIE_SECOND_FACTOR_GRACE_DAYS)


def requirement_for(user: User, *, now: datetime) -> Requirement:
    by_server = _server_requires(user)
    by_workspaces = _workspace_requirements(user)
    required = by_server or bool(by_workspaces)
    grace_until = None
    if required and not has_factor(user):
        # The strictest wins: the earliest end of the rules that ask it.
        ends: list[datetime] = []
        if _env_rule_requires(user) or by_workspaces:
            since = user.second_factor_required_since or now
            ends.append(since + _grace())
        if admin_rule_applies(user):
            ends.append(_admin_grace_until(user, now=now))
        grace_until = min(ends)
    return Requirement(
        required=required,
        by_server=by_server,
        by_workspaces=by_workspaces,
        grace_until=grace_until,
    )


def in_grace(requirement: Requirement, *, now: datetime) -> bool:
    """Required, no factor yet, and the grace period still runs."""
    return (
        requirement.required
        and requirement.grace_until is not None
        and now < requirement.grace_until
    )


def must_set_up_first(user: User, *, now: datetime) -> bool:
    """A rule asks a factor, the account has none, and the grace period is over: until it
    is set up on the web, nothing else lets the account in (not even a paired phone)."""
    requirement = requirement_for(user, now=now)
    return (
        requirement.required
        and requirement.grace_until is not None
        and now >= requirement.grace_until
    )


def note_required_since(user: User, *, now: datetime) -> None:
    """Start the grace period the first time a rule asks a factor of `user` (one atomic
    UPDATE, so two requests at once start it once). Never cleared: a rule that is missing
    for a while (a restore onto a new machine without it, a typo in `.env`) gives nobody a
    new grace period when it is back, and a factor cleared later gives none either."""
    if user.second_factor_required_since is not None:
        return
    if not (_env_rule_requires(user) or _workspace_requirements(user)):
        return
    with transaction.atomic():
        User.objects.filter(pk=user.pk, second_factor_required_since__isnull=True).update(
            second_factor_required_since=now
        )
        user.second_factor_required_since = (
            User.objects.filter(pk=user.pk)
            .values_list("second_factor_required_since", flat=True)
            .first()
        )


def session_setup_only(user: User, *, session_key: str | None) -> bool:
    """Whether this web session of `user` may only set up a second factor: the
    server-admin rule asks one, the account has none yet, and the session passed no second
    step (a sign-in through the organisation's identity provider did). Such a session
    exists only during the grace period; after it, nothing signs the admin in without the
    factor."""
    if not admin_rule_applies(user) or has_factor(user):
        return False
    if session_key is None:
        return True
    return not UserSession.objects.filter(
        session_key=session_key, user_id=user.id, second_factor=True
    ).exists()


def admin_second_factor_due(user: User, *, now: datetime) -> datetime | None:
    """For a server admin without a factor while the grace runs: its end (the date the
    banner and the notice name). None otherwise."""
    if not admin_rule_applies(user):
        return None
    requirement = requirement_for(user, now=now)
    if not in_grace(requirement, now=now):
        return None
    return requirement.grace_until


def start_admin_grace(user: User, *, now: datetime) -> None:
    """Start a server admin's 14 days again: on the grant, or when another admin clears
    its factor (never by the account itself). The caller holds the account's row and
    writes the log."""
    user.server_admin_since = now
    user.save(update_fields=["server_admin_since", "updated_at"])


def admin_factor_missing() -> ApiError:
    return ApiError(
        403,
        "second_factor_required",
        _("Zet eerst tweestapsverificatie aan. Als serverbeheerder heb je dat nodig."),
    )


# How old a server admin's factor must be before its master-key and take-over actions
# (the recovery sheet, a reset link for another account, clearing another's factor). With
# only the password somebody can set up a factor of their own; the day gives the real admin
# and the other server admins (each told by a notice) time to notice and clear it. Setting
# a factor up again or moving it to a new phone starts the day again (review C1 of PR #145).
ADMIN_FACTOR_MIN_AGE = timedelta(hours=24)
# The first admin's own factor, set up as a step of `setupServer`, counts for a phone and
# the recovery sheet without the day when it was confirmed this soon after the account was
# made (re-review 2 R2-M6 of PR #145).
FIRST_SETUP_WINDOW = timedelta(hours=1)

_MOMENT_ZONE = ZoneInfo("Europe/Amsterdam")

# For the OpenAPI descriptions of the actions `check_power_over` guards.
ADMIN_POWER_GUARD = (
    " Against another server admin the caller needs a factor confirmed at least 24 hours"
    " ago and a session that typed its code at sign-in or reauthenticate: 403"
    " second_factor_required, second_factor_too_new or second_factor_session_required."
)


def _first_setup_session(user: User, *, session_key: str | None, confirmed_at: datetime) -> bool:
    """Whether this is the session `setupServer` started for the server's first account,
    with the factor confirmed at its pending step: a fact only the setup records
    (`created_via` `setup`, made while no account existed and only with the setup token
    from the server's volume). Never derived from counts or ages alone (the first M-a fix
    failed open that way). Holds only while:

    - this session was started through the setup and passed its second step;
    - the account's current factor was confirmed before this session started (at the
      pending step) and within `FIRST_SETUP_WINDOW` of the account being made, so a
      factor replaced later, or in another session, does not count;
    - no other active server admin exists.
    """
    if session_key is None:
        return False
    started_at = (
        UserSession.objects.filter(
            session_key=session_key,
            user_id=user.id,
            created_via=UserSession.Via.SETUP,
            second_factor=True,
        )
        .values_list("created_at", flat=True)
        .first()
    )
    if started_at is None:
        return False
    if not (user.created_at <= confirmed_at <= started_at):
        return False
    if confirmed_at - user.created_at > FIRST_SETUP_WINDOW:
        return False
    return not (
        User.objects.filter(is_server_admin=True, is_active=True).exclude(pk=user.pk).exists()
    )


def check_admin_power(
    user: User,
    *,
    session_key: str | None,
    now: datetime | None = None,
    first_setup_counts: bool = False,
) -> None:
    """Before a server admin's action that reaches the master key or another account (the
    recovery sheet, a reset link, clearing a factor):

    - 403 `second_factor_required` without a confirmed factor;
    - 403 `second_factor_too_new` while the factor is younger than `ADMIN_FACTOR_MIN_AGE`
      (the sentence names from when it can);
    - 403 `second_factor_session_required` unless this session typed a code of that factor
      after it was confirmed, at sign-in or `reauthenticate`: setting it up or moving it
      to a new phone does not count.

    With `first_setup_counts` (a phone and the recovery sheet only, never an action on
    another account) the session of the server's own setup passes as well
    (`_first_setup_session`): whoever holds the setup token can read the sheet on the
    server anyway.
    """
    moment = now or timezone.now()
    confirmed_at = (
        SecondFactor.objects.filter(user_id=user.id, confirmed_at__isnull=False)
        .values_list("confirmed_at", flat=True)
        .first()
    )
    if confirmed_at is None:
        raise admin_factor_missing()
    if first_setup_counts and _first_setup_session(
        user, session_key=session_key, confirmed_at=confirmed_at
    ):
        return
    ready_at = confirmed_at + ADMIN_FACTOR_MIN_AGE
    if moment < ready_at:
        when = formats.date_format(timezone.localtime(ready_at, _MOMENT_ZONE), "j F H:i")
        raise ApiError(
            403,
            "second_factor_too_new",
            # Says why (browser test of 0.9.8, B5): the wait is a safety rule, not a fault.
            _(
                "Je tweestapsverificatie is nog geen dag oud. Dat is een veiligheidsregel: zo "
                "is er tijd om het te merken als iemand anders hem heeft ingesteld. Je kunt "
                "dit doen vanaf %(when)s. Log dan eerst opnieuw in met je code."
            )
            % {"when": when},
        )
    passed = (
        session_key is not None
        and UserSession.objects.filter(
            session_key=session_key,
            user_id=user.id,
            second_factor=True,
            code_passed_at__gte=confirmed_at,
        ).exists()
    )
    if not passed:
        raise ApiError(
            403,
            "second_factor_session_required",
            _("Log opnieuw in met je code om dit te doen."),
        )


def check_power_over(actor_id: UUID, target: User, *, session_key: str | None) -> None:
    """Before an action on another server admin's account or rights (ending its sessions,
    revoking its devices, removing it from a workspace or switching it off, changing its
    role): the same conditions as `check_admin_power` for the actor. Otherwise somebody
    with only one admin's password sets up a factor and at once locks the other admins
    out, who were to notice it (review I-A of PR #145). Nothing for the actor's own
    account, or for a target the server-admin rule does not apply to. Nothing either for
    an actor the rule does not apply to (a workspace admin who is no server admin): that
    one cannot switch an account off, and keeps the workspace rules it had (re-review 2
    R2-M1)."""
    if target.pk == actor_id or not admin_rule_applies(target):
        return
    actor = User.objects.filter(pk=actor_id).first()
    if actor is None or not admin_rule_applies(actor):
        return
    check_admin_power(actor, session_key=session_key)
