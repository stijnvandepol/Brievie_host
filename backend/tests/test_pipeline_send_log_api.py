"""`listAiRequestLog`: the AI send log for a workspace's administrators, from a web session
only, newest first, a page at a time."""

import uuid
from datetime import timedelta

from django.test import Client
from django.utils import timezone

from apps.pipeline import send_log
from apps.pipeline.models import AIRequestLog
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.documents_support import admin_of, bearer_for
from tests.factories import UserFactory


class Provider:
    name = "api.mistral.ai"
    model = "mistral-small-latest"

    def extract(self, request: object) -> str:
        raise AssertionError("the send log never asks the service")


def url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/ai/request-log"


def add_rows(workspace: Workspace, count: int) -> list[uuid.UUID]:
    """`count` rows, the first the oldest, a minute apart; their document ids."""
    ids = [uuid.uuid4() for _ in range(count)]
    now = timezone.now()
    for minutes_ago, document_id in zip(range(count, 0, -1), ids, strict=True):
        send_log.record(
            workspace.id,
            document_id,
            provider=Provider(),
            notice_version=1,
            outcome=AIRequestLog.Outcome.SENT,
            preset="masked",
            counts={"bsn": 1},
        )
        with workspace_context(workspace.id, actor=SYSTEM):
            AIRequestLog.objects.filter(document_id=document_id).update(
                created_at=now - timedelta(minutes=minutes_ago)
            )
    return ids


def admin_client(workspace: Workspace) -> Client:
    client = Client()
    client.force_login(admin_of(workspace))
    return client


def test_an_admin_reads_the_log_newest_first(ws_a: Workspace, ws_b: Workspace) -> None:
    older, newer = add_rows(ws_a, 2)
    add_rows(ws_b, 1)

    response = admin_client(ws_a).get(url(ws_a))

    assert response.status_code == 200, response.json()
    rows = response.json()
    assert [row["document_id"] for row in rows] == [str(newer), str(older)]
    assert set(rows[0]) == {
        "id",
        "created_at",
        "document_id",
        "host",
        "model",
        "preset",
        "outcome",
        "masked_counts",
        "notice_version",
        "shared",
    }
    assert (rows[0]["host"], rows[0]["outcome"], rows[0]["masked_counts"]) == (
        "api.mistral.ai",
        "sent",
        {"bsn": 1},
    )


def test_before_and_limit_give_the_next_page(ws_a: Workspace) -> None:
    first, second, third = add_rows(ws_a, 3)
    client = admin_client(ws_a)

    page = client.get(url(ws_a), {"limit": 2}).json()
    assert [row["document_id"] for row in page] == [str(third), str(second)]

    rest = client.get(url(ws_a), {"limit": 2, "before": page[-1]["created_at"]}).json()
    assert [row["document_id"] for row in rest] == [str(first)]


def test_rows_of_the_same_moment_are_paged_by_id_without_one_lost(ws_a: Workspace) -> None:
    ids = add_rows(ws_a, 3)
    moment = timezone.now() - timedelta(hours=1)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AIRequestLog.objects.filter(document_id__in=ids).update(created_at=moment)
    client = admin_client(ws_a)

    first = client.get(url(ws_a), {"limit": 2}).json()
    last = first[-1]
    rest = client.get(
        url(ws_a), {"limit": 2, "before": last["created_at"], "before_id": last["id"]}
    ).json()

    seen = [row["document_id"] for row in first + rest]
    assert sorted(seen) == sorted(str(document_id) for document_id in ids)
    assert len(rest) == 1


def test_a_limit_out_of_range_is_422(ws_a: Workspace) -> None:
    client = admin_client(ws_a)

    for limit in (0, send_log.MAX_LIMIT + 1):
        response = client.get(url(ws_a), {"limit": limit})
        assert response.status_code == 422, limit
        assert response.json()["code"] == "validation_error"


def test_a_member_who_is_no_admin_gets_403(ws_a: Workspace) -> None:
    member = UserFactory.create()
    Membership.objects.create(user=member, workspace=ws_a, role=Membership.Role.MEMBER)
    client = Client()
    client.force_login(member)

    response = client.get(url(ws_a))

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"


def test_a_device_token_gets_401_also_for_an_admin(ws_a: Workspace) -> None:
    response = Client().get(url(ws_a), headers=bearer_for(admin_of(ws_a)))

    assert response.status_code == 401


def test_another_workspace_is_404(ws_a: Workspace, ws_b: Workspace) -> None:
    add_rows(ws_b, 1)

    response = admin_client(ws_a).get(url(ws_b))

    assert response.status_code == 404
    assert response.json()["code"] == "workspace_not_found"
