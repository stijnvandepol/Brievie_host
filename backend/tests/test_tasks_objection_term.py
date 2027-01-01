"""The objection term as a calculated proposal ("From letter to done" S 7, plan Task 4):
proposed when a letter in review is read, confirmed only by a person with its rule, the
date recomputed by the server, and never by the autopilot."""

import copy
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.test import Client
from django.utils import timezone

from apps.common.errors import ApiError
from apps.documents import review
from apps.documents.models import Document, Extraction
from apps.documents.schemas import ConfirmIn, TaskIn
from apps.pipeline.autopilot import decide_confirmation
from apps.pipeline.schema import ExtractionPayload
from apps.pipeline.validation import validate
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import admin_of, jpeg, upload
from tests.test_autopilot_confirm import ANSWER, Answering, new_document, run, stored, switch_on
from tests.test_documents_review_api import confirm, task
from tests.test_documents_review_api import review as review_body

pytestmark = pytest.mark.usefixtures("without_preset_rules")

TEXT = (
    "Gemeente Utrecht\nWij hebben besloten uw aanvraag af te wijzen.\n"
    "Bent u het niet eens met dit besluit? Dan kunt u binnen zes weken na de dagtekening\n"
    "van deze brief bezwaar maken. Stuur uw bezwaarschrift naar het college."
)
SENTENCE = "Dan kunt u binnen zes weken na de dagtekening van deze brief bezwaar maken."


def _today() -> date:
    return timezone.localdate()


def _letter_date() -> date:
    return _today() - timedelta(days=7)


def _deadline() -> date:
    return _letter_date() + timedelta(weeks=6)


@pytest.fixture
def client_a(client: Client, ws_a: Workspace) -> Client:
    client.force_login(admin_of(ws_a))
    return client


def _in_review(client: Client, workspace: Workspace, text: str = TEXT) -> str:
    document_id = str(upload(client, workspace.id, [jpeg()], texts=[text]).json()["id"])
    with workspace_context(workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document_id).update(status="needs_review")
    return document_id


def _propose(workspace: Workspace, document_id: str, *rows: tuple[str, int, str, str]) -> None:
    """Extraction rows (field, group, value, confidence) as the pipeline stores them."""
    with workspace_context(workspace.id, actor=SYSTEM):
        for field, group, value, confidence in rows:
            Extraction.objects.create(
                workspace=workspace,
                document_id=document_id,
                field=field,
                group=group,
                value=value,
                quote="",
                confidence=Decimal(confidence),
            )


def _base_rows() -> list[tuple[str, int, str, str]]:
    return [
        ("document_type", 0, "decision", "0.500"),
        ("letter_date", 0, _letter_date().isoformat(), "0.950"),
    ]


def _proposals(client: Client, workspace: Workspace, document_id: str) -> list[dict[str, object]]:
    r = client.get(f"/api/v1/workspaces/{workspace.id}/documents/{document_id}")
    assert r.status_code == 200, r.json()
    return [p for p in r.json()["proposals"] if p["field"] == "objection_deadline"]


def test_a_decision_in_review_gets_the_calculated_term(client_a: Client, ws_a: Workspace) -> None:
    document_id = _in_review(client_a, ws_a)
    _propose(
        ws_a,
        document_id,
        *_base_rows(),
        ("action_type", 1, "pay", "0.500"),
        ("action_type", 2, "object", "0.500"),
        ("action_description", 2, "Maak bezwaar", "0.500"),
    )
    (proposal,) = _proposals(client_a, ws_a, document_id)
    assert proposal["value"] == _deadline().isoformat()
    assert proposal["deadline_rule"] == "awb_6_7"
    assert proposal["group"] == 2  # the AI's object action without a date
    assert proposal["quote"] == SENTENCE
    assert proposal["needs_attention"] is False


def test_without_an_object_action_the_proposal_is_group_0(
    client_a: Client, ws_a: Workspace
) -> None:
    document_id = _in_review(client_a, ws_a)
    _propose(ws_a, document_id, *_base_rows())
    (proposal,) = _proposals(client_a, ws_a, document_id)
    assert proposal["group"] == 0


