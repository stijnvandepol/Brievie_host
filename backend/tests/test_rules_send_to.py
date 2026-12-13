"""The rule action `send_to` (export-integration spec S 8.1, S 5.5, S 5.6): planned only by an
automatic rule, a delivery only on a person's confirm or a manual run, never for a private
letter or a letter the autopilot confirmed, and a manual run that waits for a full queue."""

import uuid
from datetime import date, timedelta
from uuid import UUID

import pytest
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.common.errors import ApiError
from apps.documents import review
from apps.documents.models import Document, DocumentLabel
from apps.documents.schemas import ConfirmIn
from apps.integrations import deliveries
from apps.integrations.models import Integration, OutboundDelivery
from apps.labels.models import Label
from apps.rules import definition, jobs, triggers
from apps.rules.engine import Action, Condition, DocumentFacts, RuleSpec, evaluate
from apps.rules.models import Rule, RuleRun
from apps.workspaces.context import SYSTEM, workspace_context
from tests.integrations_support import make_integration
from tests.rules_support import add_label, make_document, make_rule, text_word
from tests.visibility_support import Home, home, private_letter

pytestmark = pytest.mark.usefixtures("without_preset_rules")

HOOK = uuid.uuid4()
OTHER = uuid.uuid4()


def send_to(integration_id: UUID) -> definition.ActionIn:
    return ("send_to", None, None, integration_id)


# --- the engine (pure) ---------------------------------------------------------------------------


def _facts(*, restricted: bool = False) -> DocumentFacts:
    return DocumentFacts(
        text="Uw factuur van december",
        sender="",
        document_type="",
        source="scan",
        label_ids=frozenset(),
        addressee_ids=frozenset(),
        restricted=restricted,
    )


def _spec(*actions: Action, mode: str = "auto", condition: Condition | None = None) -> RuleSpec:
    return RuleSpec(
        id=uuid.uuid4(),
        name="Facturen",
        match="all",
        conditions=(condition or text_word("factuur"),),
        actions=actions,
        mode=mode,
        stop=False,
    )


def test_send_to_is_planned_by_an_automatic_rule_only() -> None:
    auto = evaluate(_facts(), [_spec(Action("send_to", HOOK))]).planned
    assert [(p.action, p.mode, p.target_id) for p in auto] == [("send_to", "auto", HOOK)]
    assert evaluate(_facts(), [_spec(Action("send_to", HOOK), mode="propose")]).planned == ()


def test_send_to_is_never_planned_on_a_hope() -> None:
    """A rule that matches only on an open proposal would propose: a send is never one."""
    hoped = DocumentFacts(
        text="",
        sender="",
        document_type="",
        source="scan",
        label_ids=frozenset(),
        addressee_ids=frozenset(),
        hoped_label_ids=frozenset({OTHER}),
    )
    spec = _spec(Action("send_to", HOOK), condition=Condition("label", "has", str(OTHER)))
    assert evaluate(hoped, [spec]).planned == ()


def test_send_to_is_never_planned_for_a_private_letter_or_one_this_run_makes_private() -> None:
    assert evaluate(_facts(restricted=True), [_spec(Action("send_to", HOOK))]).planned == ()
    made = evaluate(_facts(), [_spec(Action("make_private", None), Action("send_to", HOOK))])
    assert [p.action for p in made.planned] == ["make_private"]


def test_two_rules_sending_to_one_integration_plan_it_once() -> None:
    planned = evaluate(
        _facts(),
        [_spec(Action("send_to", HOOK)), _spec(Action("send_to", HOOK), Action("send_to", OTHER))],
    ).planned
    assert [p.target_id for p in planned] == [HOOK, OTHER]


# --- the definition ------------------------------------------------------------------------------


def _validate(actions: list[definition.ActionIn], *, mode: str = "auto") -> None:
    definition.validate(
        "all",
        [text_word("factuur")],
        actions,
        label_ids=set(),
        person_ids=set(),
        mode=mode,
        integration_ids={HOOK},
    )


