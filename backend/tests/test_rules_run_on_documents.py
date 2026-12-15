"""`runRuleOnDocuments`: a rule applied to chosen letters (export spec S 8.2)."""

import uuid

import pytest
from django.test import Client
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.documents.models import Document, DocumentLabel
from apps.labels.models import Label
from apps.rules import jobs
from apps.rules.models import Rule, RuleRun
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.helpers import post_json
from tests.members_support import admin_of, join, workspace_rows
from tests.rules_support import add_label, make_document, make_rule, remove_rules, text_word
from tests.visibility_support import as_actor, home, private_letter

LETTER = "Uitnodiging voor de APK van uw auto met kenteken AB-12-CD."
TASK = "apply_rule_to_documents"


@pytest.fixture
def client_a(client: Client, ws_a: Workspace) -> Client:
    client.force_login(admin_of(ws_a))
    return client


def auto_label(workspace: Workspace, key: str = "auto") -> Label:
    with workspace_context(workspace.id, actor=SYSTEM):
        return Label.objects.get(workspace=workspace, system_key=key)


def apk_rule(workspace: Workspace, *, active: bool = True) -> Rule:
    remove_rules(workspace)
    return make_rule(
        workspace,
        text_word("APK"),
        actions=[add_label(auto_label(workspace))],
        mode="auto",
        active=active,
    )


def url(workspace: Workspace, rule: Rule) -> str:
    return f"/workspaces/{workspace.id}/rules/{rule.id}/run-on-documents"


def labelled(workspace: Workspace) -> set[uuid.UUID]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return set(
            DocumentLabel.objects.filter(label=auto_label(workspace)).values_list(
                "document_id", flat=True
            )
        )


def run_job(workspace: Workspace, rule: Rule, ids: list[uuid.UUID], user_id: uuid.UUID) -> None:
    jobs.apply_rule_to_documents(
        workspace_id=str(workspace.id),
        rule_id=str(rule.id),
        user_id=str(user_id),
        document_ids=[str(i) for i in ids],
    )


