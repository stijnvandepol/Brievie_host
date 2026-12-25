"""The choices "Nooit naar AI" by person, sender, subject and scan folder (AI and privacy,
part B): a letter one of them holds for goes to no service, external or on the own network. The
send log says only that a choice kept it; which kind stands on the letter itself."""

import json
import logging
from collections.abc import Sequence
from typing import Final
from uuid import UUID

import pytest
from django.db import IntegrityError, connection, transaction
from django.forms.models import model_to_dict
from django.test import Client
from django.utils import timezone

from apps.documents.models import Document, DocumentAddressee, DocumentSuggestion
from apps.people.matching import PersonNames
from apps.people.models import Person
from apps.pipeline import choice_rules, exclusions, jobs, plain_reading, settings_service, steps
from apps.pipeline.choice_rules import Choices
from apps.pipeline.masking import KnownEntities, MaskPolicy, MaskResult, mask_text
from apps.pipeline.models import AIExclusion
from apps.pipeline.providers import ProviderRejected, ProviderUnavailable, user_message
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.ai_privacy_support import choose_privacy, keep_from_ai
from tests.documents_support import admin_of, documents_url
from tests.rules_support import make_rule, text_word
from tests.test_pipeline_exclusions import ai_on, labelled, log, outcomes, private, read_by
from tests.test_pipeline_steps import FakeProvider, answer, make_document, make_person, run, state

pytestmark = pytest.mark.usefixtures("without_preset_rules")

PERSON: Final = "Jan de Vries"
# A choice, a letter it holds for, and the reason on that letter.
KEPT: Final = [
    ({"kind": "person", "person": PERSON}, "Geachte heer J. de Vries,", "person"),
    ({"kind": "sender", "sender": "Vattenfall"}, "Vattenfall\nPostbus 1", "sender"),
    ({"kind": "subject", "code": "health"}, "Uw afspraak op de polikliniek", "subject_health"),
    ({"kind": "source", "code": "watch_folder"}, "Beste lezer", "scan_folder"),
]
ORDINARY: Final = "Stroomlijn Energie\nGeachte mevrouw Bakker,\nUw meterstand is verwerkt."


def _choose(workspace: Workspace, choice: dict[str, str]) -> None:
    """Store `choice`; its person is made when there is none of that name yet."""
    person = None
    if "person" in choice:
        with workspace_context(workspace.id, actor=SYSTEM):
            person = Person.objects.filter(display_name=choice["person"]).first()
        person = person or make_person(workspace, choice["person"])
    keep_from_ai(
        workspace,
        choice["kind"],
        person=person,
        sender=choice.get("sender", ""),
        code=choice.get("code", ""),
    )


def _letter(workspace: Workspace, text: str, reason: str = "", **fields: object) -> Document:
    """A new letter; one kept as `scan_folder` came from there."""
    if reason == "scan_folder":
        fields["source"] = Document.Source.WATCH_FOLDER
    return make_document(workspace, text=text, **fields)


def _reason(workspace: Workspace, document: Document) -> str:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Document.objects.get(id=document.id).ai_kept_reason


# --- the letter stays home ----------------------------------------------------------------


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize(("choice", "letter", "reason"), KEPT)
def test_a_letter_on_nooit_goes_to_no_service(
    ws_a: Workspace,
    caplog: pytest.LogCaptureFixture,
    mode: str,
    choice: dict[str, str],
    letter: str,
    reason: str,
) -> None:
    provider = ai_on(ws_a, mode)
    _choose(ws_a, choice)
    document = _letter(ws_a, letter, reason)

    with caplog.at_level(logging.INFO):
        run(ws_a, document, provider)

    assert provider.requests == []
    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert read_by(ws_a, document) <= {plain_reading.PROVIDER}
    assert _reason(ws_a, document) == reason
    [row] = log(ws_a)
    assert row.outcome == "excluded_choice"
    assert reason not in json.dumps(model_to_dict(row), default=str)
    assert f"Document {document.id} kept from the AI: excluded_choice" in caplog.messages
    for told in (reason, "Vries", "Vattenfall"):
        assert not any(told in message for message in caplog.messages)


