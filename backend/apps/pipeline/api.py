from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import UUID

from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from ninja import Router

from apps.accounts.auth import session_auth
from apps.accounts.services import current_user
from apps.common.errors import ApiError
from apps.common.net import valid_client_ip
from apps.common.schemas import AUTH_ERRORS, BODY_ERRORS, SESSION_WRITE_ERRORS, ErrorOut
from apps.common.throttling import CallerThrottle
from apps.pipeline import exclusion_settings, preview, send_log, settings_service
from apps.pipeline.choices import AI_TASKS
from apps.pipeline.models import AIRequestLog
from apps.pipeline.preview import RequestPreview
from apps.pipeline.schemas import (
    AiAutopilotIn,
    AiAutopilotOut,
    AiChoicesIn,
    AiChoicesOut,
    AiExclusionIn,
    AiExclusionsOut,
    AiLetterRequestOut,
    AiPauseIn,
    AiPrivacyChangePreviewIn,
    AiPrivacyIn,
    AiPrivacyOut,
    AiPrivacySampleIn,
    AiRequestChoiceOut,
    AiRequestLogEntryOut,
    AiRequestPreviewOut,
    AiSettingsIn,
    AiSettingsPreviewIn,
    AiSettingsPreviewOut,
    AiStatusOut,
    AiSupplierOut,
)
from apps.pipeline.settings_service import (
    Actor,
    AiSettingsError,
    AutopilotError,
    ConsentRequiredError,
    PauseNeedsAiError,
    Privacy,
    PrivacyError,
)
from apps.workspaces.deps import workspace_member
from apps.workspaces.models import Membership, Workspace

router = Router(tags=["ai"])

_AI = "/workspaces/{workspace_id}/ai"
# The web interface or the app; the user is recorded beside it.
API = "api"
EXCLUSIONS_THROTTLE = CallerThrottle("ai_exclusions", "60/10m")


@router.get(
    _AI,
    response={200: AiStatusOut, 404: ErrorOut, **AUTH_ERRORS},
    operation_id="getAiStatus",
    description=(
        "How the workspace's letters are read: `off`, `external` or `local`. For "
        "`external` also the supplier, the host the text goes to and since when "
        "(the moment of consent). `paused`: nothing goes to the AI until an administrator "
        "lets it go on (`pauseAi`). An administrator also gets the model. No full "
        "address and no key."
    ),
)
def get_ai_status(request: HttpRequest, workspace_id: UUID) -> AiStatusOut:
    membership = workspace_member(request, workspace_id)
    status = settings_service.status(workspace_id)
    # The model is for the form of an administrator only.
    return AiStatusOut.from_status(
        status,
        with_model=membership.has_role(Membership.Role.ADMIN),
        autopilot=settings_service.autopilot(workspace_id),
    )


@router.get(
    f"{_AI}/suppliers",
    response={200: list[AiSupplierOut], 404: ErrorOut, **AUTH_ERRORS},
    operation_id="listAiSuppliers",
    description="The external AI services with a preset, and the country each one is in.",
)
def list_ai_suppliers(request: HttpRequest, workspace_id: UUID) -> list[AiSupplierOut]:
    workspace_member(request, workspace_id)
    return [
        AiSupplierOut(
            key=key,
            name=preset.name,
            country=str(preset.country),
            host=urlsplit(preset.base_url).hostname or "",
            default_model=preset.model,
        )
        for key, preset in settings_service.SUPPLIERS.items()
    ]


