"""Letters no AI service may read (AI privacy, PR A): a private letter never goes to an
external service (a local one may read it), a letter marked "niet naar AI" or with a label
marked "nooit naar AI" goes to none. Such a letter is read as with AI off: plain reading,
no AI proposals, nothing of the autopilot. Every reading with AI on leaves one send log row.
"""

import pytest

from apps.documents.models import (
    Document,
    DocumentAddressee,
    DocumentLabel,
    DocumentSuggestion,
    Extraction,
)
from apps.labels.models import Label
from apps.pipeline import exclusions, plain_reading, settings_service
from apps.pipeline.errors import PermanentError, RetryableError
from apps.pipeline.models import AIRequestLog, AISettings
from apps.pipeline.own_network import AddressRefusedError
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import admin_of
from tests.test_pipeline_steps import (
    FakeProvider,
    answer,
    make_document,
    make_person,
    run,
    state,
)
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


def local_provider() -> FakeProvider:
    """A provider as `provider_for` gives it for the own network: named `local`."""
    provider = FakeProvider(answer())
    provider.name = "local"
    return provider


def ai_on(workspace: Workspace, mode: str) -> FakeProvider:
    """AI on in `mode` (`external` or `local`), with the provider `provider_for` would give."""
    if mode == "local":
        local(workspace)
        return local_provider()
    external(workspace)
    return FakeProvider(answer())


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
    provider = local_provider()

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert read_by(ws_a, document) == {"local"}
    [row] = log(ws_a)
    assert (row.host, row.outcome, row.notice_version) == ("local", "sent", 0)


