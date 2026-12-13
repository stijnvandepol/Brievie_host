import unicodedata
from collections.abc import Sequence
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.http import HttpRequest
from django.utils.translation import gettext as _

from apps.accounts.authority import actor_reads_all_post
from apps.accounts.models import User
from apps.accounts.second_factor_policy import has_factor
from apps.accounts.sessions import session_passed_second_factor
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditTarget, actor_from_request, record
from apps.common.errors import ApiError
from apps.labels.presets import apply_preset
from apps.labels.services import create_extra_labels
from apps.people.models import DepartmentMember, Person
from apps.people.services import ensure_person_for_member
from apps.workspaces import access
from apps.workspaces.context import NOBODY, workspace_context
from apps.workspaces.keys import workspace_key
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.presets import apply_preset_settings
from apps.workspaces.schemas import MemberOut

# Advice, not law (spec S 9.1): home 5 years, organisation 7. For the owner's bookkeeper to check.
DEFAULT_RETENTION_YEARS: dict[str, int] = {"home": 5, "business": 7}


def _new_workspace(*, name: str, kind: str) -> Workspace:
    """The workspace row with its kind's values (`presets.apply_preset_settings`)."""
    if kind not in Workspace.Kind.values:
        raise ValueError(f"Unknown workspace kind: {kind!r}")
    workspace = Workspace(name=name, kind=kind)
    apply_preset_settings(workspace)
    # "Blijft liggen" is for an organisation (navigation spec S 6, B3).
    workspace.lingering_enabled = kind == Workspace.Kind.BUSINESS
    # The default retention of a new workspace (spec S 9.1, Besluit B1); an existing one has
    # none until an admin chooses. Not part of the kind's visibility values: a later switch of
    # the kind never rewrites it.
    workspace.retention_years = DEFAULT_RETENTION_YEARS[kind]
    workspace.save()
    return workspace


def create_workspace(
    *, name: str, kind: str, admin: User, extra_labels: Sequence[str] = ()
) -> Workspace:
    """The workspace with its admin, the kind's values (Thuis: everyone sees all post;
    Organisatie: own post, departments, R40), the start set of labels and `extra_labels`
    as own labels."""
    with transaction.atomic():
        workspace = _new_workspace(name=name, kind=kind)
        Membership.objects.create(user=admin, workspace=workspace, role=Membership.Role.ADMIN)
        with workspace_context(workspace.id, actor=admin.id):
            workspace_key(workspace.id)
            ensure_person_for_member(workspace=workspace, user=admin)
            apply_preset(workspace)
            create_extra_labels(workspace=workspace, names=extra_labels)
    return workspace


def create_workspace_without_admin(*, name: str, kind: str) -> Workspace:
    """A workspace whose first admin is still to be invited (`manage.py
    create_workspace` for an address without an account): the kind's values, the key and
    the start set; no member yet."""
    with transaction.atomic():
        workspace = _new_workspace(name=name, kind=kind)
        with workspace_context(workspace.id, actor=NOBODY):
            workspace_key(workspace.id)
            apply_preset(workspace)
    return workspace


# Control characters (new lines, tabs), format characters (zero-width, bidi controls, a
# byte-order mark) and the line and paragraph separators: they make a name look empty,
# reordered or split in the switcher, the log and an invitation.
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def clean_workspace_name(name: str) -> str:
    """A workspace name as typed in the web: no invisible character and no new line
    (422), runs of spaces as one space, not blank (422)."""
    if any(unicodedata.category(char) in _INVISIBLE_CATEGORIES for char in name):
        raise ValidationError(
            _("Gebruik in de naam geen onzichtbare tekens en geen nieuwe regel."),
            code="invalid",
        )
    cleaned = " ".join(name.split())
    if not cleaned:
        raise ValidationError(_("Geef de werkruimte een naam."), code="required")
    return cleaned


