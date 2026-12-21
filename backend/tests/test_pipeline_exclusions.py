"""Letters no AI service may read (AI privacy, PR A): a private letter never goes to an
external service (a local one may read it), a letter marked "niet naar AI" or with a label
marked "nooit naar AI" goes to none. Such a letter is read as with AI off: plain reading,
no AI proposals, nothing of the autopilot. Every reading with AI on leaves one send log row.
"""

from collections.abc import Callable

import pytest

from apps.documents.models import Document, DocumentLabel, Extraction
from apps.labels.models import Label
from apps.pipeline import exclusions, plain_reading, settings_service
from apps.pipeline.errors import RetryableError
from apps.pipeline.models import AIRequestLog
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import admin_of
from tests.test_pipeline_steps import FakeProvider, answer, make_document, run, state
from tests.visibility_support import restrict_raw

pytestmark = pytest.mark.usefixtures("without_preset_rules")

LOCAL = "http://ollama:11434/v1"


def external(workspace: Workspace) -> None:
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


def local(workspace: Workspace) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id, mode="local", base_url=LOCAL, model="qwen", api_key=None
        )


def private(document: Document) -> None:
    restrict_raw(document, [admin_of(document.workspace)])


def labelled(document: Document, *, never_to_ai: bool) -> Label:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        label = Label.objects.create(
            workspace_id=document.workspace_id, name="Gevoelig", never_to_ai=never_to_ai
        )
        DocumentLabel.objects.create(
            workspace_id=document.workspace_id, document=document, label=label
        )
    return label


def log(workspace: Workspace) -> list[AIRequestLog]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(AIRequestLog.objects.order_by("created_at"))


def outcomes(workspace: Workspace) -> list[str]:
    return [row.outcome for row in log(workspace)]


def read_by(workspace: Workspace, document: Document) -> set[str]:
    """Who made the letter's proposals: the AI service's name, or plain reading."""
    with workspace_context(workspace.id, actor=SYSTEM):
        return set(Extraction.objects.filter(document=document).values_list("provider", flat=True))


def test_a_private_letter_never_goes_to_an_external_service(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a)
    private(document)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    assert state(ws_a, document)[0] == "needs_review"
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert outcomes(ws_a) == ["excluded_private"]


def test_a_private_letter_is_read_by_a_local_service(ws_a: Workspace) -> None:
    local(ws_a)
    document = make_document(ws_a)
    private(document)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert read_by(ws_a, document) == {"fake"}
    [row] = log(ws_a)
    assert (row.outcome, row.notice_version) == ("sent", 0)


def test_without_a_known_mode_a_private_letter_counts_as_going_outside(ws_a: Workspace) -> None:
    """Fail closed: a provider without settings that say `local` is treated as external."""
    document = make_document(ws_a)
    private(document)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_private"]


@pytest.mark.parametrize("configure", [external, local])
def test_a_letter_marked_niet_naar_ai_goes_to_no_service(
    ws_a: Workspace, configure: Callable[[Workspace], None]
) -> None:
    configure(ws_a)
    document = make_document(ws_a, never_to_ai=True)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert outcomes(ws_a) == ["excluded_flag"]


@pytest.mark.parametrize("configure", [external, local])
def test_a_letter_with_a_never_to_ai_label_goes_to_no_service(
    ws_a: Workspace, configure: Callable[[Workspace], None]
) -> None:
    configure(ws_a)
    document = make_document(ws_a)
    labelled(document, never_to_ai=True)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_label"]


def test_a_label_without_the_flag_keeps_nothing_back(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a)
    labelled(document, never_to_ai=False)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert outcomes(ws_a) == ["sent"]


def test_private_is_the_reason_given_first(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a, never_to_ai=True)
    private(document)
    labelled(document, never_to_ai=True)

    run(ws_a, document, FakeProvider(answer()))

    assert outcomes(ws_a) == ["excluded_private"]


def test_a_letter_made_private_after_the_reading_started_is_caught_before_the_request(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider(answer())
    real = exclusions.exclusion
    calls: list[AIRequestLog.Outcome | None] = []

    def made_private_after_the_first_look(
        current: Document, *, outside: bool
    ) -> AIRequestLog.Outcome | None:
        found = real(current, outside=outside)
        calls.append(found)
        if len(calls) == 1:
            private(document)
        return found

    monkeypatch.setattr("apps.pipeline.steps.exclusion", made_private_after_the_first_look)

    run(ws_a, document, provider)

    assert calls == [None, AIRequestLog.Outcome.EXCLUDED_PRIVATE]
    assert provider.requests == []
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert outcomes(ws_a) == ["excluded_private"]


def test_a_letter_no_longer_processing_before_the_request_is_not_sent(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider(answer())
    real = exclusions.exclusion

    def failed_after_the_first_look(
        current: Document, *, outside: bool
    ) -> AIRequestLog.Outcome | None:
        Document.objects.filter(id=document.id).update(status=Document.Status.FAILED)
        return real(current, outside=outside)

    monkeypatch.setattr("apps.pipeline.steps.exclusion", failed_after_the_first_look)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert state(ws_a, document)[0] == "failed"
    assert log(ws_a) == []


def test_nothing_automatic_happens_to_a_kept_letter(ws_a: Workspace) -> None:
    external(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure_autopilot(
            workspace_id=ws_a.id,
            organise=True,
            confirm=True,
            acknowledged=True,
            actor=settings_service.Actor(user_id=None, label="api"),
        )
    document = make_document(ws_a, never_to_ai=True)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        stored = Document.objects.get(id=document.id)
    assert (stored.status, stored.confirmed_by_ai, stored.has_automatic_link) == (
        "needs_review",
        False,
        False,
    )


def test_a_sent_letter_is_logged_with_host_model_counts_and_notice(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a, text="Uw BSN [BSN] en nog eens [BSN].\nBetaal vóór 1 mei.")

    run(ws_a, document, FakeProvider(answer()))

    [row] = log(ws_a)
    assert (row.document_id, row.host, row.model, row.preset, row.outcome) == (
        document.id,
        "fake",
        "fake-1",
        "full",
        "sent",
    )
    assert row.masked_counts == {"bsn": 2}
    assert row.notice_version == settings_service.EXTERNAL_NOTICE_VERSION


def test_a_failed_request_is_logged_as_failed_and_raised_again(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a)

    with pytest.raises(RetryableError):
        run(ws_a, document, FakeProvider(RetryableError("ai_unavailable")))

    [row] = log(ws_a)
    assert (row.outcome, row.masked_counts) == ("failed", {"bsn": 0})


def test_ai_off_writes_no_log_row(ws_a: Workspace) -> None:
    document = make_document(ws_a, never_to_ai=True)

    run(ws_a, document, None)

    assert state(ws_a, document)[0] == "needs_review"
    assert log(ws_a) == []


def test_the_flag_does_not_touch_other_letters(ws_a: Workspace) -> None:
    external(ws_a)
    kept = make_document(ws_a, never_to_ai=True)
    sent = make_document(ws_a)
    provider = FakeProvider(answer())

    run(ws_a, kept, provider)
    run(ws_a, sent, provider)

    assert len(provider.requests) == 1
    assert {(row.document_id, row.outcome) for row in log(ws_a)} == {
        (kept.id, "excluded_flag"),
        (sent.id, "sent"),
    }
