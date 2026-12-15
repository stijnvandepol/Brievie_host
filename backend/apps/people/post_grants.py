"""Toegang tot je post: give, change and end a post grant (spec 2026-12-09 S 4, S 6, S 7).

A person gives a member sight of the post on their name, at a level, until an end. The
grant itself is an arm of the letter policy (`brievie_my_post_ids`), with its end as a
predicate, so this module never decides sight: it checks who may do what, writes the row
as the system and writes the audit row. Nothing here logs a name, a letter or a reason.

The giver is the person themselves (signed in, linked to the person), the receiver a member,
the level `see` (meekijken) or, since slice V (plan Task 12), `handle` (helpen). Private post
answers 422 `grant_level_unavailable` until the slice that allows it (ruling P10).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import IntegrityError, models, transaction
from django.http import HttpRequest
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.translation import gettext as _

from apps.accounts.models import AccountNotice, User
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common.errors import ApiError
from apps.documents import visibility
from apps.documents.models import Document
from apps.people.models import Person, PostGrant
from apps.tasks.assignment import release_unseeing_assignees
from apps.workspaces.context import system_actor
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.visibility_rules import person_category
from apps.workspaces.visibility_settings import (
    confirmation_required,
    confirmation_token,
    preview_outdated,
    snapshot,
)

# The day an end falls on, in the audit row, is a day in the Netherlands.
_ZONE = ZoneInfo("Europe/Amsterdam")
_LEVEL_RANK = {PostGrant.Level.SEE: 0, PostGrant.Level.HANDLE: 1}
# The longest end of a vervanger, from the moment of giving or renewing (B5).
SUBSTITUTE_LONGEST = timedelta(days=90)
# Ended by someone who may: the person, the receiver, an admin. The others are the system's.
_BY_PEOPLE = frozenset(
    {PostGrant.EndReason.PERSON, PostGrant.EndReason.GRANTEE, PostGrant.EndReason.ADMIN}
)


@dataclass(frozen=True)
class GrantPreview:
    """What the receiver gains (S 6, `previewPostGrant`): the categories of S 4.4, the
    letters on the person's name the giver sees (not private, private), and the token a
    confirmation sends back."""

    categories: list[str]
    letter_count: int
    private_count: int
    token: str


# What a person's delete takes with it from this table (the model label), once
# `end_for_person` ended the rows: ended grants, no use of the person.
CASCADE_LABEL = PostGrant._meta.label

# --- errors -----------------------------------------------------------------------------


def grant_not_found() -> ApiError:
    return ApiError(404, "grant_not_found", _("We kunnen deze toegang niet vinden."))


def _forbidden() -> ApiError:
    return ApiError(403, "forbidden", _("Je mag dit niet doen in deze werkruimte."))


def _level_unavailable() -> ApiError:
    return ApiError(422, "grant_level_unavailable", _("Dit kan nog niet."))


# --- checks -----------------------------------------------------------------------------


def _member_name(workspace_id: UUID, user_id: UUID) -> str:
    """A member as the log names them: their person's name, else the account's."""
    name = (
        Person.objects.filter(workspace_id=workspace_id, user_id=user_id)
        .values_list("display_name", flat=True)
        .first()
    )
    if name is not None:
        return str(name)
    return str(User.objects.filter(id=user_id).values_list("name", flat=True).first() or "")


def _until(ends_at: datetime | None) -> str:
    return "" if ends_at is None else timezone.localtime(ends_at, _ZONE).date().isoformat()


def _check_level(level: str, includes_private: bool) -> None:
    if level not in PostGrant.Level.values:
        raise ApiError(422, "validation_error", _("Kies meekijken of helpen."))
    # Private post waits for its slice (ruling P10); `handle` is here since slice V.
    if includes_private:
        raise _level_unavailable()


def _check_end(ends_at: datetime | None) -> None:
    """Between full members a grant may have no end (B5); an end lies in the future."""
    if ends_at is not None and ends_at <= timezone.now():
        raise ApiError(422, "validation_error", _("Kies een einddatum in de toekomst."))


def _check_preset(preset: str, ends_at: datetime | None) -> None:
    """A vervanger (`substitute`) has an end, at most 90 days from now, at giving and at
    every renewal (B5, plan Task 14): 422 `grant_end_required`, `grant_too_long`."""
    if preset not in ("", *PostGrant.Preset.values):
        raise ApiError(422, "validation_error", _("Kies meekijken, helpen of vervanger."))
    if preset != PostGrant.Preset.SUBSTITUTE:
        return
    if ends_at is None:
        raise ApiError(
            422, "grant_end_required", _("Kies een einddatum: een vervanging stopt altijd.")
        )
    if ends_at > timezone.now() + SUBSTITUTE_LONGEST:
        raise ApiError(
            422, "grant_too_long", _("Een vervanger kan hoogstens 90 dagen toegang krijgen.")
        )


def _check_substitute_level(preset: str, level: str) -> None:
    """A vervanger helps (spec 2026-12-09 S 4, the table: helpen): 422 `validation_error`
    for a vervanger at another level, at giving and at a change (review of PR #128, M1)."""
    if preset == PostGrant.Preset.SUBSTITUTE and level != PostGrant.Level.HANDLE:
        raise ApiError(422, "validation_error", _("Een vervanger helpt: kies Helpen als niveau."))


def _giver_person(workspace: Workspace, person: Person, actor: AuditActor) -> None:
    """Only the person gives access to the post on their own name (S 4.5). A department
    gets no grant: its members see its post already (409 `grant_on_department`)."""
    if person.workspace_id != workspace.id:
        raise ApiError(404, "person_not_found", _("We kunnen deze persoon niet vinden."))
    if person.kind == Person.Kind.DEPARTMENT:
        raise ApiError(
            409,
            "grant_on_department",
            _("Een afdeling geeft geen toegang. Wie in de afdeling zit, ziet de post al."),
        )
    if actor.user_id is None or person.user_id != actor.user_id:
        raise _forbidden()


def _receiver(workspace: Workspace, grantee: User, actor: AuditActor) -> None:
    if grantee.id == actor.user_id:
        raise ApiError(409, "cannot_grant_self", _("Je kunt jezelf geen toegang geven."))
    if not Membership.objects.filter(workspace=workspace, user=grantee).exists():
        raise ApiError(404, "member_not_found", _("We kunnen dit lid niet vinden."))


def _grant_exists(workspace_id: UUID, grantee: User) -> ApiError:
    return ApiError(
        409,
        "grant_exists",
        _("%(name)s heeft al toegang; wijzig die.")
        % {"name": _member_name(workspace_id, grantee.id)},
    )


# --- the preview ------------------------------------------------------------------------


def _change_key(**values: object) -> str:
    return json.dumps({"post_grant": values}, sort_keys=True, default=str)


def _give_key(
    person: Person,
    grantee: User,
    level: str,
    ends_at: datetime | None,
    includes_private: bool,
    preset: str = "",
) -> str:
    values: dict[str, object] = {
        "kind": "give",
        "person": person.id,
        "grantee": grantee.id,
        "level": level,
        "until": ends_at.isoformat() if ends_at else "",
        "private": includes_private,
    }
    # Only a preset changes the key: a token for a grant without one stays as it was.
    if preset:
        values["preset"] = preset
    return _change_key(**values)


def _change_grant_key(grant: PostGrant, level: str, ends_at: datetime | None) -> str:
    """The change and the state it starts from, so a token for an older state is outdated.
    A paused grant's renewal is its own change: a token from before the pause confirms
    nothing after it (P8)."""
    values: dict[str, object] = {
        "kind": "change",
        "grant": grant.id,
        "level_was": grant.level,
        "until_was": grant.ends_at.isoformat() if grant.ends_at else "",
        "level": level,
        "until": ends_at.isoformat() if ends_at else "",
    }
    # Only a pause changes the key: a token for an unpaused grant stays as it was.
    if grant.suspended_at is not None:
        values["paused_at"] = grant.suspended_at.isoformat()
    return _change_key(**values)


def _token(workspace: Workspace, actor: AuditActor, change: str) -> str:
    return confirmation_token(
        workspace_id=workspace.id, actor_id=actor.user_id, change=change, before=snapshot(workspace)
    )


def _require_confirmation(
    workspace: Workspace, actor: AuditActor, change: str, *, confirmed: bool, preview_token: str
) -> None:
    """409 `confirmation_required` without the confirmation; 409 `preview_outdated` when
    the token was not given for this change, by this person, in this state (R S 4.4)."""
    if not confirmed:
        raise confirmation_required()
    if not constant_time_compare(preview_token, _token(workspace, actor, change)):
        raise preview_outdated()


def _letter_counts(workspace: Workspace, person: Person, actor: AuditActor) -> tuple[int, int]:
    """The letters on the person's name that the giver sees (through the seam, as the
    giver): not private, and private. Never a count of letters the giver cannot read."""
    if actor.user_id is None:
        raise _forbidden()
    membership = Membership.objects.filter(workspace=workspace, user_id=actor.user_id).first()
    if membership is None:
        raise _forbidden()
    letters = visibility.visible_documents(membership).filter(addressee_ids__overlap=[person.id])
    counted = letters.aggregate(
        open=models.Count("id", filter=models.Q(visibility=Document.Visibility.WORKSPACE)),
        private=models.Count("id", filter=models.Q(visibility=Document.Visibility.RESTRICTED)),
    )
    return int(counted["open"] or 0), int(counted["private"] or 0)


def preview(
    *,
    workspace: Workspace,
    person: Person,
    grantee: User,
    level: str,
    ends_at: datetime | None,
    includes_private: bool,
    actor: AuditActor,
    preset: str = "",
) -> GrantPreview:
    """What `grantee` will see when the person gives this grant, and the token that
    confirms exactly this grant (`give`). Writes nothing. The same checks as `give`."""
    _check_level(level, includes_private)
    _check_end(ends_at)
    _check_preset(preset, ends_at)
    _check_substitute_level(preset, level)
    _giver_person(workspace, person, actor)
    _receiver(workspace, grantee, actor)
    letters, private = _letter_counts(workspace, person, actor)
    return GrantPreview(
        categories=[person_category(person.id)],
        letter_count=letters,
        private_count=private,
        token=_token(
            workspace, actor, _give_key(person, grantee, level, ends_at, includes_private, preset)
        ),
    )


def preview_change(
    grant: PostGrant, *, level: str, ends_at: datetime | None, actor: AuditActor
) -> GrantPreview:
    """The preview of a change that gives more (a later or no end, a higher level)."""
    workspace = grant.workspace
    _check_level(level, grant.includes_private)
    _check_end(ends_at)
    _check_preset(grant.preset, ends_at)
    _check_substitute_level(grant.preset, level)
    person = Person.objects.get(id=grant.person_id)
    _giver_person(workspace, person, actor)
    letters, private = _letter_counts(workspace, person, actor)
    return GrantPreview(
        categories=[person_category(person.id)],
        letter_count=letters,
        private_count=private,
        token=_token(workspace, actor, _change_grant_key(grant, level, ends_at)),
    )


# --- notices (spec 2026-12-09 S 7, plan Task 16) -----------------------------------------


def _is_member(workspace_id: UUID, user_id: UUID | None) -> bool:
    return (
        user_id is not None
        and Membership.objects.filter(workspace_id=workspace_id, user_id=user_id).exists()
    )


def _tell(
    grant: PostGrant,
    code: str,
    *,
    receiver: bool,
    person: bool,
    actor: AuditActor | None = None,
    until: str | None = None,
) -> None:
    """Leave the receiver (`receiver`) and the person's account (`person`) a content-free
    notice about `grant`, in its workspace: the receiver's names the person, the person's
    names the receiver. Never to whoever did it, nor to someone no longer a member. The
    actor is named only when it is neither side (an admin); an empty name is the system or
    one of the two, whom the sentence names already."""
    # Imported here: the notices import the account services, which import this app.
    from apps.accounts.notices import notify

    person_user = grant.person.user_id
    actor_id = actor.user_id if actor is not None else None
    named = actor.name if actor is not None and actor_id not in (None, grant.grantee_id) else ""
    if actor_id is not None and actor_id == person_user:
        named = ""
    shared = {"level": grant.level, "until": _until(grant.ends_at) if until is None else until}
    recipients: list[tuple[UUID, dict[str, str]]] = []
    if receiver:
        recipients.append((grant.grantee_id, {"person": grant.person.display_name, **shared}))
    if person and person_user is not None:
        member = _member_name(grant.workspace_id, grant.grantee_id)
        recipients.append((person_user, {"member": member, **shared}))
    for user_id, values in recipients:
        if user_id == actor_id or not _is_member(grant.workspace_id, user_id):
            continue
        user = User.objects.filter(id=user_id).first()
        if user is None:
            continue
        notify(user, code, actor_name=named, values=values, workspace_id=grant.workspace_id)


# --- give, change, end ------------------------------------------------------------------


def open_ends(workspace_id: UUID) -> dict[tuple[UUID, UUID], datetime | None]:
    """(receiver, person) to the end of each open, unpaused grant of the workspace, as the
    system. For words only ("Mama gaf toegang tot 12 januari"): sight is the arm's alone."""
    with system_actor():
        return {
            (grantee_id, person_id): ends_at
            for grantee_id, person_id, ends_at in PostGrant.objects.filter(
                workspace_id=workspace_id, ended_at__isnull=True, suspended_at__isnull=True
            ).values_list("grantee_id", "person_id", "ends_at")
        }


def active_for(person: Person) -> "models.QuerySet[PostGrant]":
    """The person's grants that give sight now (not ended, not suspended, no end or an end
    after now), as the current actor: the table's policy decides which rows they read."""
    now = timezone.now()
    return PostGrant.objects.filter(
        person=person, ended_at__isnull=True, suspended_at__isnull=True
    ).filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gt=now))