def test_a_person_the_letter_is_on_counts_without_being_named(ws_a: Workspace) -> None:
    """An archived person too: the choice stays when somebody is archived."""
    provider = ai_on(ws_a, "external")
    person = make_person(ws_a, PERSON, archived=True)
    keep_from_ai(ws_a, "person", person=person)
    on_it, not_on_it = _letter(ws_a, ORDINARY), _letter(ws_a, ORDINARY)
    with workspace_context(ws_a.id, actor=SYSTEM):
        DocumentAddressee.objects.create(workspace=ws_a, document=on_it, person=person)

    run(ws_a, on_it, provider)
    assert provider.requests == []
    run(ws_a, not_on_it, provider)

    assert len(provider.requests) == 1
    assert (_reason(ws_a, on_it), _reason(ws_a, not_on_it)) == ("person", "")


def test_nothing_automatic_happens_to_a_letter_on_nooit(ws_a: Workspace) -> None:
    provider = ai_on(ws_a, "external")
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure_autopilot(
            workspace_id=ws_a.id,
            organise=True,
            confirm=True,
            acknowledged=True,
            actor=settings_service.Actor(),
        )
    person = make_person(ws_a, PERSON)
    keep_from_ai(ws_a, "person", person=person)
    document = _letter(ws_a, "T.a.v. Jan de Vries\nU moet betalen vóór 1 december 2026.")

    run(ws_a, document, provider)

    assert provider.requests == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        stored = Document.objects.get(id=document.id)
        assert not DocumentAddressee.objects.filter(document=document).exists()
        [suggestion] = DocumentSuggestion.objects.filter(document=document, person=person)
    assert (stored.status, stored.confirmed_by_ai, stored.has_automatic_link) == (
        "needs_review",
        False,
        False,
    )
    assert (suggestion.origin, suggestion.state) == ("name_match", "open")


# --- every other letter goes as before ----------------------------------------------------


@pytest.mark.parametrize("mode", ["external", "local"])
def test_a_letter_no_choice_touches_makes_the_same_request(ws_a: Workspace, mode: str) -> None:
    provider = ai_on(ws_a, mode)
    make_person(ws_a, PERSON)
    run(ws_a, _letter(ws_a, ORDINARY), provider)
    for choice, _text, _reason_given in KEPT:
        _choose(ws_a, choice)

    run(ws_a, _letter(ws_a, ORDINARY), provider)

    before, after = provider.requests
    assert before == after
    assert user_message(before).encode() == user_message(after).encode()
    assert outcomes(ws_a) == ["sent", "sent"]


@pytest.mark.parametrize("preset", ["masked", "strict", "full", "local"])
def test_the_person_list_of_another_letter_does_not_change(ws_a: Workspace, preset: str) -> None:
    """Leaving the name out would tell every member who stands on the list."""
    provider = ai_on(ws_a, "local" if preset == "local" else "external")
    if preset != "local":
        choose_privacy(ws_a, preset)
    make_person(ws_a, PERSON)
    make_person(ws_a, "Eva Bakker")
    run(ws_a, _letter(ws_a, ORDINARY), provider)
    _choose(ws_a, {"kind": "person", "person": PERSON})

    run(ws_a, _letter(ws_a, ORDINARY), provider)

    before, after = provider.requests
    assert before.persons == after.persons
    if preset == "local":
        assert PERSON in [choice.name for choice in after.persons]


# --- another reason comes first -----------------------------------------------------------


@pytest.mark.parametrize(("choice", "letter", "reason"), KEPT)
def test_a_private_letter_and_an_external_service_say_only_private(
    ws_a: Workspace, choice: dict[str, str], letter: str, reason: str
) -> None:
    provider = ai_on(ws_a, "external")
    _choose(ws_a, choice)
    document = _letter(ws_a, letter, reason)
    private(document)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_private"]
    assert _reason(ws_a, document) == ""