def create_workspace_as_server_admin(request: HttpRequest, *, name: str, kind: str) -> Membership:
    """`createWorkspace` (spec 2026-12-09 S 14 item 1, B12): the caller, a server admin,
    makes a workspace with the kind's values, its key and the start set, as setup and
    `manage.py create_workspace` do, and becomes its admin. With a second factor, only
    from a session that passed the code. The server-admin right is read under
    `lock_active_server_admins`, so a switch-off running at the same time comes first or
    after, never half. One server audit row `workspace_created` (`kind`)."""
    # Imported here: apps.accounts.services imports this module.
    from apps.accounts.services import lock_active_server_admins

    caller = request.user
    if not isinstance(caller, User):
        raise ApiError(403, "forbidden", _("Alleen een serverbeheerder mag dit doen."))
    if has_factor(caller) and not session_passed_second_factor(request):
        raise ApiError(
            403,
            "second_factor_session_required",
            _("Log opnieuw in met je code om dit te doen."),
        )
    name = clean_workspace_name(name)
    with transaction.atomic():
        admin = next((a for a in lock_active_server_admins() if a.id == caller.id), None)
        if admin is None:
            raise ApiError(403, "forbidden", _("Alleen een serverbeheerder mag dit doen."))
        # A retry after a time-out makes no second "Werk": the lock above runs two calls
        # of the same admin one after the other, so the second sees the first's workspace.
        if Workspace.objects.filter(memberships__user=admin, name__iexact=name).exists():
            raise ApiError(
                409,
                "workspace_name_taken",
                _("Je hebt al een werkruimte met deze naam. Kies een andere naam."),
            )
        workspace = create_workspace(name=name, kind=kind, admin=admin)
        record(
            AuditCode.WORKSPACE_CREATED,
            actor=actor_from_request(request),
            target=AuditTarget(TargetKind.WORKSPACE, workspace.id, workspace.name),
            values={"kind": kind},
        )
        return Membership.objects.select_related("workspace").get(user=admin, workspace=workspace)


def list_memberships(user: User) -> list[Membership]:
    return list(
        Membership.objects.filter(user=user)
        .select_related("workspace")
        .order_by("workspace__name", "workspace__id")
    )


def list_members(
    workspace: Workspace, *, viewer: User, user_id: UUID | None = None
) -> list[MemberOut]:
    """The workspace's members by name (only `user_id` when given), each with their linked
    person (needs the RLS context) and whether `viewer` may act on their account: the rule
    of `account_authority` (a server admin for anyone else; a workspace admin only for a
    member of this workspace alone who is no server admin, who reads no private post,
    while the viewer reads all post that is not private (S 4.19); nobody for their own
    account). The private-post readers in one query."""
    person_ids = dict(
        Person.objects.filter(workspace=workspace).exclude(user=None).values_list("user_id", "id")
    )
    departments: dict[UUID, list[UUID]] = {}
    for member_id, department_id in DepartmentMember.objects.filter(
        workspace=workspace
    ).values_list("user_id", "department_id"):
        departments.setdefault(member_id, []).append(department_id)
    rows = Membership.objects.filter(workspace=workspace)
    if user_id is not None:
        rows = rows.filter(user_id=user_id)
    memberships = list(rows.select_related("user").order_by("user__name", "user__id"))
    viewer_administers = viewer.is_active and (
        Membership.objects.filter(
            user=viewer, workspace=workspace, role=Membership.Role.ADMIN
        ).exists()
    )
    readers_of_private_post = (
        access.private_post_readers(workspace.id) if viewer_administers else set()
    )
    viewer_reads_all = actor_reads_all_post(workspace, actor_is_admin=viewer_administers)
    counts = dict(
        Membership.objects.filter(user_id__in=[m.user_id for m in memberships])
        .values("user_id")
        .annotate(total=Count("id"))
        .values_list("user_id", "total")
    )

    def may_manage(member: Membership) -> bool:
        target = member.user
        if target.id == viewer.id or not viewer.is_active:
            return False
        if viewer.is_server_admin:
            return True
        return bool(
            viewer_administers
            and counts.get(target.id) == 1
            and not target.is_server_admin
            and viewer_reads_all
            and target.id not in readers_of_private_post
        )

    return [
        MemberOut(
            user_id=m.user_id,
            name=m.user.name,
            role=m.role,
            person_id=person_ids.get(m.user_id),
            can_manage_account=may_manage(m),
            sorts_post=m.sorts_post,
            department_ids=sorted(departments.get(m.user_id, []), key=str),
        )
        for m in memberships
    ]