def test_send_to_needs_an_automatic_rule_and_an_active_integration() -> None:
    _validate([send_to(HOOK)])
    with pytest.raises(ApiError, match="automatisch"):
        _validate([send_to(HOOK)], mode="propose")
    with pytest.raises(ApiError, match="koppeling"):
        _validate([send_to(OTHER)])
    with pytest.raises(ApiError, match="koppeling"):
        _validate([("send_to", uuid.uuid4(), None, HOOK)])
    with pytest.raises(ApiError, match="koppeling"):
        _validate([("add_label", uuid.uuid4(), None, HOOK)])


def test_a_rule_keeps_naming_an_integration_that_stopped() -> None:
    definition.validate(
        "all",
        [text_word("factuur")],
        [send_to(OTHER)],
        label_ids=set(),
        person_ids=set(),
        mode="auto",
        integration_ids=set(),
        kept_integration_ids={OTHER},
    )


def test_send_to_is_stored_and_read_back() -> None:
    stored = definition.to_json("all", [text_word("factuur")], [send_to(HOOK)])
    assert stored["actions"] == [
        {"type": "send_to", "label_id": None, "person_id": None, "integration_id": str(HOOK)}
    ]
    rule = Rule(id=uuid.uuid4(), name="Facturen", mode="auto", definition=stored)
    spec = definition.to_spec(rule)
    assert spec is not None
    assert spec.actions == (Action("send_to", HOOK),)
    assert definition.named_integration_ids(rule) == frozenset({HOOK})
    # The other actions keep their stored form (no integration key).
    plain = definition.to_json("all", [text_word("x" * 2)], [("add_label", HOOK, None)])
    assert plain["actions"] == [{"type": "add_label", "label_id": str(HOOK), "person_id": None}]


# --- the executor through the triggers -----------------------------------------------------------


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def hook(world: Home) -> Integration:
    return make_integration(world.workspace, world.anne)


def sending_rule(world: Home, hook: Integration, *, mode: str = "auto") -> Rule:
    return make_rule(
        world.workspace,
        text_word("factuur"),
        actions=[send_to(hook.id)],
        mode=mode,
        name="Facturen",
    )


def rows(world: Home) -> list[OutboundDelivery]:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        return list(
            OutboundDelivery.objects.filter(workspace=world.workspace).order_by("created_at")
        )


def confirm(world: Home, document: Document) -> None:
    with workspace_context(world.workspace.id, actor=world.anne.id):
        review.confirm_document(
            workspace=world.workspace,
            user=world.anne,
            document_id=document.id,
            data=ConfirmIn(
                sender="Energie BV",
                document_type="invoice",
                letter_date=date(2026, 12, 1),
                summary="",
                summary_by_ai=False,
                tasks=[],
            ),
        )


def test_nothing_is_sent_when_a_letter_is_processed(world: Home, hook: Integration) -> None:
    sending_rule(world, hook)
    document = make_document(world.workspace, "Uw factuur", status="processing")
    with workspace_context(world.workspace.id, actor=SYSTEM):
        triggers.on_processed(Document.objects.get(id=document.id))
    assert rows(world) == []


def test_a_persons_confirm_queues_a_delivery_as_the_rule(world: Home, hook: Integration) -> None:
    rule = sending_rule(world, hook)
    document = make_document(world.workspace, "Uw factuur")
    confirm(world, document)
    [row] = rows(world)
    assert (row.origin, row.started_by_id, row.rule_id, row.rule_name, row.state) == (
        "rule",
        None,
        rule.id,
        "Facturen",
        "waiting",
    )
    assert row.consent_id == hook.consent_id
    with workspace_context(world.workspace.id, actor=SYSTEM):
        run = RuleRun.objects.get(document=document)
    assert (run.trigger, run.outcome) == ("confirmed", "applied")


def test_a_private_letter_is_never_queued_by_a_rule(world: Home, hook: Integration) -> None:
    sending_rule(world, hook)
    document = private_letter(world.workspace, scanned_by=world.anne)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(ocr_text="Uw factuur")
        triggers.on_confirmed(Document.objects.get(id=document.id))
    assert rows(world) == []


