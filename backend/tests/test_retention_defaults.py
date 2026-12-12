"""The default retention (design A, Task 8; spec S 9, Besluiten B1 to B3): the date of a term,
the longest of the workspace's and the labels' years, a default never shortens a date, the
autopilot sets it only under the notice that says so, and a merged duplicate may be purged
while its kept twin is retained as long. The pure parts first, then the database."""

from datetime import UTC, date, datetime, timedelta
from typing import Literal

import pytest
from django.utils import timezone

from apps.documents import organise, retention, review
from apps.documents.models import Document, DocumentEvent
from apps.documents.retention import RemovalVerdict, Term
from apps.documents.schemas import ConfirmIn, TaskIn
from apps.labels.models import Label
from apps.pipeline import settings_service
from apps.pipeline.models import AISettings
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace
from tests.documents_support import admin_of
from tests.factories import UserFactory
from tests.letter_status_support import T, letter_with_tasks
from tests.my_tasks_support import Household, household
from tests.test_autopilot_confirm import Answering, new_document, run, stored, switch_on

pytestmark = pytest.mark.usefixtures("without_preset_rules")

LETTER_DAY = date(2026, 3, 1)
CONFIRMED_ON = date(2026, 12, 12)
TODAY = date(2026, 12, 12)

# --- pure ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("letter_date", "confirmed_on", "years", "expected"),
    [
        # The year of the letter, not of the confirm: 31 December of (year + years).
        (date(2026, 3, 1), date(2026, 12, 12), 5, date(2031, 12, 31)),
        (date(2025, 12, 31), date(2026, 1, 2), 7, date(2032, 12, 31)),
        (date(2026, 1, 1), date(2026, 1, 1), 1, date(2027, 12, 31)),
        # No letter date: the year of the confirm.
        (None, date(2026, 12, 12), 5, date(2031, 12, 31)),
        (None, date(2027, 1, 3), 10, date(2037, 12, 31)),
        (date(2020, 6, 1), date(2026, 1, 1), 30, date(2050, 12, 31)),
    ],
)
def test_the_date_is_the_end_of_the_year_plus_the_years(
    letter_date: date | None, confirmed_on: date, years: int, expected: date
) -> None:
    assert retention.default_until(letter_date, confirmed_on, years) == expected


@pytest.mark.parametrize("years", [1, 5, 30])
def test_valid_years(years: int) -> None:
    assert retention.valid_years(years)


@pytest.mark.parametrize("years", [-1, 0, 31, 100])
def test_invalid_years(years: int) -> None:
    assert not retention.valid_years(years)


def test_the_longest_term_wins_and_names_its_source() -> None:
    both = retention.term_for(document_type="invoice", workspace_years=5, label_years=[None, 10, 3])
    assert both == Term(10, "label")
    shorter = retention.term_for(document_type="invoice", workspace_years=7, label_years=[3])
    assert shorter == Term(7, "default")
    # A tie names the workspace's default.
    tie = retention.term_for(document_type="invoice", workspace_years=10, label_years=[10])
    assert tie == Term(10, "default")


def test_no_years_anywhere_is_no_term() -> None:
    assert retention.term_for(document_type="invoice", workspace_years=None, label_years=[]) is None
    assert (
        retention.term_for(document_type="invoice", workspace_years=None, label_years=[None, 0])
        is None
    )


@pytest.mark.parametrize("document_type", ["information", "other", "", "identity"])
def test_the_workspace_default_skips_information_other_and_unknown_types(
    document_type: str,
) -> None:
    assert (
        retention.term_for(document_type=document_type, workspace_years=5, label_years=[None])
        is None
    )
    # A label's term skips them too (the same reason as the workspace's default).
    assert (
        retention.term_for(document_type=document_type, workspace_years=5, label_years=[10]) is None
    )


@pytest.mark.parametrize(
    "document_type",
    [
        "invoice",
        "assessment",
        "decision",
        "bill",
        "reminder",
        "demand",
        "policy",
        "annual_statement",
        "payslip",
        "inspection",
        "contract",
        "receipt",
    ],
)
def test_the_workspace_default_applies_to_every_other_letter_type(document_type: str) -> None:
    assert retention.term_for(
        document_type=document_type, workspace_years=5, label_years=[]
    ) == Term(5, "default")