def give(
    *,
    workspace: Workspace,
    person: Person,
    grantee: User,
    level: str,
    ends_at: datetime | None,
    includes_private: bool,
    confirmed: bool,
    preview_token: str,
    actor: AuditActor,
    request: HttpRequest | None = None,
    preset: str = "",
) -> PostGrant:
    """The person gives `grantee` sight of the post on their name (S 4.5). Every gain is
    previewed and confirmed (409 `confirmation_required`, `preview_outdated`). 409
    `grant_exists` for an open grant to the same member ("wijzig die"). One audit row
    `post_grant_created` (the preset is no audit value: S 7's keys only). `request` is kept
    for the private-post slice (the password typed again, B6)."""
    del request  # Private post (B6) needs it; slice G refuses private post above.
    _check_level(level, includes_private)
    _check_end(ends_at)
    _check_preset(preset, ends_at)
    _check_substitute_level(preset, level)
    with transaction.atomic():
        _giver_person(workspace, person, actor)
        _receiver(workspace, grantee, actor)
        with system_actor():
            locked = Person.objects.select_for_update(no_key=True).get(id=person.id)
        # Asked again on the locked row: the person may have been unlinked from the giver
        # since the check above (re-review of PR #124, N1).
        if locked.user_id is None or locked.user_id != actor.user_id:
            raise _forbidden()
        with system_actor():
            # An open row whose end passed (no job ran yet) gives nothing: close it, so
            # it does not answer "heeft al toegang" (security review of PR #124, M4).
            _end_rows(
                PostGrant.objects.filter(
                    person=locked,
                    grantee=grantee,
                    ended_at__isnull=True,
                    ends_at__lte=timezone.now(),
                ),
                reason=PostGrant.EndReason.EXPIRED,
                actor=AuditActor.system(),
            )
            if PostGrant.objects.filter(
                person=locked, grantee=grantee, ended_at__isnull=True
            ).exists():
                raise _grant_exists(workspace.id, grantee)
        _require_confirmation(
            workspace,
            actor,
            _give_key(person, grantee, level, ends_at, includes_private, preset),
            confirmed=confirmed,
            preview_token=preview_token,
        )
        try:
            with transaction.atomic(), system_actor():
                grant = PostGrant.objects.create(
                    workspace=workspace,
                    person=locked,
                    grantee=grantee,
                    level=level,
                    includes_private=includes_private,
                    ends_at=ends_at,
                    granted_by_id=actor.user_id,
                    granted_by_name=actor.name,
                    origin=PostGrant.Origin.PERSON,
                    preset=preset,
                )
        except IntegrityError:
            raise _grant_exists(workspace.id, grantee) from None
        record(
            AuditCode.POST_GRANT_CREATED,
            actor=actor,
            target=AuditTarget(TargetKind.PERSON, locked.id, locked.display_name),
            workspace_id=workspace.id,
            values={
                "member": _member_name(workspace.id, grantee.id),
                "level": level,
                "until": _until(ends_at),
                "private": includes_private,
                "by": PostGrant.Origin.PERSON,
            },
        )
        _tell(
            grant,
            AccountNotice.Code.POST_GRANT_RECEIVED,
            receiver=True,
            person=False,
            actor=actor,
        )
    return grant


