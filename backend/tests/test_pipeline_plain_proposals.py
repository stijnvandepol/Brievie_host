"""Plain reading in the pipeline: with AI off, a known sender and the letter date become
ordinary proposals, read as the member who scanned the letter, and nothing automatic
(no rule, no autopilot) acts on them."""

from decimal import Decimal
from uuid import UUID

import pytest
from django.utils import timezone

from apps.accounts.models import User
from apps.documents import services as document_services
from apps.documents.models import Document, DocumentLabel
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.rules_support import add_label, make_rule, sender_contains
from tests.test_pipeline_steps import FakeProvider, answer, make_document, run, state
from tests.visibility_support import office

# The preset rules would add their own proposals to these letters.
pytestmark = pytest.mark.usefixtures("without_preset_rules")

LETTER = "Belastingdienst\nDatum 3 november 2026\nU moet € 1.234,56 betalen vóór 1 december 2026."


def admin_of(workspace: Workspace) -> UUID:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Membership.objects.get(workspace=workspace, role=Membership.Role.ADMIN).user_id


def confirmed_letter(workspace: Workspace, sender: str, **fields: object) -> Document:
    """A letter a person confirmed earlier, from `sender`."""
    return make_document(
        workspace,
        text=f"Een eerdere brief van {sender}.",
        status="done",
        sender=sender,
        confirmed_at=timezone.now(),
        **fields,
    )


def scanned(workspace: Workspace, text: str = LETTER, *, by: UUID | User | None = None) -> Document:
    user_id = by.id if isinstance(by, User) else by
    return make_document(workspace, text=text, scanned_by_id=user_id or admin_of(workspace))


def proposals_of(workspace: Workspace, document: Document) -> set[tuple[str, str]]:
    return {(p.field, p.value) for p in state(workspace, document)[2]}


def test_ai_off_proposes_a_known_sender_and_the_letter_date(ws_a: Workspace) -> None:
    confirmed_letter(ws_a, "Belastingdienst")
    document = scanned(ws_a)

    run(ws_a, document, None)

    status, _, proposals = state(ws_a, document)
    assert status == "needs_review"
    assert {
        (p.field, p.group, p.value, p.quote, p.confidence, p.provider, p.model) for p in proposals
    } == {
        ("sender", 0, "Belastingdienst", "Belastingdienst", Decimal("0.500"), "plain", ""),
        ("letter_date", 0, "2026-11-03", "Datum 3 november 2026", Decimal("0.500"), "plain", ""),
    }
    # The list and the review show them as the letter's proposals, found in the text.
    with workspace_context(ws_a.id, actor=SYSTEM):
        fresh = Document.objects.get(id=document.id)
        shown = document_services._headline_proposals(fresh)
        from_text = document_services._proposed_from_text(fresh)
    assert shown == {"sender": "Belastingdienst", "letter_date": "2026-11-03"}
    assert from_text


def test_ai_proposals_are_not_from_the_text(ws_a: Workspace) -> None:
    document = scanned(ws_a)

    run(ws_a, document, FakeProvider(answer()))

    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not document_services._proposed_from_text(Document.objects.get(id=document.id))


def test_ai_off_without_a_date_or_known_sender_stores_no_proposals(ws_a: Workspace) -> None:
    confirmed_letter(ws_a, "Belastingdienst")
    document = scanned(ws_a, "Waterschap Rivierenland\nGeachte heer,\nU kreeg post.")

    run(ws_a, document, None)

    assert state(ws_a, document) == ("needs_review", "", [])


def test_ai_off_knows_only_senders_of_confirmed_letters_out_of_the_trash(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    make_document(ws_a, text="Nog te controleren.", status="needs_review", sender="Ziggo")
    confirmed_letter(ws_a, "Vattenfall", trashed_at=timezone.now())
    confirmed_letter(ws_b, "Eneco")
    document = scanned(ws_a, "Ziggo\nVattenfall\nEneco\nGeachte heer,")

    run(ws_a, document, None)

    assert state(ws_a, document) == ("needs_review", "", [])


def test_ai_off_never_proposes_a_sender_known_only_from_a_private_letter(
    ws_a: Workspace,
) -> None:
    confirmed_letter(ws_a, "Huisartsenpraktijk Jansen", visibility="restricted")
    document = scanned(ws_a, "Huisartsenpraktijk Jansen\nGeachte heer,")

    run(ws_a, document, None)

    assert state(ws_a, document) == ("needs_review", "", [])


def test_ai_off_never_proposes_a_sender_of_a_letter_the_scanner_cannot_see() -> None:
    o = office()
    with workspace_context(o.workspace.id, actor=SYSTEM):
        for name, sender in (("hr_letter", "Arbodienst Noord"), ("own_piet", "Waterbedrijf Oost")):
            Document.objects.filter(id=o.letters[name].id).update(
                sender=sender, confirmed_at=timezone.now()
            )
    assert "hr_letter" not in o.visible(o.plain.id)
    assert "own_piet" in o.visible(o.plain.id)
    probe = scanned(o.workspace, "Arbodienst Noord\nGeachte heer,", by=o.plain)
    seen = scanned(o.workspace, "Waterbedrijf Oost\nGeachte heer,", by=o.plain)

    run(o.workspace, probe, None)
    run(o.workspace, seen, None)

    assert proposals_of(o.workspace, probe) == set()
    assert proposals_of(o.workspace, seen) == {("sender", "Waterbedrijf Oost")}


def test_ai_off_without_a_scanner_proposes_no_sender(ws_a: Workspace) -> None:
    # A letter from the scan folder has nobody who scanned it.
    confirmed_letter(ws_a, "Belastingdienst")
    document = make_document(ws_a, text=LETTER)

    run(ws_a, document, None)

    assert proposals_of(ws_a, document) == {("letter_date", "2026-11-03")}


def test_ai_off_never_proposes_the_workspace_or_a_persons_name(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        Workspace.objects.filter(id=ws_a.id).update(name="Bakkerij De Vries")
    confirmed_letter(ws_a, "Bakkerij De Vries")
    confirmed_letter(ws_a, "KPN")
    document = scanned(ws_a, "KPN\nPostbus 30000\nBakkerij De Vries\nDorpsstraat 1\nGeachte heer,")

    run(ws_a, document, None)

    assert proposals_of(ws_a, document) == {("sender", "KPN")}


def test_an_automatic_rule_does_not_act_on_a_plain_sender(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        label = Label.objects.create(workspace=ws_a, name="Belasting")
    make_rule(ws_a, sender_contains("Belastingdienst"), actions=[add_label(label)], mode="auto")
    confirmed_letter(ws_a, "Belastingdienst")
    plain = scanned(ws_a)
    by_ai = scanned(ws_a, LETTER + "\nTweede brief.")

    run(ws_a, plain, None)
    run(ws_a, by_ai, FakeProvider(answer()))

    assert ("sender", "Belastingdienst") in proposals_of(ws_a, plain)
    with workspace_context(ws_a.id, actor=SYSTEM):
        labelled = set(
            DocumentLabel.objects.filter(label=label).values_list("document_id", flat=True)
        )
    # The rule acts on the AI's sender (as before), never on plain reading's.
    assert labelled == {by_ai.id}


def test_with_a_provider_nothing_is_read_plainly(ws_a: Workspace) -> None:
    confirmed_letter(ws_a, "Belastingdienst")
    document = scanned(ws_a)

    run(ws_a, document, FakeProvider(answer()))

    _, _, proposals = state(ws_a, document)
    assert {p.provider for p in proposals} == {"fake"}