def test_a_refused_address_fails_the_letter_and_is_logged_as_failed(ws_a: Workspace) -> None:
    """A local service whose name leads off the own network was never connected to. The send
    log has no outcome of its own for it: the letter's failure code says why."""
    local(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider(AddressRefusedError())
    provider.name = "local"

    with pytest.raises(PermanentError, match="ai_address_refused"):
        run(ws_a, document, provider)

    [row] = log(ws_a)
    assert (row.host, row.outcome, row.notice_version) == ("local", "failed", 0)


def test_local_needs_both_the_mode_and_the_provider(ws_a: Workspace) -> None:
    """The mode says `local`, the provider was made for another address (the mode changed
    in between): nothing goes to the old service, and the letter is read as with AI off."""
    local(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert log(ws_a) == []


@pytest.mark.parametrize("moved_to", ["local", "another address"])
def test_a_service_left_during_the_first_try_gets_no_second(ws_a: Workspace, moved_to: str) -> None:
    """The consent in force is no longer for the service the reading started with."""
    external(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider("geen JSON", answer())
    provider.base_url = settings_service.DEFAULT_EXTERNAL_URL

    def moved() -> None:
        if moved_to == "local":
            local(ws_a)
            return
        with workspace_context(ws_a.id, actor=SYSTEM):
            settings_service.configure(
                workspace_id=ws_a.id, mode="external", base_url="https://llm.example.com/v1",
                model="m", api_key="nep-sleutel-voor-tests", consent=True,
            )  # fmt: skip

    provider.during_call = moved

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert outcomes(ws_a) == ["failed"]


def test_without_a_known_mode_a_private_letter_counts_as_going_outside(ws_a: Workspace) -> None:
    """Fail closed: a provider named `local` without settings that say so is outside."""
    document = make_document(ws_a)
    private(document)
    provider = local_provider()

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_private"]


@pytest.mark.parametrize("mode", ["external", "local"])
def test_a_letter_marked_niet_naar_ai_goes_to_no_service(ws_a: Workspace, mode: str) -> None:
    provider = ai_on(ws_a, mode)
    document = make_document(ws_a, never_to_ai=True)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert outcomes(ws_a) == ["excluded_flag"]


@pytest.mark.parametrize("mode", ["external", "local"])
def test_a_letter_with_a_never_to_ai_label_goes_to_no_service(ws_a: Workspace, mode: str) -> None:
    provider = ai_on(ws_a, mode)
    document = make_document(ws_a)
    labelled(document, never_to_ai=True)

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
    # The letter names Jan de Vries in full: with the autopilot asked, the name match
    # would be applied; on a kept letter it stays a proposal.
    jan = make_person(ws_a, "Jan de Vries")
    document = make_document(
        ws_a,
        text="T.a.v. Jan de Vries\nBelastingdienst\nU moet betalen vóór 1 december 2026.",
        never_to_ai=True,
    )
    provider = FakeProvider(answer())

    run(ws_a, document, provider)

    assert provider.requests == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        stored = Document.objects.get(id=document.id)
        linked = DocumentAddressee.objects.filter(document=document, person=jan).exists()
        (suggestion,) = DocumentSuggestion.objects.filter(document=document, person=jan)
    assert (stored.status, stored.confirmed_by_ai, stored.has_automatic_link) == (
        "needs_review",
        False,
        False,
    )
    assert not linked
    assert (suggestion.origin, suggestion.state) == ("name_match", "open")


def test_a_sent_letter_is_logged_with_host_model_counts_and_notice(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a, text="Uw BSN [BSN] en nog eens [BSN].\nBetaal vóór 1 mei.")

    run(ws_a, document, FakeProvider(answer()))

    [row] = log(ws_a)
    assert (row.document_id, row.host, row.model, row.preset, row.outcome) == (
        document.id,
        "fake",
        "fake-1",
        "masked",
        "sent",
    )
    # The default preset `masked`: every category, and the BSN always.
    assert row.masked_counts == {"names": 0, "addresses": 0, "contact": 0, "numbers": 0, "bsn": 2}
    assert row.notice_version == settings_service.EXTERNAL_NOTICE_VERSION


def test_the_log_holds_the_notice_version_the_admin_agreed_to(ws_a: Workspace) -> None:
    """Not the code's current version: a consent under an older notice says so."""
    external(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=7)
    document = make_document(ws_a)

    run(ws_a, document, FakeProvider(answer()))

    [row] = log(ws_a)
    assert row.notice_version == 7


def test_consent_stores_the_notice_version_and_local_has_none(ws_a: Workspace) -> None:
    external(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        agreed = AISettings.objects.get().external_notice_version
    local(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        after_local = AISettings.objects.get().external_notice_version

    assert (agreed, after_local) == (settings_service.EXTERNAL_NOTICE_VERSION, 0)


@pytest.mark.parametrize(
    ("change", "outcome"), [("private", "excluded_private"), ("flag", "excluded_flag")]
)
def test_the_second_attempt_is_checked_again(ws_a: Workspace, change: str, outcome: str) -> None:
    """The first answer is no use; meanwhile the letter was made private or marked: the
    text is not sent a second time. The log says the text went out once (`failed`, with
    its counts), not that it was kept (`outcome`): it was not."""
    external(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider("geen JSON", answer())

    def changed_during_the_first_call() -> None:
        provider.during_call = lambda: None
        if change == "private":
            private(document)
        else:
            with workspace_context(ws_a.id, actor=SYSTEM):
                Document.objects.filter(id=document.id).update(never_to_ai=True)

    provider.during_call = changed_during_the_first_call

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert outcomes(ws_a) == ["failed"] != [outcome]
    [row] = log(ws_a)
    assert row.masked_counts["bsn"] == 0


def test_two_answers_of_no_use_are_logged_as_failed(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider("geen JSON")

    with pytest.raises(PermanentError):
        run(ws_a, document, provider)

    # One row per request that left.
    assert len(provider.requests) == 2
    assert outcomes(ws_a) == ["failed", "failed"]


def test_ai_switched_off_before_the_request_sends_nothing(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    external(ws_a)
    document = make_document(ws_a)
    provider = FakeProvider(answer())
    real = exclusions.exclusion

    def switched_off_after_the_first_look(
        current: Document, *, outside: bool
    ) -> AIRequestLog.Outcome | None:
        with workspace_context(ws_a.id, actor=SYSTEM):
            settings_service.configure(
                workspace_id=ws_a.id, mode="off", base_url="", model="", api_key=None
            )
        return real(current, outside=outside)

    monkeypatch.setattr("apps.pipeline.steps.exclusion", switched_off_after_the_first_look)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert read_by(ws_a, document) == {plain_reading.PROVIDER}
    assert log(ws_a) == []


def test_a_private_letter_never_shows_another_reason(ws_a: Workspace) -> None:
    """Locally a private letter may be read; kept back for its flag or label, the log still
    says only `excluded_private`, so an admin who cannot see it learns nothing more."""
    provider = ai_on(ws_a, "local")
    document = make_document(ws_a, never_to_ai=True)
    private(document)
    labelled(document, never_to_ai=True)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_private"]


def test_a_failed_request_is_logged_as_failed_and_raised_again(ws_a: Workspace) -> None:
    external(ws_a)
    document = make_document(ws_a)

    with pytest.raises(RetryableError):
        run(ws_a, document, FakeProvider(RetryableError("ai_unavailable")))

    [row] = log(ws_a)
    # The text left under the default preset `masked`: its counts, every category.
    assert (row.outcome, row.masked_counts) == (
        "failed",
        {"names": 0, "addresses": 0, "contact": 0, "numbers": 0, "bsn": 0},
    )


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
