"""The setup checklist (identity/NAS/installation spec S 11): what a new server admin has
still to do, derived from the server's state. Nothing is stored here. Every line is one
small function that answers a boolean, a count or a mode word, so a line is tested alone;
the answer holds no name, address or path.

The workspace lines are read in the caller's first workspace (the oldest membership), as
the caller: the letters through the visibility seam, the rest under the workspace's
policies. A server admin without a membership gets every workspace line as not done."""

from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from apps.accounts.models import User
from apps.audit.codes import AuditCode
from apps.audit.services import AuditFilter, list_server_events
from apps.backup import schedule
from apps.devices.models import Device
from apps.documents.visibility import visible_documents
from apps.intake.models import ScanFolderSettings
from apps.people.models import Person
from apps.pipeline.models import AISettings
from apps.pipeline.settings_service import is_paused
from apps.workspaces.context import enter_workspace_for_transaction
from apps.workspaces.models import Invitation, Membership


@dataclass(frozen=True)
class SetupChecklist:
    recovery_sheet: bool
    backup: bool
    device_paired: bool
    people: int
    first_letter: bool
    scan_folder_mounted: bool
    scan_folder_on: bool
    ai_mode: str
    ai_paused: bool
    sso_enabled: bool


def recovery_sheet_viewed() -> bool:
    """The sheet was made once (the audit row `createRecoverySheet` writes). Accepted: when
    the purge functions remove old audit rows, the line reopens after the retention term
    (docs/DECISIONS.md, "Setup checklist")."""
    found = list_server_events(AuditFilter(code=AuditCode.RECOVERY_SHEET_VIEWED, limit=1))
    return bool(found)


def backup_made() -> bool:
    """A back-up has succeeded (the keeper's status; a failure since does not undo it).
    Accepted: when the back-up history is trimmed, the line can reopen
    (docs/DECISIONS.md, "Setup checklist")."""
    return schedule.status().last_success_at is not None


def device_paired(user: User) -> bool:
    """The user has an app that is still paired."""
    return Device.objects.filter(user=user, revoked_at__isnull=True).exists()


def people_besides(membership: Membership, *, now: datetime) -> int:
    """Persons (not departments, not archived) other than the caller, plus open
    invitations that name no person (an invitation for a person is counted as that
    person). Needs the workspace's context."""
    persons = (
        Person.objects.filter(
            workspace_id=membership.workspace_id,
            kind=Person.Kind.PERSON,
            archived_at__isnull=True,
        )
        .exclude(user_id=membership.user_id)
        .count()
    )
    invited = Invitation.objects.filter(
        workspace_id=membership.workspace_id,
        person__isnull=True,
        accepted_at__isnull=True,
        revoked_at__isnull=True,
        expires_at__gt=now,
    ).count()
    return persons + invited


def first_letter_in(membership: Membership) -> bool:
    """A letter the caller may see has arrived (the trash left out)."""
    return visible_documents(membership).exists()


def scan_folder_mounted() -> bool:
    """The server has a scan folder (`/scan`); without it the line is not offered."""
    return bool(settings.BRIEVIE_SCAN_DIR_SET)


def scan_folder_on(membership: Membership) -> bool:
    return ScanFolderSettings.objects.filter(
        workspace_id=membership.workspace_id, enabled=True
    ).exists()


def ai_mode(membership: Membership) -> str:
    """`off`, `external` or `local`: shown as a choice, never as not done."""
    found = AISettings.objects.filter(workspace_id=membership.workspace_id).first()
    return found.mode if found is not None else AISettings.Mode.OFF.value


def ai_paused(membership: Membership) -> bool:
    """The AI is on but paused: also a choice."""
    return is_paused(membership.workspace_id)


def sso_enabled() -> bool:
    """Sign-in through the organisation does not exist yet (slice 4)."""
    return False


def first_membership(user: User) -> Membership | None:
    return Membership.objects.filter(user=user).order_by("created_at", "id").first()


def setup_checklist(user: User, *, now: datetime | None = None) -> SetupChecklist:
    """Needs an open transaction (it enters the first workspace's context, as `user`)."""
    now = now or timezone.now()
    membership = first_membership(user)
    server_side = {
        "recovery_sheet": recovery_sheet_viewed(),
        "backup": backup_made(),
        "device_paired": device_paired(user),
        "scan_folder_mounted": scan_folder_mounted(),
        "sso_enabled": sso_enabled(),
    }
    if membership is None:
        return SetupChecklist(
            people=0,
            first_letter=False,
            scan_folder_on=False,
            ai_mode=AISettings.Mode.OFF.value,
            ai_paused=False,
            **server_side,
        )
    enter_workspace_for_transaction(membership.workspace_id, actor=user.id)
    return SetupChecklist(
        people=people_besides(membership, now=now),
        first_letter=first_letter_in(membership),
        scan_folder_on=scan_folder_on(membership),
        ai_mode=ai_mode(membership),
        ai_paused=ai_paused(membership),
        **server_side,
    )