def test_endpoint_queues_one_job_with_ids_only(client_a: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    ids = [make_document(ws_a, LETTER).id for _ in range(2)]

    r = post_json(client_a, url(ws_a, rule), {"document_ids": [str(i) for i in ids]})

    assert (r.status_code, r.json()) == (202, {"queued": True})
    job = ProcrastinateJob.objects.get(task_name=TASK)
    assert job.queue_name == "pipeline"
    assert job.priority == -1
    assert job.args == {
        "workspace_id": str(ws_a.id),
        "rule_id": str(rule.id),
        "user_id": str(admin_of(ws_a).id),
        "document_ids": [str(i) for i in ids],
    }


def test_endpoint_audits_the_count(client_a: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    one = make_document(ws_a, LETTER).id
    two = make_document(ws_a, LETTER).id

    post_json(client_a, url(ws_a, rule), {"document_ids": [str(one), str(two), str(one)]})

    (row,) = workspace_rows(ws_a, "rule_run")
    assert (row.target_id, row.values) == (rule.id, {"count": 2})


def test_501_ids_is_422_too_many_documents(client_a: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)

    r = post_json(client_a, url(ws_a, rule), {"document_ids": [str(uuid.uuid4())] * 501})

    assert (r.status_code, r.json()["code"]) == (422, "too_many_documents")
    assert not ProcrastinateJob.objects.filter(task_name=TASK).exists()


def test_500_ids_are_accepted(client_a: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)

    r = post_json(
        client_a, url(ws_a, rule), {"document_ids": [str(uuid.uuid4()) for _ in range(500)]}
    )

    assert r.status_code == 202


def test_no_ids_is_422(client_a: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)

    r = post_json(client_a, url(ws_a, rule), {"document_ids": []})

    assert r.status_code == 422


def test_inactive_rule_is_409(client_a: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a, active=False)

    r = post_json(client_a, url(ws_a, rule), {"document_ids": [str(uuid.uuid4())]})

    assert (r.status_code, r.json()["code"]) == (409, "rule_inactive")
    assert not ProcrastinateJob.objects.filter(task_name=TASK).exists()
    assert workspace_rows(ws_a, "rule_run") == []


def test_unknown_rule_is_404(client_a: Client, ws_a: Workspace) -> None:
    r = post_json(
        client_a,
        f"/workspaces/{ws_a.id}/rules/{uuid.uuid4()}/run-on-documents",
        {"document_ids": [str(uuid.uuid4())]},
    )

    assert (r.status_code, r.json()["code"]) == (404, "rule_not_found")


def test_a_rule_of_another_workspace_is_404(
    client_a: Client, ws_a: Workspace, ws_b: Workspace
) -> None:
    stranger = make_rule(ws_b, text_word("APK"), actions=[add_label(auto_label(ws_b, "bank"))])

    r = post_json(client_a, url(ws_a, stranger), {"document_ids": [str(uuid.uuid4())]})

    assert (r.status_code, r.json()["code"]) == (404, "rule_not_found")


def test_a_member_is_refused(client: Client, ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    member = join(ws_a)
    client.force_login(member)

    r = post_json(client, url(ws_a, rule), {"document_ids": [str(uuid.uuid4())]})

    assert r.status_code == 403


def test_job_applies_the_rule_to_the_chosen_letters_only(ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    chosen = make_document(ws_a, LETTER, status="done")
    other = make_document(ws_a, LETTER, status="done")

    run_job(ws_a, rule, [chosen.id], admin_of(ws_a).id)

    assert labelled(ws_a) == {chosen.id}
    assert other.id not in labelled(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert set(RuleRun.objects.values_list("trigger", "outcome")) == {("manual", "applied")}


def test_job_skips_own_documents_processing_and_trashed_letters(ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    letter = make_document(ws_a, LETTER, status="done")
    busy = make_document(ws_a, LETTER, status="processing")
    own = make_document(ws_a, LETTER, status="done")
    trashed = make_document(ws_a, LETTER, status="done")
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=own.id).update(kind=Document.Kind.DOCUMENT)
        Document.objects.filter(id=trashed.id).update(trashed_at=timezone.now())

    run_job(ws_a, rule, [letter.id, busy.id, own.id, trashed.id], admin_of(ws_a).id)

    assert labelled(ws_a) == {letter.id}


def test_job_does_not_touch_letters_the_starter_may_not_see() -> None:
    h = home()
    ws = h.workspace
    rule = apk_rule(ws)
    secret = private_letter(ws, scanned_by=h.bob)
    with as_actor(ws, SYSTEM):
        Document.objects.filter(id=secret.id).update(ocr_text=LETTER)
    open_letter = make_document(ws, LETTER, status="done")
    # Only an admin runs a rule (review of 0.9.0, K9): Carla is one, and Bob's private
    # letter is still not hers.
    Membership.objects.filter(workspace=ws, user=h.carla).update(role=Membership.Role.ADMIN)

    run_job(ws, rule, [secret.id, open_letter.id], h.carla.id)

    assert secret.id not in labelled(ws)
    assert open_letter.id in labelled(ws)


def test_job_queues_the_rest_in_batches_of_fifty(ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    ids = [make_document(ws_a, LETTER, status="done").id for _ in range(jobs.BATCH_SIZE + 3)]

    run_job(ws_a, rule, ids, admin_of(ws_a).id)

    assert len(labelled(ws_a)) == jobs.BATCH_SIZE
    (next_job,) = ProcrastinateJob.objects.filter(task_name=TASK, status="todo")
    assert next_job.args["document_ids"] == [str(i) for i in ids[jobs.BATCH_SIZE :]]
    assert next_job.priority == -1


def test_job_stops_when_the_rule_was_switched_off_meanwhile(ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    ids = [make_document(ws_a, LETTER, status="done").id for _ in range(jobs.BATCH_SIZE + 3)]
    with workspace_context(ws_a.id, actor=SYSTEM):
        Rule.objects.filter(id=rule.id).update(active=False)

    run_job(ws_a, rule, ids, admin_of(ws_a).id)

    assert labelled(ws_a) == set()
    assert not ProcrastinateJob.objects.filter(task_name=TASK).exists()


def test_job_stops_when_the_starter_left(ws_a: Workspace) -> None:
    rule = apk_rule(ws_a)
    letter = make_document(ws_a, LETTER, status="done")

    run_job(ws_a, rule, [letter.id], uuid.uuid4())

    assert labelled(ws_a) == set()
