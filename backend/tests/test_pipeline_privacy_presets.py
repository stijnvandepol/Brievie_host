"""The privacy presets end to end (AI privacy, PR B2): what a fake service is sent under
`masked`, `strict` and `full`, the way back before validation, the last guard, and the
first reading that keeps a letter from the AI before it is read.

The letter is `energy_bill` of `fixtures/ai_privacy_letters.json` (all invented) with a
BSN added; the workspace knows its addressee as a person."""

import json
import logging
import re
from pathlib import Path
from typing import Final

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.documents.models import Document, DocumentAddressee, DocumentSuggestion, Extraction
from apps.labels.models import Label
from apps.people.models import Person
from apps.pipeline import outgoing, persons, settings_service, steps
from apps.pipeline.choices import ExtractionRequest
from apps.pipeline.masking import Category, MaskPolicy, mask_text
from apps.pipeline.models import PRIVACY_CATEGORIES, AIRequestLog, AISettings
from apps.pipeline.providers import user_message
from apps.rules import presets as rule_presets
from apps.rules.engine import Condition
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.ai_privacy_support import choose_privacy, external_with_consent
from tests.factories import UserFactory
from tests.rules_support import add_label, make_rule, text_word
from tests.test_pipeline_steps import FakeProvider, make_document, run

_FIXTURE: Final = Path(__file__).parent / "fixtures" / "ai_privacy_letters.json"
_ENERGY: Final = next(
    letter
    for letter in json.loads(_FIXTURE.read_text(encoding="utf-8"))["letters"]
    if letter["id"] == "energy_bill"
)
BSN: Final = "111222333"
LETTER: Final = f"{_ENERGY['text']}Uw BSN: {BSN}.\n"
SENDER: Final = "Stroomlijn Energie"

# What `masked` must never send: the known name, the IBAN, the phone number, the e-mail
# address, the postcodes, the street (in the address block and again in a sentence: the
# workspace stores no address) and the BSN (also written without spaces).
NEVER_UNDER_MASKED: Final = (
    "Verbeek",
    "Sanne",
    "Lijsterbeslaan",
    "NL97 ABNA 0178 1332 03",
    "NL97ABNA0178133203",
    "030-2345678",
    "service@stroomlijn.example.nl",
    "3571 KB",
    "3502 HK",
    BSN,
)
_TAG: Final = re.compile(r"\[[A-Z]+(?:_[1-9][0-9]*)?\]")

# Taken before `without_preset_rules` replaces it: the care test wants the preset rules.
_ENSURE_PRESET_RULES: Final = rule_presets.ensure_preset_rules

pytestmark = pytest.mark.usefixtures("without_preset_rules")


def _sanne(workspace: Workspace) -> Person:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Person.objects.create(
            workspace=workspace, display_name="Sanne Verbeek", name_variants=["S. Verbeek"]
        )


def _not_named(workspace: Workspace) -> str:
    """A person of the workspace whom `LETTER` does not name."""
    with workspace_context(workspace.id, actor=SYSTEM):
        return Person.objects.create(
            workspace=workspace, display_name="Bram Oosterling"
        ).display_name


def _admin_id(workspace: Workspace) -> object:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Membership.objects.get(workspace=workspace, role=Membership.Role.ADMIN).user_id


def _letter(workspace: Workspace, text: str = LETTER) -> Document:
    return make_document(workspace, text=text, scanned_by_id=_admin_id(workspace))


def _known_sender(workspace: Workspace) -> None:
    """A letter from the sender, confirmed before: `strict` masks the sender's name."""
    make_document(
        workspace,
        text=f"Een eerdere brief van {SENDER}.",
        status="done",
        sender=SENDER,
        confirmed_at=timezone.now(),
        scanned_by_id=_admin_id(workspace),
    )


def _line_with(text: str, needle: str) -> str:
    return next(line.strip() for line in text.splitlines() if needle in line)


def _quiet(_request: ExtractionRequest) -> str:
    return _answer()


def _answer(**changes: object) -> str:
    data: dict[str, object] = {
        "afzender": {"naam": "", "bron": "", "zekerheid": 0.0},
        "documenttype": "",
        "dagtekening": {"waarde": None, "bron": None, "zekerheid": 0.0},
        "samenvatting_b1": "",
        "acties": [],
        "factuur": None,
    }
    data.update(changes)
    return json.dumps(data)


