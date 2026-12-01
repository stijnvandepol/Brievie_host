"""Whether a back-up succeeded recently: what `./brievie move` asks before it prints the
steps towards the two-container form (spec S 7.4 step 1, plan T10)."""

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.backup import services
from apps.backup.destination import UPDATE_FALLBACK_KIND
from apps.backup.models import BackupRun


def run(
    *,
    hours_ago: float,
    kind: str = BackupRun.Kind.BACKUP,
    status: str = BackupRun.Status.SUCCEEDED,
    destination_kind: str = "folder",
) -> BackupRun:
    return BackupRun.objects.create(
        kind=kind,
        status=status,
        destination_kind=destination_kind,
        finished_at=timezone.now() - timedelta(hours=hours_ago),
    )


def test_no_back_up_at_all_is_not_recent() -> None:
    assert services.succeeded_within(24) is False


def test_a_back_up_of_two_hours_ago_is_recent() -> None:
    run(hours_ago=2)
    assert services.succeeded_within(24) is True


def test_a_back_up_of_yesterday_morning_is_not_recent() -> None:
    run(hours_ago=25)
    assert services.succeeded_within(24) is False


@pytest.mark.parametrize(
    ("kind", "status", "destination_kind"),
    [
        (BackupRun.Kind.BACKUP, BackupRun.Status.FAILED, "folder"),
        (BackupRun.Kind.BACKUP, BackupRun.Status.RUNNING, "folder"),
        (BackupRun.Kind.CHECK, BackupRun.Status.SUCCEEDED, "folder"),
        # An update's emergency copy on this computer is no back-up.
        (BackupRun.Kind.BACKUP, BackupRun.Status.SUCCEEDED, UPDATE_FALLBACK_KIND),
    ],
)
def test_only_a_succeeded_back_up_to_a_destination_counts(
    kind: str, status: str, destination_kind: str
) -> None:
    run(hours_ago=1, kind=kind, status=status, destination_kind=destination_kind)
    assert services.succeeded_within(24) is False


def test_a_back_up_dated_in_the_future_does_not_count() -> None:
    # A clock that was wrong when it ran: nothing proves it is of today.
    run(hours_ago=-3)
    assert services.succeeded_within(24) is False


def test_a_run_without_an_end_counts_by_its_creation() -> None:
    BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP, status=BackupRun.Status.SUCCEEDED, destination_kind="folder"
    )
    assert services.succeeded_within(24) is True


@pytest.mark.parametrize(("hours_ago", "answer"), [(1, "yes"), (30, "no")])
def test_the_command_answers_one_machine_line(
    hours_ago: float, answer: str, capsys: pytest.CaptureFixture[str]
) -> None:
    run(hours_ago=hours_ago)

    call_command("backup_status", "--recent-hours", "24")

    assert capsys.readouterr().out == f"recent_backup={answer}\n"


@pytest.mark.parametrize("hours", ["0", "-1"])
def test_the_command_refuses_a_window_that_is_not_positive(hours: str) -> None:
    with pytest.raises(CommandError):
        call_command("backup_status", "--recent-hours", hours)