def find(workspace: Workspace, grant_id: UUID) -> PostGrant:
    """An open grant as the current actor may read it (the table's policy: the person,
    the receiver, an admin); 404 `grant_not_found` for any other, also an ended one and one
    whose end passed before the job recorded it (review of PR #126, M4 and M5: it is no
    stop and no change, but a new grant, which records the expiry first)."""
    grant = (
        PostGrant.objects.filter(workspace=workspace, id=grant_id, ended_at__isnull=True)
        .filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gt=timezone.now()))
        .select_related("workspace")
        .first()
    )
    if grant is None:
        raise grant_not_found()
    return grant


def _locked(grant: PostGrant) -> PostGrant:
    """The row locked for a change, as the system (a user cannot lock it: only the system
    writes grants). Ended meanwhile: not found."""
    with system_actor():
        locked = (
            PostGrant.objects.select_for_update(of=("self",))
            .select_related("workspace", "person")
            .filter(id=grant.id, ended_at__isnull=True)
            .first()
        )
    if locked is None:
        raise grant_not_found()
    return locked


def _gives_more(grant: PostGrant, level: str, ends_at: datetime | None) -> bool:
    # Renewing a paused grant gives sight back: a gain, whatever the level and end (P8).
    if grant.suspended_at is not None:
        return True
    if _LEVEL_RANK[PostGrant.Level(level)] > _LEVEL_RANK[PostGrant.Level(grant.level)]:
        return True
    if ends_at is None:
        return grant.ends_at is not None
    return grant.ends_at is not None and ends_at > grant.ends_at