def _sent(provider: FakeProvider) -> str:
    [request] = provider.requests
    return user_message(request)


def _log(workspace: Workspace) -> list[AIRequestLog]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(AIRequestLog.objects.order_by("created_at"))


def _extractions(workspace: Workspace, document: Document) -> list[Extraction]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(Extraction.objects.filter(document=document))


# --- what leaves under each preset --------------------------------------------------------


def test_masked_sends_no_name_iban_phone_email_postcode_or_bsn(ws_a: Workspace) -> None:
    external_with_consent(ws_a)  # the default preset: masked
    _sanne(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    sent = _sent(provider)
    assert [value for value in NEVER_UNDER_MASKED if value in sent] == []
    # Dates and amounts are what the AI is for: they go as they are.
    assert [value for value in _ENERGY["must_survive"] if value not in sent] == []
    [request] = provider.requests
    assert [choice.name for choice in request.persons] == ["[PERSOON_1]"]
    assert all(choice.also == () for choice in request.persons)
    assert request.labels  # the label names go along under masked
    [row] = _log(ws_a)
    assert (row.outcome, row.preset) == ("sent", "masked")
    assert set(row.masked_counts) == {"names", "addresses", "contact", "numbers", "bsn"}
    assert row.masked_counts["bsn"] == 1
    assert min(row.masked_counts["names"], row.masked_counts["contact"]) >= 1


def test_a_category_switched_off_goes_along(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "masked", ["names", "contact", "numbers"])
    _sanne(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    sent = _sent(provider)
    assert "3571 KB" in sent
    assert "Verbeek" not in sent
    assert BSN not in sent
    [row] = _log(ws_a)
    assert "addresses" not in row.masked_counts


def test_a_category_switched_off_under_notice_2_is_masked_all_the_same(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "masked", ["names"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=2)
    _sanne(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert [value for value in NEVER_UNDER_MASKED if value in _sent(provider)] == []


@pytest.mark.parametrize("preset", ["masked", "full"])
def test_label_names_switched_off_do_not_go_along(ws_a: Workspace, preset: str) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.create(workspace=ws_a, name="Scheiding")
        settings_service.configure_privacy(
            workspace_id=ws_a.id,
            preset=preset,
            categories=PRIVACY_CATEGORIES,
            acknowledged=True,
            actor=settings_service.Actor(),
            label_names=False,
        )
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    [request] = provider.requests
    assert request.labels == ()
    assert "Scheiding" not in _sent(provider)


def test_strict_sends_roles_no_sender_and_no_label_names(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    _sanne(ws_a)
    _known_sender(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    sent = _sent(provider)
    [request] = provider.requests
    assert "[AFZENDER]" in request.text
    assert "[ONTVANGER]" in request.text
    assert "Stroomlijn" not in sent
    assert [value for value in NEVER_UNDER_MASKED if value in sent] == []
    assert request.labels == ()
    assert _log(ws_a)[0].preset == "strict"


def test_labels_under_strict_wait_for_notice_4(ws_a: Workspace) -> None:
    """Notice 3 said that Streng never sends the names of labels. What was agreed to under it
    (addresses stay readable) goes on."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict", ["names", "contact", "numbers"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.create(workspace=ws_a, name="Scheiding")
        Label.objects.create(workspace=ws_a, name="Mevrouw Hendriks")
        AISettings.objects.update(external_notice_version=3, privacy_label_names=True)
        waiting = settings_service.privacy(ws_a.id)
    provider = FakeProvider(_quiet, _quiet)

    run(ws_a, _letter(ws_a), provider)
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure_tasks(
            workspace_id=ws_a.id,
            changes={"labels": True},
            acknowledged=True,
            actor=settings_service.Actor(),
        )
    run(ws_a, _letter(ws_a), provider)

    assert (waiting.notice_outdated, waiting.in_force) == (True, "strict")
    assert waiting.categories_in_force == ("contact", "names", "numbers")
    first, second = provider.requests
    assert first.labels == ()
    assert "3571 KB" in user_message(first)
    names = [choice.name for choice in second.labels]
    assert "Scheiding" in names
    # A name after a title is a code under Streng, so such a label stays back.
    assert "Mevrouw Hendriks" not in names


def test_full_sends_the_whole_text_with_only_the_bsn_masked(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    _sanne(ws_a)
    other = _not_named(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    sent = _sent(provider)
    [request] = provider.requests
    assert [choice.name for choice in request.persons] == ["Sanne Verbeek"]
    assert other not in sent
    assert "S. Verbeek" in sent
    assert "030-2345678" in sent
    assert BSN not in sent
    assert "[BSN]" in sent
    [row] = _log(ws_a)
    assert (row.preset, row.masked_counts) == ("full", {"bsn": 1})


def test_full_agreed_to_under_an_older_notice_runs_as_masked(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=1)
    _sanne(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    assert "Verbeek" not in _sent(provider)
    assert _log(ws_a)[0].preset == "masked"


def test_local_reads_the_whole_text_whatever_preset_is_stored(ws_a: Workspace) -> None:
    choose_privacy(ws_a, "strict")
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id,
            mode="local",
            base_url="http://ollama:11434/v1",
            model="qwen",
            api_key=None,
        )
    _sanne(ws_a)
    other = _not_named(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)
    provider.name = "local"

    run(ws_a, document, provider)

    assert "S. Verbeek" in _sent(provider)
    # The own network gets every person, also one the letter does not name.
    [request] = provider.requests
    assert {"Sanne Verbeek", other} <= {choice.name for choice in request.persons}
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.privacy(ws_a.id).preset == "strict"


# --- the way back -------------------------------------------------------------------------


def _picks_the_tagged_person(request: ExtractionRequest) -> str:
    """What a model does with a masked letter: it quotes the tags and picks by alias."""
    [person] = request.persons
    salutation = _line_with(request.text, "Beste ")
    sender_line = request.text.splitlines()[0].strip()
    return _answer(
        afzender={"naam": sender_line, "bron": sender_line, "zekerheid": 0.95},
        samenvatting_b1=f"{person.name} krijgt de jaarafrekening. {salutation}",
        op_naam_van=[
            {
                "id": person.alias,
                "bron": _line_with(request.text, person.name),
                "zekerheid": 0.97,
            }
        ],
    )


def test_tags_are_restored_before_validation_and_the_autopilot_still_applies(
    ws_a: Workspace,
) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure_autopilot(
            workspace_id=ws_a.id,
            organise=True,
            confirm=False,
            acknowledged=True,
            actor=settings_service.Actor(user_id=None, label="api"),
        )
    sanne = _sanne(ws_a)
    document = make_document(
        ws_a, text=LETTER, scanned_by_id=_admin_id(ws_a), status=Document.Status.PROCESSING
    )
    provider = FakeProvider(_picks_the_tagged_person)

    run(ws_a, document, provider)

    assert "Verbeek" not in _sent(provider)
    with workspace_context(ws_a.id, actor=SYSTEM):
        link = DocumentAddressee.objects.get(document=document, person=sanne)
        fresh = Document.objects.get(id=document.id)
    assert link.automatic
    # Every stored word is the letter's own again: no tag reached the database.
    stored = [fresh.summary] + [f"{e.value} {e.quote}" for e in _extractions(ws_a, document)]
    assert not any(_TAG.search(text) for text in stored), stored
    assert any("Verbeek" in text for text in stored), stored


def test_strict_restores_the_sender_so_its_quote_is_found(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    _known_sender(ws_a)
    document = _letter(ws_a)

    def names_the_sender(request: ExtractionRequest) -> str:
        line = request.text.splitlines()[0].strip()  # "[AFZENDER] B.V."
        return _answer(afzender={"naam": "[AFZENDER]", "bron": line, "zekerheid": 0.9})

    run(ws_a, document, FakeProvider(names_the_sender))

    [sender] = [e for e in _extractions(ws_a, document) if e.field == "sender"]
    assert (sender.value, sender.quote) == (SENDER, f"{SENDER} B.V.")
    assert sender.confidence > 0


def test_an_unknown_tag_is_left_out_and_its_pick_dropped(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    _sanne(ws_a)
    document = _letter(ws_a)

    def makes_up_a_tag(request: ExtractionRequest) -> str:
        [person] = request.persons
        return _answer(
            samenvatting_b1="Een brief voor [PERSOON_9].",
            op_naam_van=[{"id": person.alias, "bron": "Beste [PERSOON_7],", "zekerheid": 0.9}],
        )

    run(ws_a, document, FakeProvider(makes_up_a_tag))

    with workspace_context(ws_a.id, actor=SYSTEM):
        fresh = Document.objects.get(id=document.id)
        ai_picks = DocumentSuggestion.objects.filter(
            document=document, origin="ai", person__isnull=False
        ).count()
    assert "PERSOON" not in fresh.summary
    assert ai_picks == 0
    assert all("PERSOON" not in f"{e.value} {e.quote}" for e in _extractions(ws_a, document))


# --- the last guard -----------------------------------------------------------------------


def test_what_the_guard_still_finds_is_never_sent(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A masker that misses a name (here: one that masks the BSN only): the guard reads
    the whole message and the letter takes the route without a service."""
    monkeypatch.setattr(
        outgoing,
        "mask_text",
        lambda text, known, policy: mask_text(text, known, MaskPolicy.bsn_only()),
    )
    external_with_consent(ws_a)
    _sanne(ws_a)
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    assert provider.requests == []
    [row] = _log(ws_a)
    assert (row.outcome, row.preset) == ("blocked_by_guard", "masked")
    assert row.masked_counts["names"] >= 1
    # Counts only: nothing of the letter.
    assert "Verbeek" not in json.dumps(row.masked_counts)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Document.objects.get(id=document.id).status == "needs_review"


def test_an_empty_dictionary_fails_closed(ws_a: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dictionary read wrong (empty: e.g. outside the workspace context) while the
    person list names someone: the guard stops the letter, nothing is sent."""
    monkeypatch.setattr(steps, "every_person", lambda: [])
    external_with_consent(ws_a)
    _sanne(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert provider.requests == []
    [row] = _log(ws_a)
    assert (row.outcome, row.preset) == ("blocked_by_guard", "masked")


def test_reading_persons_outside_a_workspace_context_raises(ws_a: Workspace) -> None:
    _sanne(ws_a)
    with pytest.raises(RuntimeError):
        persons.every_person()
    with pytest.raises(RuntimeError):
        persons.active_persons()
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert persons.every_person()


def test_a_row_stored_without_names_reads_with_names_under_masked(ws_a: Workspace) -> None:
    """A row saved before names were required: what is shown is what is masked."""
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.filter(workspace=ws_a).update(
            privacy_preset="masked", privacy_categories=["numbers"]
        )
        found = settings_service.privacy(ws_a.id)
    assert found.categories == ("names", "numbers")
    assert Category.NAMES in found.policy().categories


# --- the first reading --------------------------------------------------------------------


def _never_to_ai(workspace: Workspace, name: str) -> Label:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Label.objects.create(workspace=workspace, name=name, never_to_ai=True)


def test_a_rule_that_would_add_a_never_to_ai_label_keeps_the_letter_back(
    ws_a: Workspace,
) -> None:
    external_with_consent(ws_a)
    secret = _never_to_ai(ws_a, "Geheim")
    make_rule(ws_a, text_word("jaarafrekening"), actions=[add_label(secret)])
    document = _letter(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    assert provider.requests == []
    assert [row.outcome for row in _log(ws_a)] == ["excluded_label"]


def test_a_rule_on_another_word_lets_the_letter_go(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    secret = _never_to_ai(ws_a, "Geheim")
    make_rule(ws_a, text_word("dagvaarding"), actions=[add_label(secret)])
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert len(provider.requests) == 1


def test_a_rule_that_would_make_it_private_keeps_the_letter_back(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    make_rule(
        ws_a, text_word("jaarafrekening"), actions=[("make_private", None, None)], mode="auto"
    )
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert provider.requests == []
    assert [row.outcome for row in _log(ws_a)] == ["excluded_private"]


CARE_LETTER: Final = "Huisartsenpraktijk De Linde\nUw afspraak bij de huisarts is verzet."


def test_care_that_is_private_keeps_a_care_letter_back(ws_a: Workspace) -> None:
    """A home workspace: care is private (`care_is_private`), and the preset rule would
    propose Zorg. Also with Zorg's own "nooit naar AI" off, the letter would become
    private, so it never goes."""
    with workspace_context(ws_a.id, actor=SYSTEM):
        _ENSURE_PRESET_RULES(ws_a)
        Label.objects.filter(system_key="zorg").update(never_to_ai=False)
        assert Workspace.objects.get(id=ws_a.id).care_is_private
    external_with_consent(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a, CARE_LETTER), provider)

    assert provider.requests == []
    assert [row.outcome for row in _log(ws_a)] == ["excluded_private"]


# --- what the review asked for ------------------------------------------------------------


def test_an_archived_person_is_still_masked(ws_a: Workspace) -> None:
    """An ex-partner or a deceased parent is archived, but still on letters."""
    external_with_consent(ws_a)
    sanne = _sanne(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Person.objects.filter(id=sanne.id).update(archived_at=timezone.now())
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    sent = _sent(provider)
    assert "Verbeek" not in sent
    assert "Sanne" not in sent
    [request] = provider.requests
    assert request.persons == ()  # archived: not to be chosen


@pytest.mark.parametrize("preset", ["masked", "full"])
def test_a_never_to_ai_label_is_not_in_the_list(ws_a: Workspace, preset: str) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, preset)
    _never_to_ai(ws_a, "Schuldhulpverlening")
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    [request] = provider.requests
    assert request.labels
    assert "Schuldhulpverlening" not in _sent(provider)


def test_a_label_named_after_a_known_person_is_left_out(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    _sanne(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Label.objects.create(workspace=ws_a, name="Post Verbeek")
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    [request] = provider.requests
    assert "Post Verbeek" not in [choice.name for choice in request.labels]
    assert "Verbeek" not in _sent(provider)


def test_the_second_attempt_is_masked_too(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    _sanne(ws_a)
    provider = FakeProvider("geen JSON", _quiet)

    run(ws_a, _letter(ws_a), provider)

    assert len(provider.requests) == 2
    for request in provider.requests:
        assert "Verbeek" not in user_message(request)
    # Two requests left, so two rows.
    assert [row.outcome for row in _log(ws_a)] == ["failed", "sent"]


def test_a_preset_changed_between_attempts_masks_again(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    _sanne(ws_a)
    provider = FakeProvider("geen JSON", _quiet)
    provider.during_call = lambda: choose_privacy(ws_a, "strict")

    run(ws_a, _letter(ws_a), provider)

    first, second = provider.requests
    assert "S. Verbeek" in user_message(first)
    assert "Verbeek" not in user_message(second)
    assert second.labels == ()
    # Each request as it left: the first unmasked under `full`, the second under `strict`.
    first_row, second_row = _log(ws_a)
    assert (first_row.outcome, first_row.preset, first_row.masked_counts) == (
        "failed",
        "full",
        {"bsn": 1},
    )
    assert (second_row.outcome, second_row.preset) == ("sent", "strict")


def test_the_first_try_logs_the_notice_it_left_under(ws_a: Workspace) -> None:
    """The preset and the consent's notice change between the tries: the first row keeps
    the notice its own request left under."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    _sanne(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        before = AISettings.objects.get(workspace=ws_a).external_notice_version

    def change() -> None:
        choose_privacy(ws_a, "strict")
        with workspace_context(ws_a.id, actor=SYSTEM):
            AISettings.objects.filter(workspace=ws_a).update(external_notice_version=before + 1)

    provider = FakeProvider("geen JSON", _quiet)
    provider.during_call = change

    run(ws_a, _letter(ws_a), provider)

    first_row, second_row = _log(ws_a)
    assert (first_row.preset, first_row.notice_version) == ("full", before)
    assert (second_row.preset, second_row.notice_version) == ("strict", before + 1)


def test_strict_masks_a_sender_known_only_from_a_private_letter(ws_a: Workspace) -> None:
    """A sender known only from a private letter (the most sensitive kind) is masked in
    every other letter too; the list reaches no member."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    make_document(
        ws_a,
        text=f"Een eerdere brief van {SENDER}.",
        status="done",
        sender=SENDER,
        confirmed_at=timezone.now(),
        scanned_by_id=_admin_id(ws_a),
        visibility=Document.Visibility.RESTRICTED,
    )
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    [request] = provider.requests
    assert "[AFZENDER]" in request.text
    assert "Stroomlijn" not in _sent(provider)


def test_the_guard_also_reads_the_lists(ws_a: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    """A person list sent unmasked (a broken list masker) is stopped like the text."""
    monkeypatch.setattr(outgoing, "mask_people_list", lambda persons, result, policy: persons)
    external_with_consent(ws_a)
    _sanne(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert provider.requests == []
    [row] = _log(ws_a)
    assert row.outcome == "blocked_by_guard"
    assert row.masked_counts["names"] >= 1


def test_a_rule_on_an_addressee_that_name_matching_finds_keeps_the_letter_back(
    ws_a: Workspace,
) -> None:
    """Name matching (no AI) will propose Sanne; a rule "addressee is Sanne -> a never to
    AI label" holds then, so the first reading already keeps the letter back."""
    external_with_consent(ws_a)
    sanne = _sanne(ws_a)
    secret = _never_to_ai(ws_a, "Jeugdzorg")
    make_rule(ws_a, Condition("addressee", "is", str(sanne.id)), actions=[add_label(secret)])
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert provider.requests == []
    assert [row.outcome for row in _log(ws_a)] == ["excluded_label"]


# --- Pre-release review of 21-12 ------------------------------------------------------------


@pytest.mark.parametrize("scanner", ["scan_folder", "inactive"])
def test_strict_masks_a_known_sender_also_without_a_scanner_who_knows_it(
    ws_a: Workspace, scanner: str
) -> None:
    """A letter from the scan folder has no scanner, and a scanner who left reads no
    letters: the senders `strict` masks are the workspace's, read as the system."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    _known_sender(ws_a)
    if scanner == "scan_folder":
        document = make_document(ws_a, text=LETTER, scanned_by_id=None)
    else:
        user = UserFactory.create()
        Membership.objects.create(user=user, workspace=ws_a, role=Membership.Role.MEMBER)
        document = make_document(ws_a, text=LETTER, scanned_by_id=user.id)
        get_user_model().objects.filter(id=user.id).update(is_active=False)
    provider = FakeProvider(_quiet)

    run(ws_a, document, provider)

    [request] = provider.requests
    assert "[AFZENDER]" in request.text
    assert "Stroomlijn" not in _sent(provider)


def test_the_senders_to_mask_are_not_read_outside_a_workspace_context(ws_a: Workspace) -> None:
    _known_sender(ws_a)
    with pytest.raises(RuntimeError):
        steps.senders_to_mask(today=timezone.localdate())
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert steps.senders_to_mask(today=timezone.localdate()) == ([SENDER], [])


def test_a_masker_that_fails_sends_nothing_and_logs_no_text(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fails(*_args: object) -> outgoing.Outgoing:
        raise ValueError("Sanne Verbeek")

    monkeypatch.setattr(steps, "prepare", fails)
    external_with_consent(ws_a)
    _sanne(ws_a)
    provider = FakeProvider(_quiet)

    with caplog.at_level(logging.DEBUG):
        run(ws_a, _letter(ws_a), provider)

    assert provider.requests == []
    [row] = _log(ws_a)
    assert (row.outcome, row.masked_counts) == ("blocked_by_guard", {})
    assert "Verbeek" not in caplog.text
    assert "ValueError" in caplog.text


def _ai_off(workspace: Workspace) -> None:
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=workspace.id, mode="off", base_url="", model="", api_key=None
        )


def test_ai_switched_off_after_the_first_try_left_logs_it_as_failed(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    _sanne(ws_a)
    provider = FakeProvider("geen JSON", _quiet)
    provider.during_call = lambda: _ai_off(ws_a)

    run(ws_a, _letter(ws_a), provider)

    assert len(provider.requests) == 1
    assert [row.outcome for row in _log(ws_a)] == ["failed"]


def test_a_second_try_the_guard_stops_logs_the_first_as_failed(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first try left under `full`; then `masked` is chosen and the masker misses the
    name: the guard stops the second try, and the row says what did leave."""
    monkeypatch.setattr(
        outgoing,
        "mask_text",
        lambda text, known, policy: mask_text(text, known, MaskPolicy.bsn_only()),
    )
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    _sanne(ws_a)
    provider = FakeProvider("geen JSON", _quiet)
    provider.during_call = lambda: choose_privacy(ws_a, "masked")

    run(ws_a, _letter(ws_a), provider)

    assert len(provider.requests) == 1
    assert [(row.outcome, row.preset) for row in _log(ws_a)] == [("failed", "full")]


def test_an_unknown_stored_preset_and_categories_mask_as_masked_with_everything(
    ws_a: Workspace,
) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.filter(workspace=ws_a).update(
            privacy_preset="xx", privacy_categories={"a": 1}
        )
    _sanne(ws_a)
    provider = FakeProvider(_quiet)

    run(ws_a, _letter(ws_a), provider)

    assert [value for value in NEVER_UNDER_MASKED if value in _sent(provider)] == []
    [row] = _log(ws_a)
    assert row.preset == "masked"
    assert set(row.masked_counts) == {"names", "addresses", "contact", "numbers", "bsn"}