def test_a_twin_covers_a_date_it_equals_or_outlasts() -> None:
    until = date(2031, 12, 31)
    assert retention.covered_by_twin(until, date(2031, 12, 31))
    assert retention.covered_by_twin(until, date(2040, 12, 31))
    assert not retention.covered_by_twin(until, date(2031, 12, 30))
    assert not retention.covered_by_twin(until, None)


def _confirmed(**fields: object) -> Document:
    return Document(
        kind="letter",
        status="done",
        document_type="invoice",
        letter_date=LETTER_DAY,
        confirmed_at=datetime(2026, 12, 12, 10, 0, tzinfo=UTC),
        **fields,
    )


def _wanted(document: Document) -> tuple[date, Term] | None:
    return retention.wanted(document, workspace_years=5, label_years=[], today=TODAY)


def test_wanted_leaves_a_manual_source_alone() -> None:
    assert _wanted(_confirmed(retain_until=None, retain_until_source="manual")) is None
    assert _wanted(_confirmed(retain_until=date(2028, 1, 1), retain_until_source="manual")) is None


def test_wanted_never_shortens_and_skips_what_is_over() -> None:
    assert _wanted(_confirmed()) == (date(2031, 12, 31), Term(5, "default"))
    # A later date by hand stays; an equal one needs no change.
    assert _wanted(_confirmed(retain_until=date(2040, 1, 1))) is None
    assert _wanted(_confirmed(retain_until=date(2031, 12, 31))) is None
    # An earlier date is lengthened (the safe side).
    assert _wanted(_confirmed(retain_until=date(2028, 1, 1))) is not None
    # A term that is over already is not set.
    old = _confirmed()
    old.letter_date = date(2010, 1, 1)
    assert _wanted(old) is None


@pytest.mark.parametrize(
    "fields",
    [
        {"kind": "document"},
        {"status": "needs_review"},
        {"status": "processing"},
        {"confirmed_at": None},
        {"trashed_at": datetime(2026, 12, 1, tzinfo=UTC)},
    ],
)
def test_wanted_only_for_a_confirmed_live_letter(fields: dict[str, object]) -> None:
    document = _confirmed()
    for name, value in fields.items():
        setattr(document, name, value)
    assert _wanted(document) is None


# --- the database --------------------------------------------------------------------------


