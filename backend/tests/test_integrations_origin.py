"""Slice 4 on the outbox: who a delivery runs as is stored (review of PR #127, M7), a pending
delivery does not follow a changed address (M10), the history line `sent_to` on success,
and the integration's last failure for the Koppelingen page (N6, `queue_full`)."""

from collections.abc import Callable
from uuid import UUID

import pytest

from apps.documents.models import Document, DocumentEvent
from apps.integrations import deliveries, settings_service
from apps.integrations.deliveries import CheckTarget, Outcome, Prepared, run_delivery
from apps.integrations.models import Integration, OutboundDelivery
from apps.rules.models import Rule
from apps.workspaces.context import SYSTEM, workspace_context
from tests.integrations_support import ADDRESS, delivery, make_integration
from tests.rules_support import make_rule, text_word
from tests.visibility_support import Home, home, letter, private_letter

OTHER = "https://ander.thuis.lan/hook"


class Recorder:
    def __init__(self, code: str = "") -> None:
        self.code = code
        self.calls: list[Prepared] = []

    def __call__(self, prepared: Prepared) -> Outcome:
        self.calls.append(prepared)
        return Outcome(self.code)


def senders(sender: Callable[[Prepared], Outcome]) -> dict[str, Callable[[Prepared], Outcome]]:
    return {"webhook": sender, "paperless": sender}


@pytest.fixture(autouse=True)
def _inside_the_tests_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deliveries, "check_no_transaction", lambda: None)


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def hook(world: Home) -> Integration:
    return make_integration(world.workspace, world.anne)


def queue(
    world: Home,
    integration: Integration,
    document: Document,
    *,
    origin: str,
    by: UUID | None,
    rule: Rule | None = None,
) -> OutboundDelivery:
    with workspace_context(world.workspace.id, actor=by or world.anne.id):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=integration.kind,
            integration_id=integration.id,
            origin=origin,
            started_by=by,
            rule_id=rule.id if rule is not None else None,
            rule_name=rule.name if rule is not None else "",
        )
    assert queued is not None
    return queued


def integration(world: Home, hook: Integration) -> Integration:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        return Integration.objects.get(id=hook.id)


def events(world: Home, document: Document) -> list[DocumentEvent]:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        return list(DocumentEvent.objects.filter(document=document, kind="sent_to"))


def move(world: Home, hook: Integration, address: str) -> None:
    with workspace_context(world.workspace.id, actor=world.anne.id):
        settings_service.configure(
            workspace_id=world.workspace.id,
            kind=hook.kind,
            name="Koppeling",
            address=address,
            secret="nieuw-geheim-456",
            actor=settings_service.Actor(user_id=world.anne.id),
            integration_id=hook.id,
            consent_address=address,
        )


# --- the origin column (M7) --------------------------------------------------------------------


def test_the_origin_is_stored_and_a_member_origin_needs_a_member(world: Home) -> None:
    hook = make_integration(world.workspace, world.anne)
    document = letter(world.workspace)
    queued = queue(world, hook, document, origin="member", by=world.bob.id)
    assert delivery(world.workspace, queued.id).origin == "member"
    with pytest.raises(ValueError, match="names the member"):
        queue(world, hook, letter(world.workspace), origin="rule_run", by=None)
    with pytest.raises(ValueError, match="Unknown delivery origin"):
        queue(world, hook, letter(world.workspace), origin="robot", by=world.bob.id)


def test_a_members_delivery_whose_account_went_is_skipped_not_run_as_the_owner(
    world: Home, hook: Integration
) -> None:
    queued = queue(world, hook, letter(world.workspace), origin="member", by=world.bob.id)
    # What a SET_NULL on the member leaves behind: before slice 4 this read as a rule's.
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=queued.id).update(started_by=None)
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == ""
    assert sender.calls == []
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("skipped", "no_longer_allowed")


