from uuid import UUID

from django.http import HttpRequest
from django.utils.translation import gettext as _
from ninja import Router, Status

from apps.audit.services import actor_from_request
from apps.common.errors import ApiError
from apps.common.schemas import AUTH_ERRORS, BODY_ERRORS, SESSION_WRITE_ERRORS, ErrorOut
from apps.common.throttling import CallerThrottle
from apps.rules import services
from apps.rules.models import Rule
from apps.rules.schemas import (
    RuleIn,
    RuleOrderIn,
    RuleOut,
    RuleRunOnDocumentsIn,
    RuleRunStartedOut,
    RuleTemplateOut,
    RuleTestOut,
)
from apps.rules.templates import RuleTemplate
from apps.workspaces.deps import workspace_member
from apps.workspaces.models import Membership

router = Router(tags=["rules"])

_RULES = "/workspaces/{workspace_id}/rules"
_RULE = "/workspaces/{workspace_id}/rules/{rule_id}"


def _sending_needs_the_web(request: HttpRequest, *, sends: bool) -> None:
    """A rule that sends letters away (`send_to`) is made, changed and run only from a web
    session (review of PR #129, I2; like `sendDocument`, S 12): a device token gets 401. On
    the public route a web session counts only after the second step (`session_allowed`,
    in `SessionAuth`). A rule without `send_to` keeps the device token."""
    if sends and getattr(request, "device", None) is not None:
        raise ApiError(
            401,
            "web_session_required",
            _("Een regel die brieven verstuurt, maak, wijzig of start je in de webinterface."),
        )


@router.get(
    _RULES,
    response={200: list[RuleOut], 404: ErrorOut, **AUTH_ERRORS},
    operation_id="listRules",
    description="The workspace's rules in the order they run.",
)
def list_rules(request: HttpRequest, workspace_id: UUID) -> list[Rule]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    return services.list_rules(membership.workspace)


@router.post(
    _RULES,
    response={201: RuleOut, 404: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="createRule",
    description="Appended after the other rules; at most 200 per workspace.",
)
def create_rule(request: HttpRequest, workspace_id: UUID, payload: RuleIn) -> Status[Rule]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    _sending_needs_the_web(request, sends=services.payload_sends(payload))
    return Status(
        201,
        services.create_rule(
            workspace=membership.workspace, data=payload, actor=actor_from_request(request)
        ),
    )


# Before `_RULE`, so `templates`, `order` and `test` are not read as a rule id.
@router.get(
    f"{_RULES}/templates",
    response={200: list[RuleTemplateOut], 404: ErrorOut, **AUTH_ERRORS},
    operation_id="listRuleTemplates",
    description=(
        "Example rules to start from, with blanks: a condition with an empty `value` is "
        "typed by the user, and the label or person of every action is picked by the "
        "user. The same list for every workspace; `kinds` says whom each is meant for."
    ),
)
def list_rule_templates(request: HttpRequest, workspace_id: UUID) -> tuple[RuleTemplate, ...]:
    workspace_member(request, workspace_id, min_role=Membership.Role.MEMBER)
    return services.list_templates()


@router.put(
    f"{_RULES}/order",
    response={200: list[RuleOut], 404: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="reorderRules",
    description="Every rule of the workspace exactly once, in the new order; else 422.",
)
def reorder_rules(request: HttpRequest, workspace_id: UUID, payload: RuleOrderIn) -> list[Rule]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return services.reorder_rules(workspace=membership.workspace, rule_ids=payload.rule_ids)


@router.post(
    f"{_RULES}/test",
    response={200: RuleTestOut, 404: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="testRule",
    description=(
        f"Checks the unsaved rule against the newest {services.TEST_LIMIT} documents that "
        "are not being processed and counts those whose conditions hold. Stores nothing. "
        f"Reads at most the first {services.TEST_TEXT_CHARS:,} characters of each document "
        f"and {services.TEST_TEXT_BUDGET:,} in all, so it can stop earlier; `checked_count` "
        "says how many documents it checked."
    ),
)
def test_rule(request: HttpRequest, workspace_id: UUID, payload: RuleIn) -> RuleTestOut:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    return services.test_rule(workspace=membership.workspace, data=payload)


@router.put(
    _RULE,
    response={200: RuleOut, 404: ErrorOut, **SESSION_WRITE_ERRORS, **BODY_ERRORS},
    operation_id="updateRule",
)
def update_rule(request: HttpRequest, workspace_id: UUID, rule_id: UUID, payload: RuleIn) -> Rule:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    _sending_needs_the_web(
        request,
        sends=services.payload_sends(payload)
        or services.rule_sends(workspace=membership.workspace, rule_id=rule_id),
    )
    return services.update_rule(
        workspace=membership.workspace,
        rule_id=rule_id,
        data=payload,
        actor=actor_from_request(request),
    )


@router.delete(
    _RULE,
    response={204: None, 404: ErrorOut, **SESSION_WRITE_ERRORS},
    operation_id="deleteRule",
    description="History events keep the rule's name.",
)
def delete_rule(request: HttpRequest, workspace_id: UUID, rule_id: UUID) -> Status[None]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    services.delete_rule(
        workspace=membership.workspace, rule_id=rule_id, actor=actor_from_request(request)
    )
    return Status(204, None)


@router.post(
    f"{_RULE}/run",
    response={202: RuleRunStartedOut, 404: ErrorOut, 409: ErrorOut, **SESSION_WRITE_ERRORS},
    operation_id="runRule",
    description=(
        "Queues applying the rule to the existing documents in the background. "
        "409 `rule_inactive` when the rule is switched off."
    ),
)
def run_rule(request: HttpRequest, workspace_id: UUID, rule_id: UUID) -> Status[RuleRunStartedOut]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    _sending_needs_the_web(
        request, sends=services.rule_sends(workspace=membership.workspace, rule_id=rule_id)
    )
    services.run_rule(
        workspace=membership.workspace, rule_id=rule_id, actor=actor_from_request(request)
    )
    return Status(202, RuleRunStartedOut(queued=True))


@router.post(
    f"{_RULE}/run-on-documents",
    response={
        202: RuleRunStartedOut,
        404: ErrorOut,
        409: ErrorOut,
        429: ErrorOut,
        **SESSION_WRITE_ERRORS,
        **BODY_ERRORS,
    },
    throttle=CallerThrottle("rule_run_on_documents", "30/h"),
    operation_id="runRuleOnDocuments",
    description=(
        "Queues applying the rule to the chosen letters (1 to 500) in the background, as "
        "the member who asks: a letter they may not see is skipped, as are own documents "
        "and letters still being processed. 409 `rule_inactive` when the rule is switched "
        "off, 422 `too_many_documents` over 500, 429 after 30 an hour. A rule that sends "
        "letters away runs only from a web session (401 `web_session_required`)."
    ),
)
def run_rule_on_documents(
    request: HttpRequest, workspace_id: UUID, rule_id: UUID, payload: RuleRunOnDocumentsIn
) -> Status[RuleRunStartedOut]:
    membership = workspace_member(request, workspace_id, min_role=Membership.Role.ADMIN)
    # As `runRule` (security review of 0.9.0, B2): a device token never starts a send.
    _sending_needs_the_web(
        request, sends=services.rule_sends(workspace=membership.workspace, rule_id=rule_id)
    )
    services.run_rule_on_documents(
        workspace=membership.workspace,
        rule_id=rule_id,
        document_ids=payload.document_ids,
        actor=actor_from_request(request),
    )
    return Status(202, RuleRunStartedOut(queued=True))
