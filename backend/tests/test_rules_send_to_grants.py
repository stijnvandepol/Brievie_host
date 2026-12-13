"""A letter seen only through someone's grant never leaves by a rule (ruling on the integration
of #128 "toegang tot je post" with #129 `send_to`): not in a manual run (all letters or the
chosen ones), not on confirm, also not when the integration's owner holds a grant. Only the
sight of one's own counts. In `office()` (E off, D on, A off) Piet's own letter is
`own_piet`; Hans and Anne see it only through Piet's grant."""

from collections.abc import Callable
from uuid import UUID

import pytest

from apps.documents.models import Document
from apps.integrations import deliveries
from apps.integrations.deliveries import Outcome, Prepared
from apps.integrations.models import Integration, OutboundDelivery
from apps.rules import definition, jobs
from apps.rules.definition import to_spec
from apps.rules.engine import evaluate
from apps.rules.executor import execute
from apps.rules.facts import facts_for, plannable
from apps.rules.models import Rule, RuleRun
from apps.workspaces.context import SYSTEM, workspace_context
from tests.integrations_support import make_integration
from tests.post_grants_support import grant_raw, piet_gives_hans
from tests.rules_support import make_rule, remove_rules, text_word
from tests.visibility_support import Office, as_actor, office


def _send_to(integration_id: UUID) -> definition.ActionIn:
    return ("send_to", None, None, integration_id)


def _sender(prepared: Prepared) -> Outcome:
    return Outcome("", "")


SENDERS: dict[str, Callable[[Prepared], Outcome]] = {"webhook": _sender, "paperless": _sender}


@pytest.fixture
def o() -> Office:
    world = office()
    with as_actor(world.workspace, SYSTEM):
        Document.objects.filter(id=world.letters["own_piet"].id).update(
            ocr_text="Uw factuur van december."
        )
    return world


@pytest.fixture
def hook(o: Office) -> Integration:
    return make_integration(o.workspace, o.admin)


@pytest.fixture
def rule(o: Office, hook: Integration) -> Rule:
    remove_rules(o.workspace)
    return make_rule(o.workspace, text_word("factuur"), actions=[_send_to(hook.id)], mode="auto")


def _rows(o: Office) -> list[OutboundDelivery]:
    with workspace_context(o.workspace.id, actor=SYSTEM):
        return list(
            OutboundDelivery.objects.filter(document_id=o.letters["own_piet"].id).order_by(
                "created_at"
            )
        )


def _confirm_trigger(o: Office, rule: Rule) -> None:
    """The rules' run on confirm, as Piet confirming his own letter."""
    with workspace_context(o.workspace.id, actor=o.plain.id):
        document = Document.objects.get(id=o.letters["own_piet"].id)
        written = to_spec(rule)
        assert written is not None
        spec = plannable(o.workspace.id, [written])[0]
        assert spec is not None
        execute(document, evaluate(facts_for(document), [spec]), trigger=RuleRun.Trigger.CONFIRMED)


def test_a_manual_run_on_chosen_letters_never_sends_a_grant_only_letter(
    o: Office, rule: Rule
) -> None:
    piet_gives_hans(o)
    assert "own_piet" in o.visible(o.hr.id)
    jobs.apply_rule_to_chosen_batch(
        o.workspace.id, rule.id, user_id=o.hr.id, document_ids=[o.letters["own_piet"].id]
    )
    assert _rows(o) == []


def test_a_manual_run_over_all_letters_never_sends_a_grant_only_letter(
    o: Office, rule: Rule
) -> None:
    piet_gives_hans(o)
    jobs.apply_rule_batch(o.workspace.id, rule.id, user_id=o.hr.id, after=None)
    assert _rows(o) == []


def test_the_owner_of_the_letter_does_send_it_by_a_manual_run(o: Office, rule: Rule) -> None:
    """The control: Piet's own run sends his letter."""
    piet_gives_hans(o)
    jobs.apply_rule_to_chosen_batch(
        o.workspace.id, rule.id, user_id=o.plain.id, document_ids=[o.letters["own_piet"].id]
    )
    [row] = _rows(o)
    assert (row.origin, row.started_by_id) == ("rule_run", o.plain.id)


def test_a_delivery_queued_as_a_grant_only_reader_is_skipped(o: Office, hook: Integration) -> None:
    """The courier's own wall: whatever queued it, a delivery that would run as someone who
    sees the letter only through a grant is skipped."""
    piet_gives_hans(o)
    queued = deliveries.queue_delivery(
        workspace_id=o.workspace.id,
        document_id=o.letters["own_piet"].id,
        kind=hook.kind,
        integration_id=hook.id,
        origin=OutboundDelivery.Origin.RULE_RUN,
        started_by=o.hr.id,
    )
    assert queued is not None
    assert deliveries.prepare(o.workspace.id, queued.id, senders=SENDERS) is None
    [row] = _rows(o)
    assert (row.state, row.failure_code) == ("skipped", deliveries.NO_LONGER_ALLOWED)


def test_on_confirm_an_owner_with_only_a_grant_sends_nothing(
    o: Office, hook: Integration, rule: Rule
) -> None:
    """The integration's owner (Anne, admin, "Beheerders lezen alle post" off) sees Piet's
    letter only through his grant: the rule's delivery on confirm never leaves."""
    grant_raw(o, person=o.persons["Piet"], grantee=o.admin)
    assert "own_piet" in o.visible(o.admin.id)
    _confirm_trigger(o, rule)
    for row in _rows(o):
        assert deliveries.prepare(o.workspace.id, row.id, senders=SENDERS) is None
    assert all(row.state == "skipped" for row in _rows(o))


def test_on_confirm_an_owner_who_reads_the_letter_herself_sends_it(
    o: Office, hook: Integration, rule: Rule
) -> None:
    """The control: with "Beheerders lezen alle post" on Anne reads it by her own right,
    and her grant changes nothing."""
    o.state(e=False, d=True, a=True)
    grant_raw(o, person=o.persons["Piet"], grantee=o.admin)
    _confirm_trigger(o, rule)
    [row] = _rows(o)
    assert row.origin == "rule"
    assert deliveries.prepare(o.workspace.id, row.id, senders=SENDERS) is not None
