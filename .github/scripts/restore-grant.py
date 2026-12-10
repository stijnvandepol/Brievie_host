"""Gives a grant to post on a restored server for the CI job `one-restore` (plan Task 17).

Run inside the brievie container, through the app's own services, before the job's second
back-up:

    docker compose exec -T brievie /app/deploy/brievie/run-as api python manage.py shell \
        -c "$(cat .github/scripts/restore-grant.py)"

It makes two users and a workspace "Toegang na herstel" with both as members; the first
gives the second sight of the post on their name, previewed and confirmed. The ONLY thing
it prints is one JSON line: {"grant": "<uuid>"}. Passwords are random and never printed.
restore-grant-check.py judges the grant after the restore of that back-up.
"""

import json
import secrets
import sys
import uuid

from apps.accounts.models import User
from apps.audit.services import AuditActor
from apps.people import post_grants
from apps.people.models import Person
from apps.people.services import ensure_person_for_member
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership
from apps.workspaces.services import create_workspace

WORKSPACE_NAME = "Toegang na herstel"


def user(name: str) -> User:
    return User.objects.create_user(
        f"restore-grant-{uuid.uuid4().hex[:8]}@example.com", secrets.token_urlsafe(24), name=name
    )


def give() -> dict[str, str]:
    giver, receiver = user("Gever"), user("Ontvanger")
    workspace = create_workspace(name=WORKSPACE_NAME, kind="home", admin=giver)
    Membership.objects.create(workspace=workspace, user=receiver, role=Membership.Role.MEMBER)
    with workspace_context(workspace.id, actor=SYSTEM):
        ensure_person_for_member(workspace=workspace, user=receiver)
        person = Person.objects.get(workspace=workspace, user=giver)
    actor = AuditActor.for_user(giver)
    with workspace_context(workspace.id, actor=giver.id):
        shown = post_grants.preview(
            workspace=workspace,
            person=person,
            grantee=receiver,
            level="see",
            ends_at=None,
            includes_private=False,
            actor=actor,
        )
        grant = post_grants.give(
            workspace=workspace,
            person=person,
            grantee=receiver,
            level="see",
            ends_at=None,
            includes_private=False,
            confirmed=True,
            preview_token=shown.token,
            actor=actor,
        )
    return {"grant": str(grant.id)}


sys.stdout.write(json.dumps(give(), separators=(",", ":")) + "\n")
