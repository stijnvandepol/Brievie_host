from uuid import UUID

from django.http import HttpRequest
from django.utils.translation import gettext as _
from ninja import Router, Status

from apps.audit.services import actor_from_request
from apps.common.errors import ApiError
from apps.common.schemas import AUTH_ERRORS, BODY_ERRORS, SESSION_WRITE_ERRORS, ErrorOut
from apps.labels import presets, services
from apps.labels.models import Label
from apps.labels.schemas import LabelIn, LabelOut, LabelUpdateIn
from apps.workspaces.deps import workspace_member
from apps.workspaces.models import Membership

router = Router(tags=["labels"])

_LABELS = "/workspaces/{workspace_id}/labels"
_LABEL = "/workspaces/{workspace_id}/labels/{label_id}"


def _retention_needs_the_web(request: HttpRequest, *, changes: bool) -> None:
    """A label's retention term is set only from a web session, as the workspace's default
    (`updateRetentionSettings`, session-only): a device token gets 401 (security review of
    0.9.0, K5). Name, colour and department stay open to the app."""
    if changes and getattr(request, "device", None) is not None:
        raise ApiError(
            401,
            "web_session_required",
            _("De bewaartermijn van een label stel je in de webinterface in."),
        )


@router.get(
    _LABELS,
    response={200: list[LabelOut], 404: ErrorOut, **AUTH_ERRORS},
    operation_id="listLabels",
)
def list_labels(request: HttpRequest, workspace_id: UUID) -> list[Label]:
    membership = workspace_member(request, workspace_id)
    return services.list_labels(membership.workspace, offered_to=membership)


@router.post(
    _LABELS,
    response={201: LabelOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="createLabel",
    description=(
        "`retention_years` only from a web session (401 `web_session_required` for a device token)."
    ),
)
def create_label(request: HttpRequest, workspace_id: UUID, payload: LabelIn) -> Status[Label]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    _retention_needs_the_web(request, changes=payload.retention_years is not None)
    label = services.create_label(
        workspace=membership.workspace,
        name=payload.name,
        color=payload.color,
        department_id=payload.department_id,
        retention_years=payload.retention_years,
        never_to_ai=bool(payload.never_to_ai),
        audit_actor=actor_from_request(request),
        actor=membership,
    )
    return Status(201, label)


@router.post(
    f"{_LABELS}/preset",
    response={200: list[LabelOut], 404: ErrorOut, **SESSION_WRITE_ERRORS},
    operation_id="applyLabelPreset",
    description=(
        "Create the start set's labels that are missing (matched on `system_key`, then "
        "on name); existing labels stay as they are. Returns all labels."
    ),
)
def apply_label_preset(request: HttpRequest, workspace_id: UUID) -> list[Label]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return presets.apply_preset(membership.workspace)


@router.put(
    _LABEL,
    response={200: LabelOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="updateLabel",
    description=(
        "`retention_years` and `clear_retention_years` only from a web session (401 "
        "`web_session_required` for a device token). `never_to_ai` goes on by whoever may "
        "edit the label; off only by an admin (403 `forbidden`) from a web session (401 "
        "`web_session_required`). Each change of `never_to_ai` is in the audit log "
        "(`label_ai_exclusion_changed`)."
    ),
)
def update_label(
    request: HttpRequest, workspace_id: UUID, label_id: UUID, payload: LabelUpdateIn
) -> Label:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    _retention_needs_the_web(
        request,
        changes=payload.retention_years is not None or bool(payload.clear_retention_years),
    )
    return services.update_label(
        workspace=membership.workspace,
        label_id=label_id,
        name=payload.name,
        color=payload.color,
        move="department_id" in payload.model_fields_set,
        department_id=payload.department_id,
        retention_years=payload.retention_years,
        clear_retention_years=bool(payload.clear_retention_years),
        never_to_ai=payload.never_to_ai,
        from_web=getattr(request, "device", None) is None,
        audit_actor=actor_from_request(request),
        actor=membership,
    )


@router.delete(
    _LABEL,
    response={204: None, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS},
    operation_id="deleteLabel",
    description=(
        "Also removes the label from its documents (their history keeps its name) and its "
        "preset rule. 409 `label_in_use` when another rule names the label."
    ),
)
def delete_label(request: HttpRequest, workspace_id: UUID, label_id: UUID) -> Status[None]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    services.delete_label(
        workspace=membership.workspace,
        label_id=label_id,
        actor=actor_from_request(request),
        membership=membership,
    )
    return Status(204, None)