def test_no_proposal_when_the_letter_prints_the_date(client_a: Client, ws_a: Workspace) -> None:
    document_id = _in_review(client_a, ws_a)
    _propose(
        ws_a,
        document_id,
        *_base_rows(),
        ("action_type", 1, "object", "0.500"),
        ("action_deadline", 1, _deadline().isoformat(), "0.900"),
    )
    assert _proposals(client_a, ws_a, document_id) == []


@pytest.mark.parametrize(
    ("document_type", "days_ago", "text"),
    [
        ("invoice", 7, TEXT),
        ("decision", 7, "Uw aanvraag is toegekend."),
        ("decision", 60, TEXT),  # the term ended
        ("decision", -3, TEXT),  # a date in the future: a misread
    ],
)
def test_no_proposal(
    client_a: Client, ws_a: Workspace, document_type: str, days_ago: int, text: str
) -> None:
    document_id = _in_review(client_a, ws_a, text)
    day = _today() - timedelta(days=days_ago)
    _propose(
        ws_a,
        document_id,
        ("document_type", 0, document_type, "0.500"),
        ("letter_date", 0, day.isoformat(), "0.950"),
    )
    assert _proposals(client_a, ws_a, document_id) == []


def test_a_confirmed_letter_has_no_proposal(client_a: Client, ws_a: Workspace) -> None:
    document_id = _in_review(client_a, ws_a)
    _propose(ws_a, document_id, *_base_rows())
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document_id).update(status="done")
    assert _proposals(client_a, ws_a, document_id) == []


def _calculated(**changes: object) -> dict[str, object]:
    body = task(
        type="object",
        description="Maak bezwaar",
        deadline=_deadline().isoformat(),
        deadline_source="calculated",
        deadline_quote="",
        deadline_rule="awb_6_7",
    )
    body.update(changes)
    return body


def _decision(*tasks: dict[str, object], **changes: object) -> dict[str, object]:
    body = review_body(
        sender="Gemeente Utrecht",
        document_type="decision",
        letter_date=_letter_date().isoformat(),
        tasks=list(tasks),
    )
    body.update(changes)
    return body


def _tasks(workspace: Workspace) -> list[Task]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(Task.objects.order_by("created_at", "id"))


def test_a_person_confirms_the_calculated_term(client_a: Client, ws_a: Workspace) -> None:
    document_id = _in_review(client_a, ws_a)
    body = _decision(_calculated())
    r = confirm(client_a, ws_a.id, document_id, body)
    assert r.status_code == 200, r.json()
    (stored_task,) = _tasks(ws_a)
    assert stored_task.deadline == _deadline()
    assert stored_task.deadline_source == "calculated"
    assert stored_task.deadline_rule == "awb_6_7"
    assert stored_task.deadline_quote == SENTENCE
    (answered,) = r.json()["tasks"]
    assert answered["deadline_rule"] == "awb_6_7"
    assert answered["deadline_source"] == "calculated"
    # The same review again is a repeat, not a second task.
    again = confirm(client_a, ws_a.id, document_id, body)
    assert again.status_code == 200
    assert len(_tasks(ws_a)) == 1
    # The task lists say the rule too.
    listed = client_a.get(f"/api/v1/workspaces/{ws_a.id}/tasks").json()
    assert listed[0]["deadline_rule"] == "awb_6_7"


@pytest.mark.parametrize(
    ("task_changes", "review_changes"),
    [
        # Another date than the rule gives.
        ({"deadline": "2030-01-01"}, {}),
        ({"deadline": None}, {}),
        # A rule without the source, and the source without a rule or with another rule.
        ({"deadline_source": "manual"}, {}),
        ({"deadline_rule": ""}, {}),
        ({"deadline_rule": "awb_9_9"}, {}),
        # Not an objection, or not a decision or assessment.
        ({"type": "pay"}, {}),
        ({}, {"document_type": "invoice"}),
        # Without the letter's date the rule gives nothing.
        ({}, {"letter_date": None}),
    ],
)
def test_a_calculated_date_that_does_not_fit_is_refused(
    client_a: Client,
    ws_a: Workspace,
    task_changes: dict[str, object],
    review_changes: dict[str, object],
) -> None:
    document_id = _in_review(client_a, ws_a)
    body = _decision(_calculated(**task_changes), **review_changes)
    r = confirm(client_a, ws_a.id, document_id, body)
    assert r.status_code == 422, r.json()
    assert r.json()["code"] == "deadline_rule_mismatch"
    assert _tasks(ws_a) == []