def test_a_manual_rule_run_runs_as_its_member_and_sends_an_autopilot_letter(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(confirmed_by_ai=True)
    queued = queue(world, hook, document, origin="rule_run", by=world.bob.id)
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == "sent"
    assert sender.calls[0].runs_as == world.bob.id
    assert sender.calls[0].origin == "rule_run"


def test_a_manual_rule_run_never_sends_a_private_letter(world: Home, hook: Integration) -> None:
    document = private_letter(world.workspace, scanned_by=world.bob)
    queued = queue(world, hook, document, origin="rule_run", by=world.bob.id)
    sender = Recorder()
    run_delivery(world.workspace.id, queued.id, senders=senders(sender))
    assert sender.calls == []
    assert delivery(world.workspace, queued.id).failure_code == "no_longer_allowed"


def test_a_rule_on_confirm_runs_as_the_owner(world: Home, hook: Integration) -> None:
    queued = queue(world, hook, letter(world.workspace), origin="rule", by=None)
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == "sent"
    assert sender.calls[0].runs_as == world.anne.id


# --- a pending delivery does not follow a changed address (M10) -------------------------------


def test_a_pending_delivery_does_not_follow_a_changed_address(
    world: Home, hook: Integration
) -> None:
    queued = queue(world, hook, letter(world.workspace), origin="member", by=world.bob.id)
    assert delivery(world.workspace, queued.id).consent_id == integration(world, hook).consent_id
    move(world, hook, OTHER)
    sender = Recorder()
    assert run_delivery(world.workspace.id, queued.id, senders=senders(sender)) == ""
    assert sender.calls == []
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("skipped", "no_longer_allowed")
    # What is queued after the change goes to the new address.
    fresh = queue(world, hook, letter(world.workspace), origin="member", by=world.bob.id)
    assert run_delivery(world.workspace.id, fresh.id, senders=senders(sender)) == "sent"
    assert sender.calls[0].address == OTHER


def test_a_consent_given_again_for_the_same_address_is_another_consent(
    world: Home, hook: Integration
) -> None:
    queued = queue(world, hook, letter(world.workspace), origin="member", by=world.bob.id)
    with workspace_context(world.workspace.id, actor=world.anne.id):
        settings_service.withdraw(
            workspace_id=world.workspace.id,
            integration_id=hook.id,
            actor=settings_service.Actor(user_id=world.anne.id),
        )
    move(world, hook, ADDRESS)
    run_delivery(world.workspace.id, queued.id, senders=senders(Recorder()))
    assert delivery(world.workspace, queued.id).failure_code == "no_longer_allowed"


def test_a_paused_integration_starts_again_with_a_new_consent_and_owner(
    world: Home, hook: Integration
) -> None:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        row = Integration.objects.select_for_update().get(id=hook.id)
        settings_service.pause(row, "owner_not_admin")
    # A change without a new consent (a new name) keeps it paused, with its owner.
    with workspace_context(world.workspace.id, actor=world.bob.id):
        settings_service.configure(
            workspace_id=world.workspace.id,
            kind=hook.kind,
            name="Andere naam",
            address=ADDRESS,
            secret=None,
            actor=settings_service.Actor(user_id=world.bob.id),
            integration_id=hook.id,
        )
    still = integration(world, hook)
    assert (still.state, still.owner_id, still.consent_id) == (
        "paused",
        hook.owner_id,
        hook.consent_id,
    )
    with workspace_context(world.workspace.id, actor=world.bob.id):
        settings_service.configure(
            workspace_id=world.workspace.id,
            kind=hook.kind,
            name="Koppeling",
            address=ADDRESS,
            secret=None,
            actor=settings_service.Actor(user_id=world.bob.id),
            integration_id=hook.id,
            consent_address=ADDRESS,
        )
    again = integration(world, hook)
    assert (again.state, again.owner_id) == ("active", world.bob.id)
    assert again.consent_id != hook.consent_id
    # The secret stayed: same address.
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert settings_service.open_secret(again) == "sleutel-geheim-123"


# --- the history line and the integration's last failure --------------------------------------


def test_a_rules_delivery_writes_sent_to_when_it_is_sent_not_when_queued(
    world: Home, hook: Integration
) -> None:
    rule = make_rule(world.workspace, text_word("factuur"), actions=[], name="Facturen")
    document = letter(world.workspace)
    queued = queue(world, hook, document, origin="rule", by=None, rule=rule)
    assert events(world, document) == []
    run_delivery(world.workspace.id, queued.id, senders=senders(Recorder()))
    [event] = events(world, document)
    assert (event.origin, event.actor_id, event.rule_id, event.rule_name, event.note) == (
        "rule",
        None,
        rule.id,
        "Facturen",
        "Koppeling",
    )


def test_a_members_delivery_writes_sent_to_with_the_member(world: Home, hook: Integration) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, origin="member", by=world.bob.id)
    run_delivery(world.workspace.id, queued.id, senders=senders(Recorder()))
    [event] = events(world, document)
    assert (event.origin, event.actor_id, event.rule_name) == ("user", world.bob.id, "")


