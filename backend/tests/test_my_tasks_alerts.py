"""The heads-up on "Mijn taken" (spec "From letter to done" S 5.1, plan Task 2): `alert_due`
is calculated when the list is opened, only for part `mine`, open and not waiting or snoozed."""

from datetime import date, datetime, timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.tasks import services
from apps.tasks.models import Task, TaskSnooze
from apps.workspaces.context import SYSTEM
from tests.letter_status_support import T, letter_with_tasks
from tests.my_tasks_support import Household, household, mine
from tests.visibility_support import as_actor, office

TODAY = date(2026, 12, 9)


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    def fixed(now: datetime | None = None) -> date:
        return TODAY

    monkeypatch.setattr(services, "task_today", fixed)


def _task(h: Household, days: int | None, *, waiting: date | None = None) -> Task:
    deadline = TODAY + timedelta(days=days) if days is not None else None
    _, (task,) = letter_with_tasks(
        h.workspace,
        [T(type="pay", deadline=deadline, waiting_until=waiting)],
        on=[h.persons["Anne"]],
    )
    return task


def _due(h: Household) -> dict[str, bool]:
    result = mine(h.workspace, h.anne)
    return {item.task.id.hex: item.alert_due for item in result.items}


def test_the_default_is_due_from_seven_days_before_and_stays_due_when_overdue() -> None:
    h = household()
    far = _task(h, 8)
    week = _task(h, 7)
    today = _task(h, 0)
    late = _task(h, -4)
    undated = _task(h, None)
    due = _due(h)
    assert due == {
        far.id.hex: False,
        week.id.hex: True,
        today.id.hex: True,
        late.id.hex: True,
        undated.id.hex: False,
    }


def test_the_members_own_days_decide() -> None:
    h = household()
    task = _task(h, 5)
    assert _due(h)[task.id.hex] is True
    User.objects.filter(pk=h.anne.pk).update(alert_days=[2, 0])
    assert _due(h)[task.id.hex] is False
    User.objects.filter(pk=h.anne.pk).update(alert_days=[14])
    assert _due(h)[task.id.hex] is True


def test_an_empty_set_means_no_heads_up_at_all() -> None:
    h = household()
    task = _task(h, -2)
    User.objects.filter(pk=h.anne.pk).update(alert_days=[])
    assert _due(h)[task.id.hex] is False


def test_a_waiting_task_is_not_in_the_heads_up_even_when_listed() -> None:
    h = household()
    waiting = _task(h, 1, waiting=TODAY + timedelta(days=3))
    ordinary = _task(h, 1)
    result = mine(h.workspace, h.anne, include_waiting=True)
    flags = {item.task.id: item.alert_due for item in result.items}
    assert flags == {waiting.id: False, ordinary.id: True}


def test_a_snoozed_task_is_not_in_the_heads_up_even_when_listed() -> None:
    h = household()
    task = _task(h, 1)
    with as_actor(h.workspace, SYSTEM):
        TaskSnooze.objects.create(
            workspace=h.workspace, task=task, user=h.anne, until=TODAY + timedelta(days=1)
        )
    result = mine(h.workspace, h.anne, include_waiting=True)
    assert {item.task.id: item.alert_due for item in result.items} == {task.id: False}


def test_a_done_task_has_no_heads_up() -> None:
    h = household()
    _, (task,) = letter_with_tasks(
        h.workspace, [T(type="pay", deadline=TODAY)], on=[h.persons["Anne"]]
    )
    with as_actor(h.workspace, SYSTEM):
        Task.objects.filter(id=task.id).update(
            status=Task.Status.DONE, completed_at=timezone.now(), completed_by=h.anne
        )
    result = mine(h.workspace, h.anne, status="done")
    assert [item.task.id for item in result.items] == [task.id]
    assert not any(item.alert_due for item in result.items)


def test_the_organisations_pick_up_part_has_no_heads_up() -> None:
    o = office()
    with as_actor(o.workspace, SYSTEM):
        Task.objects.filter(workspace=o.workspace).update(deadline=TODAY)
    own = mine(o.workspace, o.finance)
    pick_up = mine(o.workspace, o.finance, part="to_pick_up")
    assert own.items
    assert all(item.alert_due for item in own.items)
    assert pick_up.items
    assert not any(item.alert_due for item in pick_up.items)


def test_the_list_answers_with_the_flag(client: Client) -> None:
    h = household()
    task = _task(h, 3)
    client.force_login(h.anne)
    r = client.get(f"/api/v1/workspaces/{h.workspace.id}/my-tasks")
    assert r.status_code == 200
    (item,) = r.json()["items"]
    assert item["id"] == str(task.id)
    assert item["alert_due"] is True


def test_other_lists_never_set_the_flag(client: Client) -> None:
    h = household()
    _task(h, 0)
    client.force_login(h.anne)
    r = client.get(f"/api/v1/workspaces/{h.workspace.id}/tasks")
    assert r.status_code == 200
    assert r.json()
    assert not any(item["alert_due"] for item in r.json())
