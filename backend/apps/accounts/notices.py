"""Account notices: what somebody else did to your account, or a device paired with it,
shown until you dismiss it."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import transaction
from django.db.models import Q
from django.http import HttpRequest
from django.utils import formats, timezone
from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import AccountNotice, User, UserSession
from apps.accounts.services import current_user

Code = AccountNotice.Code

# Dates in a notice are days in the Netherlands, whatever the server's clock zone.
NOTICE_ZONE = ZoneInfo("Europe/Amsterdam")

MESSAGES: dict[str, Promise] = {
    Code.PASSWORD_RESET_CREATED: _(
        "%(name)s heeft op %(date)s een herstellink voor je wachtwoord gemaakt."
    ),
    # Fixed by the design (D 6.3).
    Code.PASSWORD_RESET_COMPLETED: _(
        "Je wachtwoord is op %(date)s opnieuw ingesteld door %(name)s."
    ),
    Code.PASSWORD_RESET_BY_COMMAND: _(
        "Je wachtwoord is op %(date)s opnieuw ingesteld op de server."
    ),
    Code.SESSIONS_ENDED: _("%(name)s heeft op %(date)s je sessies beëindigd."),
    Code.DEVICE_REVOKED: _(
        "%(name)s heeft op %(date)s je apparaat \u2018%(device)s\u2019 ingetrokken."
    ),
    Code.DEVICE_PAIRED: _(
        "Op %(date)s is het apparaat \u2018%(device)s\u2019 aan je account gekoppeld. Was jij "
        "dat niet? Trek het in bij Apparaten en wijzig je wachtwoord."
    ),
    Code.SERVER_ADMIN_GRANTED: _("Je bent op %(date)s serverbeheerder gemaakt op de server."),
    Code.SERVER_ADMIN_REVOKED: _(
        "Je bent op %(date)s geen serverbeheerder meer. Dat is op de server geregeld."
    ),
    Code.SECOND_FACTOR_CLEARED: _("%(name)s heeft op %(date)s je tweestapsverificatie gewist."),
    Code.SECOND_FACTOR_CLEARED_BY_COMMAND: _(
        "Je tweestapsverificatie is op %(date)s gewist op de server."
    ),
    # Fixed by the design (two-step sign-in, S 4 and S 5).
    Code.SECOND_FACTOR_LOCKED: _(
        "Iemand heeft op %(date)s met jouw wachtwoord geprobeerd in te loggen, maar had de "
        "code niet. Verander je wachtwoord als jij dat niet was."
    ),
    Code.SECOND_FACTOR_REQUIRED: _(
        "Zet tweestapsverificatie aan vóór %(until)s. Daarna kun je pas inloggen als je het "
        "hebt aangezet."
    ),
    Code.SECOND_FACTOR_SET_UP: _(
        "Op %(date)s is tweestapsverificatie voor je account ingesteld. Was jij dit niet? "
        "Laat je tweestapsverificatie dan meteen wissen, door een andere serverbeheerder of "
        "op de server, en kies een nieuw wachtwoord."
    ),
    Code.ADMIN_SECOND_FACTOR_SET_UP: _(
        "%(name)s heeft op %(date)s tweestapsverificatie ingesteld. Weet je niet zeker dat "
        "%(name)s dat zelf deed? Wis dan meteen de tweestapsverificatie van %(name)s en maak "
        "een herstellink, zodat %(name)s een nieuw wachtwoord kiest."
    ),
    Code.SECOND_FACTOR_RECOVERY_USED: _(
        "Op %(date)s is met een herstelcode op je account ingelogd. Je hebt nog %(count)s "
        "herstelcodes."
    ),
    Code.EMERGENCY_ACCESS_SWITCHED_ON: _(
        "%(name)s heeft op %(date)s noodtoegang voor de beheerder aangezet in %(workspace)s."
    ),
    Code.EMERGENCY_ACCESS_SWITCHED_OFF: _(
        "%(name)s heeft op %(date)s noodtoegang voor de beheerder uitgezet in %(workspace)s."
    ),
    Code.EMERGENCY_ACCESS_USED: _(
        "%(name)s heeft op %(date)s met noodtoegang %(count)s brieven van %(person)s "
        "geopend. De reden staat bij elke brief."
    ),
    Code.PRIVATE_WITHOUT_READERS: _(
        "Er is post die privé had moeten worden, maar niemand zou hem kunnen lezen. Hij is "
        "zichtbaar gebleven voor iedereen in %(workspace)s (document %(document_id)s)."
    ),
    Code.PRIVATE_WITHOUT_READERS_UNNAMED: _(
        "Er is post in %(workspace)s die privé had moeten worden, maar niemand zou hem "
        "kunnen lezen. Hij is zichtbaar gebleven voor wie hem mag zien."
    ),
    # The sentence of the category `all`; `CATEGORY_MESSAGES` has the others.
    Code.SIGHT_WIDENED: _(
        "Je kunt nu alle post zien die niet privé is. Dat heeft %(name)s op %(date)s ingesteld."
    ),
    Code.SIGHT_NARROWED: _("Je ziet de post van anderen niet meer."),
    Code.ADMINS_READ_ALL_ON: _(
        "De beheerders kunnen nu alle post lezen die niet privé is, ook de jouwe. Dat heeft "
        "%(name)s op %(date)s ingesteld."
    ),
    Code.SELF_GRANT: _("%(name)s heeft zichzelf toegang gegeven tot post zonder naam."),
    # Toegang tot je post: the first sentence of each `GRANT_MESSAGES` entry.
    Code.POST_GRANT_RECEIVED: _("Je kunt nu meekijken met de post van %(person)s."),
    Code.POST_GRANT_GIVEN: _("%(name)s laat %(member)s meekijken met je post."),
    Code.POST_GRANT_ENDING: _("Je toegang tot de post van %(person)s stopt op %(until)s."),
    Code.POST_GRANT_ENDED: _("Je toegang tot de post van %(person)s is gestopt."),
    Code.POST_GRANT_SUSPENDED: _(
        "Er is een back-up teruggezet. Daarom staat je toegang tot de post van %(person)s op "
        "pauze, tot %(person)s hem opnieuw bevestigt."
    ),
}

# Notices about sight say which kind of post (`category`, visibility_rules): one sentence
# per kind. A kind not listed here falls back to `MESSAGES`.
CATEGORY_MESSAGES: dict[str, dict[str, Promise]] = {
    Code.SIGHT_WIDENED: {
        "all": MESSAGES[Code.SIGHT_WIDENED],
        "all_as_admin": _(
            "Je kunt als beheerder nu alle post zien die niet privé is. Dat heeft %(name)s op "
            "%(date)s ingesteld."
        ),
        "department": _(
            "Je ziet nu ook de post van %(department)s. Dat heeft %(name)s op %(date)s ingesteld."
        ),
        "person": _(
            "Je ziet nu ook de post van %(person)s. Dat heeft %(name)s op %(date)s ingesteld."
        ),
        "unassigned": _(
            "Je ziet nu post zonder naam, om er een naam op te zetten. Dat heeft %(name)s op "
            "%(date)s ingesteld."
        ),
        # Toegang tot je post (spec 2026-12-09): a grant's own notices are its own codes;
        # this one is for a change of sight that brings a grant's post back.
        "grant": _("%(person)s gaf je toegang: je ziet nu ook die post."),
    },
    Code.SIGHT_NARROWED: {
        "all": MESSAGES[Code.SIGHT_NARROWED],
        "all_as_admin": _("Je leest als beheerder niet meer alle post."),
        "department": _("Je ziet de post van %(department)s niet meer."),
        "person": _("Je ziet de post van %(person)s niet meer."),
        "unassigned": _("Je ziet post zonder naam niet meer."),
        "grant": _("Je ziet de post van %(person)s niet meer. De toegang is gestopt."),
    },
    Code.SELF_GRANT: {
        "unassigned": MESSAGES[Code.SELF_GRANT],
        "department": _("%(name)s heeft zichzelf toegang gegeven tot de post van %(department)s."),
        "person": _("%(name)s heeft zichzelf toegang gegeven tot de post van %(person)s."),
    },
}


# Toegang tot je post (spec 2026-12-09 S 7): the sentence follows the level and whether
# there is an end, and the side it is for. The receiver's notice names the person
# (`person`), the person's names the receiver (`member`). An end by a third party (an admin)
# carries their name as the notice's actor; an expiry carries the end (`until`, an ISO date
# shown as "12 januari"); the system's other ends carry neither.
GRANT_MESSAGES: dict[str, dict[str, Promise]] = {
    Code.POST_GRANT_RECEIVED: {
        "see": MESSAGES[Code.POST_GRANT_RECEIVED],
        "see_until": _("Je kunt nu meekijken met de post van %(person)s, tot %(until)s."),
        "handle": _("Je kunt nu helpen met de post van %(person)s."),
        "handle_until": _("Je kunt nu helpen met de post van %(person)s, tot %(until)s."),
    },
    Code.POST_GRANT_GIVEN: {
        "see": MESSAGES[Code.POST_GRANT_GIVEN],
        "see_until": _("%(name)s laat %(member)s meekijken met je post, tot %(until)s."),
        "handle": _("%(name)s laat %(member)s helpen met je post."),
        "handle_until": _("%(name)s laat %(member)s helpen met je post, tot %(until)s."),
    },
    Code.POST_GRANT_ENDING: {
        "receiver": MESSAGES[Code.POST_GRANT_ENDING],
        "person": _("De toegang van %(member)s tot je post stopt op %(until)s."),
    },
    Code.POST_GRANT_ENDED: {
        "receiver": MESSAGES[Code.POST_GRANT_ENDED],
        "receiver_by": _("%(name)s heeft je toegang tot de post van %(person)s gestopt."),
        "receiver_expired": _(
            "Je toegang tot de post van %(person)s is gestopt: de einddatum is voorbij."
        ),
        "person": _("De toegang van %(member)s tot je post is gestopt."),
        "person_by": _("%(name)s heeft de toegang van %(member)s tot je post gestopt."),
        "person_expired": _(
            "De toegang van %(member)s tot je post is gestopt: de einddatum is voorbij."
        ),
    },
    Code.POST_GRANT_SUSPENDED: {
        "receiver": MESSAGES[Code.POST_GRANT_SUSPENDED],
        "person": _(
            "Er is een back-up teruggezet. Daarom staat de toegang van %(member)s tot je post "
            "op pauze. Had je die toegang gestopt nadat de back-up gemaakt was? Stop hem dan "
            "opnieuw op de pagina Wie kan mijn post zien. Anders kun je hem daar opnieuw "
            "bevestigen."
        ),
    },
}


def _grant_variant(code: str, values: Mapping[str, str]) -> str:
    """Which sentence of `GRANT_MESSAGES` a grant notice reads as."""
    if code in (Code.POST_GRANT_RECEIVED, Code.POST_GRANT_GIVEN):
        level = values["level"] or "see"
        return f"{level}_until" if values["until"] else level
    # The receiver's notice names the person, the person's names the member: read from the
    # key, as a member's name can be empty (review of PR #130, minor 3).
    side = "receiver" if "person" in values else "person"
    if code == Code.POST_GRANT_ENDED:
        if values["name"]:
            return f"{side}_by"
        if values["until"]:
            return f"{side}_expired"
    return side


def _grant_day(value: str) -> str:
    """A grant's end, kept as an ISO date, as "12 januari" in the reader's language."""
    try:
        day = date.fromisoformat(value)
    except ValueError:
        return value
    return formats.date_format(day, "j F")


# The values each notice may carry (S 4.14). A notice outlives the member's sight of a
# letter, so none holds letter content: a letter is named by its id, a person, department,
# workspace or device by its name (a directory, not post). `notify` refuses any other key.
NOTICE_VALUE_KEYS: Final[dict[str, frozenset[str]]] = {
    Code.PASSWORD_RESET_CREATED: frozenset(),
    Code.PASSWORD_RESET_COMPLETED: frozenset(),
    Code.PASSWORD_RESET_BY_COMMAND: frozenset(),
    Code.SESSIONS_ENDED: frozenset(),
    Code.DEVICE_REVOKED: frozenset({"device"}),
    Code.DEVICE_PAIRED: frozenset({"device"}),
    Code.SERVER_ADMIN_GRANTED: frozenset(),
    Code.SERVER_ADMIN_REVOKED: frozenset(),
    Code.SECOND_FACTOR_CLEARED: frozenset(),
    Code.SECOND_FACTOR_CLEARED_BY_COMMAND: frozenset(),
    Code.SECOND_FACTOR_LOCKED: frozenset(),
    # until: the last day of the grace period as an ISO date, shown as "4 december" (an
    # older notice holds the Dutch day itself).
    Code.SECOND_FACTOR_REQUIRED: frozenset({"until"}),
    # count: the recovery codes left; never a code.
    Code.SECOND_FACTOR_RECOVERY_USED: frozenset({"count"}),
    Code.SECOND_FACTOR_SET_UP: frozenset(),
    Code.ADMIN_SECOND_FACTOR_SET_UP: frozenset(),
    Code.EMERGENCY_ACCESS_SWITCHED_ON: frozenset({"workspace"}),
    Code.EMERGENCY_ACCESS_SWITCHED_OFF: frozenset({"workspace"}),
    Code.EMERGENCY_ACCESS_USED: frozenset({"count", "person"}),
    Code.PRIVATE_WITHOUT_READERS: frozenset({"workspace", "document_id"}),
    Code.PRIVATE_WITHOUT_READERS_UNNAMED: frozenset({"workspace"}),
    Code.SIGHT_WIDENED: frozenset({"category", "department", "person"}),
    Code.SIGHT_NARROWED: frozenset({"category", "department", "person"}),
    Code.ADMINS_READ_ALL_ON: frozenset(),
    Code.SELF_GRANT: frozenset({"category", "department", "person"}),
    # person: the giver's person; member: the receiver's name; level: see or handle;
    # until: the end as an ISO date, empty for none. Never a letter, sender or label.
    Code.POST_GRANT_RECEIVED: frozenset({"person", "member", "level", "until"}),
    Code.POST_GRANT_GIVEN: frozenset({"person", "member", "level", "until"}),
    Code.POST_GRANT_ENDING: frozenset({"person", "member", "level", "until"}),
    Code.POST_GRANT_ENDED: frozenset({"person", "member", "level", "until"}),
    Code.POST_GRANT_SUSPENDED: frozenset({"person", "member", "level", "until"}),
}


# The notices about one workspace (navigation spec S 8, B7): made with that workspace and
# shown only there. The others are about the account and shown everywhere.
WORKSPACE_CODES: Final = frozenset(
    {
        Code.EMERGENCY_ACCESS_SWITCHED_ON,
        Code.EMERGENCY_ACCESS_SWITCHED_OFF,
        Code.EMERGENCY_ACCESS_USED,
        Code.PRIVATE_WITHOUT_READERS,
        Code.PRIVATE_WITHOUT_READERS_UNNAMED,
        Code.SIGHT_WIDENED,
        Code.SIGHT_NARROWED,
        Code.ADMINS_READ_ALL_ON,
        Code.SELF_GRANT,
        Code.POST_GRANT_RECEIVED,
        Code.POST_GRANT_GIVEN,
        Code.POST_GRANT_ENDING,
        Code.POST_GRANT_ENDED,
        Code.POST_GRANT_SUSPENDED,
    }
)


class _Values(dict[str, str]):
    """A value a sentence names but the notice lacks reads as empty, never a crash."""

    def __missing__(self, key: str) -> str:
        return ""


@dataclass(frozen=True)
class NoticeView:
    id: UUID
    code: str
    message: str
    created_at: datetime
    can_dismiss: bool
    workspace_id: UUID | None


def notify(
    user: User,
    code: str,
    *,
    actor_name: str,
    values: Mapping[str, str] | None = None,
    workspace_id: UUID | None = None,
) -> None:
    """Leave `user` a notice that `actor_name` did `code` (values fill in the sentence).

    Only the value keys `NOTICE_VALUE_KEYS` allows for the code: never letter content. A
    code about a workspace (`WORKSPACE_CODES`) needs that workspace and an account code
    takes none, so no notice shows in the wrong place."""
    if code not in Code.values:
        raise ValueError(f"Unknown account notice code: {code!r}")
    unknown = sorted(set(values or {}) - NOTICE_VALUE_KEYS[code])
    if unknown:
        raise ValueError(f"Account notice {code!r} takes no value {', '.join(unknown)}")
    if (code in WORKSPACE_CODES) != (workspace_id is not None):
        raise ValueError(f"Account notice {code!r}: workspace {workspace_id!r} does not fit")
    with transaction.atomic():
        AccountNotice.objects.create(
            user=user,
            code=code,
            actor_name=actor_name,
            values=dict(values or {}),
            workspace_id=workspace_id,
        )


def notice_message(notice: AccountNotice) -> str:
    """The notice as a Dutch sentence, with the day as "3 mei"."""
    day = formats.date_format(timezone.localtime(notice.created_at, NOTICE_ZONE), "j F")
    values = _Values({str(k): str(v) for k, v in notice.values.items()})
    values.update(name=notice.actor_name, date=day)
    if notice.code in GRANT_MESSAGES:
        message = GRANT_MESSAGES[notice.code].get(
            _grant_variant(notice.code, values), MESSAGES[notice.code]
        )
        values["until"] = _grant_day(values["until"])
    elif notice.code == Code.SECOND_FACTOR_REQUIRED:
        # An ISO date since 0.9.9; an older notice keeps its Dutch day as it was written.
        message = MESSAGES[notice.code]
        values["until"] = _grant_day(values["until"])
    else:
        message = CATEGORY_MESSAGES.get(notice.code, {}).get(
            values["category"], MESSAGES[notice.code]
        )
    return str(message) % values


# How long the notice that a server admin's factor was set up stays, whoever is signed in
# (review I-B of PR #145): with one server admin it goes to the account itself, where
# somebody who set a factor up with only the password would otherwise dismiss it.
FACTOR_NOTICE_KEPT = timedelta(days=7)


def can_dismiss(notice: AccountNotice, session: UserSession | None) -> bool:
    """Whoever completed a reset cannot hide that it happened (D 21): a session that the
    reset itself started cannot dismiss the reset notice. Nobody dismisses
    `second_factor_set_up` in its first `FACTOR_NOTICE_KEPT`."""
    if notice.code == Code.SECOND_FACTOR_SET_UP:
        return timezone.now() - notice.created_at >= FACTOR_NOTICE_KEPT
    return not (
        notice.code == Code.PASSWORD_RESET_COMPLETED
        and session is not None
        and session.created_via == UserSession.Via.RESET
    )


def security_alert(user_id: UUID) -> str | None:
    """The newest `second_factor_set_up` notice of the account younger than
    `FACTOR_NOTICE_KEPT`, as a sentence (seen or not), for `getMe`: the account's paired
    phones read it too, and they belong to the real owner (review I-B)."""
    notice = (
        AccountNotice.objects.filter(
            user_id=user_id,
            code=Code.SECOND_FACTOR_SET_UP,
            created_at__gt=timezone.now() - FACTOR_NOTICE_KEPT,
        )
        .order_by("-created_at")
        .first()
    )
    return notice_message(notice) if notice is not None else None


def _current_session(request: HttpRequest) -> UserSession | None:
    return UserSession.objects.filter(session_key=request.session.session_key).first()


def unseen_notices(request: HttpRequest) -> list[NoticeView]:
    """The caller's notices not dismissed yet, oldest first: about the account, or about a
    workspace they are still a member of (one they left may name its people, security
    review of PR #44, point 4)."""
    user = current_user(request)
    session = _current_session(request)
    notices = (
        AccountNotice.objects.filter(user=user, seen_at=None)
        .filter(Q(workspace__isnull=True) | Q(workspace__memberships__user=user))
        .distinct()
        .order_by("created_at", "id")
    )
    return [
        NoticeView(
            id=notice.id,
            code=notice.code,
            message=notice_message(notice),
            created_at=notice.created_at,
            can_dismiss=can_dismiss(notice, session),
            workspace_id=notice.workspace_id,
        )
        for notice in notices
    ]


def settle_factor_reminder(user: User, *, now: datetime) -> None:
    """The account's factor is confirmed: an open reminder to turn it on
    (`second_factor_required`) is out of date, so it counts as seen (browser test of 0.9.8,
    B7: it stayed beside the notice that the factor was set up)."""
    with transaction.atomic():
        AccountNotice.objects.filter(
            user=user, code=Code.SECOND_FACTOR_REQUIRED, seen_at__isnull=True
        ).update(seen_at=now)


def mark_seen(request: HttpRequest, notice_ids: Sequence[UUID]) -> None:
    """Dismiss the caller's notices among `notice_ids` that this session may dismiss.

    Another user's notice, an unknown id or one this session may not dismiss is left as
    it is, without an error.
    """
    user = current_user(request)
    session = _current_session(request)
    with transaction.atomic():
        notices = AccountNotice.objects.select_for_update().filter(
            user=user, id__in=notice_ids, seen_at=None
        )
        dismissable = [n.id for n in notices if can_dismiss(n, session)]
        AccountNotice.objects.filter(id__in=dismissable).update(seen_at=timezone.now())