def test_a_failure_writes_no_history_and_is_kept_on_the_integration_until_a_success(
    world: Home, hook: Integration
) -> None:
    document = letter(world.workspace)
    queued = queue(world, hook, document, origin="member", by=world.bob.id)
    run_delivery(world.workspace.id, queued.id, senders=senders(Recorder("unauthorized")))
    assert events(world, document) == []
    failed = integration(world, hook)
    assert failed.last_failure_code == "unauthorized"
    assert failed.last_failure_at is not None
    again = queue(world, hook, letter(world.workspace), origin="member", by=world.bob.id)
    run_delivery(world.workspace.id, again.id, senders=senders(Recorder()))
    healed = integration(world, hook)
    assert (healed.last_failure_code, healed.last_failure_at) == ("", None)


def test_a_full_queue_is_kept_on_the_integration(
    world: Home, hook: Integration, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deliveries, "QUEUE_FULL_AT", 1)
    queue(world, hook, letter(world.workspace), origin="rule", by=None)
    full = queue(world, hook, letter(world.workspace), origin="rule", by=None)
    assert delivery(world.workspace, full.id).failure_code == "queue_full"
    assert integration(world, hook).last_failure_code == "queue_full"


def test_own_addresses_unknown_reaches_the_integration(world: Home, hook: Integration) -> None:
    """N6: a courier that cannot read its own addresses shows on the Koppelingen page."""
    queued = queue(world, hook, letter(world.workspace), origin="member", by=world.bob.id)
    run_delivery(world.workspace.id, queued.id, senders=senders(Recorder("own_addresses_unknown")))
    assert integration(world, hook).last_failure_code == "own_addresses_unknown"


# --- "Verbinding testen" ------------------------------------------------------------------------


def test_a_check_calls_with_the_secret_and_no_transaction_and_writes_its_code(
    world: Home, hook: Integration
) -> None:
    seen: list[CheckTarget] = []

    def checker(target: CheckTarget) -> str:
        seen.append(target)
        return "timeout"

    assert deliveries.check_connection(world.workspace.id, hook.id, checker=checker) == "timeout"
    assert seen[0].secret == "sleutel-geheim-123"
    assert "sleutel" not in repr(seen[0])
    row = integration(world, hook)
    assert (row.last_test_code, row.last_test_at is not None) == ("timeout", True)


def test_a_check_without_consent_calls_nothing(world: Home, hook: Integration) -> None:
    with workspace_context(world.workspace.id, actor=world.anne.id):
        settings_service.withdraw(
            workspace_id=world.workspace.id,
            integration_id=hook.id,
            actor=settings_service.Actor(user_id=world.anne.id),
        )

    def checker(target: CheckTarget) -> str:
        raise AssertionError("no call without consent")

    code = deliveries.check_connection(world.workspace.id, hook.id, checker=checker)
    assert code == "no_longer_allowed"
    assert integration(world, hook).last_test_code == "no_longer_allowed"
