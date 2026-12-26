"""The check right before each request to the AI service (final reviews of AI and privacy, part
A): masking takes a while and the first of two tries longer, so whatever the request was made
from may have changed by then. It goes only when nothing did, else it is made anew."""

import logging
from collections.abc import Callable
from uuid import UUID

import pytest
from django.db import connection
from django.utils import timezone

from apps.documents.models import Document
from apps.labels.models import Label
from apps.people.models import Person
from apps.pipeline import jobs, outgoing, settings_service, steps
from apps.pipeline.errors import PostponedError
from apps.pipeline.models import PRIVACY_CATEGORIES, AIRequestLog, AISettings
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.ai_privacy_support import (
    choose_privacy,
    external_with_consent,
    keep_from_ai,
    own_network,
)
from tests.documents_support import admin_of
from tests.test_pipeline_exclusions import labelled, log, outcomes, private, read_by
from tests.test_pipeline_steps import TODAY, FakeProvider, answer, make_document, state

pytestmark = pytest.mark.usefixtures("without_preset_rules")

TEXT = "Stroomlijn Energie\nGeachte mevrouw Hendriks,\nUw huis: Kerkstraat 12, 3571 KB Utrecht."
ELSEWHERE = "https://llm.example.com/v1"

Change = Callable[[Workspace, Document], None]


class _Service(FakeProvider):
    """A service as `provider_for` makes it from what is stored at that moment."""

    def __init__(self, base_url: str, *answers: str) -> None:
        super().__init__(*answers)
        self.base_url = base_url


class _Factory:
    """Every provider the reading asked for, in order. They share the answers."""

    def __init__(self, *answers: str) -> None:
        self.answers = answers or (answer(),)
        self.made: list[_Service] = []
        self.during_call: Callable[[], None] = lambda: None

    def __call__(self, workspace_id: UUID) -> _Service | None:
        row = AISettings.objects.get(workspace_id=workspace_id)
        if row.mode == AISettings.Mode.OFF or row.paused:
            return None
        service = _Service(row.base_url, *self.answers[len(self.requests) :])
        service.name = "local" if row.mode == AISettings.Mode.LOCAL else "fake"
        service.during_call = self.during_call
        self.made.append(service)
        return service

    @property
    def asked(self) -> list[_Service]:
        return [service for service in self.made if service.requests]

    @property
    def requests(self) -> list[object]:
        return [request for service in self.made for request in service.requests]


def _change_while_masking(
    monkeypatch: pytest.MonkeyPatch, *changes: Callable[[], None]
) -> list[bool]:
    """Run the n-th change while the n-th request is made. Returns whether a transaction was
    open then, once per request made."""
    done: list[bool] = []
    real = outgoing.prepare
    waiting = list(changes)

    def prepare(*args: object, **kwargs: object) -> outgoing.Outgoing:
        made = real(*args, **kwargs)  # type: ignore[arg-type]
        if waiting:
            waiting.pop(0)()
        # After the change: one that raised is not counted (the pipeline swallows it).
        done.append(connection.in_atomic_block)
        return made

    monkeypatch.setattr(steps, "prepare", prepare)
    return done


def _run(workspace: Workspace, document: Document, factory: _Factory) -> None:
    steps.run_pipeline(workspace.id, document.id, provider_factory=factory, today=lambda: TODAY)


def _letter(workspace: Workspace) -> Document:
    return make_document(workspace, text=TEXT, status=Document.Status.PROCESSING)


def _reason(workspace: Workspace, document: Document) -> str:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Document.objects.get(id=document.id).ai_kept_reason


def _pause(workspace: Workspace, _document: Document) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.set_paused(
            workspace_id=workspace.id, paused=True, actor=settings_service.Actor()
        )


def _off(workspace: Workspace, _document: Document) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id, mode="off", base_url="", model="", api_key=None
        )


def _private(_workspace: Workspace, document: Document) -> None:
    private(document)


def _flag(workspace: Workspace, document: Document) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(never_to_ai=True)


def _label(_workspace: Workspace, document: Document) -> None:
    labelled(document, never_to_ai=True)


def _choice(workspace: Workspace, _document: Document) -> None:
    keep_from_ai(workspace, "sender", sender="Stroomlijn Energie")


def _move(workspace: Workspace, *, key: str = "nep-andere") -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id, mode="external", base_url=ELSEWHERE, model="m",
            api_key=key, consent=True,
        )  # fmt: skip


def _strict(workspace: Workspace) -> None:
    choose_privacy(workspace, "strict")