def change(
    grant: PostGrant,
    *,
    level: str,
    ends_at: datetime | None,
    confirmed: bool,
    preview_token: str,
    actor: AuditActor,
) -> PostGrant:
    """The person changes the level or the end (S 6, `updatePostGrant`). A shorter end or
    a lower level needs no confirmation; a later end, no end or a higher level is a gain and
    needs the preview again, as does renewing a grant paused after a restore, which clears
    the pause (B13, P8; only the person renews). Nothing changed writes nothing. One audit row
    `post_grant_changed`; a lower level releases what the receiver may no longer do."""
    workspace = grant.workspace
    _check_level(level, grant.includes_private)
    _check_end(ends_at)
    with transaction.atomic():
        locked = _locked(grant)
        _giver_person(workspace, locked.person, actor)
        _check_substitute_level(locked.preset, level)
        # A vervanger's renewal is capped from now, as its giving was (B5).
        if ends_at != locked.ends_at:
            _check_preset(locked.preset, ends_at)
        if locked.level == level and locked.ends_at == ends_at and locked.suspended_at is None:
            return locked
        gives_more = _gives_more(locked, level, ends_at)
        if gives_more:
            _require_confirmation(
                workspace,
                actor,
                _change_grant_key(locked, level, ends_at),
                confirmed=confirmed,
                preview_token=preview_token,
            )
        lowered = _LEVEL_RANK[PostGrant.Level(level)] < _LEVEL_RANK[PostGrant.Level(locked.level)]
        # A renewal before the job wrote the pause's books writes them first.
        _record_suspension(locked)
        locked.level = level
        locked.ends_at = ends_at
        locked.suspended_at = None
        locked.suspended_reason = ""
        with system_actor():
            locked.save(
                update_fields=[
                    "level",
                    "ends_at",
                    "suspended_at",
                    "suspended_reason",
                    "suspension_recorded",
                    "updated_at",
                ]
            )
        record(
            AuditCode.POST_GRANT_CHANGED,
            actor=actor,
            target=AuditTarget(TargetKind.PERSON, locked.person_id, locked.person.display_name),
            workspace_id=workspace.id,
            values={
                "member": _member_name(workspace.id, locked.grantee_id),
                "level": level,
                "until": _until(ends_at),
            },
        )
        if lowered:
            release_unseeing_assignees(workspace_id=workspace.id)
        if gives_more:
            # The receiver gets more (a later or no end, a higher level): told as at giving.
            _tell(
                locked,
                AccountNotice.Code.POST_GRANT_RECEIVED,
                receiver=True,
                person=False,
                actor=actor,
            )
    return locked


