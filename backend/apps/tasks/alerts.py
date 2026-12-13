"""The heads-up before a deadline, as a pure rule (spec "From letter to done" S 5.1).

No database and no Django: a deadline, today and the person's leads go in, a yes or a date
comes out. Nothing here sends, stores or schedules anything; the web asks on every read
(`apps.tasks.services.my_tasks`), the iPhone plans its own notifications from the leads, and
a calendar client alarms on its own. So nothing is written when a date passes.

A lead is a number of days before the deadline: 0 is the day itself. A task is "in its
heads-up" from `deadline - max(leads)` until it is done; once the deadline has passed it
stays in. The rule says nothing about waiting or snoozed tasks and tasks that are not the
member's own ("Mijn taken", part `mine`): the caller leaves those out.
"""

from collections.abc import Collection
from datetime import date, timedelta
from typing import Final

# The days a person may choose (S 5.1): 2 weeks, 1 week, 3 days, 2 days, 1 day, the day itself.
ALLOWED: Final = (14, 7, 3, 2, 1, 0)
# At most this many at once.
MAX_LEADS: Final = 4
# 1 week, 2 days, on the day (SPEC 8 Kern 7), longest first.
DEFAULT: Final = (7, 2, 0)


def alert_due(deadline: date | None, today: date, alert_days: Collection[int]) -> bool:
    """True from the longest lead before `deadline` on, overdue included; False without a
    deadline or without any lead."""
    if deadline is None or not alert_days:
        return False
    return deadline - timedelta(days=max(alert_days)) <= today


def next_alert(deadline: date | None, today: date, alert_days: Collection[int]) -> date | None:
    """The first day, today or later, on which a lead falls; None without a deadline, without
    leads, or when every lead has passed (the iPhone plans nothing then)."""
    if deadline is None:
        return None
    days = [deadline - timedelta(days=lead) for lead in set(alert_days)]
    return min((day for day in days if day >= today), default=None)


def normalise(alert_days: Collection[int]) -> list[int] | None:
    """The leads as stored: each once, longest first. None when one is not in `ALLOWED` or
    more than `MAX_LEADS` are asked for."""
    distinct = set(alert_days)
    if not distinct <= set(ALLOWED) or len(distinct) > MAX_LEADS:
        return None
    return sorted(distinct, reverse=True)
