from uuid import UUID

from django.http import HttpRequest
from django.utils.translation import gettext as _
from ninja import Router, Status

from apps.accounts.auth import session_auth
from apps.audit.services import actor_from_request
from apps.common.errors import ApiError
from apps.common.schemas import AUTH_ERRORS, BODY_ERRORS, SESSION_WRITE_ERRORS, ErrorOut
from apps.people import post_grants, services
from apps.people.models import Person
from apps.people.schemas import (
    DepartmentMemberIn,
    DepartmentMemberUpdateIn,
    EmergencyAccessUseIn,
    EmergencyAccessUseOut,
    PersonAccountOut,
    PersonIn,
    PersonManagerIn,
    PersonMemberIn,
    PersonOut,
    PersonPrivatePostOut,
    PostGrantIn,
    PostGrantOut,
    PostGrantPreviewIn,
    PostGrantPreviewOut,
    PostGrantUpdateIn,
)
from apps.workspaces.deps import workspace_member
from apps.workspaces.models import Membership

router = Router(tags=["people"])

_PEOPLE = "/workspaces/{workspace_id}/people"
_PERSONS = "/workspaces/{workspace_id}/persons"
_PERSON = "/workspaces/{workspace_id}/persons/{person_id}"


@router.get(
    _PERSONS,
    response={200: list[PersonOut], 404: ErrorOut, **AUTH_ERRORS},
    operation_id="listPersons",
)
def list_persons(request: HttpRequest, workspace_id: UUID) -> list[Person]:
    membership = workspace_member(request, workspace_id)
    return services.list_persons(membership.workspace)


@router.get(
    _PEOPLE,
    response={200: list[PersonAccountOut], 404: ErrorOut, 422: ErrorOut, **AUTH_ERRORS},
    auth=session_auth,
    operation_id="listPeople",
    description=(
        "Web session only: a bearer token answers 401 not_authenticated. Mensen: every "
        "person (never a department) with the state of their account, active ones by name "
        "and archived ones last. `state` filters: inactive, invited, active or deactivated "
        "(empty: all). The account facts are filled for admins only; anybody else gets "
        "`state` active or inactive and may filter on those two only (422 "
        "validation_error otherwise)."
    ),
)
def list_people(
    request: HttpRequest, workspace_id: UUID, state: str = ""
) -> list[PersonAccountOut]:
    membership = workspace_member(request, workspace_id)
    return [
        PersonAccountOut(
            id=a.person.id,
            display_name=a.person.display_name,
            name_variants=list(a.person.name_variants),
            archived=a.person.archived_at is not None,
            document_count=a.document_count,
            state=str(a.state),
            user_id=a.person.user_id,
            role=a.role,
            sorts_post=a.sorts_post,
            department_ids=list(a.department_ids),
            email=a.email,
            last_sign_in_at=a.last_sign_in_at,
            last_app_use_at=a.last_app_use_at,
            deactivated_at=a.deactivated_at,
            invitation_id=a.invitation_id,
            invitation_role=a.invitation_role,
            invitation_expires_at=a.invitation_expires_at,
            invitation_expired=a.invitation_expired,
            can_manage_account=a.can_manage_account,
            managed_by_user_id=a.managed_by_user_id,
            activity_hidden=a.activity_hidden,
        )
        for a in services.list_people(membership.workspace, viewer=membership, state=state[:20])
    ]


@router.get(
    f"{_PERSON}/private-post",
    response={
        200: PersonPrivatePostOut,
        403: ErrorOut,
        404: ErrorOut,
        409: ErrorOut,
        **AUTH_ERRORS,
    },
    auth=session_auth,
    operation_id="getPersonHasPrivatePost",
    description=(
        "Web session only, admins (403 forbidden for others). Whether a private letter is on "
        "the name of a person with an active account, also one the admin cannot read: a yes "
        "or no, for the dialog that switches an account off. 404 person_not_found for a "
        "department; 409 person_has_no_account for a person without an active account."
    ),
)
def get_person_has_private_post(
    request: HttpRequest, workspace_id: UUID, person_id: UUID
) -> PersonPrivatePostOut:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return PersonPrivatePostOut(
        has_private_post=services.person_has_private_post(membership.workspace, person_id)
    )


