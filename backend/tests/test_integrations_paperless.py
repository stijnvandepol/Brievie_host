"""The Paperless sender (export-integration spec S 7.2, S 5.6): what goes, what never goes,
the last check right before the file leaves, and the poll of the consumption task. A fake
Paperless answers as the CI proof recorded (tests/paperless_support.py)."""

import logging
from collections.abc import Callable
from datetime import date, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.common import crypto
from apps.documents import visibility
from apps.documents.models import Document, DocumentLabel, DocumentReader
from apps.integrations import deliveries, paperless, paperless_api, settings_service
from apps.integrations.deliveries import Outcome, Prepared, run_delivery
from apps.integrations.models import Integration, OutboundDelivery
from apps.integrations.sending import DOCUMENT_PREFIX, TASK_PREFIX
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.keys import workspace_key
from apps.workspaces.models import Membership
from tests.documents_support import trashed
from tests.integrations_support import delivery, make_integration
from tests.paperless_support import TASK_ID, FakePaperless
from tests.visibility_support import Home, home, letter, private_letter

TOKEN = "paperless-token-0123456789"
PDF = b"%PDF-1.4 de brief"


@pytest.fixture(autouse=True)
def _inside_the_tests_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    """The suite's transaction is open: the guard against a call inside one is proven in
    test_integrations_no_transaction.py."""
    monkeypatch.setattr(deliveries, "check_no_transaction", lambda: None)


