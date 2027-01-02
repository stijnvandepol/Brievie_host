from datetime import datetime
from uuid import UUID

from ninja import Schema


class BackupStatusOut(Schema):
    """What the web interface shows of the back-up. No path, key, credential or address."""

    # none (nothing set up), folder, remote, or invalid (the settings contradict each other).
    destination: str
    last_success_at: datetime | None
    last_success_size_bytes: int | None
    last_failure_at: datetime | None
    # The server's own sentence (static, in the language of the request); "" when none.
    last_failure_reason: str
    last_check_at: datetime | None
    running: bool
    # A destination is set but the last good back-up is older than 36 hours (or none yet).
    late: bool
    # 0.9.9: False when the start saw the back-up folder without Brievie's marker (often a
    # back-up disk that is not connected) and no `backup_init` or back-up succeeded since.
    destination_ready: bool = True
    # When a new installation's first back-up comes. null once one succeeded, without a
    # destination, and when that moment passed without one.
    first_backup_at: datetime | None = None
    # The back-up that is queued or running has been so for more than six hours.
    running_too_long: bool = False


class BackupRunOut(Schema):
    run_id: UUID
