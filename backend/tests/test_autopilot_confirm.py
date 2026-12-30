"""The autopilot's confirm switch: a letter is confirmed when every guard rail holds."""

import copy
import json
import logging
import uuid
from datetime import date
from decimal import Decimal

import pytest
from django.test import override_settings

from apps.common.errors import ApiError
from apps.documents import review, suggestions
from apps.documents.models import (
    Document,
    DocumentAddressee,
    DocumentEvent,
    DocumentLabel,
    DocumentSuggestion,
)
from apps.documents.schemas import ConfirmIn, TaskIn
from apps.labels.models import Label
from apps.pipeline import settings_service, steps
from apps.pipeline.choices import ExtractionRequest
from apps.pipeline.steps import run_pipeline
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.ai_privacy_support import choose_privacy
from tests.documents_support import admin_of, make_person
from tests.rules_support import add_label, make_rule, sender_contains

pytestmark = pytest.mark.usefixtures("without_preset_rules")

TODAY = date(2026, 11, 14)
TEXT = (
    "Belastingdienst\nDatum 3 november 2026\n"
    "Uw aanslag is vastgesteld. Jan de Vries moet betalen vóór 1 december 2026."
)
ANSWER: dict[str, object] = {
    "afzender": {"naam": "Belastingdienst", "bron": "Belastingdienst", "zekerheid": 0.95},
    "documenttype": "aanslag",
    "dagtekening": {"waarde": "2026-11-03", "bron": "Datum 3 november 2026", "zekerheid": 0.95},
    "samenvatting_b1": "Je moet de aanslag betalen.",
    "acties": [
        {
            "type": "betalen",
            "omschrijving": "Betaal de aanslag",
            "deadline": {"waarde": "2026-12-01", "bron": "vóór 1 december 2026", "zekerheid": 0.95},
        }
    ],
    "factuur": None,
    "nieuwe_personen": [],
}


class Answering:
    """A provider that answers the same payload, picking labels by name when told to."""

    name = "fake"
    model = "fake-1"

    def __init__(
        self, answer: dict[str, object] | None = None, labels: dict[str, float] | None = None
    ) -> None:
        self.answer = copy.deepcopy(answer if answer is not None else ANSWER)
        self.labels = labels or {}

    def extract(self, request: ExtractionRequest) -> str:
        body = dict(self.answer)
        body["op_naam_van"] = []
        body["labels"] = [
            {"id": c.alias, "zekerheid": self.labels[c.name]}
            for c in request.labels
            if c.name in self.labels
        ]
        return json.dumps(body)


def switch_on(workspace: Workspace, *, organise: bool = False, confirm: bool = True) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id,
            mode="external",
            supplier="mistral",
            base_url="",
            model="",
            api_key="nep-sleutel-voor-tests",
            consent=True,
        )
        settings_service.configure_autopilot(
            workspace_id=workspace.id,
            organise=organise,
            confirm=confirm,
            acknowledged=True,
            actor=settings_service.Actor(user_id=None, label="api"),
        )


def new_document(
    workspace: Workspace, text: str = TEXT, document_id: uuid.UUID | None = None
) -> Document:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Document.objects.create(
            id=document_id or uuid.uuid4(),
            workspace=workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            ocr_text=text,
            status=Document.Status.PROCESSING,
        )


def run(workspace: Workspace, document: Document, provider: Answering | None) -> None:
    run_pipeline(
        workspace.id, document.id, provider_factory=lambda _: provider, today=lambda: TODAY
    )


def stored(workspace: Workspace, document: Document) -> Document:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Document.objects.get(id=document.id)


def test_switch_off_leaves_the_letter_for_review(ws_a: Workspace) -> None:
    switch_on(ws_a, confirm=False)
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW


def test_when_every_rail_holds_the_letter_is_confirmed_by_the_ai(ws_a: Workspace) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    done = stored(ws_a, document)
    assert done.status == Document.Status.DONE
    assert (done.confirmed_by, done.confirmed_by_ai, done.confirmed_organisation) == (
        None,
        True,
        None,
    )
    assert done.confirmed_at is not None
    assert (done.sender, done.document_type, done.letter_date) == (
        "Belastingdienst",
        "assessment",
        date(2026, 11, 3),
    )
    assert (done.summary, done.summary_by_ai) == ("Je moet de aanslag betalen.", True)
    with workspace_context(ws_a.id, actor=SYSTEM):
        (task,) = Task.objects.filter(document=done)
        events = DocumentEvent.objects.filter(document=done, kind="confirmed")
        (event,) = events
    assert (task.created_by_ai, task.deadline, task.deadline_source) == (
        True,
        date(2026, 12, 1),
        "in_document",
    )
    assert task.deadline_quote == "vóór 1 december 2026"
    assert (event.origin, event.actor) == ("ai", None)


@pytest.mark.parametrize(
    ("kind", "confirmed"),
    [
        (Document.OriginalKind.PDF, False),
        (Document.OriginalKind.JPEG, True),
        (Document.OriginalKind.NONE, True),
    ],
)
def test_an_uploaded_pdf_never_confirms_on_its_own(
    ws_a: Workspace, kind: str, confirmed: bool
) -> None:
    """Security review of PR #58, point 4: a PDF can hold text the reader does not see
    (an amount, a deadline, an instruction to the AI). An uploaded PDF stays for a
    person to confirm; a photo has no such layer."""
    switch_on(ws_a)
    document = new_document(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(
            source=Document.Source.UPLOAD if kind else Document.Source.SCAN,
            original_kind=kind,
        )

    run(ws_a, document, Answering())

    done = stored(ws_a, document)
    assert done.confirmed_by_ai is confirmed
    assert done.status == (Document.Status.DONE if confirmed else Document.Status.NEEDS_REVIEW)


def test_the_rules_of_trigger_confirmed_run(ws_a: Workspace) -> None:
    switch_on(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        label = Label.objects.create(workspace=ws_a, name="Belasting")
    make_rule(ws_a, sender_contains("Belastingdienst"), actions=[add_label(label)], mode="auto")
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.DONE
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert DocumentLabel.objects.filter(document=document, label=label).exists()


@pytest.mark.parametrize("deadline", [None, {"waarde": None, "bron": None, "zekerheid": 0.0}])
def test_a_letter_without_a_dated_task_waits_for_a_person(
    ws_a: Workspace, deadline: dict[str, object] | None
) -> None:
    """No task at all, or one without a date, in a letter that names no term (2026-12-30)."""
    switch_on(ws_a)
    text = "Belastingdienst\nDatum 3 november 2026\nUw aanslag is vastgesteld."
    task = {"type": "betalen", "omschrijving": "Betaal de aanslag", "deadline": deadline}
    document = new_document(ws_a, text)

    run(ws_a, document, Answering({**ANSWER, "acties": [task] if deadline else []}))

    waiting = stored(ws_a, document)
    assert (waiting.status, waiting.confirmed_by_ai) == (Document.Status.NEEDS_REVIEW, False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert set(waiting.extractions.values_list("provider", flat=True)) == {"fake"}
        assert not Task.objects.filter(document=document).exists()


def test_a_failing_rail_leaves_the_letter_for_review_with_its_proposals(ws_a: Workspace) -> None:
    switch_on(ws_a)
    answer = copy.deepcopy(ANSWER)
    answer["afzender"] = {"naam": "Belastingdienst", "bron": "Belastingdienst", "zekerheid": 0.8}
    document = new_document(ws_a)

    run(ws_a, document, Answering(answer))

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert document.extractions.count() > 0
        assert not Task.objects.filter(document=document).exists()


def test_an_open_label_proposal_does_not_stop_the_confirm(ws_a: Workspace) -> None:
    switch_on(ws_a, organise=True)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.create(workspace=ws_a, name="Gezondheid")
    document = new_document(ws_a)

    # Below AUTO_APPLY_FROM, so the proposal stays open after the organise step. A label
    # that is still a question says nothing about the sender, the date or the tasks.
    run(ws_a, document, Answering(labels={"Gezondheid": 0.7}))

    assert stored(ws_a, document).status == Document.Status.DONE
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert DocumentSuggestion.objects.filter(document=document, state="open").count() == 1


def test_an_open_addressee_proposal_waits_for_review(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    switch_on(ws_a, organise=True)
    make_person(ws_a, "Jan de Vries")
    document = new_document(ws_a)
    # The organise step leaves the name match open: whose letter it is, is still a question.
    monkeypatch.setattr(steps, "apply_open_proposals", lambda _document: 0)

    run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW
    with workspace_context(ws_a.id, actor=SYSTEM):
        open_rows = DocumentSuggestion.objects.filter(document=document, state="open")
        assert [row.action for row in open_rows] == ["add_addressee"]


def test_an_open_proposal_does_not_block_when_organise_is_off(ws_a: Workspace) -> None:
    switch_on(ws_a, organise=False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.create(workspace=ws_a, name="Gezondheid")
    document = new_document(ws_a)

    run(ws_a, document, Answering(labels={"Gezondheid": 0.7}))

    assert stored(ws_a, document).status == Document.Status.DONE
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert DocumentSuggestion.objects.filter(document=document, state="open").count() == 1


def test_both_switches_on_and_nothing_left_open_confirms(ws_a: Workspace) -> None:
    switch_on(ws_a, organise=True)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.create(workspace=ws_a, name="Gezondheid")
    make_person(ws_a, "Jan de Vries")
    document = new_document(ws_a)

    run(ws_a, document, Answering(labels={"Gezondheid": 0.9}))

    assert stored(ws_a, document).status == Document.Status.DONE


def test_the_server_switch_off_leaves_the_letter_for_review(ws_a: Workspace) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    with override_settings(BRIEVIE_AI_AUTOPILOT_ALLOWED=False):
        run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW


def test_without_an_ai_answer_nothing_is_confirmed(ws_a: Workspace) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    run(ws_a, document, None)

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW


def test_a_deadline_the_letter_does_not_hold_stays_a_proposal(ws_a: Workspace) -> None:
    # The quote is not in the stored text, so validation gives the deadline confidence 0.
    switch_on(ws_a)
    answer = copy.deepcopy(ANSWER)
    action = answer["acties"][0]  # type: ignore[index]
    action["deadline"]["bron"] = "vóór 2 december 2026"
    document = new_document(ws_a)

    run(ws_a, document, Answering(answer))

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW


def test_a_failure_while_confirming_rolls_back_and_leaves_the_letter_for_review(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    def broken(document: Document, data: ConfirmIn) -> None:
        document.sender = "half geschreven"
        document.save()
        raise RuntimeError("Belastingdienst Jan de Vries")

    monkeypatch.setattr(review, "confirm_automatically", broken)
    with caplog.at_level(logging.INFO):
        run(ws_a, document, Answering())

    after = stored(ws_a, document)
    assert (after.status, after.sender, after.confirmed_by_ai) == ("needs_review", "", False)
    assert "RuntimeError" in caplog.text
    assert "Jan de Vries" not in caplog.text


def test_the_log_line_holds_no_letter_content(
    ws_a: Workspace, caplog: pytest.LogCaptureFixture
) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    with caplog.at_level(logging.INFO):
        run(ws_a, document, Answering())

    assert "Belastingdienst" not in caplog.text
    assert "aanslag" not in caplog.text.lower()


def test_a_persons_confirm_after_a_reopen_leaves_confirmed_by_ai_false(
    ws_a: Workspace,
) -> None:
    from apps.documents import services

    switch_on(ws_a)
    document = new_document(ws_a)
    run(ws_a, document, Answering())
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        services.reopen_document(workspace=ws_a, user=admin, document_id=document.id)
        review.confirm_document(
            workspace=ws_a,
            user=admin,
            document_id=document.id,
            data=ConfirmIn(
                sender="Belastingdienst",
                document_type="assessment",
                letter_date=date(2026, 11, 3),
                summary="",
                summary_by_ai=False,
                tasks=[],
            ),
        )
    done = stored(ws_a, document)
    assert (done.status, done.confirmed_by, done.confirmed_by_ai) == ("done", admin, False)


def test_a_persons_confirm_clears_a_stale_ai_flag(ws_a: Workspace) -> None:
    document = new_document(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(status="needs_review", confirmed_by_ai=True)
        review.confirm_document(
            workspace=ws_a,
            user=admin_of(ws_a),
            document_id=document.id,
            data=ConfirmIn(
                sender="Belastingdienst",
                document_type="assessment",
                letter_date=date(2026, 11, 3),
                summary="",
                summary_by_ai=False,
                tasks=[],
            ),
        )
    assert stored(ws_a, document).confirmed_by_ai is False


def test_confirm_automatically_validates_a_deadline_quote_against_the_letter(
    ws_a: Workspace,
) -> None:
    from apps.common.errors import ApiError
    from apps.documents.schemas import TaskIn

    document = new_document(ws_a, "Een brief zonder datum.")
    data = ConfirmIn(
        sender="X",
        document_type="other",
        letter_date=date(2026, 11, 3),
        summary="",
        summary_by_ai=True,
        tasks=[
            TaskIn(
                type="pay",
                description="Betaal",
                deadline=date(2026, 12, 1),
                deadline_source="in_document",
                deadline_quote="vóór 1 december 2026",
            )
        ],
    )
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ApiError):
        review.confirm_automatically(document, data)


def test_a_failure_in_the_decision_leaves_the_letter_for_review_not_processing(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    switch_on(ws_a)
    # The id of CI run 47823232097: its last group holds nine digits that pass the elfproef
    # (157844791). The log line keeps the whole id (a UUID is never a BSN), on every run.
    document = new_document(ws_a, document_id=uuid.UUID("a06eec56-b971-492a-86a8-6df157844791"))

    def broken(**kwargs: object) -> None:
        raise ValueError("Belastingdienst Jan de Vries")

    monkeypatch.setattr(steps, "decide_confirmation", broken)
    with caplog.at_level(logging.INFO):
        run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert document.extractions.count() > 0
        assert not Task.objects.filter(document=document).exists()
    line = next(r.getMessage() for r in caplog.records if "while confirming" in r.getMessage())
    assert line == f"Unexpected ValueError while confirming document {document.id}"
    assert "Jan de Vries" not in caplog.text


def test_when_applying_the_picks_failed_the_letter_is_not_confirmed(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No label or person to pick: without the step nothing is open, so the "nothing
    # open" rail alone would pass vacuously.
    switch_on(ws_a, organise=True)
    document = new_document(ws_a)

    def broken(document: Document) -> int:
        raise RuntimeError("stuk")

    monkeypatch.setattr(steps, "apply_open_proposals", broken)
    run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW


def broken_organise(document: Document, text: str, persons: object, ai_choices: object) -> None:
    raise RuntimeError("Jan de Vries")


@pytest.mark.parametrize("organise_on", [False, True])
def test_a_failed_organise_step_stops_the_confirm_whatever_the_switches(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, organise_on: bool
) -> None:
    switch_on(ws_a, organise=organise_on)
    document = new_document(ws_a)
    monkeypatch.setattr(steps, "organise_processed", broken_organise)

    run(ws_a, document, Answering())

    after = stored(ws_a, document)
    assert (after.status, after.confirmed_by_ai) == ("needs_review", False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not Task.objects.filter(document=document).exists()


def test_a_failed_organise_step_stops_applying_proposals_left_open(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A retry after `mark_failed`: a strong name match from the first run is still open.
    switch_on(ws_a, organise=True)
    person = make_person(ws_a, "Jan de Vries")
    document = new_document(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        locked = Document.objects.select_for_update().get(id=document.id)
        suggestions.propose(
            locked,
            action=DocumentSuggestion.Action.ADD_ADDRESSEE,
            person=person,
            origin=DocumentSuggestion.Origin.NAME_MATCH,
            quote="Jan de Vries",
            confidence=Decimal("0.950"),
            preselected=True,
        )
    applied: list[object] = []

    def counting(locked: Document) -> int:
        applied.append(locked.id)
        return 0

    monkeypatch.setattr(steps, "organise_processed", broken_organise)
    monkeypatch.setattr(steps, "apply_open_proposals", counting)

    run(ws_a, document, Answering())

    assert applied == []
    after = stored(ws_a, document)
    assert (after.status, after.confirmed_by_ai) == ("needs_review", False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not DocumentAddressee.objects.filter(document=document).exists()
        assert DocumentSuggestion.objects.get(document=document).state == "open"


def test_a_refused_validation_is_logged_at_info_with_the_id_only(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    def refused(document: Document, data: ConfirmIn) -> None:
        raise ApiError(422, "validation_error", "Jan de Vries")

    monkeypatch.setattr(review, "confirm_automatically", refused)
    with caplog.at_level(logging.INFO):
        run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.NEEDS_REVIEW
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    line = next(r for r in caplog.records if "not confirmed" in r.getMessage())
    assert line.levelno == logging.INFO
    assert line.getMessage() == (
        f"Document {document.id} not confirmed by AI: the review did not pass validation"
    )
    assert "Jan de Vries" not in caplog.text


def test_the_rules_of_trigger_confirmed_run_exactly_once(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.rules import triggers

    calls: list[object] = []
    original = triggers.on_confirmed

    def counting(document: Document) -> None:
        calls.append(document.id)
        original(document)

    monkeypatch.setattr(triggers, "on_confirmed", counting)
    switch_on(ws_a)
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    assert stored(ws_a, document).status == Document.Status.DONE
    assert calls == [document.id]


def test_confirm_automatically_never_sets_the_organisation(ws_a: Workspace) -> None:
    document = new_document(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        label = Label.objects.create(workspace=ws_a, name="Belasting")
        review.confirm_automatically(
            document,
            ConfirmIn(
                sender="Belastingdienst",
                document_type="assessment",
                letter_date=date(2026, 11, 3),
                summary="",
                summary_by_ai=True,
                tasks=[],
                sets_organisation=True,
                label_ids=[label.id],
            ),
        )
        assert not DocumentLabel.objects.filter(document=document).exists()


def test_a_task_the_person_ticked_off_is_not_created_again_after_a_reopen(
    ws_a: Workspace,
) -> None:
    from apps.documents import services

    switch_on(ws_a)
    document = new_document(ws_a)
    run(ws_a, document, Answering())
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Task.objects.filter(document=document).update(status=Task.Status.DONE)
        services.reopen_document(workspace=ws_a, user=admin, document_id=document.id)
        review.confirm_document(
            workspace=ws_a,
            user=admin,
            document_id=document.id,
            data=ConfirmIn(
                sender="Belastingdienst",
                document_type="assessment",
                letter_date=date(2026, 11, 3),
                summary="",
                summary_by_ai=False,
                tasks=[
                    TaskIn(
                        type="pay",
                        description="Betaal de aanslag",
                        deadline=date(2026, 12, 1),
                        deadline_source="in_document",
                        deadline_quote="vóór 1 december 2026",
                    ),
                    TaskIn(
                        type="respond",
                        description="Bel de Belastingdienst",
                        deadline_source="manual",
                    ),
                ],
            ),
        )
        tasks = list(Task.objects.filter(document=document).order_by("description"))
    assert [(t.description, t.status, t.created_by_ai) for t in tasks] == [
        ("Bel de Belastingdienst", "open", False),
        ("Betaal de aanslag", "done", True),
    ]


def _organised_by_ai(workspace: Workspace) -> tuple[Document, Label, object]:
    """A letter the AI organised and confirmed: label Gezondheid and Jan de Vries, automatic."""
    switch_on(workspace, organise=True)
    with workspace_context(workspace.id, actor=SYSTEM):
        label = Label.objects.create(workspace=workspace, name="Gezondheid")
    person = make_person(workspace, "Jan de Vries")
    document = new_document(workspace)
    run(workspace, document, Answering(labels={"Gezondheid": 0.9}))
    assert stored(workspace, document).confirmed_by_ai is True
    with workspace_context(workspace.id, actor=SYSTEM):
        assert DocumentLabel.objects.get(document=document).automatic is True
        assert DocumentAddressee.objects.get(document=document).automatic is True
    return document, label, person


def _person_review(label: Label, person: object, *, sets_organisation: bool) -> ConfirmIn:
    return ConfirmIn(
        sender="Belastingdienst",
        document_type="assessment",
        letter_date=date(2026, 11, 3),
        summary="",
        summary_by_ai=False,
        tasks=[],
        sets_organisation=sets_organisation,
        label_ids=[label.id] if sets_organisation else [],
        addressee_ids=[person.id] if sets_organisation else [],  # type: ignore[attr-defined]
    )


def _undoable(workspace: Workspace, document: Document) -> dict[str, bool]:
    from apps.documents import services
    from apps.documents.schemas import DocumentEventOut

    membership = Membership.objects.get(workspace=workspace, role="admin")
    with workspace_context(workspace.id, actor=membership.user_id):
        events = services.list_document_events(membership=membership, document_id=document.id)
    return {
        e.kind: DocumentEventOut.resolve_can_undo(e)
        for e in events
        if e.kind in ("label_added", "addressee_added")
    }


def test_a_persons_confirm_with_the_organisation_takes_the_automatic_links_over(
    ws_a: Workspace,
) -> None:
    from apps.documents import services

    document, label, person = _organised_by_ai(ws_a)
    assert _undoable(ws_a, document) == {"label_added": True, "addressee_added": True}
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        services.reopen_document(workspace=ws_a, user=admin, document_id=document.id)
        review.confirm_document(
            workspace=ws_a,
            user=admin,
            document_id=document.id,
            data=_person_review(label, person, sets_organisation=True),
        )
        assert DocumentLabel.objects.get(document=document).automatic is False
        assert DocumentAddressee.objects.get(document=document).automatic is False
    assert _undoable(ws_a, document) == {"label_added": False, "addressee_added": False}
    with workspace_context(ws_a.id, actor=SYSTEM):
        event = DocumentEvent.objects.get(document=document, kind="label_added")
        with pytest.raises(ApiError) as refused:
            services.undo_document_event(
                workspace=ws_a, user=admin, document_id=document.id, event_id=event.id
            )
    assert (refused.value.status, refused.value.code) == (409, "event_not_undoable")


def test_a_hand_edit_leaves_the_flag_of_kept_links_alone(ws_a: Workspace) -> None:
    from apps.documents import services

    document, label, person = _organised_by_ai(ws_a)
    admin = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        services.set_document_labels(
            workspace=ws_a, user=admin, document_id=document.id, label_ids=[label.id]
        )
        services.set_document_addressees(
            workspace=ws_a,
            user=admin,
            document_id=document.id,
            person_ids=[person.id],  # type: ignore[attr-defined]
        )
        assert DocumentLabel.objects.get(document=document).automatic is True
        assert DocumentAddressee.objects.get(document=document).automatic is True
    assert _undoable(ws_a, document) == {"label_added": True, "addressee_added": True}


def test_a_persons_review_of_an_ai_confirmed_letter_is_no_repeat(ws_a: Workspace) -> None:
    # The same review the AI stored, sent by a person: a conflict, as for any other review.
    switch_on(ws_a)
    document = new_document(ws_a)
    run(ws_a, document, Answering())
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ApiError) as refused:
        review.confirm_document(
            workspace=ws_a,
            user=admin_of(ws_a),
            document_id=document.id,
            data=ConfirmIn(
                sender="Belastingdienst",
                document_type="assessment",
                letter_date=date(2026, 11, 3),
                summary="Je moet de aanslag betalen.",
                summary_by_ai=True,
                tasks=[
                    TaskIn(
                        type="pay",
                        description="Betaal de aanslag",
                        deadline=date(2026, 12, 1),
                        deadline_source="in_document",
                        deadline_quote="vóór 1 december 2026",
                    )
                ],
            ),
        )
    assert (refused.value.status, refused.value.code) == (409, "document_not_reviewable")
    done = stored(ws_a, document)
    assert (done.confirmed_by_ai, done.confirmed_by) == (True, None)


# --- An answer that lost an action on the way back (pre-release review of 21-12, A1) -------

_PAY: dict[str, object] = {
    "type": "betalen",
    "omschrijving": "Betaal de aanslag",
    "deadline": {"waarde": "2026-12-01", "bron": "vóór 1 december 2026", "zekerheid": 0.95},
}
# A code that was never sent: restoring the answer leaves this action out. Without it the
# letter would wait for a person (it names a term and this action has no date).
_MADE_UP: dict[str, object] = {
    "type": "reageren",
    "omschrijving": "Bel [TEL_9] voor een afspraak",
    "deadline": {"waarde": None, "bron": None, "zekerheid": 0.0},
}


class _Local(Answering):
    name = "local"


def _switch_on_with(workspace: Workspace, setup: str) -> None:
    """The autopilot's confirm on, with an external service under a preset or a local one."""
    if setup != "local":
        switch_on(workspace)
        choose_privacy(workspace, setup)
        return
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id,
            mode="local",
            base_url="http://ollama:11434/v1",
            model="qwen",
            api_key=None,
        )
        settings_service.configure_autopilot(
            workspace_id=workspace.id,
            organise=False,
            confirm=True,
            acknowledged=True,
            actor=settings_service.Actor(user_id=None, label="api"),
        )


def _answering(setup: str, actions: list[dict[str, object]]) -> Answering:
    answer = {**ANSWER, "acties": actions}
    return _Local(answer) if setup == "local" else Answering(answer)


@pytest.mark.parametrize("setup", ["masked", "strict", "full", "local"])
def test_an_action_left_out_for_an_unknown_code_stops_the_confirm(
    ws_a: Workspace, setup: str
) -> None:
    _switch_on_with(ws_a, setup)
    document = new_document(ws_a)

    run(ws_a, document, _answering(setup, [_PAY, _MADE_UP]))

    done = stored(ws_a, document)
    assert done.status == Document.Status.NEEDS_REVIEW
    assert not done.confirmed_by_ai


@pytest.mark.parametrize("setup", ["masked", "strict", "full", "local"])
def test_the_same_answer_without_that_action_is_confirmed(ws_a: Workspace, setup: str) -> None:
    _switch_on_with(ws_a, setup)
    document = new_document(ws_a)

    run(ws_a, document, _answering(setup, [_PAY]))

    done = stored(ws_a, document)
    assert done.status == Document.Status.DONE
    assert done.confirmed_by_ai


# --- Only a letter the AI was asked everything about (AI and privacy, part A) ---------------


def _set_task(workspace: Workspace, task: str, on: bool) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure_tasks(
            workspace_id=workspace.id,
            changes={task: on},
            acknowledged=True,
            actor=settings_service.Actor(),
        )


class _SwitchedOnMeanwhile(Answering):
    """While the service reads, an administrator switches the task and confirming on."""

    def __init__(self, workspace: Workspace, task: str) -> None:
        super().__init__()
        self.workspace = workspace
        self.task = task
        self.asked: list[frozenset[str]] = []

    def extract(self, request: ExtractionRequest) -> str:
        self.asked.append(request.tasks)
        _set_task(self.workspace, self.task, True)
        switch_on(self.workspace)
        return super().extract(request)


@pytest.mark.parametrize("was_off", [True, False])
@pytest.mark.parametrize("task", ["payment", "persons"])
def test_a_letter_asked_without_a_task_is_never_confirmed(
    ws_a: Workspace, task: str, was_off: bool
) -> None:
    """Also when the task and confirming are both on again once the answer is stored. Asked in
    full, the same letter is confirmed: only the request stops it."""
    switch_on(ws_a)
    if was_off:
        _set_task(ws_a, task, False)
    document = new_document(ws_a)
    provider = _SwitchedOnMeanwhile(ws_a, task)

    run(ws_a, document, provider)

    (asked,) = provider.asked
    assert (task not in asked) is was_off
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.autopilot_in_force(ws_a.id).confirm is True
    done = stored(ws_a, document)
    assert done.confirmed_by_ai is not was_off
    assert done.status == (Document.Status.NEEDS_REVIEW if was_off else Document.Status.DONE)


@pytest.mark.parametrize("was_off", [True, False])
def test_a_letter_asked_without_actions_is_never_confirmed(
    ws_a: Workspace, was_off: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """The same letter and the same answer with a dated task: only the request differs, and the
    log says that nobody asked."""
    switch_on(ws_a)
    if was_off:
        _set_task(ws_a, "actions", False)
    document = new_document(ws_a)
    provider = _SwitchedOnMeanwhile(ws_a, "actions")

    with caplog.at_level(logging.INFO):
        run(ws_a, document, provider)

    done = stored(ws_a, document)
    assert done.confirmed_by_ai is not was_off
    assert done.status == (Document.Status.NEEDS_REVIEW if was_off else Document.Status.DONE)
    refusal = f"Document {document.id} not confirmed by AI: it was not asked for actions"
    assert (refusal in caplog.messages) is was_off


class _SwitchedOffMeanwhile(Answering):
    """While the service reads, an administrator switches the task off."""

    def __init__(self, workspace: Workspace, task: str) -> None:
        super().__init__()
        self.workspace = workspace
        self.task = task

    def extract(self, request: ExtractionRequest) -> str:
        assert self.task in request.tasks
        _set_task(self.workspace, self.task, False)
        return super().extract(request)


@pytest.mark.parametrize("task", ["actions", "payment", "persons"])
def test_a_task_switched_off_while_the_service_reads_stops_the_confirm(
    ws_a: Workspace, task: str
) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    run(ws_a, document, _SwitchedOffMeanwhile(ws_a, task))

    done = stored(ws_a, document)
    assert (done.status, done.confirmed_by_ai) == (Document.Status.NEEDS_REVIEW, False)
    # The answer itself is kept, as proposals.
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert set(done.extractions.values_list("provider", flat=True)) == {"fake"}


def test_without_a_summary_a_letter_is_still_confirmed(ws_a: Workspace) -> None:
    switch_on(ws_a)
    _set_task(ws_a, "summary", False)
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    done = stored(ws_a, document)
    assert (done.status, done.confirmed_by_ai, done.summary) == (Document.Status.DONE, True, "")
    assert done.summary_by_ai is False


@pytest.mark.parametrize("silent", [True, False])
def test_an_answer_that_does_not_say_who_else_it_is_for_is_never_confirmed(
    ws_a: Workspace, silent: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """Asked for persons, an answer without `nieuwe_personen` is kept as proposals only: with
    the field empty (the same answer in the other tests) it is confirmed."""
    switch_on(ws_a)
    document = new_document(ws_a)
    answer = {key: value for key, value in ANSWER.items() if key != "nieuwe_personen"}
    if not silent:
        answer["nieuwe_personen"] = []

    with caplog.at_level(logging.INFO):
        run(ws_a, document, Answering(answer))

    done = stored(ws_a, document)
    assert done.confirmed_by_ai is not silent
    assert done.status == (Document.Status.NEEDS_REVIEW if silent else Document.Status.DONE)
    refusal = (
        f"Document {document.id} not confirmed by AI: its answer does not say who else it is for"
    )
    assert (refusal in caplog.messages) is silent
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert set(done.extractions.values_list("provider", flat=True)) == {"fake"}


class _WithoutAddressees(Answering):
    """An answer without the field `op_naam_van`."""

    def extract(self, request: ExtractionRequest) -> str:
        self.offered = len(request.persons)
        body = json.loads(super().extract(request))
        del body["op_naam_van"]
        return json.dumps(body)


@pytest.mark.parametrize(
    ("listed", "silent", "confirmed"),
    [
        (True, True, False),
        # An empty list says "nobody".
        (True, False, True),
        # Without a person to choose from the field was not asked.
        (False, True, True),
    ],
)
def test_an_answer_that_skips_the_addressee_is_never_confirmed(
    ws_a: Workspace,
    listed: bool,
    silent: bool,
    confirmed: bool,
    caplog: pytest.LogCaptureFixture,
) -> None:
    switch_on(ws_a)
    if listed:
        make_person(ws_a, "Jan de Vries")
    document = new_document(ws_a)
    provider = _WithoutAddressees() if silent else Answering()

    with caplog.at_level(logging.INFO):
        run(ws_a, document, provider)

    if isinstance(provider, _WithoutAddressees):
        assert provider.offered == (1 if listed else 0)
    done = stored(ws_a, document)
    assert done.confirmed_by_ai is confirmed
    assert done.status == (Document.Status.DONE if confirmed else Document.Status.NEEDS_REVIEW)
    refusal = f"Document {document.id} not confirmed by AI: its answer does not say who it is for"
    assert (refusal in caplog.messages) is not confirmed
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert set(done.extractions.values_list("provider", flat=True)) == {"fake"}