@pytest.fixture(autouse=True)
def _pages_as_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test letters have no page files on disk: their PDF is made up here."""
    monkeypatch.setattr(paperless, "_pdf_of_pages", lambda _membership, _document: PDF)


@pytest.fixture
def world() -> Home:
    return home()


@pytest.fixture
def box(world: Home) -> Integration:
    return make_integration(
        world.workspace,
        world.anne,
        kind=Integration.Kind.PAPERLESS,
        address="https://paperless.thuis.lan/",
        secret=TOKEN,
    )


@pytest.fixture
def fake() -> FakePaperless:
    return FakePaperless()


def senders(fake: FakePaperless) -> dict[str, Callable[[Prepared], Outcome]]:
    def send(prepared: Prepared) -> Outcome:
        return paperless.send(
            prepared,
            make_client=lambda p: paperless_api.Client(
                address=p.address, token=p.secret, caller=fake
            ),
        )

    return {"paperless": send}


def queue(
    world: Home,
    box: Integration,
    document: Document,
    *,
    origin: str = OutboundDelivery.Origin.MEMBER,
    private_confirmed: bool = False,
) -> OutboundDelivery:
    by = None if origin == OutboundDelivery.Origin.RULE else world.bob.id
    with workspace_context(world.workspace.id, actor=world.anne.id):
        queued = deliveries.queue_delivery(
            workspace_id=world.workspace.id,
            document_id=document.id,
            kind=box.kind,
            integration_id=box.id,
            started_by=by,
            origin=origin,
            private_confirmed=private_confirmed,
        )
    assert queued is not None
    return queued


def described(world: Home, document: Document) -> Document:
    """The letter with a sender, a date, a type and a label."""
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(
            sender="Gemeente Utrecht", letter_date=date(2026, 12, 9), document_type="assessment"
        )
        label = Label.objects.create(workspace=world.workspace, name="Belasting")
        DocumentLabel.objects.create(workspace=world.workspace, document=document, label=label)
        return Document.objects.get(id=document.id)


# --- what goes ---------------------------------------------------------------------------------


def test_a_letter_goes_with_its_sender_type_date_and_labels(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = described(world, letter(world.workspace))
    queued = queue(world, box, document)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    assert fake.names["correspondents"].keys() == {"Gemeente Utrecht"}
    assert fake.names["document_types"].keys() == {"Aanslag"}
    assert fake.names["tags"].keys() == {"Belasting", "brievie"}
    [posted] = fake.posted()
    body = posted.body.decode("utf-8")
    assert 'name="title"\r\n\r\nGemeente Utrecht \u2013 9 december 2026\r\n' in body
    assert 'name="created"\r\n\r\n2026-12-09\r\n' in body
    assert body.count('name="tags"') == 2
    assert PDF.decode() in body
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.remote_id) == ("sent", f"{TASK_PREFIX}{TASK_ID}")


def test_nothing_of_the_summary_text_tasks_or_persons_goes(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = letter(world.workspace, on=[world.persons["Oma"]])
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(
            summary="Geheime samenvatting", ocr_text="Geheime tekst van de brief"
        )
    queued = queue(world, box, document)
    run_delivery(world.workspace.id, queued.id, senders=senders(fake))
    sent = b"".join(call.body for call in fake.calls) + b"".join(
        str(call.query).encode() for call in fake.calls
    )
    for secret in (b"Geheime samenvatting", b"Geheime tekst", b"Oma", b"Betalen"):
        assert secret not in sent


def test_the_handed_over_file_is_polled_after_30_seconds(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, letter(world.workspace))
    run_delivery(world.workspace.id, queued.id, senders=senders(fake))
    job = ProcrastinateJob.objects.get(task_name="confirm_paperless")
    assert job.queue_name == "outbound"
    assert job.args == {
        "workspace_id": str(world.workspace.id),
        "delivery_id": str(queued.id),
        "round_number": 0,
    }
    assert job.scheduled_at is not None


def test_a_file_paperless_holds_already_is_not_handed_over_again(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    import hashlib

    fake.checksums[hashlib.sha256(PDF).hexdigest()] = 77
    queued = queue(world, box, letter(world.workspace))
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    assert fake.posted() == []
    assert delivery(world.workspace, queued.id).remote_id == f"{DOCUMENT_PREFIX}77"
    assert not ProcrastinateJob.objects.filter(task_name="confirm_paperless").exists()


def test_a_wrong_token_gives_up_at_once(world: Home, box: Integration, fake: FakePaperless) -> None:
    fake.refuse["/api/correspondents/"] = 401
    queued = queue(world, box, described(world, letter(world.workspace)))
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "gave_up"
    assert delivery(world.workspace, queued.id).failure_code == "unauthorized"
    assert fake.posted() == []


def test_a_token_without_rights_to_make_a_tag_is_paperless_forbidden(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    fake.refuse["/api/tags/"] = 403
    queued = queue(world, box, letter(world.workspace))
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "gave_up"
    assert delivery(world.workspace, queued.id).failure_code == "paperless_forbidden"


def test_no_token_and_no_name_in_the_log(
    world: Home, box: Integration, fake: FakePaperless, caplog: pytest.LogCaptureFixture
) -> None:
    fake.refuse["/post_document/"] = 500
    queued = queue(world, box, described(world, letter(world.workspace)))
    with caplog.at_level(logging.DEBUG):
        run_delivery(world.workspace.id, queued.id, senders=senders(fake))
    for secret in (TOKEN, "Gemeente", "Belasting", "paperless.thuis.lan"):
        assert secret not in caplog.text


# --- what never goes ---------------------------------------------------------------------------


def make_private(world: Home, document: Document) -> None:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        result = visibility.make_private(
            Document.objects.get(id=document.id), actor=AuditActor.system(), origin="user"
        )
    # The hook runs before every tag look-up: the second time it is private already.
    assert result in ("made_private", "already_private")


def test_private_after_queue_is_skipped(world: Home, box: Integration, fake: FakePaperless) -> None:
    """Review focus 2: a rule queued the letter, then somebody made it private. Before the
    job's first check, and between that check and the hand-over: skipped, never sent."""
    before = letter(world.workspace, scanned_by=world.anne)
    queued = queue(world, box, before, origin=OutboundDelivery.Origin.RULE)
    make_private(world, before)
    # Skipped by the job's first check: nothing to send ("").
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == ""
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("skipped", "no_longer_allowed")
    assert fake.calls == []

    during = described(world, letter(world.workspace, scanned_by=world.anne))
    queued = queue(world, box, during, origin=OutboundDelivery.Origin.RULE)
    # Made private while the sender looks the names up in Paperless.
    fake.before["/api/tags/"] = lambda: make_private(world, during)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "skipped"
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("skipped", "no_longer_allowed")
    assert fake.posted() == []
    with workspace_context(world.workspace.id, actor=SYSTEM):
        # Skipped is no failure of the integration.
        assert Integration.objects.get(id=box.id).last_failure_code == ""