def _letter(ws: Workspace, **fields: object) -> Document:
    """A confirmed invoice of 1 March 2026 with one task, written as the system."""
    document, _tasks = letter_with_tasks(ws, [T()])
    values: dict[str, object] = {
        "document_type": "invoice",
        "letter_date": LETTER_DAY,
        "confirmed_at": timezone.now(),
        **fields,
    }
    with workspace_context(ws.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(**values)
        return Document.objects.get(id=document.id)


def _years(ws: Workspace, years: int | None) -> None:
    Workspace.objects.filter(id=ws.id).update(retention_years=years)


def _label(ws: Workspace, name: str, years: int | None) -> Label:
    with workspace_context(ws.id, actor=SYSTEM):
        return Label.objects.create(workspace=ws, name=name, retention_years=years)


def _fresh(document: Document) -> Document:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        return Document.objects.get(id=document.id)


def _lines(document: Document) -> list[DocumentEvent]:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        return list(
            DocumentEvent.objects.filter(document=document, kind="retention_changed").order_by(
                "created_at", "id"
            )
        )


def _apply(document: Document, *, automatic: bool = False) -> bool:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        return retention.apply_default(document, automatic=automatic)


def test_a_new_workspace_starts_with_the_kinds_years() -> None:
    from apps.workspaces.services import create_workspace

    home = create_workspace(name="Thuis", kind="home", admin=UserFactory.create())
    business = create_workspace(name="Kantoor", kind="business", admin=UserFactory.create())

    assert Workspace.objects.get(id=home.id).retention_years == 5
    assert Workspace.objects.get(id=business.id).retention_years == 7


def test_a_default_sets_the_date_with_its_source_and_one_system_line() -> None:
    h = household()
    document = _letter(h.workspace)

    assert _apply(document) is True

    stored_document = _fresh(document)
    assert stored_document.retain_until == date(2031, 12, 31)
    assert stored_document.retain_until_source == "default"
    (line,) = _lines(document)
    assert (line.origin, line.actor_id, line.on_date) == ("system", None, date(2031, 12, 31))
    # Once is enough: the same date again changes and writes nothing.
    assert _apply(_fresh(document)) is False
    assert len(_lines(document)) == 1


def test_a_default_is_not_audited_per_letter() -> None:
    from apps.audit.models import WorkspaceAuditEvent

    h = household()
    document = _letter(h.workspace)

    _apply(document)

    with workspace_context(h.workspace.id, actor=SYSTEM):
        assert not WorkspaceAuditEvent.objects.filter(code="retention_changed").exists()


def test_no_workspace_years_and_no_label_years_set_nothing() -> None:
    h = household()
    _years(h.workspace, None)
    document = _letter(h.workspace)

    assert _apply(document) is False
    assert _fresh(document).retain_until is None


def test_information_and_other_letters_get_no_default() -> None:
    h = household()
    for document_type in ("information", "other"):
        document = _letter(h.workspace, document_type=document_type)
        assert _apply(document) is False
        assert _fresh(document).retain_until is None


def test_a_label_with_years_beats_a_shorter_default() -> None:
    h = household()
    woning = _label(h.workspace, "Erfgoed", 10)
    document = _letter(h.workspace)
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        added = organise.add_label(locked, woning, actor=h.anne, origin=DocumentEvent.Origin.USER)

    assert added
    stored_document = _fresh(document)
    assert stored_document.retain_until == date(2036, 12, 31)
    assert stored_document.retain_until_source == "label"


def test_a_label_with_years_does_not_hold_an_information_letter() -> None:
    h = household()
    woning = _label(h.workspace, "Erfgoed", 10)
    document = _letter(h.workspace, document_type="information")
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.set_labels(document=locked, label_ids=[woning.id], actor=h.anne)

    assert _fresh(document).retain_until is None


def test_a_cleared_date_is_not_put_back_by_a_label_or_the_backfill() -> None:
    h = household()
    woning = _label(h.workspace, "Erfgoed", 10)
    document = _letter(h.workspace, retain_until=None, retain_until_source="manual")
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.add_label(locked, woning, actor=h.anne, origin=DocumentEvent.Origin.USER)
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.set_labels(document=locked, label_ids=[woning.id], actor=h.anne)

    assert _fresh(document).retain_until is None
    assert _wanted(_confirmed(retain_until_source="manual")) is None
    assert _lines(document) == []


def test_a_rule_label_counts_as_automatic_for_the_notice_gate(ws_a: Workspace) -> None:
    switch_on(ws_a)
    _agree_to(ws_a, 2)
    erfgoed = _label(ws_a, "Erfgoed", 10)
    document = _letter(ws_a)
    user = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=user.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.add_label(locked, erfgoed, actor=None, origin=DocumentEvent.Origin.RULE)

    assert _fresh(document).retain_until is None
    _agree_to(ws_a, 3)
    with workspace_context(ws_a.id, actor=user.id):
        other = _label(ws_a, "Pensioen", 10)
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.add_label(locked, other, actor=None, origin=DocumentEvent.Origin.RULE)
    assert _fresh(document).retain_until == date(2036, 12, 31)


def test_a_person_touching_the_labels_gives_a_letter_without_a_date_its_default() -> None:
    h = household()
    document = _letter(h.workspace)
    other = _label(h.workspace, "Hobby", None)
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.set_labels(document=locked, label_ids=[other.id], actor=h.anne)

    assert _fresh(document).retain_until == date(2031, 12, 31)


def test_a_default_never_shortens_a_date_somebody_set() -> None:
    h = household()
    woning = _label(h.workspace, "Erfgoed", 10)
    later = date(2045, 1, 1)
    document = _letter(h.workspace, retain_until=later, retain_until_source="manual")
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.add_label(locked, woning, actor=h.anne, origin=DocumentEvent.Origin.USER)

    stored_document = _fresh(document)
    assert (stored_document.retain_until, stored_document.retain_until_source) == (
        later,
        "manual",
    )
    assert _lines(document) == []


def test_a_label_without_years_changes_no_date() -> None:
    h = household()
    _years(h.workspace, None)
    plain = _label(h.workspace, "Hobby", None)
    document = _letter(h.workspace)
    with workspace_context(h.workspace.id, actor=h.anne.id):
        locked = Document.objects.select_for_update().get(id=document.id)
        organise.add_label(locked, plain, actor=h.anne, origin=DocumentEvent.Origin.USER)

    assert _fresh(document).retain_until is None


def test_a_letter_in_the_trash_or_not_confirmed_gets_nothing() -> None:
    h = household()
    trash = _letter(h.workspace, trashed_at=timezone.now())
    review_letter = _letter(h.workspace, status="needs_review")

    assert _apply(trash) is False
    assert _apply(review_letter) is False


def _confirm(h: Household, document: Document, document_type: str) -> None:
    data = ConfirmIn(
        sender="Afzender",
        document_type=document_type,
        letter_date=LETTER_DAY,
        summary="Samenvatting",
        summary_by_ai=False,
        tasks=[
            TaskIn(
                type="pay",
                description="Betaal de rekening",
                deadline=date(2099, 1, 1),
                deadline_source="manual",
            )
        ],
    )
    with workspace_context(h.workspace.id, actor=h.anne.id):
        review.confirm_document(
            workspace=h.workspace, user=h.anne, document_id=document.id, data=data
        )


def test_a_persons_confirm_sets_the_default() -> None:
    h = household()
    document, _ = letter_with_tasks(h.workspace, status="needs_review")

    _confirm(h, document, "invoice")

    done = _fresh(document)
    assert (done.retain_until, done.retain_until_source) == (date(2031, 12, 31), "default")
    (line,) = _lines(document)
    assert (line.origin, line.actor_id) == ("system", None)


def test_a_persons_confirm_of_an_information_letter_sets_nothing() -> None:
    h = household()
    document, _ = letter_with_tasks(h.workspace, status="needs_review")

    _confirm(h, document, "information")

    assert _fresh(document).retain_until is None
    assert _lines(document) == []


def _agree_to(ws: Workspace, version: int) -> None:
    with workspace_context(ws.id, actor=SYSTEM):
        AISettings.objects.filter(workspace=ws).update(autopilot_notice_version=version)


def test_the_notice_is_one_version_up_and_says_it() -> None:
    assert settings_service.AUTOPILOT_NOTICE_VERSION == 3
    assert settings_service.RETENTION_FROM_NOTICE == 3
    assert (
        "Een brief die Brievie zelf bevestigt, krijgt ook de bewaartermijn van de werkruimte."
        in settings_service.autopilot_notice()
    )


def test_the_autopilot_confirm_sets_the_default_under_the_new_notice(ws_a: Workspace) -> None:
    switch_on(ws_a)
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    done = stored(ws_a, document)
    assert done.confirmed_by_ai is True
    assert (done.retain_until, done.retain_until_source) == (date(2031, 12, 31), "default")


def test_an_older_agreement_keeps_the_older_scope_no_date_on_an_automatic_confirm(
    ws_a: Workspace,
) -> None:
    switch_on(ws_a)
    _agree_to(ws_a, 2)
    with workspace_context(ws_a.id, actor=SYSTEM):
        state = settings_service.autopilot(ws_a.id)
    assert (state.notice_outdated, state.retention) == (True, False)
    document = new_document(ws_a)

    run(ws_a, document, Answering())

    done = stored(ws_a, document)
    assert done.status == Document.Status.DONE
    assert done.confirmed_by_ai is True
    assert (done.retain_until, done.retain_until_source) == (None, "")
    assert _lines(done) == []
    # The first person's touch of its labels gives it the date (spec S 9.1).
    with workspace_context(ws_a.id, actor=SYSTEM):
        label = Label.objects.create(workspace=ws_a, name="Belasting")
    user = admin_of(ws_a)
    with workspace_context(ws_a.id, actor=user.id):
        locked = Document.objects.select_for_update().get(id=done.id)
        organise.set_labels(document=locked, label_ids=[label.id], actor=user)
    assert stored(ws_a, document).retain_until == date(2031, 12, 31)


def test_agreeing_again_brings_the_retention_default_back(ws_a: Workspace) -> None:
    switch_on(ws_a)
    _agree_to(ws_a, 2)
    actor = settings_service.Actor(user_id=None, label="api")
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure_autopilot(
            workspace_id=ws_a.id, organise=False, confirm=True, acknowledged=True, actor=actor
        )
        state = settings_service.autopilot(ws_a.id)
    assert (state.notice_outdated, state.retention) == (False, True)


def test_the_autopilot_default_is_off_when_both_switches_are_off(ws_a: Workspace) -> None:
    switch_on(ws_a, confirm=False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.autopilot(ws_a.id).retention is False


# --- check_removal: a merged duplicate and its twin -----------------------------------------


def _merged_pair(
    h: Household, *, twin_until: date | None, own_until: date | None
) -> tuple[Document, Document]:
    """A duplicate in the trash whose latest trash line (origin `merge`) names the kept twin."""
    ws = h.workspace
    keep = _letter(ws, retain_until=twin_until)
    other = _letter(ws, retain_until=own_until)
    with workspace_context(ws.id, actor=SYSTEM):
        DocumentEvent.objects.create(
            workspace=ws,
            document=other,
            kind=DocumentEvent.Kind.TRASHED,
            origin=DocumentEvent.Origin.MERGE,
            related_document=keep,
        )
        Document.objects.filter(id=other.id).update(trashed_at=timezone.now())
    return keep, _fresh(other)


def _verdict(document: Document, step: Literal["trash", "purge"] = "purge") -> RemovalVerdict:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        return retention.check_removal(document, step=step, today=TODAY)


def test_a_duplicate_may_be_purged_while_its_twin_is_retained_as_long() -> None:
    h = household()
    _keep, other = _merged_pair(h, twin_until=date(2031, 12, 31), own_until=date(2031, 12, 31))

    assert _verdict(other) == RemovalVerdict()


def test_a_duplicate_may_be_purged_while_its_twin_is_retained_longer() -> None:
    h = household()
    _keep, other = _merged_pair(h, twin_until=date(2040, 12, 31), own_until=date(2031, 12, 31))

    assert _verdict(other).allowed


@pytest.mark.parametrize(
    "twin_until",
    [None, date(2031, 12, 30)],
    ids=["twin without a date", "twin with an earlier date"],
)
def test_a_duplicate_stays_when_the_twin_does_not_hold_the_record(twin_until: date | None) -> None:
    h = household()
    _keep, other = _merged_pair(h, twin_until=twin_until, own_until=date(2031, 12, 31))

    verdict = _verdict(other)

    assert not verdict.allowed
    assert "31 december 2031" in verdict.warning


def test_a_duplicate_stays_when_the_twin_is_in_the_trash_or_marked_for_purge() -> None:
    h = household()
    now = timezone.now()
    for field in ({"trashed_at": now}, {"trashed_at": now, "purge_started_at": now}):
        keep, other = _merged_pair(h, twin_until=date(2031, 12, 31), own_until=date(2031, 12, 31))
        with workspace_context(h.workspace.id, actor=SYSTEM):
            Document.objects.filter(id=keep.id).update(**field)
        assert not _verdict(other).allowed


def test_a_letter_trashed_by_hand_after_a_merge_gets_no_exemption() -> None:
    h = household()
    _keep, other = _merged_pair(h, twin_until=date(2031, 12, 31), own_until=date(2031, 12, 31))
    # Restored and trashed again by a person: the latest trash line is the user's.
    with workspace_context(h.workspace.id, actor=SYSTEM):
        DocumentEvent.objects.create(
            workspace=h.workspace,
            document=other,
            kind=DocumentEvent.Kind.TRASHED,
            origin=DocumentEvent.Origin.USER,
        )

    assert not _verdict(other).allowed


def test_a_letter_trashed_by_a_person_has_no_twin_to_lean_on() -> None:
    h = household()
    other = _letter(h.workspace, retain_until=date(2031, 12, 31), trashed_at=timezone.now())

    assert not _verdict(other).allowed


def test_the_purge_of_a_retained_duplicate_follows_the_hook() -> None:
    from apps.documents import purge

    h = household()
    _keep, other = _merged_pair(h, twin_until=date(2031, 12, 31), own_until=date(2031, 12, 31))
    with workspace_context(h.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=other.id).update(trashed_at=timezone.now() - timedelta(days=40))
    assert purge.mark_expired(h.workspace.id, now=timezone.now()) == 1
    assert _fresh(other).purge_started_at is not None