@router.post(
    f"{_AI}/preview",
    response={
        200: AiSettingsPreviewOut,
        404: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_settings_preview", "60/10m"),
    operation_id="previewAiSettings",
    description=(
        "Check AI settings without saving them. Web session only: a bearer token answers "
        "401 not_authenticated. When saving them needs consent, "
        "`notice` is the text to show (the same `configure_ai` prints) and `address` "
        "is what to send back as `consent_address`, `fingerprint` as `consent_fingerprint`. "
        "Administrators only."
    ),
)
def preview_ai_settings(
    request: HttpRequest, workspace_id: UUID, payload: AiSettingsPreviewIn
) -> AiSettingsPreviewOut:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        preview = settings_service.preview(
            workspace_id=workspace_id,
            workspace_name=membership.workspace.name,
            mode=payload.mode,
            supplier=payload.supplier,
            base_url=payload.base_url,
            model=payload.model,
        )
    except AiSettingsError as exc:
        raise _invalid(exc) from exc
    return AiSettingsPreviewOut(
        needs_consent=preview.needs_consent,
        notice=preview.notice,
        address=preview.address,
        fingerprint=preview.fingerprint,
    )


@router.put(
    _AI,
    response={
        200: AiStatusOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_settings", "30/10m"),
    operation_id="updateAiSettings",
    description=(
        "Set how the workspace's letters are read. Web session only: a bearer token "
        "answers 401 not_authenticated. Administrators only. Switching to an "
        "external address without consent in force answers 409 `ai_consent_required` "
        "unless `consent_address` is exactly the address these settings lead to: first "
        "show the notice of `previewAiSettings` and send its `fingerprint` back as "
        "`consent_fingerprint`. The same answer, and nothing stored, when that consent comes "
        "without it or something else would be agreed to now. Leaving the own "
        "network (also for `off`) with the preset `strict` switches the label names off. "
        "`off` ends a pause (`pauseAi`); another service or model keeps it. "
        "Without `api_key` the stored key stays, at the same address only. "
        "The key is never returned."
    ),
)
def update_ai_settings(
    request: HttpRequest, workspace_id: UUID, payload: AiSettingsIn
) -> AiStatusOut:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        settings_service.configure(
            workspace_id=workspace_id,
            mode=payload.mode,
            supplier=payload.supplier,
            base_url=payload.base_url,
            model=payload.model,
            api_key=payload.api_key or None,
            actor=Actor(
                user_id=current_user(request).id, label=API, client_ip=valid_client_ip(request)
            ),
            consent_address=payload.consent_address,
            consent_fingerprint=payload.consent_fingerprint,
        )
    except ConsentRequiredError as exc:
        raise _consent_required() from exc
    except AiSettingsError as exc:
        raise _invalid(exc) from exc
    return AiStatusOut.from_status(
        settings_service.status(workspace_id),
        with_model=True,
        autopilot=settings_service.autopilot(workspace_id),
    )


def _consent_required() -> ApiError:
    return ApiError(
        409,
        "ai_consent_required",
        _("Lees eerst wat er naar de AI-dienst gaat en geef akkoord."),
    )


def _autopilot_out(workspace_id: UUID) -> AiAutopilotOut:
    state = settings_service.autopilot(workspace_id)
    return AiAutopilotOut(
        auto_organise=state.organise,
        auto_confirm=state.confirm,
        allowed=state.allowed,
        notice=settings_service.autopilot_notice(),
        notice_outdated=state.notice_outdated,
        confirm_needs=list(state.confirm_needs),
    )


@router.get(
    f"{_AI}/autopilot",
    response={200: AiAutopilotOut, 404: ErrorOut, **AUTH_ERRORS},
    operation_id="getAiAutopilot",
    description=(
        "The AI autopilot of the workspace: whether letters are put under persons and "
        "labels (`auto_organise`) and confirmed (`auto_confirm`) without anybody checking "
        "first, whether the server `allowed` it, and the `notice` to agree to. "
        "`confirm_needs`: the tasks that are off and that confirming needs. Any member."
    ),
)
def get_ai_autopilot(request: HttpRequest, workspace_id: UUID) -> AiAutopilotOut:
    workspace_member(request, workspace_id)
    return _autopilot_out(workspace_id)


@router.put(
    f"{_AI}/autopilot",
    response={
        200: AiAutopilotOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_autopilot", "30/10m"),
    operation_id="updateAiAutopilot",
    description=(
        "Switch the AI autopilot on or off. Web session only: a bearer token answers 401 "
        "not_authenticated. Administrators only. Only the switches in the body change. A "
        "switch that goes on needs "
        "`acknowledged` (409 `ai_autopilot_ack_required`), AI on for the workspace "
        "(409 `ai_autopilot_needs_ai`) and the server's permission (409 "
        "`ai_autopilot_forbidden`). `auto_confirm` also needs the tasks `actions`, `payment` "
        "and `persons` of `updateAiChoices` (409 `ai_autopilot_needs_tasks`). "
        "Switching off always works. Switching AI off or "
        "agreeing to another AI address also switches both off. `acknowledged` with a "
        "switch on records that the current `notice` was agreed to (clears "
        "`notice_outdated`), also when no switch changes."
    ),
)
def update_ai_autopilot(
    request: HttpRequest, workspace_id: UUID, payload: AiAutopilotIn
) -> AiAutopilotOut:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        settings_service.configure_autopilot(
            workspace_id=workspace_id,
            organise=payload.auto_organise,
            confirm=payload.auto_confirm,
            acknowledged=payload.acknowledged,
            actor=Actor(
                user_id=current_user(request).id, label=API, client_ip=valid_client_ip(request)
            ),
        )
    except AutopilotError as exc:
        messages = {
            "ack_required": _("Lees eerst wat de autopilot doet en geef akkoord."),
            "needs_ai": _("Zet eerst AI aan voor deze werkruimte."),
            "forbidden": _("De beheerder van deze server staat de autopilot niet toe."),
            "needs_tasks": _(
                "Zet eerst taken en termijnen, betaalgegevens en personen herkennen aan. Zonder "
                "die drie kan Brievie een brief niet zelf bevestigen."
            ),
        }
        raise ApiError(
            409,
            f"ai_autopilot_{exc.reason}",
            messages.get(exc.reason, _("De autopilot kan nu niet worden aangezet.")),
        ) from exc
    return _autopilot_out(workspace_id)


def _invalid(error: AiSettingsError) -> ApiError:
    """The Dutch sentence for settings that cannot be saved."""
    messages = {
        "model_required": _("Vul de naam van het model in."),
        "model_invalid": _("De naam van het model is te lang."),
        "key_required": _("Vul de sleutel van de AI-dienst in."),
        "not_https": _("Het adres van een AI-dienst op internet moet met https:// beginnen."),
        "not_public": _(
            "Een AI-dienst op internet moet een openbaar adres hebben, "
            "geen intern IP-adres. Kies de optie voor je eigen netwerk."
        ),
        "not_local": _(
            "Dit adres ligt niet op je eigen netwerk. Vul het IP-adres van je AI in, "
            "zoals 192.168.1.20."
        ),
        "address_invalid": _("Dit adres van de AI-dienst klopt niet."),
        "cloud_model": _(
            "Dit model draait bij Ollama op internet, niet op je eigen netwerk. Kies een "
            "model dat je zelf hebt gedownload, zonder :cloud of -cloud aan het eind."
        ),
    }
    message = messages.get(error.reason, _("Deze AI-instelling klopt niet."))
    code = "ai_address_not_public" if error.reason == "not_public" else "ai_settings_invalid"
    return ApiError(422, code, message)


@router.get(
    f"{_AI}/request-log",
    response={
        200: list[AiRequestLogEntryOut],
        403: ErrorOut,
        404: ErrorOut,
        422: ErrorOut,
        **AUTH_ERRORS,
    },
    auth=session_auth,
    operation_id="listAiRequestLog",
    description=(
        "The AI send log: one row per request to the service (a second try for the same "
        "letter is a row of its own), or per letter kept from it and why, with counts of what "
        "was masked; never text or names. A letter the caller may not read (or one that is in "
        "the trash or purged) has only its rows of requests that left (`sent`, `failed`), none "
        "that says it was kept from the service. Web session "
        "only: a bearer token answers 401 not_authenticated. Administrators only (403 "
        f"forbidden). Newest first, at most `limit` rows (1 to {send_log.MAX_LIMIT}, default "
        f"{send_log.DEFAULT_LIMIT}; else 422 `validation_error`). Next page: pass the last "
        "row's `created_at` as `before` and its `id` as `before_id` (rows of the same moment "
        "are ordered by id, so none is skipped); `before` alone gives rows strictly older. "
        "URL-encode `before` (a `+` in its offset). Rows older than "
        f"{send_log.RETENTION_DAYS} days are removed."
    ),
)
def list_ai_request_log(
    request: HttpRequest,
    workspace_id: UUID,
    before: datetime | None = None,
    before_id: UUID | None = None,
    limit: int = send_log.DEFAULT_LIMIT,
) -> list[AIRequestLog]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    if not 1 <= limit <= send_log.MAX_LIMIT:
        raise ApiError(
            422,
            "validation_error",
            _("Vraag tussen 1 en %(max)d brieven tegelijk op.") % {"max": send_log.MAX_LIMIT},
        )
    if before is not None and timezone.is_naive(before):
        before = before.replace(tzinfo=UTC)
    return send_log.entries(membership, before=before, before_id=before_id, limit=limit)


def _privacy_out(workspace_id: UUID, *, admin: bool) -> AiPrivacyOut:
    """`notice`: the whole external notice (service, model, address) for an administrator,
    who may choose `full`; what each preset sends for anybody else (the model and the full
    address are an administrator's, as in `getAiSettings`)."""
    found = settings_service.privacy(workspace_id)
    if admin:
        name = str(Workspace.objects.values_list("name", flat=True).get(id=workspace_id))
        notice = settings_service.privacy_notice(workspace_id, name)
        more_notice = settings_service.more_notice(workspace_id, name)
    else:
        notice = more_notice = settings_service.presets_notice()
    return AiPrivacyOut(
        preset=found.preset,
        categories=list(found.categories),
        in_force=found.in_force,
        applies=found.applies,
        notice_outdated=found.notice_outdated,
        notice=notice,
        more_notice=more_notice,
        notice_version=settings_service.EXTERNAL_NOTICE_VERSION,
        categories_in_force=list(found.categories_in_force),
        label_names=found.label_names,
    )


@router.get(
    f"{_AI}/privacy",
    response={200: AiPrivacyOut, 404: ErrorOut, **AUTH_ERRORS},
    auth=session_auth,
    operation_id="getAiPrivacy",
    description=(
        "How much of a letter goes to an external AI service: the privacy `preset` "
        "(`masked`, `strict` or `full`), the `categories` `masked` and `strict` mask "
        "(`names`, `addresses`, `contact`, `numbers`; the BSN always), the preset `in_force` "
        "and whether it `applies` (only to an external service). `label_names`: whether the "
        "names of the labels go along, as stored. `more_notice` is what to agree "
        "to before another choice than `full` that sends more, without naming it "
        "(`previewAiPrivacyChange` does). `notice` is what to "
        "agree to before choosing `full`: for an administrator with an external service whose "
        "consent is in force the whole external notice (version `notice_version`) for that "
        "service, else what each preset sends (never the model or full address to a member "
        "who is no administrator). Any member (everybody whose post is read may know this), web "
        "session only: a bearer token answers 401 not_authenticated."
    ),
)
def get_ai_privacy(request: HttpRequest, workspace_id: UUID) -> AiPrivacyOut:
    membership = workspace_member(request, workspace_id)
    return _privacy_out(workspace_id, admin=membership.role == Membership.Role.ADMIN)


@router.put(
    f"{_AI}/privacy",
    response={
        200: AiPrivacyOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_privacy", "60/10m"),
    operation_id="updateAiPrivacy",
    description=(
        "Set the privacy preset and its categories. Web session only: a bearer token "
        "answers 401 not_authenticated. Administrators only. A choice that lets an external "
        "service get more than what is in force needs `acknowledged` (409 "
        "`ai_privacy_ack_required`) after the notice of `previewAiPrivacyChange`: `full` (the "
        "whole text with only the BSN masked), `masked` after `strict`, a category switched "
        "off or `label_names` switched on; also to keep a choice when `notice_outdated`. The "
        "agreement covers the whole stored choice. A choice that sends less never asks. "
        "Another preset sets `label_names` to its default (off under `strict`) unless it is "
        "given. `consent_fingerprint`: the `fingerprint` that came with that notice. An agreement "
        "that is needed and comes without it, or for something else than what would be stored "
        "now (the service or a choice changed since), answers 409 `ai_consent_required` and "
        "nothing is stored. An "
        "unknown preset or category answers 422 `ai_privacy_invalid`; `masked` or `strict` "
        "without `names` 422 `ai_privacy_names_required` (names are always masked there). "
        "Every change is in the audit log (`ai_privacy_changed`). Stored also while AI is "
        "off or local, without a question: it applies to an external service only, and "
        "consent for that names everything that is on."
    ),
)
def update_ai_privacy(
    request: HttpRequest, workspace_id: UUID, payload: AiPrivacyIn
) -> AiPrivacyOut:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        settings_service.configure_privacy(
            workspace_id=workspace_id,
            preset=payload.preset,
            categories=payload.categories,
            label_names=payload.label_names,
            acknowledged=payload.acknowledged,
            actor=Actor(
                user_id=current_user(request).id, label=API, client_ip=valid_client_ip(request)
            ),
            consent_fingerprint=payload.consent_fingerprint,
        )
    except ConsentRequiredError as exc:
        raise _consent_required() from exc
    except PrivacyError as exc:
        raise _privacy_invalid(exc) from exc
    return _privacy_out(workspace_id, admin=True)


@router.post(
    f"{_AI}/privacy/preview",
    response={
        200: AiSettingsPreviewOut,
        404: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_privacy_preview", "60/10m"),
    operation_id="previewAiPrivacyChange",
    description=(
        "What saving a change would ask, without saving it. With `preset`: the same body as "
        "`updateAiPrivacy`. Without it: the switches of `updateAiChoices`, with `label_names` "
        "for `labels`. When the change needs an agreement, "
        "`notice` is the text to show: it names the whole choice as it would be stored, also "
        "what waited for a newer notice, since the agreement covers all of it. `fingerprint` is "
        "what to send back as `consent_fingerprint`: it fits only a save that stores exactly "
        "this choice, so send every switch that is saved along. With `preset` and switches "
        "together it fits the last of the two saves. `address`: the external service (empty "
        "when none applies). Web "
        "session only: a bearer token answers 401 not_authenticated. Administrators only. 422 "
        "as `updateAiPrivacy`."
    ),
)
def preview_ai_privacy_change(
    request: HttpRequest, workspace_id: UUID, payload: AiPrivacyChangePreviewIn
) -> AiSettingsPreviewOut:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        found = settings_service.preview_change(
            workspace_id=workspace_id,
            workspace_name=membership.workspace.name,
            preset=payload.preset,
            categories=payload.categories,
            label_names=payload.label_names,
            switches=payload.dict(include=set(AI_TASKS), exclude_none=True),
        )
    except PrivacyError as exc:
        raise _privacy_invalid(exc) from exc
    return AiSettingsPreviewOut(
        needs_consent=found.needs_consent,
        notice=found.notice,
        address=found.address,
        fingerprint=found.fingerprint,
    )


def _privacy_invalid(error: PrivacyError) -> ApiError:
    message = settings_service.privacy_error_message(error.reason)
    if error.reason == "ack_required":
        return ApiError(409, "ai_privacy_ack_required", message)
    if error.reason == "names_required":
        return ApiError(422, "ai_privacy_names_required", message)
    return ApiError(422, "ai_privacy_invalid", message)


def _choices_out(workspace_id: UUID, found: Privacy) -> AiChoicesOut:
    return AiChoicesOut(
        summary="summary" in found.tasks,
        actions="actions" in found.tasks,
        payment="payment" in found.tasks,
        labels=found.label_names_in_force,
        persons="persons" in found.tasks,
        paused=found.paused,
        differs=list(settings_service.deviations(found)),
        exceptions=exclusion_settings.any_set(workspace_id),
    )


@router.get(
    f"{_AI}/choices",
    response={200: AiChoicesOut, 404: ErrorOut, **AUTH_ERRORS},
    auth=session_auth,
    operation_id="getAiChoices",
    description=(
        "What the AI does with a letter: `summary`, `actions` (tasks and deadlines), "
        "`payment`, `persons` (whose letter it is) and `labels` (whether it gets the label "
        "names to choose from), for an external service and on the own network. `differs`: "
        "codes of where the choices in force differ from the standard of the privacy preset. "
        "`exceptions`: whether some letters never go (`listAiExclusions`), never which. "
        "Any member, web session only: a bearer token answers 401 not_authenticated."
    ),
)
def get_ai_choices(request: HttpRequest, workspace_id: UUID) -> AiChoicesOut:
    workspace_member(request, workspace_id)
    return _choices_out(workspace_id, settings_service.privacy(workspace_id))


@router.put(
    f"{_AI}/choices",
    response={
        200: AiChoicesOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_choices", "60/10m"),
    operation_id="updateAiChoices",
    description=(
        "Switch what the AI does on or off. Web session only: a bearer token answers 401 "
        "not_authenticated. Administrators only. Only the switches in the body change. "
        "`labels` or `persons` on lets an external service get more: that needs "
        "`acknowledged` (409 `ai_privacy_ack_required`) after the notice of "
        "`previewAiPrivacyChange`; the agreement covers the whole stored choice, and "
        "`consent_fingerprint` is checked as in `updateAiPrivacy` (409 `ai_consent_required`). "
        "Switching off never asks, nor does any switch while AI is off or on the own "
        "network. With `actions`, `payment` or `persons` off, `auto_confirm` of "
        "`updateAiAutopilot` goes off too, and stays off when they come back. "
        "Every change is in the audit log."
    ),
)
def update_ai_choices(
    request: HttpRequest, workspace_id: UUID, payload: AiChoicesIn
) -> AiChoicesOut:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        found = settings_service.configure_tasks(
            workspace_id=workspace_id,
            changes=payload.dict(
                exclude={"acknowledged", "consent_fingerprint"}, exclude_none=True
            ),
            acknowledged=payload.acknowledged,
            actor=Actor(
                user_id=current_user(request).id, label=API, client_ip=valid_client_ip(request)
            ),
            consent_fingerprint=payload.consent_fingerprint,
        )
    except ConsentRequiredError as exc:
        raise _consent_required() from exc
    except PrivacyError as exc:
        raise _privacy_invalid(exc) from exc
    return _choices_out(workspace_id, found)


@router.put(
    f"{_AI}/pause",
    response={
        200: AiChoicesOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_pause", "60/10m"),
    operation_id="pauseAi",
    description=(
        "Pause the AI or let it go on. Web session only: a bearer token answers 401 "
        "not_authenticated. Administrators only. While `paused` nothing goes to the AI, on "
        "the own network neither, and new letters are read without it (`ai_kept_reason` "
        "`paused`); they are not sent later by themselves. A request that already left "
        "cannot be stopped. The service, key, agreement and choices stay, and going on needs "
        "no new agreement. A pause while AI is off answers 409 `ai_pause_needs_ai`; `paused` "
        "false always works. Every change is in the audit log."
    ),
)
def pause_ai(request: HttpRequest, workspace_id: UUID, payload: AiPauseIn) -> AiChoicesOut:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    try:
        settings_service.set_paused(
            workspace_id=workspace_id,
            paused=payload.paused,
            actor=Actor(
                user_id=current_user(request).id, label=API, client_ip=valid_client_ip(request)
            ),
        )
    except PauseNeedsAiError as exc:
        raise ApiError(
            409, "ai_pause_needs_ai", _("Zet eerst AI aan voor deze werkruimte.")
        ) from exc
    return _choices_out(workspace_id, settings_service.privacy(workspace_id))


@router.get(
    f"{_AI}/exclusions",
    response={200: AiExclusionsOut, 403: ErrorOut, 404: ErrorOut, **AUTH_ERRORS},
    auth=session_auth,
    operation_id="listAiExclusions",
    description=(
        '"Nooit naar AI": the persons, senders and subjects whose letters go to no AI service, '
        "also not on the own network, and whether letters from the scan folder do. Every "
        "subject comes with the words it is recognised by. `known_senders`: at most "
        f"{exclusion_settings.MAX_KNOWN_SENDERS} senders to choose from, only of letters the "
        "caller may read. Web session only: a bearer token answers 401 not_authenticated. "
        "Administrators only (403 forbidden); a member learns from `getAiChoices` only that "
        "there are exceptions. Cache-Control: no-store."
    ),
)
def list_ai_exclusions(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID
) -> exclusion_settings.Listed:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    response["Cache-Control"] = "no-store"
    return exclusion_settings.listed(membership)


@router.put(
    f"{_AI}/exclusions",
    response={
        200: AiExclusionsOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=EXCLUSIONS_THROTTLE,
    operation_id="setAiExclusion",
    description=(
        'Put one person, sender, subject or the scan folder on "Nooit naar AI" (`never`) or '
        "take it off; answers the whole list. Web session only: a bearer token answers 401 "
        "not_authenticated. Administrators only. Taking something off lets new letters go to "
        "the AI again: 409 `ai_exclusion_confirm_needed` without `confirmed`. Putting "
        "something on never asks, and what is so already changes nothing. 422 "
        "`ai_exclusion_invalid` for a `kind` or `code` that does not exist, a field that does "
        "not belong to the kind, or a sender that is too short or too long or holds a BSN; 404 "
        "`person_not_found`; 409 `ai_exclusions_full` past "
        f"{exclusion_settings.MAX_SENDERS} senders. A sender with and without its legal form "
        "(N.V., B.V.) is one sender. Every change is in the audit log (`ai_exclusion_changed`), "
        "never which person or sender. Cache-Control: no-store."
    ),
)
def set_ai_exclusion(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID, payload: AiExclusionIn
) -> exclusion_settings.Listed:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    response["Cache-Control"] = "no-store"
    exclusion_settings.set_exclusion(
        workspace_id=workspace_id,
        target=exclusion_settings.Target(
            kind=payload.kind,
            person_id=payload.person_id,
            sender=payload.sender,
            code=payload.code,
        ),
        never=payload.never,
        confirmed=payload.confirmed,
        actor=Actor(
            user_id=current_user(request).id, label=API, client_ip=valid_client_ip(request)
        ),
    )
    return exclusion_settings.listed(membership)


def _preview_out(found: RequestPreview) -> AiRequestPreviewOut:
    outgoing, mode, preset, kept = found.outgoing, found.mode, found.preset, found.kept
    if outgoing is None:
        return AiRequestPreviewOut(mode=mode, preset=preset, sends=False, kept=kept)
    return AiRequestPreviewOut(
        mode=mode,
        preset=preset,
        sends=not kept,
        kept=kept,
        text=outgoing.letter_text,
        persons=[
            AiRequestChoiceOut(alias=c.alias, name=c.name, also=list(c.also))
            for c in outgoing.request.persons
        ],
        labels=[AiRequestChoiceOut(alias=c.alias, name=c.name) for c in outgoing.request.labels],
        masked_counts=outgoing.masked_counts(),
        found_counts=outgoing.found_counts(),
    )


@router.post(
    f"{_AI}/privacy/sample",
    response={
        200: AiRequestPreviewOut,
        404: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    auth=session_auth,
    throttle=CallerThrottle("ai_privacy_sample", "60/10m"),
    operation_id="previewAiPrivacySample",
    description=(
        "What an external AI service would get for a made-up sample letter under a privacy "
        "`preset` and `categories`, before they are saved: the text as sent, the person "
        "and label lists, the counts and whether the last guard would stop it. The sample "
        "is addressed to the workspace's first person and carries the workspace's own "
        "person and label lists; nothing else of the workspace. `persons`: with or without the "
        "list of persons, before that switch is saved. Web session only (401 for "
        "a bearer token), administrators only. Computed now, never stored; Cache-Control: "
        "no-store. 422 `ai_privacy_invalid` for an unknown preset or category."
    ),
)
def preview_ai_privacy_sample(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID, payload: AiPrivacySampleIn
) -> AiRequestPreviewOut:
    workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    response["Cache-Control"] = "no-store"
    try:
        found = preview.sample_preview(
            workspace_id,
            preset=payload.preset,
            categories=payload.categories,
            label_names=payload.label_names,
            persons_task=payload.persons,
        )
    except PrivacyError as exc:
        raise _privacy_invalid(exc) from exc
    return _preview_out(found)


@router.get(
    "/workspaces/{workspace_id}/documents/{document_id}/ai-preview",
    response={200: AiRequestPreviewOut, 404: ErrorOut, 429: ErrorOut, **AUTH_ERRORS},
    auth=session_auth,
    # One count for all letters: masking one takes real work.
    throttle=CallerThrottle("ai_request_preview", "60/10m", per_path=False),
    operation_id="previewAiRequest",
    description=(
        '"Wat ziet de AI?": what the workspace\'s AI service would get for this letter now, '
        "under the privacy preset in force: the letter's text exactly as sent (masked, cut "
        "to size), the person and label lists as sent, the counts per category and whether "
        "the last guard would stop it. `sends` false with `kept` says why nothing would go; "
        "a letter kept back for another reason than the guard shows no text. Any member "
        "who may read the letter (404 `document_not_found` otherwise, as for a letter that "
        "does not exist). Web session only (401 for a bearer token). Computed now, never "
        "stored or logged; Cache-Control: no-store."
    ),
)
def preview_ai_request(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID, document_id: UUID
) -> AiRequestPreviewOut:
    membership = workspace_member(request, workspace_id)
    response["Cache-Control"] = "no-store"
    found = preview.letter_preview(membership, document_id, today=timezone.localdate())
    return _preview_out(found)


@router.get(
    "/workspaces/{workspace_id}/documents/{document_id}/ai-requests",
    response={200: list[AiLetterRequestOut], 404: ErrorOut, 429: ErrorOut, **AUTH_ERRORS},
    auth=session_auth,
    throttle=CallerThrottle("ai_letter_requests", "60/10m"),
    operation_id="listDocumentAiRequests",
    description=(
        "When this letter went to an AI service: one row per request that left, newest first, "
        f"at most {send_log.LETTER_LIMIT}, with the service, the privacy preset, how many values "
        "went as codes (no counts under `strict`) and which kinds went readable; "
        "never text or names. A letter that was "
        "kept from the AI has no row for that. Any member who may read the letter (404 "
        "`document_not_found` otherwise, also for a letter in the trash, as for a letter that "
        f"does not exist). Rows older than {send_log.RETENTION_DAYS} days are removed. Web "
        "session only (401 for a bearer token). Cache-Control: no-store."
    ),
)
def list_document_ai_requests(
    request: HttpRequest, response: HttpResponse, workspace_id: UUID, document_id: UUID
) -> list[AIRequestLog]:
    membership = workspace_member(request, workspace_id)
    response["Cache-Control"] = "no-store"
    return send_log.letter_entries(membership, document_id)