def test_a_paused_integration_gets_nothing_from_a_rule(world: Home, hook: Integration) -> None:
    sending_rule(world, hook)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=hook.id).update(state="paused")
    confirm(world, make_document(world.workspace, "Uw factuur"))
    assert rows(world) == []


def test_autopilot_confirm_sends_nothing(world: Home, hook: Integration) -> None:
    """S 5.6 and B4: with the autopilot on, nothing leaves unless a person looked at the
    letter. The confirm trigger runs and the rule applies (its label lands), and no delivery
    is queued."""
    with workspace_context(world.workspace.id, actor=SYSTEM):
        label = Label.objects.create(workspace=world.workspace, name="Facturen")
    make_rule(
        world.workspace,
        text_word("factuur"),
        actions=[add_label(label), send_to(hook.id)],
        mode="auto",
        name="Facturen",
    )
    document = make_document(world.workspace, "Uw factuur", status="processing")
    with workspace_context(world.workspace.id, actor=SYSTEM):
        locked = Document.objects.select_for_update().get(id=document.id)
        review.confirm_automatically(
            locked,
            ConfirmIn(
                sender="Energie BV",
                document_type="invoice",
                letter_date=date(2026, 12, 1),
                summary="",
                summary_by_ai=True,
                tasks=[],
            ),
        )
        done = Document.objects.get(id=document.id)
        labelled = DocumentLabel.objects.filter(document=document, label=label).exists()
        runs = list(RuleRun.objects.filter(document=document).values_list("trigger", flat=True))
    assert (done.status, done.confirmed_by_ai) == ("done", True)
    assert labelled  # the rule did run on this confirm
    assert runs == ["confirmed"]
    assert rows(world) == []


def test_a_manual_run_queues_as_the_member_who_ran_it(world: Home, hook: Integration) -> None:
    rule = sending_rule(world, hook)
    document = make_document(world.workspace, "Uw factuur", status="done")
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(confirmed_by_ai=True)
    jobs.apply_rule_batch(world.workspace.id, rule.id, user_id=world.anne.id, after=None)
    [row] = rows(world)
    assert (row.origin, row.started_by_id) == ("rule_run", world.anne.id)


def test_a_manual_run_skips_a_letter_nobody_confirmed(world: Home, hook: Integration) -> None:
    """Review of PR #129, N12: it goes by the confirm trigger once a person confirms it."""
    rule = sending_rule(world, hook)
    document = make_document(world.workspace, "Uw factuur", status="needs_review")
    jobs.apply_rule_batch(world.workspace.id, rule.id, user_id=world.anne.id, after=None)
    assert rows(world) == []
    confirm(world, document)
    [row] = rows(world)
    assert row.origin == "rule"


def test_a_rule_run_twice_queues_once(world: Home, hook: Integration) -> None:
    rule = sending_rule(world, hook)
    make_document(world.workspace, "Uw factuur", status="done")
    jobs.apply_rule_batch(world.workspace.id, rule.id, user_id=world.anne.id, after=None)
    jobs.apply_rule_batch(world.workspace.id, rule.id, user_id=world.anne.id, after=None)
    assert len(rows(world)) == 1


# --- batches and the throttle -------------------------------------------------------------------


def test_a_batch_queues_at_most_fifty_deliveries() -> None:
    """Each queued delivery holds an advisory lock until its batch's transaction ends."""
    one = _spec(Action("send_to", HOOK))
    ten = _spec(*(Action("send_to", uuid.uuid4()) for _ in range(10)))
    assert jobs.batch_size(_spec(Action("add_label", HOOK))) == jobs.BATCH_SIZE
    assert jobs.batch_size(one) == 50
    assert jobs.batch_size(ten) == 5
    assert jobs.batch_size(ten) * 10 <= jobs.SEND_LOCKS_PER_BATCH