def _may_end(grant: PostGrant, reason: str, actor: AuditActor) -> bool:
    if reason not in _BY_PEOPLE:
        return actor.user_id is None
    if reason == PostGrant.EndReason.PERSON:
        return actor.user_id is not None and grant.person.user_id == actor.user_id
    if reason == PostGrant.EndReason.GRANTEE:
        return actor.user_id is not None and grant.grantee_id == actor.user_id
    if actor.user_id is None:
        return False
    return Membership.objects.filter(
        workspace_id=grant.workspace_id, user_id=actor.user_id, role=Membership.Role.ADMIN
    ).exists()


def end_reason_for(grant: PostGrant, user_id: UUID) -> str:
    """Who `user_id` is to the grant, as an end reason: the person, the receiver or an
    admin (in that order); "" for nobody who may end it."""
    if grant.person.user_id == user_id:
        return PostGrant.EndReason.PERSON
    if grant.grantee_id == user_id:
        return PostGrant.EndReason.GRANTEE
    if Membership.objects.filter(
        workspace_id=grant.workspace_id, user_id=user_id, role=Membership.Role.ADMIN
    ).exists():
        return PostGrant.EndReason.ADMIN
    return ""


def end(grant: PostGrant, *, reason: str, actor: AuditActor) -> None:
    """End the grant now (S 4.8): by the person, the receiver ("Ik stop met helpen") or an
    admin, each with their own reason; the other reasons are the system's. Sight ends with
    the row (the arm reads `ended_at`); the receiver's assignments on letters they no longer
    read are released. One audit row `post_grant_ended`. 404 `grant_not_found` for anyone
    else, and for a grant that ended meanwhile."""
    if reason not in PostGrant.EndReason.values:
        raise ValueError(f"Not an end reason: {reason!r}")
    with transaction.atomic():
        locked = _locked(grant)
        if not _may_end(locked, reason, actor):
            raise grant_not_found()
        with system_actor():
            _end_rows(PostGrant.objects.filter(id=locked.id), reason=reason, actor=actor)
        # After `ended_at` is written: the release asks who still reads each letter.
        release_unseeing_assignees(workspace_id=locked.workspace_id)


def _end_rows(grants: "models.QuerySet[PostGrant]", *, reason: str, actor: AuditActor) -> int:
    """End these open grants now, as the caller decided (run as the system), one audit row
    `post_grant_ended` and the notices to both sides each. No release: the caller releases
    once. The number ended."""
    rows = list(
        grants.filter(ended_at__isnull=True)
        .select_for_update(of=("self",))
        .select_related("person")
        .order_by("id")
    )
    now = timezone.now()
    for grant in rows:
        # A pause the job had not written into the books yet comes first.
        _record_suspension(grant)
        grant.ended_at = now
        grant.end_reason = reason
        grant.save(update_fields=["ended_at", "end_reason", "suspension_recorded", "updated_at"])
        record(
            AuditCode.POST_GRANT_ENDED,
            actor=actor,
            target=AuditTarget(TargetKind.PERSON, grant.person_id, grant.person.display_name),
            workspace_id=grant.workspace_id,
            values={
                "member": _member_name(grant.workspace_id, grant.grantee_id),
                "reason": reason,
            },
        )
        # Both sides learn it; an expiry says so with its end date.
        _tell(
            grant,
            AccountNotice.Code.POST_GRANT_ENDED,
            receiver=True,
            person=True,
            actor=actor if actor.user_id is not None else None,
            until=_until(grant.ends_at) if reason == PostGrant.EndReason.EXPIRED else "",
        )
    return len(rows)


def end_for_member(workspace_id: UUID, user_id: UUID) -> int:
    """A member left or was removed (inside that transaction, after their person links
    went): their grants as receiver end (`member_removed`), and so do the grants they gave
    on a person no longer theirs (`person_unlinked`). As the system, audited; the caller
    releases. The SQL arm closed both already (I1); this keeps the books and makes sure a
    new invitation brings nothing back."""
    gave = models.Q(origin=PostGrant.Origin.PERSON, granted_by_id=user_id)
    with transaction.atomic(), system_actor():
        # Both sets locked at once, in id order, as the job locks its rows: two lock sets
        # taken one after the other could meet the job's crosswise (review of PR #126, M2).
        list(
            PostGrant.objects.filter(workspace_id=workspace_id, ended_at__isnull=True)
            .filter(models.Q(grantee_id=user_id) | gave)
            .select_for_update(of=("self",))
            .order_by("id")
            .values_list("id", flat=True)
        )
        ended = _end_rows(
            PostGrant.objects.filter(workspace_id=workspace_id, grantee_id=user_id),
            reason=PostGrant.EndReason.MEMBER_REMOVED,
            actor=AuditActor.system(),
        )
        return ended + _end_rows(
            PostGrant.objects.filter(
                workspace_id=workspace_id,
                origin=PostGrant.Origin.PERSON,
                granted_by_id=user_id,
            ).exclude(person__user_id=user_id),
            reason=PostGrant.EndReason.PERSON_UNLINKED,
            actor=AuditActor.system(),
        )


