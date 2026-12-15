"""A rule run never acts on a letter its starter sees only through someone's grant or only
through emergency access (security review of 0.9.0, B1; spec 2026-12-09 S 4.3: `handle`
never runs rules, and what a grant opens is never passed on). Two walls: the run leaves such
a letter alone (`jobs._run_on`), and a delivery queued anyhow is skipped (`_may_send_as`)."""

import uuid
from datetime import timedelta
from uuid import UUID

import pytest
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.documents import visibility
from apps.documents.models import Document, DocumentLabel, DocumentReader
from apps.integrations import deliveries
from apps.integrations.models import Integration, OutboundDelivery
from apps.labels.models import Label
from apps.people.models import PostGrant
from apps.rules import definition, jobs
from apps.rules.models import Rule
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.integrations_support import make_integration
from tests.post_grants_support import grant_raw
from tests.rules_support import add_label, make_rule, text_word
from tests.visibility_support import Office, as_actor, letter, office

pytestmark = pytest.mark.usefixtures("without_preset_rules")


def send_to(integration_id: UUID) -> definition.ActionIn:
    return ("send_to", None, None, integration_id)


class World:
    """Anne (admin, "Beheerders lezen alle post" off) helps Piet with a `handle` grant; she
    reads Hans's HR letter only through an hour of emergency access; one letter is her own.
    Every letter says "factuur"."""

    def __init__(self) -> None:
        self.o: Office = office()
        o = self.o
        grant_raw(o, person=o.persons["Piet"], grantee=o.admin, level=PostGrant.Level.HANDLE)
        self.piet = o.letters["own_piet"]
        self.hr = o.letters["hr_letter"]
        self.mine = letter(o.workspace, on=[o.persons["Anne"]])
        with as_actor(o.workspace, SYSTEM):
            Document.objects.filter(id__in=[self.piet.id, self.hr.id, self.mine.id]).update(
                ocr_text="Uw factuur van december"
            )
            DocumentReader.objects.create(
                workspace=o.workspace,
                document_id=self.hr.id,
                user=o.admin,
                reason=DocumentReader.Reason.EMERGENCY,
                expires_at=timezone.now() + timedelta(hours=1),
            )
            self.label = Label.objects.create(workspace=o.workspace, name="Facturen")
        self.hook: Integration = make_integration(o.workspace, o.admin)
        self.rule: Rule = make_rule(
            o.workspace,
            text_word("factuur"),
            actions=[add_label(self.label), send_to(self.hook.id)],
            mode="auto",
            name="Facturen",
        )

    def sent(self) -> set[UUID]:
        with as_actor(self.o.workspace, SYSTEM):
            return set(
                OutboundDelivery.objects.filter(integration_id=self.hook.id).values_list(
                    "document_id", flat=True
                )
            )

    def labelled(self) -> set[UUID]:
        with as_actor(self.o.workspace, SYSTEM):
            return set(
                DocumentLabel.objects.filter(label=self.label).values_list("document_id", flat=True)
            )


@pytest.fixture
def world() -> World:
    return World()


def test_the_world_is_as_described(world: World) -> None:
    o = world.o
    with as_actor(o.workspace, o.admin.id):
        assert visibility.only_through_grant(Document.objects.get(id=world.piet.id))
        assert visibility.only_through_emergency(Document.objects.get(id=world.hr.id))
        mine = Document.objects.get(id=world.mine.id)
        assert not visibility.only_through_grant(mine)
        assert not visibility.only_through_emergency(mine)


def test_a_run_over_all_letters_leaves_grant_and_emergency_letters_alone(world: World) -> None:
    jobs.apply_rule_batch(world.o.workspace.id, world.rule.id, user_id=world.o.admin.id, after=None)

    assert world.mine.id in world.sent()
    assert world.mine.id in world.labelled()
    for other in (world.piet.id, world.hr.id):
        assert other not in world.sent()
        assert other not in world.labelled()


def test_a_run_on_chosen_letters_leaves_grant_and_emergency_letters_alone(world: World) -> None:
    jobs.apply_rule_to_chosen_batch(
        world.o.workspace.id,
        world.rule.id,
        user_id=world.o.admin.id,
        document_ids=[world.piet.id, world.hr.id, world.mine.id],
    )

    assert world.sent() == {world.mine.id}
    assert world.labelled() & {world.piet.id, world.hr.id, world.mine.id} == {world.mine.id}


@pytest.mark.parametrize("origin", ["rule_run", "rule"])
def test_a_delivery_of_a_letter_seen_only_through_a_grant_is_skipped(
    world: World, origin: str
) -> None:
    """The second wall: a delivery queued anyhow (also by a rule on confirm, which runs as
    the integration's owner) does not leave."""
    o = world.o
    starter = None if origin == "rule" else o.admin.id
    with as_actor(o.workspace, o.admin.id):
        queued = deliveries.queue_delivery(
            workspace_id=o.workspace.id,
            document_id=world.piet.id,
            kind=world.hook.kind,
            integration_id=world.hook.id,
            origin=origin,
            started_by=starter,
        )
        own = deliveries.queue_delivery(
            workspace_id=o.workspace.id,
            document_id=world.mine.id,
            kind=world.hook.kind,
            integration_id=world.hook.id,
            origin=origin,
            started_by=starter,
        )
    assert queued is not None
    assert own is not None

    assert deliveries.prepare(o.workspace.id, queued.id) is None
    assert deliveries.prepare(o.workspace.id, own.id) is not None
    with as_actor(o.workspace, SYSTEM):
        skipped = OutboundDelivery.objects.get(id=queued.id)
    assert (skipped.state, skipped.failure_code) == ("skipped", deliveries.NO_LONGER_ALLOWED)


# --- K8: a run on chosen letters holds as few send locks as the walk ---------------------------


def test_a_run_on_chosen_letters_that_sends_twice_takes_half_a_batch(world: World) -> None:
    o = world.o
    other = make_integration(o.workspace, o.admin, address="https://paperless.kantoor.lan/")
    rule = make_rule(
        o.workspace,
        text_word("factuur"),
        actions=[send_to(world.hook.id), send_to(other.id)],
        mode="auto",
        name="Twee kanten op",
    )
    size = jobs.SEND_LOCKS_PER_BATCH // 2
    chosen = [uuid.uuid4() for _ in range(size + 2)]

    jobs.apply_rule_to_chosen_batch(
        o.workspace.id, rule.id, user_id=o.admin.id, document_ids=chosen
    )

    (rest,) = ProcrastinateJob.objects.filter(task_name="apply_rule_to_documents", status="todo")
    assert rest.args["document_ids"] == [str(i) for i in chosen[size:]]


# --- K9: only an admin's run goes on -----------------------------------------------------------


def test_a_run_of_an_admin_made_member_meanwhile_does_nothing(world: World) -> None:
    o = world.o
    Membership.objects.filter(workspace=o.workspace, user=o.admin).update(
        role=Membership.Role.MEMBER
    )

    jobs.apply_rule_batch(o.workspace.id, world.rule.id, user_id=o.admin.id, after=None)
    jobs.apply_rule_to_chosen_batch(
        o.workspace.id, world.rule.id, user_id=o.admin.id, document_ids=[world.mine.id]
    )

    assert world.sent() == set()
    assert world.mine.id not in world.labelled()