def test_the_server_recomputes_from_the_confirmed_letter_date(
    client_a: Client, ws_a: Workspace
) -> None:
    # The reviewer corrected the letter's date: the client recomputes, and so does the server.
    document_id = _in_review(client_a, ws_a)
    corrected = _letter_date() - timedelta(days=2)
    stale = _calculated()  # computed from the uncorrected date
    r = confirm(client_a, ws_a.id, document_id, _decision(stale, letter_date=corrected.isoformat()))
    assert r.status_code == 422
    fresh = _calculated(deadline=(corrected + timedelta(weeks=6)).isoformat())
    r = confirm(client_a, ws_a.id, document_id, _decision(fresh, letter_date=corrected.isoformat()))
    assert r.status_code == 200, r.json()


def test_the_autopilot_never_confirms_a_calculated_term(ws_a: Workspace) -> None:
    document = new_document(ws_a, TEXT)
    data = ConfirmIn(
        sender="Gemeente Utrecht",
        document_type="decision",
        letter_date=_letter_date(),
        summary="",
        summary_by_ai=True,
        tasks=[
            TaskIn(
                type="object",
                description="Maak bezwaar",
                deadline=_deadline(),
                deadline_source="calculated",
                deadline_rule="awb_6_7",
            )
        ],
    )
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ApiError):
        review.confirm_automatically(document, data)
    assert _tasks(ws_a) == []


DECISION_ANSWER: dict[str, object] = {
    **copy.deepcopy(ANSWER),
    "afzender": {"naam": "Gemeente Utrecht", "bron": "Gemeente Utrecht", "zekerheid": 0.95},
    "documenttype": "beschikking",
    "acties": [
        {
            "type": "bezwaar",
            "omschrijving": "Maak bezwaar als je het er niet mee eens bent",
            "deadline": {"waarde": None, "bron": None, "zekerheid": 0.0},
        }
    ],
}
# Names bezwaar without any word `mentions_term` knows.
BARE_DECISION = (
    "Gemeente Utrecht\nDatum 3 november 2026\n"
    "Uw aanvraag is afgewezen. U kunt bezwaar maken bij het college.\n"
    "Wij schrijven de leges af op 1 december 2026."
)
# The only task: a payment on the day the letter prints, so the autopilot may confirm it.
_PAYS_DATED: dict[str, object] = {
    "type": "betalen",
    "omschrijving": "Betaal de leges",
    "deadline": {"waarde": "2026-12-01", "bron": "1 december 2026", "zekerheid": 0.95},
}


def test_the_decision_still_refuses_a_letter_that_names_the_term() -> None:
    # The usual wording names the term, so the letter waits for a person (S 7 "Never
    # automatic"), also beside a task with a date.
    answer = {**DECISION_ANSWER, "acties": [_PAYS_DATED]}
    payload = ExtractionPayload.model_validate(answer)
    text = BARE_DECISION + "\n" + TEXT
    values = validate(payload, text, today=date(2026, 11, 14))
    assert (
        decide_confirmation(payload=payload, values=values, text=text, today=date(2026, 11, 14))
        is None
    )


def test_the_autopilot_leaves_a_decision_naming_bezwaar_for_review(ws_a: Workspace) -> None:
    switch_on(ws_a)
    document = new_document(ws_a, BARE_DECISION)
    # No action to object: only the words of the letter stop it (see the control below).
    answer = copy.deepcopy(DECISION_ANSWER)
    answer["acties"] = [_PAYS_DATED]
    run(ws_a, document, Answering(answer))
    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW
    assert _tasks(ws_a) == []


def test_the_same_letter_without_bezwaar_is_confirmed(ws_a: Workspace) -> None:
    # The control: what stops the letter above is the objection guard, nothing else.
    switch_on(ws_a)
    document = new_document(ws_a, BARE_DECISION.replace("U kunt bezwaar maken", "Groet"))
    answer = copy.deepcopy(DECISION_ANSWER)
    answer["acties"] = [_PAYS_DATED]
    run(ws_a, document, Answering(answer))
    assert stored(ws_a, document).status == Document.Status.DONE