def test_a_private_letter_goes_by_the_members_own_confirmed_button(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    confirmed = private_letter(world.workspace, scanned_by=world.bob)
    queued = queue(world, box, confirmed, private_confirmed=True)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    unconfirmed = private_letter(world.workspace, scanned_by=world.bob)
    queued = queue(world, box, unconfirmed)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == ""
    assert delivery(world.workspace, queued.id).state == "skipped"


def test_trashed_between_check_and_hand_over_is_skipped(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = letter(world.workspace)
    queued = queue(world, box, document)
    fake.before["/api/tags/"] = lambda: trashed(document)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "skipped"
    assert fake.posted() == []


def test_a_rule_never_sends_an_autopilot_confirmed_letter_even_late(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = letter(world.workspace)
    queued = queue(world, box, document, origin=OutboundDelivery.Origin.RULE)

    def autopilot() -> None:
        with workspace_context(world.workspace.id, actor=SYSTEM):
            Document.objects.filter(id=document.id).update(confirmed_by_ai=True)

    fake.before["/api/tags/"] = autopilot
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "skipped"
    assert fake.posted() == []


def test_a_removed_integration_sends_nothing_mid_call(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, letter(world.workspace))

    def removed() -> None:
        with workspace_context(world.workspace.id, actor=SYSTEM):
            deliveries.skip_waiting(box.id, deliveries.NO_LONGER_ALLOWED)

    fake.before["/api/tags/"] = removed
    run_delivery(world.workspace.id, queued.id, senders=senders(fake))
    assert fake.posted() == []
    assert delivery(world.workspace, queued.id).state == "skipped"


# --- the poll ----------------------------------------------------------------------------------


def sent_row(world: Home, box: Integration, fake: FakePaperless) -> OutboundDelivery:
    queued = queue(world, box, letter(world.workspace))
    run_delivery(world.workspace.id, queued.id, senders=senders(fake))
    return delivery(world.workspace, queued.id)


def answers(
    state: paperless_api.TaskState,
) -> Callable[[paperless_api.Client, str], paperless_api.TaskState]:
    def ask(client: paperless_api.Client, task_id: str) -> paperless_api.TaskState:
        assert task_id == TASK_ID
        assert client.token == TOKEN
        return state

    return ask


def test_a_consumed_file_becomes_in_paperless(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    row = sent_row(world, box, fake)
    done = paperless_api.TaskState(done=True, document_id=42)
    assert paperless.confirm(world.workspace.id, row.id, 0, ask=answers(done)) == "sent"
    assert delivery(world.workspace, row.id).remote_id == f"{DOCUMENT_PREFIX}42"


@pytest.mark.parametrize("code", ["paperless_duplicate", "paperless_consume_failed"])
def test_a_failed_consumption_is_failed_with_its_code(
    world: Home, box: Integration, fake: FakePaperless, code: str
) -> None:
    row = sent_row(world, box, fake)
    failed = paperless_api.TaskState(failed=True, code=code)
    assert paperless.confirm(world.workspace.id, row.id, 0, ask=answers(failed)) == "failed"
    after = delivery(world.workspace, row.id)
    assert (after.state, after.failure_code) == ("failed", code)


def test_a_task_still_running_is_asked_again_twice_then_left(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    row = sent_row(world, box, fake)
    ProcrastinateJob.objects.filter(task_name="confirm_paperless").delete()
    waiting = paperless_api.TaskState()
    for round_number in (0, 1):
        paperless.confirm(world.workspace.id, row.id, round_number, ask=answers(waiting))
    rounds = sorted(
        job.args["round_number"]
        for job in ProcrastinateJob.objects.filter(task_name="confirm_paperless")
    )
    assert rounds == [1, 2]
    paperless.confirm(world.workspace.id, row.id, 2, ask=answers(waiting))
    assert ProcrastinateJob.objects.filter(task_name="confirm_paperless").count() == 2
    assert delivery(world.workspace, row.id).state == "sent"


def test_a_poll_paperless_refuses_shows_on_the_integration(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """A token without the right to view tasks: the letter stays sent, the page says why."""
    row = sent_row(world, box, fake)
    refused = paperless_api.TaskState(code="paperless_forbidden")
    assert paperless.confirm(world.workspace.id, row.id, 0, ask=answers(refused)) == "sent"
    with workspace_context(world.workspace.id, actor=SYSTEM):
        assert Integration.objects.get(id=box.id).last_failure_code == "paperless_forbidden"


def test_no_poll_without_the_consent(world: Home, box: Integration, fake: FakePaperless) -> None:
    row = sent_row(world, box, fake)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=box.id).update(consented_address="")

    def never(client: paperless_api.Client, task_id: str) -> paperless_api.TaskState:
        raise AssertionError("asked without the consent")

    assert paperless.confirm(world.workspace.id, row.id, 0, ask=never) == ""


# --- who the delivery runs as, when it runs (review of PR #131, I1, I2) ---------------------


def runs_skipped(world: Home, queued: OutboundDelivery, fake: FakePaperless) -> None:
    run_delivery(world.workspace.id, queued.id, senders=senders(fake))
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("skipped", "no_longer_allowed")
    assert fake.posted() == []


def emergency_only(world: Home, document: Document) -> None:
    """Bob loses normal sight of the letter and keeps it through an hour of emergency access."""
    make_private(world, document)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        DocumentReader.objects.update_or_create(
            workspace=world.workspace,
            document_id=document.id,
            user=world.bob,
            reason=DocumentReader.Reason.EMERGENCY,
            defaults={"expires_at": timezone.now() + timedelta(hours=1)},
        )


def test_emergency_access_after_the_queue_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = letter(world.workspace, scanned_by=world.anne)
    # Confirmed by Bob, so only his sight of the letter decides.
    queued = queue(world, box, document, private_confirmed=True)
    emergency_only(world, document)
    runs_skipped(world, queued, fake)


def test_emergency_access_during_the_call_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = described(world, letter(world.workspace, scanned_by=world.anne))
    queued = queue(world, box, document, private_confirmed=True)
    fake.before["/api/tags/"] = lambda: emergency_only(world, document)
    runs_skipped(world, queued, fake)


def set_role(world: Home, user: User, role: str) -> None:
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Membership.objects.filter(workspace=world.workspace, user=user).update(role=role)


def test_a_member_made_viewer_after_the_queue_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, letter(world.workspace))
    set_role(world, world.bob, Membership.Role.VIEWER)
    runs_skipped(world, queued, fake)


def test_a_member_made_viewer_during_the_call_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, described(world, letter(world.workspace)))
    fake.before["/api/tags/"] = lambda: set_role(world, world.bob, Membership.Role.VIEWER)
    runs_skipped(world, queued, fake)


def switch_off(user: User) -> None:
    type(user).objects.filter(id=user.id).update(is_active=False)


def test_a_switched_off_member_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, letter(world.workspace))
    switch_off(world.bob)
    runs_skipped(world, queued, fake)


def test_a_member_switched_off_during_the_call_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, described(world, letter(world.workspace)))
    fake.before["/api/tags/"] = lambda: switch_off(world.bob)
    runs_skipped(world, queued, fake)


def test_a_rule_of_a_switched_off_owner_sends_nothing(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, letter(world.workspace), origin=OutboundDelivery.Origin.RULE)
    switch_off(world.anne)
    runs_skipped(world, queued, fake)


# --- review of PR #131, minor points -------------------------------------------------------


def test_no_name_is_made_once_the_letter_may_not_go(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """M1: made private while the sender looks the type up: neither the type nor a tag is
    made in Paperless, and the file stays home."""
    document = described(world, letter(world.workspace, scanned_by=world.anne))
    queued = queue(world, box, document)
    fake.before["/api/document_types/"] = lambda: make_private(world, document)
    runs_skipped(world, queued, fake)
    assert fake.names["document_types"] == {}
    assert fake.names["tags"] == {}
    assert [c for c in fake.calls if c.method == "POST" and "/document_types/" in c.path] == []


def test_a_file_paperless_holds_makes_no_names(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """M6: a checksum hit is the delivery's document; no name is made for it first."""
    import hashlib

    fake.checksums[hashlib.sha256(PDF).hexdigest()] = 77
    queued = queue(world, box, described(world, letter(world.workspace)))
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    assert all(table == {} for table in fake.names.values())


def test_a_poll_that_cannot_go_on_marks_the_delivery_unconfirmed(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """M2: the integration paused after the hand-over: the letter was sent, Paperless's
    answer will never be asked, and the page says so instead of "being processed"."""
    row = sent_row(world, box, fake)
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=box.id).update(state=Integration.State.PAUSED)

    def never(client: paperless_api.Client, task_id: str) -> paperless_api.TaskState:
        raise AssertionError("asked a paused integration")

    assert paperless.confirm(world.workspace.id, row.id, 0, ask=never) == ""
    after = delivery(world.workspace, row.id)
    assert (after.state, after.failure_code) == ("sent", "paperless_unconfirmed")


def test_the_last_poll_without_an_answer_marks_the_delivery_unconfirmed(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    row = sent_row(world, box, fake)
    last = len(paperless.CONFIRM_AFTER) - 1
    paperless.confirm(world.workspace.id, row.id, last, ask=answers(paperless_api.TaskState()))
    after = delivery(world.workspace, row.id)
    assert (after.state, after.failure_code) == ("sent", "paperless_unconfirmed")


# --- second review of PR #131, minor points ------------------------------------------------


def test_a_copy_that_arrives_while_names_are_looked_up_is_not_imported_twice(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """The checksum is asked again after the last wall: a copy another delivery made in
    the meantime is this delivery's document and nothing is posted."""
    import hashlib

    fake.before["/api/tags/"] = lambda: fake.checksums.update({hashlib.sha256(PDF).hexdigest(): 88})
    queued = queue(world, box, described(world, letter(world.workspace)))
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    assert [c for c in fake.calls if c.path.endswith("/post_document/")] == []
    assert delivery(world.workspace, queued.id).remote_id == "doc:88"


def test_the_token_is_opened_once_per_run(
    world: Home, box: Integration, fake: FakePaperless, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[object] = []
    real = settings_service.open_secret

    def counting(integration: Integration) -> str | None:
        opened.append(integration.id)
        return real(integration)

    monkeypatch.setattr(settings_service, "open_secret", counting)
    queued = queue(world, box, described(world, letter(world.workspace)))
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    # `prepare` once; every `recheck` of the run (one per name made, and the last wall)
    # compares with that token, it never opens the sealed key again.
    assert len(opened) == 1


def test_the_poll_locks_the_delivery_row_it_may_write(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """The poll's target is read under the row lock, like the write that follows."""
    row = sent_row(world, box, fake)
    with CaptureQueriesContext(connection) as queries:
        target = paperless._poll_target(world.workspace.id, row.id)
    assert target is not None
    reads = [q["sql"] for q in queries if 'FROM "integrations_outbounddelivery"' in q["sql"]]
    assert reads
    assert all("FOR UPDATE" in sql for sql in reads)


def reseal(world: Home, box: Integration) -> None:
    """The same token sealed again (a re-save, or a rewrap): other bytes, same key."""
    with workspace_context(world.workspace.id, actor=SYSTEM):
        Integration.objects.filter(id=box.id).update(
            sealed_secret=crypto.seal(
                workspace_key(world.workspace.id),
                TOKEN.encode(),
                aad=settings_service.secret_aad(box.kind, world.workspace.id, box.id, box.address),
            )
        )


def test_a_key_sealed_again_mid_call_is_tried_again_not_skipped(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    queued = queue(world, box, described(world, letter(world.workspace)))
    fake.before["/api/tags/"] = lambda: reseal(world, box)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "waiting"
    row = delivery(world.workspace, queued.id)
    assert (row.state, row.failure_code) == ("waiting", "key_changed")
    assert row.next_attempt_at is not None
    assert fake.posted() == []
    # The next attempt opens the key as it is now and sends.
    fake.before.clear()
    with workspace_context(world.workspace.id, actor=SYSTEM):
        OutboundDelivery.objects.filter(id=queued.id).update(next_attempt_at=None)
    assert run_delivery(world.workspace.id, queued.id, senders=senders(fake)) == "sent"
    assert len(fake.posted()) == 1


def test_a_key_sealed_again_does_not_hide_a_letter_that_may_not_go(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    document = described(world, letter(world.workspace, scanned_by=world.anne))
    queued = queue(world, box, document)

    def both() -> None:
        reseal(world, box)
        make_private(world, document)

    fake.before["/api/tags/"] = both
    runs_skipped(world, queued, fake)


def test_the_last_wall_stands_right_before_the_post(
    world: Home, box: Integration, fake: FakePaperless
) -> None:
    """A letter made private while the checksum is asked the second time never leaves."""
    document = described(world, letter(world.workspace, scanned_by=world.anne))
    queued = queue(world, box, document)
    asked: list[int] = []

    def second_ask() -> None:
        asked.append(1)
        if len(asked) == 2:
            make_private(world, document)

    fake.before["/api/documents/"] = second_ask
    runs_skipped(world, queued, fake)
    assert len(asked) == 2