def end_for_link_change(workspace_id: UUID, person_id: UUID, user_id: UUID | None) -> int:
    """The person was linked to `user_id` (None: unlinked), inside that change: every open
    grant on the person that no longer holds ends, as the system, audited. A person's own
    grant holds only while the person is linked to its giver (`person_unlinked`); an
    admin's only while the person has no account, and none to the newly linked account
    (`person_activated`). The caller releases."""
    with transaction.atomic(), system_actor():
        grants = PostGrant.objects.filter(workspace_id=workspace_id, person_id=person_id)
        ended = _end_rows(
            grants.filter(origin=PostGrant.Origin.PERSON).exclude(granted_by_id=user_id)
            if user_id is not None
            else grants.filter(origin=PostGrant.Origin.PERSON),
            reason=PostGrant.EndReason.PERSON_UNLINKED,
            actor=AuditActor.system(),
        )
        if user_id is None:
            return ended
        return ended + _end_rows(
            grants.filter(models.Q(origin=PostGrant.Origin.ADMIN) | models.Q(grantee_id=user_id)),
            reason=PostGrant.EndReason.PERSON_ACTIVATED,
            actor=AuditActor.system(),
        )


def end_for_person(workspace_id: UUID, person_id: UUID) -> int:
    """The person is about to be deleted, inside that transaction: every open grant on
    them ends first (`person_deleted`), as the system with an audit row, so the delete's
    cascade never takes an open grant away unrecorded (spec 2026-12-09 S 4.8). The person
    is on no letter (only an unused person is deleted), so nobody's assignment rests on it."""
    with transaction.atomic(), system_actor():
        return _end_rows(
            PostGrant.objects.filter(workspace_id=workspace_id, person_id=person_id),
            reason=PostGrant.EndReason.PERSON_DELETED,
            actor=AuditActor.system(),
        )


def record_ended(now: datetime) -> int:
    """The bookkeeping of ended grants (spec 2026-12-09 S 4.8, plan Task 8), as the system:
    per workspace, in its own short transaction, every open grant whose end lies at or
    before `now` is ended (`expired`, one audit row each), the receiver's assignments on
    letters they no longer read are released and the receiver's running exports end (a
    finished one holds no grant letter and stays).
    Never decides sight: the arm closed each grant the second its end passed. Idempotent:
    an ended grant is not seen again. The number ended."""
    from apps.documents.member_export import remove_running_member_exports
    from apps.workspaces.context import SYSTEM, workspace_context

    ended = 0
    for workspace_id in Workspace.objects.order_by("id").values_list("id", flat=True):
        with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
            due = PostGrant.objects.filter(
                workspace_id=workspace_id, ended_at__isnull=True, ends_at__lte=now
            )
            receivers = sorted(set(due.values_list("grantee_id", flat=True)), key=str)
            if not receivers:
                continue
            ended += _end_rows(due, reason=PostGrant.EndReason.EXPIRED, actor=AuditActor.system())
            release_unseeing_assignees(workspace_id=workspace_id)
            for user_id in receivers:
                remove_running_member_exports(workspace_id, user_id)
    return ended


def _record_suspension(grant: PostGrant) -> bool:
    """Write the books of a pause the restore step set (ruling P4): one audit row
    `post_grant_suspended`, as the system, and `suspension_recorded` set on the instance
    (the caller saves it). Nothing when there is none to write. Whether it wrote one."""
    if grant.suspension_recorded:
        return False
    grant.suspension_recorded = True
    if grant.suspended_at is None:
        return False
    record(
        AuditCode.POST_GRANT_SUSPENDED,
        actor=AuditActor.system(),
        target=AuditTarget(TargetKind.PERSON, grant.person_id, grant.person.display_name),
        workspace_id=grant.workspace_id,
        values={
            "member": _member_name(grant.workspace_id, grant.grantee_id),
            "reason": grant.suspended_reason or PostGrant.SuspendedReason.RESTORE,
        },
    )
    return True


def record_suspended() -> int:
    """The books of the grants a restore paused (spec 2026-12-09 B13, plan Task 17), as the
    system: per workspace, in its own short transaction, every grant with
    `suspension_recorded = false` gets its audit row `post_grant_suspended` and, while it is
    still open, a notice to both sides; the receiver's assignments on letters they no longer
    read are released and their running exports end. Never decides sight: the arm closed the
    grant when the restore paused it. Idempotent. The number recorded."""
    from apps.documents.member_export import remove_running_member_exports
    from apps.workspaces.context import SYSTEM, workspace_context

    recorded = 0
    for workspace_id in Workspace.objects.order_by("id").values_list("id", flat=True):
        with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
            rows = list(
                PostGrant.objects.filter(workspace_id=workspace_id, suspension_recorded=False)
                .select_for_update(of=("self",))
                .select_related("person")
                .order_by("id")
            )
            if not rows:
                continue
            now = timezone.now()
            receivers: set[UUID] = set()
            for grant in rows:
                if _record_suspension(grant):
                    recorded += 1
                    receivers.add(grant.grantee_id)
                    # A grant that is over (its end passed) is told it ended, not asked to
                    # be confirmed again.
                    if grant.ended_at is None and (grant.ends_at is None or grant.ends_at > now):
                        _tell(
                            grant,
                            AccountNotice.Code.POST_GRANT_SUSPENDED,
                            receiver=True,
                            person=True,
                        )
                grant.save(update_fields=["suspension_recorded", "updated_at"])
            release_unseeing_assignees(workspace_id=workspace_id)
            for user_id in sorted(receivers, key=str):
                remove_running_member_exports(workspace_id, user_id)
    return recorded