@pytest.mark.parametrize("by_rule", [False, True])
@pytest.mark.parametrize(("choice", "letter", "reason"), KEPT)
def test_a_private_letter_a_choice_keeps_from_the_own_network(
    ws_a: Workspace, choice: dict[str, str], letter: str, reason: str, by_rule: bool
) -> None:
    """The log is read by admins who may not see the letter; its readers see the real reason.
    So too for a letter a rule is about to make private."""
    provider = ai_on(ws_a, "local")
    _choose(ws_a, choice)
    document = _letter(ws_a, f"{letter}\nDossier geheim.", reason)
    if by_rule:
        actions = [("make_private", None, None)]
        make_rule(ws_a, text_word("geheim"), actions=actions, mode="auto")
    else:
        private(document)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_private"]
    assert _reason(ws_a, document) == reason


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize("mark", ["flag", "label"])
def test_a_flag_or_a_label_wins_over_a_choice(ws_a: Workspace, mode: str, mark: str) -> None:
    """The letter gives no reason: its reader may not see that label."""
    provider = ai_on(ws_a, mode)
    keep_from_ai(ws_a, "sender", sender="Vattenfall")
    document = _letter(ws_a, "Vattenfall\nPostbus 1", never_to_ai=mark == "flag")
    if mark == "label":
        labelled(document, never_to_ai=True)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == [f"excluded_{mark}"]
    assert _reason(ws_a, document) == ""


# --- a choice made while the letter is read -----------------------------------------------


@pytest.mark.parametrize(("choice", "letter", "reason"), KEPT)
def test_a_choice_made_between_two_tries_stops_the_second(
    ws_a: Workspace, choice: dict[str, str], letter: str, reason: str
) -> None:
    """The text left once: the log says so, and the letter does not claim it stayed home."""
    provider = ai_on(ws_a, "external")
    provider.answers = ["geen JSON", answer()]
    provider.during_call = lambda: _choose(ws_a, choice)
    document = _letter(ws_a, letter, reason)

    run(ws_a, document, provider)

    assert len(provider.requests) == 1
    assert outcomes(ws_a) == ["failed"]
    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert read_by(ws_a, document) <= {plain_reading.PROVIDER}
    assert _reason(ws_a, document) == ""


def test_a_choice_made_between_two_attempts_does_not_say_it_stayed_home(ws_a: Workspace) -> None:
    provider = ai_on(ws_a, "external")
    provider.answers = [ProviderUnavailable()]
    document = _letter(ws_a, "Vattenfall\nPostbus 1")
    with pytest.raises(ProviderUnavailable):
        _run_job(ws_a, document, provider)
    keep_from_ai(ws_a, "sender", sender="Vattenfall")

    _run_job(ws_a, document, provider, attempts=1)

    assert len(provider.requests) == 1
    assert outcomes(ws_a) == ["failed", "excluded_choice"]
    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert _reason(ws_a, document) == ""


@pytest.mark.parametrize("left_as", ["failed", "sent"])
def test_a_choice_made_before_a_manual_retry_does_not_say_it_stayed_home(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, left_as: str
) -> None:
    provider = ai_on(ws_a, "external")
    document = _letter(ws_a, "Vattenfall\nPostbus 1")
    with monkeypatch.context() as patched:
        if left_as == "failed":
            provider.answers = [ProviderRejected("ai_key_rejected")]
        else:
            # A good answer came, and reading it went wrong.
            patched.delattr(steps, "validate")
        _run_job(ws_a, document, provider)
    assert outcomes(ws_a) == [left_as]
    assert state(ws_a, document)[0] == "failed"
    keep_from_ai(ws_a, "sender", sender="Vattenfall")
    # Another letter of that sender, which never left, does give the reason.
    other = _letter(ws_a, "Vattenfall\nPostbus 2")
    client = Client()
    client.force_login(admin_of(ws_a))

    response = client.post(
        f"{documents_url(ws_a.id)}/{document.id}/retry", content_type="application/json"
    )
    assert response.status_code == 202, response.json()
    _run_job(ws_a, document, provider)
    _run_job(ws_a, other, provider)

    assert len(provider.requests) == 1
    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert (_reason(ws_a, document), _reason(ws_a, other)) == ("", "sender")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("paused", [False, True])