# --- stop ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "outcome", "reason"),
    [
        (_private, ["excluded_private"], ""),
        (_flag, ["excluded_flag"], ""),
        (_label, ["excluded_label"], ""),
        (_choice, ["excluded_choice"], "sender"),
        (_pause, [], "paused"),
        (_off, [], ""),
    ],
)
def test_a_change_while_masking_that_keeps_the_letter_stops_the_request(
    ws_a: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    change: Change,
    outcome: list[str],
    reason: str,
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(monkeypatch, lambda: change(ws_a, document))

    _run(ws_a, document, factory)

    assert len(made) == 1
    assert factory.requests == []
    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert read_by(ws_a, document) <= {"plain"}
    assert outcomes(ws_a) == outcome
    assert _reason(ws_a, document) == reason


# --- make it anew --------------------------------------------------------------------------


def test_a_stricter_preset_while_masking_is_what_goes(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(monkeypatch, lambda: _strict(ws_a))

    _run(ws_a, document, factory)

    assert len(made) == 2
    [service] = factory.asked
    [request] = service.requests
    assert "Hendriks" not in request.text  # Gemaskeerd lets this name through
    assert request.labels == ()
    [row] = log(ws_a)
    assert (row.outcome, row.preset) == ("sent", "strict")
    assert "label_names" not in row.shared


def test_a_task_switched_off_while_masking_is_not_asked(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()

    def off() -> None:
        with workspace_context(ws_a.id, actor=SYSTEM):
            settings_service.configure_tasks(
                workspace_id=ws_a.id,
                changes={"persons": False, "labels": False},
                acknowledged=False,
                actor=settings_service.Actor(),
            )

    made = _change_while_masking(monkeypatch, off)

    _run(ws_a, document, factory)

    assert len(made) == 2
    [service] = factory.asked
    [request] = service.requests
    assert "persons" not in request.tasks
    assert (request.persons, request.labels) == ((), ())


def test_another_service_while_masking_gets_the_request_and_the_old_one_nothing(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(monkeypatch, lambda: _move(ws_a))

    _run(ws_a, document, factory)

    assert len(made) == 2
    assert [service.base_url for service in factory.asked] == [ELSEWHERE]
    assert outcomes(ws_a) == ["sent"]


def test_another_key_while_masking_is_the_one_used(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    _move(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(monkeypatch, lambda: _move(ws_a, key="nep-nieuwe"))

    _run(ws_a, document, factory)

    assert len(made) == 2
    # Made from the settings after the change: never the first one.
    assert factory.asked != []
    assert factory.asked[0] is not factory.made[0]


def test_from_outside_to_the_own_network_while_masking(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(monkeypatch, lambda: own_network(ws_a))

    _run(ws_a, document, factory)

    assert len(made) == 2
    assert [service.name for service in factory.asked] == ["local"]
    assert read_by(ws_a, document) == {"local"}
    assert [row.host for row in log(ws_a)] == ["local"]


def test_a_person_added_while_masking_is_masked(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = make_document(ws_a, text="Voor Aagje Hendriks.", status="processing")
    factory = _Factory()

    def add() -> None:
        with workspace_context(ws_a.id, actor=SYSTEM):
            Person.objects.create(workspace=ws_a, display_name="Aagje Hendriks")

    made = _change_while_masking(monkeypatch, add)

    _run(ws_a, document, factory)

    assert len(made) == 2
    [service] = factory.asked
    assert "Hendriks" not in service.requests[0].text


def test_a_label_marked_never_to_ai_while_masking_stays_out_of_the_list(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The letter does not carry it: it may go, without the name of that label."""
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        label = Label.objects.create(workspace=ws_a, name="Scheiding")
    document = _letter(ws_a)
    factory = _Factory()

    def mark() -> None:
        with workspace_context(ws_a.id, actor=SYSTEM):
            Label.objects.filter(id=label.id).update(never_to_ai=True)

    made = _change_while_masking(monkeypatch, mark)

    _run(ws_a, document, factory)

    assert len(made) == 2
    [service] = factory.asked
    assert "Scheiding" not in [choice.name for choice in service.requests[0].labels]


@pytest.mark.parametrize("preset", ["masked", "strict"])
def test_a_sender_confirmed_while_masking_counts_only_under_strict(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, preset: str
) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, preset)
    document = _letter(ws_a)
    factory = _Factory()

    def confirm_another() -> None:
        make_document(
            ws_a,
            text="Een eerdere brief.",
            status="done",
            sender="Stroomlijn Energie",
            confirmed_at=timezone.now(),
            scanned_by_id=admin_of(ws_a).id,
        )

    made = _change_while_masking(monkeypatch, confirm_another)

    _run(ws_a, document, factory)

    assert len(made) == (2 if preset == "strict" else 1)
    [service] = factory.asked
    assert ("Stroomlijn" in service.requests[0].text) is (preset == "masked")


def test_a_change_that_the_request_was_not_made_from_changes_nothing(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()

    def autopilot() -> None:
        with workspace_context(ws_a.id, actor=SYSTEM):
            settings_service.configure_autopilot(
                workspace_id=ws_a.id,
                organise=True,
                acknowledged=True,
                actor=settings_service.Actor(),
            )

    made = _change_while_masking(monkeypatch, autopilot)

    _run(ws_a, document, factory)

    assert len(made) == 1
    assert len(factory.requests) == 1


# --- no endless loop -----------------------------------------------------------------------


def test_a_second_change_postpones_the_letter(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(
        monkeypatch, lambda: _strict(ws_a), lambda: choose_privacy(ws_a, "masked")
    )

    with caplog.at_level(logging.INFO), pytest.raises(PostponedError):
        _run(ws_a, document, factory)

    assert len(made) == 2
    assert factory.requests == []
    assert log(ws_a) == []
    assert state(ws_a, document) == ("processing", "", [])
    assert f"Document {document.id} postponed: the AI settings keep changing" in caplog.messages

    # The job's next attempt starts with what is stored then.
    _run(ws_a, document, factory)

    assert len(factory.requests) == 1
    assert outcomes(ws_a) == ["sent"]


def test_postponed_on_the_last_attempt_the_letter_does_not_fail(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    _change_while_masking(
        monkeypatch, lambda: _strict(ws_a), lambda: choose_privacy(ws_a, "masked")
    )

    jobs.run_job(
        ws_a.id,
        document.id,
        attempts=jobs.MAX_ATTEMPTS - 1,
        run=lambda _workspace, _document: _run(ws_a, document, _Factory()),
    )

    assert state(ws_a, document)[:2] == ("processing", "")


# --- the second try ------------------------------------------------------------------------


def test_the_second_try_follows_a_preset_changed_during_the_first(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory("geen JSON", answer())

    def once() -> None:
        with workspace_context(ws_a.id, actor=SYSTEM):
            if AISettings.objects.get().privacy_preset == AISettings.Privacy.MASKED:
                settings_service.configure_privacy(
                    workspace_id=ws_a.id,
                    preset="strict",
                    categories=PRIVACY_CATEGORIES,
                    acknowledged=False,
                    actor=settings_service.Actor(),
                )

    factory.during_call = once

    _run(ws_a, document, factory)

    first, second = [request for service in factory.made for request in service.requests]
    assert "Hendriks" in first.text
    assert "Hendriks" not in second.text
    assert [(row.outcome, row.preset) for row in log(ws_a)] == [
        ("failed", "masked"),
        ("sent", "strict"),
    ]


# --- where it runs -------------------------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_no_transaction_is_open_while_masking_again_or_asking(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    factory = _Factory()
    made = _change_while_masking(monkeypatch, lambda: _strict(ws_a))

    _run(ws_a, document, factory)

    assert made == [False, False]
    [service] = factory.asked
    assert service.in_transaction == [False]


# --- "op pauze" is said only when the pause is the reason ----------------------------------


@pytest.mark.parametrize("why", [_private, _flag, _label, _choice])
def test_a_letter_that_would_not_go_anyway_does_not_say_paused(
    ws_a: Workspace, why: Change
) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    why(ws_a, document)
    _pause(ws_a, document)

    _run(ws_a, document, _Factory())

    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert _reason(ws_a, document) == ""
    assert log(ws_a) == []


def test_a_private_letter_on_the_own_network_does_say_paused(ws_a: Workspace) -> None:
    """There it would have been read."""
    own_network(ws_a)
    document = _letter(ws_a)
    private(document)
    _pause(ws_a, document)

    _run(ws_a, document, _Factory())

    assert _reason(ws_a, document) == "paused"


def test_a_letter_kept_before_the_pause_has_its_own_reason(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kept for its flag; the flag goes and the pause comes before the letter is stored."""
    external_with_consent(ws_a)
    document = make_document(ws_a, text=TEXT, status="processing", never_to_ai=True)
    real = steps._record_kept

    def then_paused(*args: object, **kwargs: object) -> None:
        real(*args, **kwargs)  # type: ignore[arg-type]
        with workspace_context(ws_a.id, actor=SYSTEM):
            Document.objects.filter(id=document.id).update(never_to_ai=False)
        _pause(ws_a, document)

    monkeypatch.setattr(steps, "_record_kept", then_paused)

    _run(ws_a, document, _Factory())

    assert outcomes(ws_a) == [AIRequestLog.Outcome.EXCLUDED_FLAG]
    assert _reason(ws_a, document) == ""