@dataclass(frozen=True)
class Books:
    """What one round of the grants' books wrote: counts only."""

    paused: int
    ended: int
    told: int


def keep_books(now: datetime, *, tell_ending: bool) -> Books:
    """The books of the grants as the system: the pauses a restore left, the ends that
    passed and (`tell_ending`) the notices of an end within three days. A failure of the
    pauses' books does not hold up the ends' (review of PR #130, minor 5): those go first
    on their own (`record_ended` writes an unrecorded pause before the end), and the
    failure is raised afterwards, so the job still fails and runs again. Sight never waits
    for either: the arm reads the pause and the end itself."""
    failure: Exception | None = None
    paused = 0
    try:
        paused = record_suspended()
    except Exception as error:  # noqa: BLE001 - raised again below, after the ends
        failure = error
    ended = record_ended(now)
    told = send_ending_notices(now) if tell_ending else 0
    if failure is not None:
        raise failure
    return Books(paused=paused, ended=ended, told=told)


# Three days before an end date, both sides are told (spec 2026-12-09 S 4.8).
ENDING_NOTICE_BEFORE = timedelta(days=3)


def send_ending_notices(now: datetime) -> int:
    """Tell both sides of every open, unpaused grant whose end falls within three days of
    `now` that it stops then (`post_grant_ending`), as the system, once per grant and end
    date: a new end date sends a new one (plan Task 16). Per workspace in its own short
    transaction. The number of grants told."""
    from apps.workspaces.context import SYSTEM, workspace_context

    told = 0
    for workspace_id in Workspace.objects.order_by("id").values_list("id", flat=True):
        with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
            due = list(
                PostGrant.objects.filter(
                    workspace_id=workspace_id,
                    ended_at__isnull=True,
                    suspended_at__isnull=True,
                    ends_at__gt=now,
                    ends_at__lte=now + ENDING_NOTICE_BEFORE,
                )
                .filter(
                    models.Q(ending_notice_for__isnull=True)
                    | ~models.Q(ending_notice_for=models.F("ends_at"))
                )
                .select_for_update(of=("self",))
                .select_related("person")
                .order_by("id")
            )
            for grant in due:
                _tell(grant, AccountNotice.Code.POST_GRANT_ENDING, receiver=True, person=True)
                grant.ending_notice_for = grant.ends_at
                grant.save(update_fields=["ending_notice_for", "updated_at"])
            told += len(due)
    return told


# --- the API's side (spec 2026-12-09 S 6, plan Task 9) ------------------------------------


@dataclass(frozen=True)
class GrantView:
    """A grant as `listPostGrants` shows it."""

    id: UUID
    person_id: UUID
    person_name: str
    grantee_id: UUID
    grantee_name: str
    level: str
    includes_private: bool
    ends_at: datetime | None
    origin: str
    suspended: bool
    last_opened_at: datetime | None
    preset: str = ""


def _is_admin(membership: Membership) -> bool:
    return membership.role == Membership.Role.ADMIN


def _view(grant: PostGrant, viewer: Membership, *, as_admin: bool = True) -> GrantView:
    shows_opening = (as_admin and _is_admin(viewer)) or grant.person.user_id == viewer.user_id
    return GrantView(
        id=grant.id,
        person_id=grant.person_id,
        person_name=grant.person.display_name,
        grantee_id=grant.grantee_id,
        grantee_name=_member_name(grant.workspace_id, grant.grantee_id),
        level=grant.level,
        includes_private=grant.includes_private,
        ends_at=grant.ends_at,
        origin=grant.origin,
        suspended=grant.suspended_at is not None,
        last_opened_at=grant.last_opened_through_at if shows_opening else None,
        preset=grant.preset,
    )


def listing(membership: Membership, *, as_admin: bool = True) -> list[GrantView]:
    """`listPostGrants`: the open grants the caller may read, as the caller (the table's
    policy: given on their name, received, or all for an admin). A grant whose end passed
    is left out also before the job recorded it. By person, then receiver.

    `as_admin` False (a device token; security review of 0.9.0, K3): only the caller's own
    grants, given on their name or received, as for a member; the admin's view of everyone's
    grants and their "Laatst geopend" is the web's (administering people is session-only)."""
    now = timezone.now()
    grants = (
        PostGrant.objects.filter(workspace_id=membership.workspace_id, ended_at__isnull=True)
        .filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gt=now))
        .select_related("person")
        .order_by("person__display_name", "created_at", "id")
    )
    if not as_admin:
        grants = grants.filter(
            models.Q(grantee_id=membership.user_id) | models.Q(person__user_id=membership.user_id)
        )
    return [_view(grant, membership, as_admin=as_admin) for grant in grants]


def _person(workspace: Workspace, person_id: UUID | None) -> Person:
    person = (
        Person.objects.filter(workspace=workspace, id=person_id).first()
        if person_id is not None
        else None
    )
    if person is None:
        raise ApiError(404, "person_not_found", _("We kunnen deze persoon niet vinden."))
    return person


def _member(workspace: Workspace, user_id: UUID | None) -> User:
    user = (
        User.objects.filter(id=user_id, memberships__workspace=workspace).first()
        if user_id is not None
        else None
    )
    if user is None:
        raise ApiError(404, "member_not_found", _("We kunnen dit lid niet vinden."))
    return user