def _run_jobs(world: Home, rule: Rule) -> list[ProcrastinateJob]:
    return list(
        ProcrastinateJob.objects.filter(
            task_name="apply_rule_to_existing", args__rule_id=str(rule.id), status="todo"
        )
    )


def test_a_manual_run_waits_five_minutes_while_its_integration_has_a_full_queue(
    world: Home, hook: Integration, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deliveries, "THROTTLE_AT", 1)
    rule = sending_rule(world, hook)
    first = make_document(world.workspace, "Uw factuur")
    with workspace_context(world.workspace.id, actor=world.anne.id):
        deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=first.id,
            kind=hook.kind,
            integration_id=hook.id,
            origin="member",
            started_by=world.anne.id,
        )
    make_document(world.workspace, "Nog een factuur", status="done")
    before = timezone.now()
    jobs.apply_rule_batch(world.workspace.id, rule.id, user_id=world.anne.id, after=None)
    assert len(rows(world)) == 1  # nothing more queued
    [later] = _run_jobs(world, rule)
    assert later.args.get("after") is None  # the same batch, from the same letter
    assert later.args["user_id"] == str(world.anne.id)
    assert later.scheduled_at is not None
    assert later.scheduled_at >= before + timedelta(minutes=5) - timedelta(seconds=1)


def test_a_run_on_chosen_letters_waits_too_while_its_integration_has_a_full_queue(
    world: Home, hook: Integration, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`runRuleOnDocuments` walks letters for a manual run as well: the same throttle, and
    the same letters again later (integration of PR #122 with #129)."""
    monkeypatch.setattr(deliveries, "THROTTLE_AT", 1)
    rule = sending_rule(world, hook)
    first = make_document(world.workspace, "Uw factuur")
    with workspace_context(world.workspace.id, actor=world.anne.id):
        deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=first.id,
            kind=hook.kind,
            integration_id=hook.id,
            origin="member",
            started_by=world.anne.id,
        )
    chosen = [make_document(world.workspace, "Nog een factuur", status="done").id]
    before = timezone.now()
    jobs.apply_rule_to_chosen_batch(
        world.workspace.id, rule.id, user_id=world.anne.id, document_ids=chosen
    )
    assert len(rows(world)) == 1  # nothing more queued
    [later] = ProcrastinateJob.objects.filter(
        task_name="apply_rule_to_documents", args__rule_id=str(rule.id), status="todo"
    )
    assert later.args["document_ids"] == [str(i) for i in chosen]
    assert later.args["user_id"] == str(world.anne.id)
    assert later.scheduled_at is not None
    assert later.scheduled_at >= before + timedelta(minutes=5) - timedelta(seconds=1)


def test_a_run_on_chosen_letters_sends_as_the_member_who_chose(
    world: Home, hook: Integration
) -> None:
    rule = sending_rule(world, hook)
    letter = make_document(world.workspace, "Uw factuur", status="done")
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=letter.id).update(confirmed_by_ai=True)
    jobs.apply_rule_to_chosen_batch(
        world.workspace.id, rule.id, user_id=world.anne.id, document_ids=[letter.id]
    )
    [row] = rows(world)
    assert (row.origin, row.started_by_id) == ("rule_run", world.anne.id)


def test_only_a_rule_that_sends_to_a_full_integration_is_throttled(
    world: Home, hook: Integration, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deliveries, "THROTTLE_AT", 1)
    sends = _spec(Action("send_to", hook.id))
    assert jobs.throttled(world.workspace.id, sends) is False
    with workspace_context(world.workspace.id, actor=world.anne.id):
        deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=make_document(world.workspace, "Uw factuur").id,
            kind=hook.kind,
            integration_id=hook.id,
            origin="member",
            started_by=world.anne.id,
        )
    assert jobs.throttled(world.workspace.id, sends) is True
    assert jobs.throttled(world.workspace.id, _spec(Action("add_label", hook.id))) is False
    assert jobs.throttled(world.workspace.id, _spec(Action("send_to", OTHER))) is False