@router.post(
    _PERSONS,
    response={201: PersonOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="createPerson",
    description='`kind` "department" makes a department: admins only (403 `forbidden`).',
)
def create_person(request: HttpRequest, workspace_id: UUID, payload: PersonIn) -> Status[Person]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    person = services.create_person(
        workspace=membership.workspace,
        display_name=payload.display_name,
        name_variants=payload.name_variants,
        archived=payload.archived,
        kind=payload.kind,
        actor_role=membership.role,
        actor=actor_from_request(request),
    )
    return Status(201, person)


def sent_fields(payload: PersonIn) -> set[str]:
    """The fields the client sent; a field it left out keeps the stored value on update."""
    return set(payload.model_fields_set)


@router.put(
    _PERSON,
    response={200: PersonOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="updatePerson",
    description=(
        "`name_variants` and `archived` left out keep the person's current value (a rename "
        "never archives, restores or clears the variants); sent, they replace it. A "
        "department or a person linked to an account: admins only (403 `forbidden`)."
    ),
)
def update_person(
    request: HttpRequest, workspace_id: UUID, person_id: UUID, payload: PersonIn
) -> Person:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    sent = sent_fields(payload)
    return services.update_person(
        workspace=membership.workspace,
        person_id=person_id,
        display_name=payload.display_name,
        name_variants=payload.name_variants if "name_variants" in sent else None,
        archived=payload.archived if "archived" in sent else None,
        actor_role=membership.role,
        actor=actor_from_request(request),
    )


@router.delete(
    _PERSON,
    response={204: None, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS},
    operation_id="deletePerson",
    description=(
        "Admins only (403 `forbidden` for others): `person_in_use` also counts letters the "
        "caller cannot see, so only an admin learns that a person is in use."
    ),
)
def delete_person(request: HttpRequest, workspace_id: UUID, person_id: UUID) -> Status[None]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    services.delete_person(
        workspace=membership.workspace,
        person_id=person_id,
        actor=actor_from_request(request),
        viewer=membership,
    )
    return Status(204, None)


@router.put(
    f"{_PERSON}/member",
    response={200: PersonOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    auth=session_auth,
    description=(
        "Web session only: a bearer token answers 401 not_authenticated. Link the person "
        "to a member of the workspace (`user_id`; administrators only), or unlink it "
        "(null). A linked person is unlinked only by its own member (409 `cannot_unlink` "
        "for anybody else); 409 `cannot_grant_self` for an admin linking themselves to a "
        "person with private post; 409 `is_a_department`; 409 `member_person_never_to_ai` (told "
        "to administrators only) when the member's own unused person, which would make way, "
        'stands on "Nooit naar AI". A link by which somebody gains sight '
        "needs `confirmed` and the preview's token (409 `confirmation_required`, "
        "`preview_outdated`; see `previewVisibilityChange`)."
    ),
    operation_id="linkPersonToMember",
)
def link_person_to_member(
    request: HttpRequest, workspace_id: UUID, person_id: UUID, payload: PersonMemberIn
) -> Person:
    membership = workspace_member(request, workspace_id)
    return services.link_member(
        workspace=membership.workspace,
        person_id=person_id,
        user_id=payload.user_id,
        actor=actor_from_request(request),
        actor_role=membership.role,
        confirmed=payload.confirmed,
        preview_token=payload.preview_token,
    )


@router.put(
    f"{_PERSON}/manager",
    response={200: PersonOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    auth=session_auth,
    operation_id="setPersonManager",
    description=(
        'Web session only, admins. "Beheerd door": a member (`user_id`) reads the post of '
        "a person without an active account as their own, and that post no longer goes to "
        "whoever sorts post; null ends it. 409 `is_a_department`, `person_has_account`, "
        "`cannot_grant_self` (an admin naming themselves while private post is on the "
        "person), `private_post_acknowledgement_required` (private post on the person: send "
        "`private_post_acknowledged`); 404 `member_not_found`. A gain needs `confirmed` "
        "and the token of "
        "`previewVisibilityChange` with member_change `manage` (409 "
        "`confirmation_required`, `preview_outdated`). Accepting an invitation for the "
        "person, or the manager leaving the workspace, ends it."
    ),
)
def set_person_manager(
    request: HttpRequest, workspace_id: UUID, person_id: UUID, payload: PersonManagerIn
) -> Person:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return services.set_manager(
        workspace=membership.workspace,
        person_id=person_id,
        user_id=payload.user_id,
        actor=actor_from_request(request),
        confirmed=payload.confirmed,
        preview_token=payload.preview_token,
        private_post_acknowledged=payload.private_post_acknowledged,
    )


_MEMBERS = f"{_PERSON}/members"
_DEPARTMENT_WRITE = {
    200: PersonOut,
    404: ErrorOut,
    409: ErrorOut,
    **SESSION_WRITE_ERRORS,
    **BODY_ERRORS,
}


@router.post(
    _MEMBERS,
    response=_DEPARTMENT_WRITE,
    auth=session_auth,
    operation_id="addDepartmentMember",
    description=(
        "Web session only. Admins put a member in a department (a grant). 409 "
        "`not_a_department`, 409 `cannot_grant_self` (an admin adding themselves where "
        "there is private post). A member already in it: 200, unchanged. When the member gains "
        'sight (departments on, "Iedereen ziet alle post" off): 409 '
        "`confirmation_required` without `confirmed`, 409 `preview_outdated` for an old "
        "preview's token."
    ),
)
def add_department_member(
    request: HttpRequest, workspace_id: UUID, person_id: UUID, payload: DepartmentMemberIn
) -> Person:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return services.add_department_member(
        workspace=membership.workspace,
        person_id=person_id,
        user_id=payload.user_id,
        is_lead=payload.is_lead,
        actor=actor_from_request(request),
        confirmed=payload.confirmed,
        preview_token=payload.preview_token,
    )


@router.put(
    f"{_MEMBERS}/{{user_id}}",
    response=_DEPARTMENT_WRITE,
    auth=session_auth,
    operation_id="updateDepartmentMember",
    description="Web session only. Admins make a department member its lead, or not.",
)
def update_department_member(
    request: HttpRequest,
    workspace_id: UUID,
    person_id: UUID,
    user_id: UUID,
    payload: DepartmentMemberUpdateIn,
) -> Person:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return services.update_department_member(
        workspace=membership.workspace,
        person_id=person_id,
        user_id=user_id,
        is_lead=payload.is_lead,
        actor=actor_from_request(request),
    )


@router.delete(
    f"{_MEMBERS}/{{user_id}}",
    response={200: PersonOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS},
    auth=session_auth,
    operation_id="removeDepartmentMember",
    description="Web session only. Admins take a member out of a department.",
)
def remove_department_member(
    request: HttpRequest, workspace_id: UUID, person_id: UUID, user_id: UUID
) -> Person:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return services.remove_department_member(
        workspace=membership.workspace,
        person_id=person_id,
        user_id=user_id,
        actor=actor_from_request(request),
    )


@router.post(
    f"{_PERSON}/emergency-access",
    response={
        200: EmergencyAccessUseOut,
        404: ErrorOut,
        409: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    operation_id="openEmergencyAccess",
    description=(
        "Web session only, admins. Opens for one hour, read-only, every letter on the name of"
        " this person or department that the admin cannot see, with a reason of 10 to 200"
        " characters: a history line on each, an audit row, a notice to the person or the"
        " department's members. 409 `emergency_access_off` when the workspace has it off."
    ),
)
def open_emergency_access(
    request: HttpRequest, workspace_id: UUID, person_id: UUID, payload: EmergencyAccessUseIn
) -> EmergencyAccessUseOut:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    result = services.open_emergency_access(
        workspace=membership.workspace,
        person_id=person_id,
        reason=payload.reason,
        actor=actor_from_request(request),
    )
    return EmergencyAccessUseOut(opened_count=result.opened_count, expires_at=result.expires_at)


# --- toegang tot je post (spec 2026-12-09 S 6) --------------------------------------------

_GRANTS = "/workspaces/{workspace_id}/post-grants"
_GRANT = "/workspaces/{workspace_id}/post-grants/{grant_id}"


def _from_the_web(request: HttpRequest) -> bool:
    """Whether the caller came with a web session, not a device token: administering other
    people's grants is the web's (CLAUDE.md; security review of 0.9.0, K3)."""
    return getattr(request, "device", None) is None


def _grant_out(view: post_grants.GrantView) -> PostGrantOut:
    return PostGrantOut(
        id=view.id,
        person_id=view.person_id,
        person_name=view.person_name,
        grantee_id=view.grantee_id,
        grantee_name=view.grantee_name,
        level=view.level,
        includes_private=view.includes_private,
        ends_at=view.ends_at,
        origin=view.origin,
        suspended=view.suspended,
        last_opened_at=view.last_opened_at,
        preset=view.preset,
    )


@router.get(
    _GRANTS,
    response={200: list[PostGrantOut], 404: ErrorOut, **AUTH_ERRORS},
    operation_id="listPostGrants",
    description=(
        '"Toegang tot je post": the open grants the caller may see: given on their name, '
        "received, and every grant for an admin (never the letters a grant opens). A grant "
        "whose end passed is left out at once. `last_opened_at` (the receiver's latest opening "
        "of a letter seen only through this grant) is filled for the person and "
        "admins only. With a device token an admin gets only their own grants, as a member "
        "(everyone's grants are the web's)."
    ),
)
def list_post_grants(request: HttpRequest, workspace_id: UUID) -> list[PostGrantOut]:
    membership = workspace_member(request, workspace_id)
    views = post_grants.listing(membership, as_admin=_from_the_web(request))
    return [_grant_out(view) for view in views]


@router.post(
    f"{_GRANTS}/preview",
    response={
        200: PostGrantPreviewOut,
        403: ErrorOut,
        404: ErrorOut,
        409: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    operation_id="previewPostGrant",
    description=(
        "Web session only: a bearer token answers 401 not_authenticated. What the receiver "
        "would see: for a new grant `person_id` and `grantee_id`, for a change of an open "
        "grant `grant_id` (renewing a paused grant too). The person gives access to their "
        "own post only (403 `forbidden`); 409 `cannot_grant_self`, `grant_on_department`; "
        "404 `person_not_found`, `member_not_found`, `grant_not_found`; 422 "
        "`grant_level_unavailable` (private post comes later), `validation_error` "
        "(an end in the past, an unknown preset), `grant_end_required` and `grant_too_long` "
        "(`preset` substitute, a vervanger: an end at most 90 days from now). Writes "
        "nothing."
    ),
)
def preview_post_grant(
    request: HttpRequest, workspace_id: UUID, payload: PostGrantPreviewIn
) -> PostGrantPreviewOut:
    membership = workspace_member(request, workspace_id)
    result = post_grants.preview_request(
        membership,
        grant_id=payload.grant_id,
        person_id=payload.person_id,
        grantee_id=payload.grantee_id,
        level=payload.level,
        ends_at=payload.ends_at,
        includes_private=payload.includes_private,
        actor=actor_from_request(request),
        preset=payload.preset,
    )
    return PostGrantPreviewOut(
        categories=result.categories,
        letter_count=result.letter_count,
        private_count=result.private_count,
        preview_token=result.token,
    )


@router.post(
    _GRANTS,
    response={
        201: PostGrantOut,
        403: ErrorOut,
        404: ErrorOut,
        409: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    operation_id="createPostGrant",
    description=(
        "Web session only. The person gives a member sight of the post on their name, "
        "read-only (`see`) or helping (`handle`). Needs `confirmed` and the token of "
        "`previewPostGrant` (409 `confirmation_required`, `preview_outdated`); 409 "
        "`grant_exists` for an open grant to the same member; the errors of "
        "`previewPostGrant`. One audit row."
    ),
)
def create_post_grant(
    request: HttpRequest, workspace_id: UUID, payload: PostGrantIn
) -> Status[PostGrantOut]:
    membership = workspace_member(request, workspace_id)
    view = post_grants.create(
        membership,
        person_id=payload.person_id,
        grantee_id=payload.grantee_id,
        level=payload.level,
        ends_at=payload.ends_at,
        includes_private=payload.includes_private,
        confirmed=payload.confirmed,
        preview_token=payload.preview_token,
        actor=actor_from_request(request),
        request=request,
        preset=payload.preset,
    )
    return Status(201, _grant_out(view))


@router.patch(
    _GRANT,
    response={
        200: PostGrantOut,
        403: ErrorOut,
        404: ErrorOut,
        409: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    operation_id="updatePostGrant",
    description=(
        "Web session only, the person. An empty `level` keeps the level; `ends_at` left out "
        "or null keeps the end, `no_end` true removes it (422 `validation_error` with both). "
        "A vervanger (`preset` substitute) keeps an end of at most 90 days from now (422 "
        "`grant_end_required`, `grant_too_long`). A shorter end or a lower level needs no "
        "confirmation; a later end, no end or a higher level needs the token of "
        "`previewPostGrant` with `grant_id` (409 `confirmation_required`, "
        "`preview_outdated`), and so does every change of a grant paused after a restore "
        "(`suspended`): a confirmed change brings it back. 404 `grant_not_found`."
    ),
)
def update_post_grant(
    request: HttpRequest, workspace_id: UUID, grant_id: UUID, payload: PostGrantUpdateIn
) -> PostGrantOut:
    membership = workspace_member(request, workspace_id)
    if payload.no_end and payload.ends_at is not None:
        raise ApiError(422, "validation_error", _("Kies een einddatum of geen einddatum."))
    view = post_grants.update(
        membership,
        grant_id,
        level=payload.level,
        ends_at=payload.ends_at,
        keep_end=payload.ends_at is None and not payload.no_end,
        confirmed=payload.confirmed,
        preview_token=payload.preview_token,
        actor=actor_from_request(request),
    )
    return _grant_out(view)


@router.post(
    f"{_GRANT}/end",
    response={204: None, 404: ErrorOut, **SESSION_WRITE_ERRORS},
    operation_id="endPostGrant",
    description=(
        'From the web or the app: the person, the receiver ("Ik stop met helpen") or an '
        "admin ends the grant now; an admin who is neither only from a web session (401 "
        "`web_session_required` for a device token). 404 `grant_not_found` for anybody else "
        "and for an ended grant. One audit row."
    ),
)
def end_post_grant(request: HttpRequest, workspace_id: UUID, grant_id: UUID) -> Status[None]:
    membership = workspace_member(request, workspace_id)
    post_grants.end_request(
        membership,
        grant_id,
        actor=actor_from_request(request),
        as_admin=_from_the_web(request),
    )
    return Status(204, None)