def preview_request(
    membership: Membership,
    *,
    grant_id: UUID | None,
    person_id: UUID | None,
    grantee_id: UUID | None,
    level: str,
    ends_at: datetime | None,
    includes_private: bool,
    actor: AuditActor,
    preset: str = "",
) -> GrantPreview:
    """`previewPostGrant`: a new grant (person and receiver) or a change of an open one
    (`grant_id`; renewing a paused grant is a change, ruling P8; its preset stays). Writes
    nothing."""
    workspace = membership.workspace
    if grant_id is not None:
        grant = find(workspace, grant_id)
        return preview_change(grant, level=level or grant.level, ends_at=ends_at, actor=actor)
    return preview(
        workspace=workspace,
        person=_person(workspace, person_id),
        grantee=_member(workspace, grantee_id),
        level=level,
        ends_at=ends_at,
        includes_private=includes_private,
        actor=actor,
        preset=preset,
    )


def create(
    membership: Membership,
    *,
    person_id: UUID,
    grantee_id: UUID,
    level: str,
    ends_at: datetime | None,
    includes_private: bool,
    confirmed: bool,
    preview_token: str,
    actor: AuditActor,
    request: HttpRequest | None = None,
    preset: str = "",
) -> GrantView:
    """`createPostGrant`: `give`, and the grant as the list shows it."""
    workspace = membership.workspace
    grant = give(
        workspace=workspace,
        person=_person(workspace, person_id),
        grantee=_member(workspace, grantee_id),
        level=level,
        ends_at=ends_at,
        includes_private=includes_private,
        confirmed=confirmed,
        preview_token=preview_token,
        actor=actor,
        request=request,
        preset=preset,
    )
    return _view(grant, membership)


def update(
    membership: Membership,
    grant_id: UUID,
    *,
    level: str,
    ends_at: datetime | None,
    keep_end: bool,
    confirmed: bool,
    preview_token: str,
    actor: AuditActor,
) -> GrantView:
    """`updatePostGrant`: an empty level keeps the level, `keep_end` the end (an end left
    out of the request is not "no end")."""
    grant = find(membership.workspace, grant_id)
    changed = change(
        grant,
        level=level or grant.level,
        ends_at=grant.ends_at if keep_end else ends_at,
        confirmed=confirmed,
        preview_token=preview_token,
        actor=actor,
    )
    return _view(changed, membership)


def end_request(
    membership: Membership, grant_id: UUID, *, actor: AuditActor, as_admin: bool = True
) -> None:
    """`endPostGrant`: the person, the receiver ("Ik stop met helpen") or an admin ends it,
    each with their own reason; 404 `grant_not_found` for anybody else. The person and the
    receiver also from the app (taking access away must be easy, spec 2026-12-09 S 6); an
    admin who is neither only with `as_admin`, from a web session (401
    `web_session_required`; security review of 0.9.0, K3)."""
    grant = find(membership.workspace, grant_id)
    reason = end_reason_for(grant, membership.user_id)
    if not reason:
        raise grant_not_found()
    if reason == PostGrant.EndReason.ADMIN and not as_admin:
        raise ApiError(
            401,
            "web_session_required",
            _("Toegang van een ander stop je als beheerder in de webinterface."),
        )
    end(grant, reason=reason, actor=actor)


def note_opening(document: Document, user_id: UUID) -> None:
    """The receiver opened `document`, which they see only through someone's grant (the
    caller asked `visibility.only_through_grant`): "Laatst geopend" of every open grant on a
    person of the letter to them moves to now (review of PR #126, I1). A private letter
    counts only for a grant that includes private post. As the system: one moment per
    grant, never which letter, no audit row."""
    now = timezone.now()
    grants = PostGrant.objects.filter(
        workspace_id=document.workspace_id,
        grantee_id=user_id,
        person_id__in=document.addressee_ids,
        ended_at__isnull=True,
        suspended_at__isnull=True,
    ).filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gt=now))
    if document.visibility == Document.Visibility.RESTRICTED:
        grants = grants.filter(includes_private=True)
    with system_actor():
        grants.update(last_opened_through_at=now)


def giving_accounts(document: Document, user_id: UUID) -> list[UUID]:
    """The accounts of `document`'s persons who gave `user_id` an open grant (not ended,
    not paused, the end not passed), read as the system. `tasks.assignment` asks it: a
    helper may give a task only to themselves or to such a person."""
    now = timezone.now()
    with system_actor():
        return [
            uid
            for uid in PostGrant.objects.filter(
                workspace_id=document.workspace_id,
                grantee_id=user_id,
                person_id__in=document.addressee_ids,
                level=PostGrant.Level.HANDLE,
                ended_at__isnull=True,
                suspended_at__isnull=True,
            )
            .filter(models.Q(ends_at__isnull=True) | models.Q(ends_at__gt=now))
            .values_list("person__user_id", flat=True)
            if uid is not None
        ]


def ever_granted(workspace_id: UUID, user_id: UUID, person_ids: Sequence[UUID]) -> bool:
    """Whether one of `person_ids` gave `user_id` a grant, open, paused or ended, as the
    system. Only to take something away (`visibility.scanned_as_helper`): a scanner who
    scanned as a helper is never made a reader of the person's private post."""
    if not person_ids:
        return False
    with system_actor():
        return PostGrant.objects.filter(
            workspace_id=workspace_id, grantee_id=user_id, person_id__in=list(person_ids)
        ).exists()
