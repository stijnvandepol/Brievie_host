"""The AI send log (`AIRequestLog`): its one writer, its read and its purge.

A row says that a letter was read with AI on and what happened: sent, kept from the
service (and why), or a request that failed. Counts and codes only, never content.
"""

import logging
from collections.abc import Mapping
from datetime import datetime
from uuid import UUID

from django.db import connection, transaction
from django.db.models import DateTimeField, Exists, Func, OuterRef, Q

from apps.pipeline.models import AIRequestLog
from apps.pipeline.providers import LLMProvider
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace

logger = logging.getLogger(__name__)

Outcome = AIRequestLog.Outcome

# Rows are kept this long. The purge function of migration 0006 holds the same number: it
# decides, this one documents it. The web's AI page names it too ("180 dagen").
RETENTION_DAYS = 180

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

# Every outcome is on one of two sides (a test names both, so a new one is a decision).
# The outcomes of a request that left, or may have: every administrator sees those rows.
_LEFT = frozenset({Outcome.SENT, Outcome.FAILED})
# Nothing was sent. The reason can tell what stands in the letter (a rule with a label "nooit
# naar AI", that an administrator made to find out), so such a row is only for who may see the
# letter. Whatever is not in `_LEFT`, so a new outcome is hidden until decided.
NOT_SENT = frozenset(Outcome) - _LEFT
# The outcomes with counts: what was masked in text that went, or may have gone, to the
# service, and what the last guard found in a request it stopped.
_COUNTED = _LEFT | {Outcome.BLOCKED_BY_GUARD}


def record(
    workspace_id: UUID,
    document_id: UUID,
    *,
    provider: LLMProvider,
    notice_version: int,
    outcome: Outcome,
    preset: str,
    counts: Mapping[str, int] | None = None,
) -> None:
    """Add one row, in its own short transaction: call it with no transaction open, and
    never while a request to the service runs. `notice_version`: the external notice the
    admin agreed to (`AISettings.external_notice_version`; 0 for a local service).
    `preset`: the privacy preset in force. `counts`: per category, how many values were
    masked in what was sent (`sent`, `failed`) or what the last guard found
    (`blocked_by_guard`); a letter kept back for another reason has none. Numbers only:
    anything else is refused."""
    stored = dict(counts or {}) if outcome in _COUNTED else {}
    if not all(isinstance(key, str) and type(value) is int for key, value in stored.items()):
        raise ValueError("The send log holds counts only.")
    with workspace_context(workspace_id, actor=SYSTEM):
        AIRequestLog.objects.create(
            workspace_id=workspace_id,
            document_id=document_id,
            host=provider.name,
            model=provider.model,
            preset=preset,
            outcome=outcome,
            masked_counts=stored,
            notice_version=notice_version,
        )


class _Millis(Func):
    """A moment cut to whole milliseconds: what the API answers as `created_at` (Django's
    JSON encoder drops the last three digits), so a page cursor compares as it was shown."""

    template = "date_trunc('milliseconds', %(expressions)s)"
    output_field = DateTimeField()


def entries(
    membership: Membership,
    *,
    before: datetime | None,
    before_id: UUID | None = None,
    limit: int,
) -> list[AIRequestLog]:
    """The workspace's newest rows as `membership` may see them, at most `limit`, after the row
    (`before`, `before_id`) in the order newest first (the last row's `created_at` and `id` ask
    for the next page; rows of the same millisecond are ordered by id, so none is skipped).
    `before` alone: rows strictly older. Needs the caller's RLS context.

    A row that says nothing was sent (`NOT_SENT`) is left out when the member may not see the
    letter (another's post, in the trash or purged): else an administrator could make a rule
    with a label "nooit naar AI" and read here which hidden letters match. What did leave is
    always shown: that is what the log is for. Left out before the limit, so a page is as full
    as without such rows."""
    # Late: apps.documents queues through `pipeline.jobs`, which imports this module.
    from apps.documents import visibility

    seen = visibility.visible_documents(membership).filter(id=OuterRef("document_id"))
    rows = (
        AIRequestLog.objects.filter(workspace_id=membership.workspace_id)
        .exclude(Q(outcome__in=sorted(NOT_SENT)) & ~Exists(seen))
        .annotate(shown_at=_Millis("created_at"))
    )
    if before is not None and before_id is not None:
        rows = rows.filter(Q(shown_at__lt=before) | Q(shown_at=before, id__lt=before_id))
    elif before is not None:
        rows = rows.filter(shown_at__lt=before)
    return list(rows.order_by("-shown_at", "-id")[:limit])


def purge_expired() -> int:
    """Remove the rows older than `RETENTION_DAYS`, one workspace at a time, each through
    the purge function in its own short transaction; how many went."""
    removed = 0
    for workspace_id in Workspace.objects.values_list("id", flat=True):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT brievie_purge_ai_request_log(%s)", [workspace_id])
            row = cursor.fetchone()
        removed += int(row[0]) if row else 0
    logger.info("Removed %d AI send log rows older than %d days", removed, RETENTION_DAYS)
    return removed
