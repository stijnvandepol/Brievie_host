"""Background job of the people app: the books of "toegang tot je post" (spec 2026-12-09
S 4.8). Thin: the work is in `post_grants.record_ended`.

The job never decides sight: a grant's end is a predicate in the letter policy, so it is
closed the second it passes whether this job ran or not. The job only writes what the
books need afterwards (the end, the audit row, the releases), every quarter hour and once
more in the nightly visibility check. The log gets a count, never a name.
"""

import logging

from django.utils import timezone
from procrastinate.contrib.django import app

from apps.pipeline.jobs import QUEUE

logger = logging.getLogger(__name__)


@app.periodic(cron="*/15 * * * *")
# Every worker defers every periodic task; the queueing lock keeps at most one waiting.
@app.task(name="record_ended_grants", queue=QUEUE, queueing_lock="record_ended_grants")
def record_ended_grants(timestamp: int) -> None:
    """Every 15 minutes, as the system: record every grant a restore paused, end and
    record every grant whose end passed, and tell both sides of a grant that ends within
    three days."""
    from apps.people import post_grants

    # A pause after a restore first: a paused grant whose end passed is recorded paused,
    # then ended.
    paused = post_grants.record_suspended()
    now = timezone.now()
    ended = post_grants.record_ended(now)
    told = post_grants.send_ending_notices(now)
    logger.info(
        "Recorded %d post grants paused by a restore, %d whose end passed; %d ending soon told",
        paused,
        ended,
        told,
    )