def test_nothing_is_masked_for_a_choice_while_the_letter_is_locked(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, paused: bool
) -> None:
    provider = ai_on(ws_a, "external")
    _choose(ws_a, {"kind": "person", "person": PERSON})
    if paused:
        with workspace_context(ws_a.id, actor=SYSTEM):
            settings_service.set_paused(
                workspace_id=ws_a.id, paused=True, actor=settings_service.Actor()
            )
    masked: list[str] = []

    def outside_a_transaction(text: str, known: KnownEntities, policy: MaskPolicy) -> MaskResult:
        assert not connection.in_atomic_block
        masked.append(text)
        return mask_text(text, known, policy)

    monkeypatch.setattr(choice_rules, "mask_text", outside_a_transaction)
    document = _letter(ws_a, ORDINARY)

    run(ws_a, document, provider)

    # Once for the whole reading, however often it is asked.
    assert masked == [ORDINARY]
    assert len(provider.requests) == (0 if paused else 1)
    assert _reason(ws_a, document) == ("paused" if paused else "")


def test_a_person_renamed_before_the_lock_is_judged_by_the_new_name(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = ai_on(ws_a, "external")
    person = make_person(ws_a, "Piet Jansen")
    keep_from_ai(ws_a, "person", person=person)
    document = _letter(ws_a, "Geachte heer J. de Vries,")
    real = steps._lock_processing

    def renamed_first(document_id: UUID) -> Document | None:
        Person.objects.filter(id=person.id).update(display_name=PERSON)
        return real(document_id)

    monkeypatch.setattr(steps, "_lock_processing", renamed_first)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert outcomes(ws_a) == ["excluded_choice"]
    assert _reason(ws_a, document) == "person"


def test_the_name_reader_reads_again_only_when_something_changed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    jan, eva = PersonNames(UUID(int=1), (PERSON,)), PersonNames(UUID(int=2), ("Eva Bakker",))
    real = choice_rules.named_persons
    asked: list[str] = []

    def counted(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
        asked.append(text)
        return real(text, persons)

    monkeypatch.setattr(exclusions, "named_persons", counted)
    names = exclusions.NameReader()

    assert names.named("Beste Jan de Vries,", [jan, eva]) == {jan.person_id}
    # The database gives them in any order.
    assert names.named("Beste Jan de Vries,", [eva, jan]) == {jan.person_id}
    assert len(asked) == 1
    assert names.named("Beste Eva Bakker,", [jan, eva]) == {eva.person_id}
    renamed = PersonNames(eva.person_id, ("Ria Smit",))
    assert names.named("Beste Eva Bakker,", [jan, renamed]) == frozenset()
    assert len(asked) == 3


# --- fail closed --------------------------------------------------------------------------


def _run_job(
    workspace: Workspace, document: Document, provider: FakeProvider, *, attempts: int = 0
) -> None:
    jobs.run_job(
        workspace.id,
        document.id,
        attempts=attempts,
        run=lambda _w, _d: run(workspace, document, provider),
    )


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize("broken", ["judging", "reading"])
def test_when_the_choices_cannot_be_judged_no_letter_leaves(
    ws_a: Workspace,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    mode: str,
    broken: str,
) -> None:
    provider = ai_on(ws_a, mode)
    keep_from_ai(ws_a, "subject", code="health")
    document = _letter(ws_a, ORDINARY)

    def fails(*_args: object) -> str:
        raise RuntimeError(f"brief van {PERSON}")

    if broken == "judging":
        monkeypatch.setattr(exclusions, "kept_by", fails)
    else:
        # A row this version does not know, as after going back to an older one.
        monkeypatch.setattr(exclusions, "SUBJECTS", ())

    with caplog.at_level(logging.INFO):
        _run_job(ws_a, document, provider)

    assert provider.requests == []
    assert state(ws_a, document)[:2] == ("failed", "internal_error")
    assert _reason(ws_a, document) == ""
    assert log(ws_a) == []
    assert not any("Vries" in message or "health" in message for message in caplog.messages)


def test_with_ai_off_the_choices_stop_no_letter(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep_from_ai(ws_a, "subject", code="health")
    monkeypatch.setattr(exclusions, "SUBJECTS", ())
    document = _letter(ws_a, ORDINARY)

    run(ws_a, document, None)

    assert state(ws_a, document)[:2] == ("needs_review", "")
    assert _reason(ws_a, document) == ""


def test_an_own_document_never_reads_the_choices(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = ai_on(ws_a, "external")
    keep_from_ai(ws_a, "subject", code="health")
    monkeypatch.setattr(exclusions, "SUBJECTS", ())
    document = _letter(
        ws_a,
        ORDINARY,
        kind=Document.Kind.DOCUMENT,
        title="Meterstand",
        scanned_by_id=admin_of(ws_a).id,
    )

    _run_job(ws_a, document, provider)

    assert provider.requests == []
    assert state(ws_a, document)[:2] == ("done", "")


def test_reading_the_choices_outside_the_workspace_raises(ws_a: Workspace, ws_b: Workspace) -> None:
    """RLS would show no row, which reads as "no choices"."""
    with pytest.raises(RuntimeError):
        exclusions.stored_choices(ws_a.id)
    with workspace_context(ws_b.id, actor=SYSTEM), pytest.raises(RuntimeError):
        exclusions.stored_choices(ws_a.id)


# --- "Wat ziet de AI?" --------------------------------------------------------------------


def _preview(workspace: Workspace, document: Document) -> dict[str, object]:
    client = Client()
    client.force_login(admin_of(workspace))
    response = client.get(f"{documents_url(workspace.id)}/{document.id}/ai-preview")
    assert response.status_code == 200, response.json()
    shown: dict[str, object] = response.json()
    return shown


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize("is_private", [False, True])
@pytest.mark.parametrize(("choice", "letter", "reason"), KEPT)
def test_the_letter_preview_gives_the_reason_and_no_text(
    ws_a: Workspace,
    mode: str,
    is_private: bool,
    choice: dict[str, str],
    letter: str,
    reason: str,
) -> None:
    ai_on(ws_a, mode)
    _choose(ws_a, choice)
    document = _letter(ws_a, letter, reason, status="needs_review")
    if is_private:
        private(document)

    shown = _preview(ws_a, document)

    kept = "excluded_private" if is_private and mode == "external" else reason
    assert (shown["sends"], shown["kept"]) == (False, kept)
    assert (shown["text"], shown["persons"], shown["labels"]) == ("", [], [])


def test_the_preview_of_a_letter_no_choice_touches_sends(ws_a: Workspace) -> None:
    ai_on(ws_a, "external")
    for choice, _text, _reason_given in KEPT:
        _choose(ws_a, choice)

    shown = _preview(ws_a, _letter(ws_a, ORDINARY, status="needs_review"))

    assert (shown["sends"], shown["kept"]) == (True, "")


def test_the_preview_of_a_confirmed_letter_shows_what_would_go(ws_a: Workspace) -> None:
    """The sender a person confirmed does not count: a new letter like it has none yet, so it
    would go when its top does not name the sender."""
    ai_on(ws_a, "external")
    keep_from_ai(ws_a, "sender", sender="Vattenfall")
    for text, kept in ((ORDINARY, ""), (f"Vattenfall\n{ORDINARY}", "sender")):
        document = _letter(
            ws_a, text, sender="Vattenfall", confirmed_at=timezone.now(), status="done"
        )

        shown = _preview(ws_a, document)

        assert (shown["sends"], shown["kept"]) == (kept == "", kept)
        assert ("Stroomlijn Energie" in str(shown["text"])) is (kept == "")


# --- the table ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "with_person", "sender", "code"),
    [
        ("person", False, "", ""),
        ("person", True, "Vattenfall", ""),
        ("person", True, "", "health"),
        ("sender", False, "", ""),
        ("sender", False, "  ", ""),
        ("sender", True, "Vattenfall", ""),
        ("sender", False, "Vattenfall", "health"),
        ("subject", False, "", ""),
        ("subject", False, "", "watch_folder"),
        ("subject", False, "", "post"),
        ("subject", False, "Vattenfall", "health"),
        ("subject", True, "", "health"),
        ("source", False, "", ""),
        ("source", False, "", "health"),
        ("source", True, "", "watch_folder"),
        ("letter", False, "", "health"),
    ],
)
def test_a_kind_with_the_wrong_target_is_refused(
    ws_a: Workspace, kind: str, with_person: bool, sender: str, code: str
) -> None:
    person = make_person(ws_a, PERSON) if with_person else None

    with pytest.raises(IntegrityError, match="one_target"), transaction.atomic():
        keep_from_ai(ws_a, kind, person=person, sender=sender, code=code)


@pytest.mark.parametrize("choice", [choice for choice, _text, _reason_given in KEPT])
def test_one_row_per_target_and_workspace(
    ws_a: Workspace, ws_b: Workspace, choice: dict[str, str]
) -> None:
    _choose(ws_a, choice)
    _choose(ws_b, choice)
    # Another spelling of the same sender.
    again = {**choice, "sender": "VATTENFALL N.V."} if "sender" in choice else choice

    with pytest.raises(IntegrityError, match="pipeline_aiexclusion_unique"), transaction.atomic():
        _choose(ws_a, again)


def test_a_sender_keeps_the_spelling_it_was_typed_in(ws_a: Workspace) -> None:
    """A short name counts only as it was typed, so the key never replaces it."""
    row = keep_from_ai(ws_a, "sender", sender="ING Bank N.V.")

    with workspace_context(ws_a.id, actor=SYSTEM):
        row.refresh_from_db()
        assert exclusions.stored_choices(ws_a.id).senders == ("ING Bank N.V.",)
    assert (row.sender, row.sender_key) == ("ING Bank N.V.", "ing bank")


def test_a_sender_that_folds_to_too_long_a_key_is_refused(ws_a: Workspace) -> None:
    """200 characters fit, but each folds to two. The error repeats nothing of the name."""
    with pytest.raises(ValueError, match="too long") as refused:
        keep_from_ai(ws_a, "sender", sender="ß" * 200)

    assert "ß" not in str(refused.value)
    assert "ss" not in str(refused.value)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AIExclusion.objects.exists()


def test_saving_only_the_sender_stores_its_key_too(ws_a: Workspace) -> None:
    row = keep_from_ai(ws_a, "sender", sender="Vattenfall")

    with workspace_context(ws_a.id, actor=SYSTEM):
        row.sender = "Essent N.V."
        row.save(update_fields=["sender"])
        row.refresh_from_db()

    assert (row.sender, row.sender_key) == ("Essent N.V.", "essent")


def test_a_person_of_another_workspace_is_refused(ws_a: Workspace, ws_b: Workspace) -> None:
    stranger = make_person(ws_b, PERSON)

    with pytest.raises(ValueError, match="same workspace"):
        keep_from_ai(ws_a, "person", person=stranger)


def test_deleting_a_person_removes_the_choice(ws_a: Workspace) -> None:
    person = make_person(ws_a, PERSON)
    keep_from_ai(ws_a, "person", person=person)

    with workspace_context(ws_a.id, actor=SYSTEM):
        person.delete()
        assert not AIExclusion.objects.exists()


def test_another_workspace_sees_no_choice(ws_a: Workspace, ws_b: Workspace) -> None:
    """The tests' role is bound by the forced policy exactly as `brievie_app` is: the policy is
    for every role, and neither may pass it by."""
    row = keep_from_ai(ws_a, "sender", sender="Vattenfall")

    with workspace_context(ws_b.id, actor=SYSTEM):
        assert not AIExclusion.objects.filter(id=row.id).exists()
        assert AIExclusion.objects.filter(id=row.id).update(sender="Ander") == 0
        assert AIExclusion.objects.filter(id=row.id).delete()[0] == 0
        assert exclusions.stored_choices(ws_b.id) == Choices()
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert exclusions.stored_choices(ws_a.id) == Choices(senders=("Vattenfall",))
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT polroles = '{0}' FROM pg_policy"
            " WHERE polrelid = 'pipeline_aiexclusion'::regclass"
        )
        assert cursor.fetchall() == [(True,)]
        cursor.execute(
            "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = 'brievie_app'"
        )
        assert cursor.fetchall() == [(False,)]
