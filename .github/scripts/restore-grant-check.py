"""Judges the grant of restore-grant.py after a restore, for the CI job `one-restore` (plan
Task 17, spec 2026-12-09 B13): a back-up holds the grant open; after the restore it must be
paused (`suspended_at`, reason `restore`) and give no sight, before anyone confirms it again.

    docker compose exec -T brievie /app/deploy/brievie/run-as api python manage.py shell \
        -c "$(cat .github/scripts/restore-grant-check.py)"

The ONLY thing it prints is one JSON line:
{"grants": <n>, "paused": <n paused by the restore>, "open_sight": <n persons the receiver
sees through a grant>}. The job wants 1, 1 and 0.
"""

import json
import sys

from django.db import connection

from apps.people.models import PostGrant
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Workspace

WORKSPACE_NAME = "Toegang na herstel"


def judge() -> dict[str, int]:
    workspace = Workspace.objects.get(name=WORKSPACE_NAME)
    with workspace_context(workspace.id, actor=SYSTEM):
        grants = list(PostGrant.objects.filter(workspace=workspace, ended_at__isnull=True))
    paused = [g for g in grants if g.suspended_at is not None and g.suspended_reason == "restore"]
    open_sight = 0
    for grant in grants:
        # The arm as the receiver's own policy reads it: the person must not be in it.
        with workspace_context(workspace.id, actor=grant.grantee_id), connection.cursor() as c:
            c.execute(
                "SELECT %s = ANY(public.brievie_my_post_ids(%s))",
                [grant.person_id, grant.grantee_id],
            )
            row = c.fetchone()
        open_sight += int(bool(row and row[0]))
    return {"grants": len(grants), "paused": len(paused), "open_sight": open_sight}


sys.stdout.write(json.dumps(judge(), separators=(",", ":")) + "\n")
