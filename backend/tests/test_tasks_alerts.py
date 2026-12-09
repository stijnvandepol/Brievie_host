"""The heads-up rule, pure (spec "From letter to done" S 5.1, plan Task 2). No database."""

import ast
from datetime import date, timedelta
from pathlib import Path

import pytest

from apps.tasks import alerts
from apps.tasks.alerts import DEFAULT, alert_due, next_alert, normalise

TODAY = date(2026, 12, 9)


def due_in(days: int) -> date:
    return TODAY + timedelta(days=days)


@pytest.mark.parametrize(
    ("days_left", "due"),
    [(8, False), (7, True), (6, True), (2, True), (0, True), (-1, True), (-30, True)],
)
def test_the_default_leads_start_at_the_longest_one_and_overdue_stays_due(
    days_left: int, due: bool
) -> None:
    assert alert_due(due_in(days_left), TODAY, DEFAULT) is due


@pytest.mark.parametrize(
    ("lead", "days_left", "due"),
    [
        (0, 1, False),
        (0, 0, True),
        (1, 2, False),
        (1, 1, True),
        (3, 4, False),
        (3, 3, True),
        (14, 15, False),
        (14, 14, True),
        (14, 9, True),
    ],
)
def test_each_lead_alone(lead: int, days_left: int, due: bool) -> None:
    assert alert_due(due_in(days_left), TODAY, [lead]) is due


def test_only_the_longest_lead_matters() -> None:
    assert alert_due(due_in(5), TODAY, [0, 3]) is False
    assert alert_due(due_in(5), TODAY, [0, 3, 7]) is True


def test_no_deadline_is_never_due() -> None:
    assert alert_due(None, TODAY, DEFAULT) is False
    assert next_alert(None, TODAY, DEFAULT) is None


def test_an_empty_set_means_no_heads_up() -> None:
    assert alert_due(due_in(0), TODAY, []) is False
    assert alert_due(due_in(-5), TODAY, ()) is False
    assert next_alert(due_in(10), TODAY, []) is None


def test_the_order_and_repeats_of_the_set_do_not_matter() -> None:
    assert alert_due(due_in(7), TODAY, [0, 7, 2, 7]) is True
    assert alert_due(due_in(8), TODAY, [0, 7, 2, 7]) is False


@pytest.mark.parametrize(
    ("days_left", "from_today"),
    [(30, 23), (8, 1), (7, 0), (5, 3), (2, 0), (1, 1), (0, 0)],
)
def test_next_alert_is_the_first_lead_day_not_before_today(days_left: int, from_today: int) -> None:
    assert next_alert(due_in(days_left), TODAY, DEFAULT) == due_in(from_today)


def test_next_alert_after_every_lead_has_passed_is_none() -> None:
    assert next_alert(due_in(-1), TODAY, DEFAULT) is None
    assert next_alert(due_in(-20), TODAY, DEFAULT) is None


def test_next_alert_is_today_when_a_lead_falls_today() -> None:
    assert next_alert(due_in(2), TODAY, DEFAULT) == TODAY
    assert next_alert(due_in(0), TODAY, DEFAULT) == TODAY


def test_normalise_sorts_longest_first_and_drops_repeats() -> None:
    assert normalise([0, 7, 2, 7, 2]) == [7, 2, 0]
    assert normalise([]) == []
    assert normalise([14, 1]) == [14, 1]


@pytest.mark.parametrize(
    "bad",
    [[4], [-1], [15], [30], [0, 1, 2, 3, 7], [7, 7, 7, 7, 2, 2, 1, 0, 3]],
)
def test_normalise_refuses_a_value_outside_the_list_and_more_than_four(bad: list[int]) -> None:
    assert normalise(bad) is None


def test_four_distinct_moments_are_allowed_and_repeats_do_not_count() -> None:
    assert normalise([0, 1, 2, 3]) == [3, 2, 1, 0]
    assert normalise([0, 0, 0, 0, 0, 1]) == [1, 0]


def test_the_default_is_a_valid_choice() -> None:
    assert normalise(list(DEFAULT)) == list(DEFAULT)
    assert tuple(DEFAULT) == (7, 2, 0)


def test_the_rule_has_no_database() -> None:
    tree = ast.parse(Path(alerts.__file__).read_text(encoding="utf-8"))
    imported = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else [a.name for a in node.names]
        )
    }
    assert not any(name.split(".")[0] in {"django", "apps"} for name in imported), imported
