import logging
import os
import re
import stat
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.db.models import F, QuerySet, Value
from django.db.models.functions import Coalesce
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.backup import destination, jobs, restic, safepaths
from apps.backup.database import (
    backup_conninfo,
    libpq_env,
    require_backup_role,
    require_client_for,
)
from apps.backup.destination import (
    UPDATE_FALLBACK_KIND,
    backup_password,
    backup_repository,
    destination_kind,
)
from apps.backup.envcopy import ENV_COPY_NAME
from apps.backup.errors import REASONS, BackupError
from apps.backup.locks import backup_lock
from apps.backup.manifest import (
    MANIFEST_NAME,
    brievie_version,
    build_manifest,
    counting_transaction,
    export_snapshot,
    manifest_to_json,
)
from apps.backup.models import OPEN_STATUSES, BackupRun
from apps.backup.privatefile import write_private
from apps.common import ids
from apps.common.log_language import stored
from apps.installer.settings_copy import older_copy_saw_a_folder, parse_settings_copy

logger = logging.getLogger(__name__)

# The keeper's uid (10001 in both forms): the back-up folder is its. The one-off container
# that initialises runs as root.
KEEPER_UID = ids.KEEPER

# Run by restic (`--stdin-from-command`); database, user and password come from the
# environment (libpq_env). Never `--enable-row-security`: that dumps only visible rows.
DUMP_COMMAND = ("pg_dump", "--format=custom", "--no-password")

# A request takes this transaction lock, so two requests never make two open runs.
_REQUEST_LOCK_KEY = int.from_bytes(b"brvbkreq", "big")
_STDERR_TAIL = 500
# restic prints the cause first and a Go stack after it (Synology test of 0.9.8): both ends.
_STDERR_HEAD = 300
# For restic calls that start no child and should be quick: unlock and the clean-up.
SHORT_RESTIC_TIMEOUT = 600
_VERSION_TIMEOUT = 30
_DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"
_PG_DUMP_VERSION = re.compile(r"\(PostgreSQL\)\s+(\S+)")
_RESTIC_VERSION = re.compile(r"^restic\s+(\S+)")


def stderr_ends(stderr: str) -> str:
    """The first lines (the cause) and the end of restic's stderr, already redacted."""
    if len(stderr) <= _STDERR_HEAD + _STDERR_TAIL:
        return stderr
    head = stderr.lstrip()[:_STDERR_HEAD]
    return f"{head} [...] {stderr[-_STDERR_TAIL:]}"


def initialise_destination(
    *,
    allow_same_disk: bool,
    fallback: bool = False,
    new_disk: bool = False,
    record_run: bool = False,
) -> str:
    """Prepare the configured destination (or an update's fallback) for the first time;
    returns its kind.

    A folder that is not ready after an earlier destination is refused without `new_disk`
    (`destination_prepared_before`, 0.9.9): it is most likely the empty folder an unplugged
    disk leaves. As root, an empty folder of another user becomes the keeper's first, as the
    start does (`apps.installer.backup_folder.prepare_owner`), so the next start can write.

    `record_run` (`backup_init`): leave a row that says so once the marker is written, for the
    status of a running server (`schedule.destination_ready`). The start needs none: it looks
    at the folder itself afterwards, and may run before the table exists.
    """
    if not fallback and not new_disk and _unready_folder_after_earlier():
        raise BackupError("destination_prepared_before")
    owner_uid = KEEPER_UID if os.geteuid() == 0 else None
    if owner_uid is not None and not fallback:
        _keeper_owns_empty_folder()
    with backup_lock():
        destination.initialise(
            allow_same_disk=allow_same_disk, owner_uid=owner_uid, fallback=fallback
        )
    kind = destination.destination_kind()
    if not fallback:
        remember_prepared()
        if record_run and kind == "folder":
            _record_prepared_folder()
    return kind


def _record_prepared_folder() -> None:
    """Best effort: the folder is prepared; without the row the status says so only after the
    next back-up that succeeds, or a restart."""
    now = timezone.now()
    try:
        with transaction.atomic():
            BackupRun.objects.create(
                kind=BackupRun.Kind.INIT,
                status=BackupRun.Status.SUCCEEDED,
                destination_kind="folder",
                started_at=now,
                finished_at=now,
            )
    except DatabaseError as error:
        logger.warning("backup: the prepared folder was not recorded (%s)", type(error).__name__)


def _unready_folder_after_earlier() -> bool:
    try:
        kind = destination_kind()
    except BackupError:
        return False
    return kind == "folder" and not destination.folder_is_ready() and ever_prepared()


def _keeper_owns_empty_folder() -> None:
    """The one owner the start sets (an empty mounted folder of root's, or of another user on
    another disk than the data), for a `backup_init` in a one-off container (Synology test of
    0.9.8, B5: the start then said it could not write)."""
    from apps.installer import backup_folder

    backup_folder.prepare_owner(
        safepaths.configured_path(settings.BRIEVIE_BACKUP_MOUNT),
        data=Path(settings.BRIEVIE_STORAGE_ROOT),
    )


# 0.9.8 (review B1): that a back-up destination was ever prepared here, in the config folder
# (it outlives the destination: an unplugged disk leaves an empty folder at /backup).
# BRIEVIE_BACKUP_AUTO_INIT prepares an empty folder only while this is not so.
PREPARED_NAME = "destination-prepared"
_PREPARED_TEXT = "A back-up destination was prepared on this installation.\n"
# The kinds of a back-up that went to an own destination (not an update's fallback).
_OWN_DESTINATIONS = ("folder", "rest", "s3")


def remember_prepared() -> None:
    """Write the record (best effort: the next start that sees the marker writes it again)."""
    owner = KEEPER_UID if os.geteuid() == 0 else None
    try:
        write_private(
            Path(settings.BRIEVIE_BACKUP_CONFIG_DIR), PREPARED_NAME, _PREPARED_TEXT, owner=owner
        )
    except (BackupError, OSError):
        logger.warning("backup: the record of a prepared destination was not written")


def _record_state() -> bool | None:
    """True: the record is there; False: it is not; None: it cannot be told."""
    config = safepaths.configured_path(settings.BRIEVIE_BACKUP_CONFIG_DIR)
    try:
        descriptor = safepaths.open_dir_nofollow(config)
    except FileNotFoundError:
        return False
    except (BackupError, OSError):
        return None
    try:
        os.stat(PREPARED_NAME, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    finally:
        os.close(descriptor)
    return True


def _succeeded_own_backup() -> bool:
    """A back-up that succeeded to an own destination (installs prepared before 0.9.8 have
    no record). No table yet (a first start runs before the migrations): none."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass(%s) IS NOT NULL", [BackupRun._meta.db_table])
        row = cursor.fetchone()
    if not row or not row[0]:
        return False
    return BackupRun.objects.filter(
        kind=BackupRun.Kind.BACKUP,
        status=BackupRun.Status.SUCCEEDED,
        destination_kind__in=_OWN_DESTINATIONS,
    ).exists()


def prepared_is_recorded() -> bool:
    return _record_state() is True


_COPY_LIMIT = 65536


def _older_copy_saw_a_folder() -> bool | None:
    """The settings copy of the last start (written by `entry` after the keeper's phase and
    never after a failed one, so it is the previous good start's) is one of 0.9.8 or older
    with a back-up folder mounted. None when it cannot be read or says nothing sensible;
    False when there is none (a first start)."""
    config = safepaths.configured_path(settings.BRIEVIE_BACKUP_CONFIG_DIR)
    try:
        descriptor = safepaths.open_dir_nofollow(config)
    except FileNotFoundError:
        return False
    except (BackupError, OSError):
        return None
    try:
        data = safepaths.read_regular_at(descriptor, ENV_COPY_NAME, limit=_COPY_LIMIT)
    except (BackupError, OSError):
        return None
    finally:
        os.close(descriptor)
    if data is None:
        return False
    copy = parse_settings_copy(data.decode("utf-8", errors="replace"))
    return older_copy_saw_a_folder(copy)


# The first version that records a prepared destination itself (0.9.8, review B1): where
# the database already belongs to it, its record and history say all, and an older copy
# would only block a folder that 0.9.8 let be prepared (review of PR #180, B-3).
RECORDING_SINCE = "0.9.8"


def _installed_before_recording() -> bool:
    """The database belongs to a version before 0.9.8, or that cannot be told (no table, no
    row, a broken value): fails closed."""
    from apps.updates.models import InstalledVersion
    from apps.updates.release import ReleaseError, Version

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass(%s) IS NOT NULL", [InstalledVersion._meta.db_table])
            row = cursor.fetchone()
        if not row or not row[0]:
            return True
        from apps.updates.services import installed_version

        found = installed_version()
    except (DatabaseError, ReleaseError):
        return True
    return found is None or found < Version.parse(RECORDING_SINCE)


# Why a destination counts as prepared before ("" when it does not).
RECORD, OLDER_COPY, HISTORY, UNKNOWN = "record", "older_copy", "history", "unknown"


def prepared_evidence() -> str:
    """Why a back-up destination counts as prepared on this installation, or "": the record;
    a settings copy of 0.9.8 or older that saw a back-up folder (0.9.7's auto-init wrote no
    record, review of 0.9.8 K1); a back-up that succeeded to an own destination; or what
    cannot be read (`unknown`: fails closed)."""
    found = _record_state()
    if found is None:
        return UNKNOWN
    if found:
        return RECORD
    older = _older_copy_saw_a_folder()
    if older is None:
        return UNKNOWN
    if older and _installed_before_recording():
        return OLDER_COPY
    try:
        return HISTORY if _succeeded_own_backup() else ""
    except DatabaseError:
        return UNKNOWN


def ever_prepared() -> bool:
    """Whether a back-up destination was ever prepared here (`prepared_evidence`). The
    evidence of an older version is recorded, so it is not lost when the next copy is
    written."""
    evidence = prepared_evidence()
    if evidence in (OLDER_COPY, HISTORY):
        remember_prepared()
    return bool(evidence)


def keep_older_evidence() -> None:
    """Record what only the previous start's copy knows, also on a start without a folder
    at /backup: the next copy no longer says it (review of PR #180, edge case of section 1)."""
    if prepared_evidence() == OLDER_COPY:
        remember_prepared()


INSTALLATION_ID_NAME = "installation-id"
_INSTALLATION_ID = re.compile(r"[0-9a-f]{32}")
_INSTALLATION_ID_LIMIT = 128


def installation_id() -> str | None:
    """This installation's id from the config folder (./brievie writes it), when the
    file is a regular file (never read through a link) holding 32 lowercase hex."""
    config = safepaths.configured_path(settings.BRIEVIE_BACKUP_CONFIG_DIR)
    safepaths.require_emptiable(config, allowed=[config], fixed=[safepaths.BACKUP_CONFIG])
    try:
        descriptor = safepaths.open_dir_nofollow(config)
    except (FileNotFoundError, BackupError):
        return None
    try:
        data = safepaths.read_regular_at(
            descriptor, INSTALLATION_ID_NAME, limit=_INSTALLATION_ID_LIMIT
        )
    except (BackupError, OSError):
        return None
    finally:
        os.close(descriptor)
    if data is None:
        return None
    text = data.decode("ascii", errors="replace").strip()
    return text if _INSTALLATION_ID.fullmatch(text) else None


def backup_host() -> str:
    """The restic host of this installation's back-ups and retention:
    `brievie-<first 12 hex of the installation id>`, else the shared `brievie`."""
    found = installation_id()
    return f"{restic.HOST}-{found[:12]}" if found else restic.HOST


def file_excludes() -> list[str]:
    """Never in a back-up: the installation id (and its temporary file), and the members'
    exports (sealed, gone after 24 hours; a restore has no use for them)."""
    config = str(settings.BRIEVIE_BACKUP_CONFIG_DIR).rstrip("/")
    storage = str(settings.BRIEVIE_STORAGE_ROOT).rstrip("/")
    return [
        f"{config}/{INSTALLATION_ID_NAME}",
        f"{config}/{INSTALLATION_ID_NAME}.tmp",
        f"{storage}/exports",
    ]


def file_paths() -> list[str]:
    """What the files snapshot holds: the documents, the authority copy and the config dir."""
    return [
        settings.BRIEVIE_STORAGE_ROOT,
        settings.BRIEVIE_AUTHORITY_COPY_DIR,
        settings.BRIEVIE_BACKUP_CONFIG_DIR,
    ]


def _kind_or_blank() -> str:
    try:
        return destination_kind()
    except BackupError:
        # The run fails with the reason when it starts; a request never refuses.
        return ""


def _has_live_job(run_id: UUID) -> bool:
    return ProcrastinateJob.objects.filter(
        task_name="run_backup", status__in=["todo", "doing"], args__run_id=str(run_id)
    ).exists()


@transaction.atomic
def request_run(kind: str, *, requested_by: str = "cli", label: str = "") -> BackupRun:
    """The open run of this kind, or a new queued one with its job deferred.

    An open run without a waiting or running job was abandoned (its job was
    cancelled, or recording its end failed): it is closed, so it never blocks, and
    the new run's job removes the snapshots it may have left (its id travels in the
    job's arguments, together with those its own job still had to remove).
    `label` names an update's safety back-up (`pre-update-X.Y.Z`) on both snapshots.
    """
    if label:
        restic.check_label(label)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [_REQUEST_LOCK_KEY])
    clean_up: list[str] = []
    for existing in BackupRun.objects.filter(kind=kind, status__in=OPEN_STATUSES):
        if _has_live_job(existing.id):
            return existing
        logger.warning("Backup run %s has no job left; closed as abandoned", existing.id)
        _finish(
            existing.id,
            BackupRun.Status.INTERRUPTED,
            reason_code="abandoned",
            reason=stored(REASONS["abandoned"]),
        )
        if existing.kind == BackupRun.Kind.BACKUP:
            clean_up += [str(existing.id), *_pending_clean_up(existing.id)]
    run = BackupRun.objects.create(
        kind=kind, requested_by=requested_by, destination_kind=_kind_or_blank(), label=label
    )
    if clean_up:
        jobs.run_backup.defer(run_id=str(run.id), clean_up_run_ids=clean_up)
    else:
        jobs.run_backup.defer(run_id=str(run.id))
    return run


def _pending_clean_up(run_id: UUID) -> list[str]:
    """The clean-up the jobs of an abandoned run were given and may not have done."""
    pending: list[str] = []
    for args in ProcrastinateJob.objects.filter(
        task_name="run_backup", args__run_id=str(run_id)
    ).values_list("args", flat=True):
        ids = args.get("clean_up_run_ids") if isinstance(args, dict) else None
        if isinstance(ids, list):
            pending += [str(i) for i in ids]
    return pending


@transaction.atomic
def _mark_running(run_id: UUID) -> None:
    # A resumed run (retried stalled job) keeps the moment it first started.
    now = timezone.now()
    BackupRun.objects.filter(id=run_id, status__in=OPEN_STATUSES).update(
        status=BackupRun.Status.RUNNING,
        started_at=Coalesce(F("started_at"), Value(now)),
        updated_at=now,
    )


@transaction.atomic
def _finish(run_id: UUID, status: str, **fields: object) -> None:
    # Only an open run: a restore may have closed it meanwhile, and that stands.
    now = timezone.now()
    BackupRun.objects.filter(id=run_id, status__in=OPEN_STATUSES).update(
        status=status, finished_at=now, updated_at=now, **fields
    )


def location_secrets(repository: restic.Repository) -> list[str]:
    """The repository address and its host: they never reach a log or a reason."""
    values = [repository.location]
    if repository.kind != "folder":
        inner = repository.location.split(":", 1)[1]
        split = urlsplit(inner if "://" in inner else f"//{inner}")
        values += [inner, split.netloc]
        if split.hostname and len(split.hostname) >= 3:
            values.append(split.hostname)
    return [value for value in values if value]


class _Restic:
    """Runs restic for one run; puts the redacted stderr tail of a failure in `failures`."""

    def __init__(
        self,
        repository: restic.Repository,
        password: str,
        failures: list[str],
        host: str = restic.HOST,
    ) -> None:
        self.repository = repository
        self.host = host
        self.password = password
        self.secrets = [*destination.secrets(), *location_secrets(repository)]
        self.failures = failures

    def result(
        self,
        argv: Sequence[str],
        *,
        extra: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> restic.ResticResult:
        """Run without raising on an exit code; a failure's stderr tail is kept."""
        env = restic.restic_env(self.repository, self.password, extra=extra)
        result = restic.run(argv, env, secrets=self.secrets, timeout=timeout)
        if result.returncode != 0:
            self.failures.append(stderr_ends(result.stderr))
        return result

    def __call__(
        self,
        argv: Sequence[str],
        *,
        extra: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> bytes:
        result = self.result(argv, extra=extra, timeout=timeout)
        restic.raise_for(result)
        return result.stdout

    def forget_run_unless_whole(self, run_id: UUID) -> None:
        """Remove an abandoned run's snapshots, unless it has both: a run that died after
        its files snapshot but before it was recorded is a whole back-up and is kept.
        When the listing fails nothing is removed."""
        try:
            listed = restic.parse_snapshots(
                self(restic.snapshots_argv(f"run:{run_id}"), timeout=SHORT_RESTIC_TIMEOUT)
            )
        except BackupError as error:
            logger.warning("Backup run %s: listing its snapshots failed: %s", run_id, error.code)
            return
        kinds = {tag for snapshot in listed for tag in snapshot.tags if tag.startswith("kind:")}
        if {"kind:db", "kind:files"} <= kinds:
            logger.warning("Backup run %s was abandoned but is whole: kept", run_id)
            return
        self.forget_run(run_id)

    def forget_run(self, run_id: UUID) -> None:
        """Remove the snapshots of one run; a failure is logged (code only), never raised."""
        if settings.BRIEVIE_BACKUP_APPEND_ONLY:
            return
        try:
            self(restic.forget_run_argv(run_id, self.host), timeout=SHORT_RESTIC_TIMEOUT)
        except BackupError as error:
            logger.warning("Backup run %s: removing its snapshots failed: %s", run_id, error.code)


def _database_conninfo() -> str:
    # The database the app uses, read as the back-up role.
    return backup_conninfo(dbname=str(connection.settings_dict["NAME"]))


class _IncompleteBackupError(BackupError):
    """The files snapshot was made, but restic could not read some files (exit 3)."""

    def __init__(self, size_bytes: int | None) -> None:
        super().__init__("files_incomplete")
        self.size_bytes = size_bytes


def _summary_or_none(stdout: bytes) -> int | None:
    try:
        return restic.summary_bytes(stdout)
    except BackupError:
        return None


def _back_up(
    run: BackupRun, failures: list[str], *, resumed: bool, clean_up: Sequence[UUID]
) -> None:
    """Steps 3-10 of a run, under the back-up lock (D 4.3: database first, then files).

    Only `unlock` and the clean-up have a timeout: killing restic during the dump
    would orphan the pg_dump it started, and the back-up, prune and check of a
    large archive can take hours.
    """
    with backup_lock():
        fallback = run.destination_kind == UPDATE_FALLBACK_KIND
        repository = backup_repository(fallback=fallback)
        host = backup_host()
        run_restic = _Restic(repository, backup_password(), failures, host)
        run_restic(restic.unlock_argv(), timeout=SHORT_RESTIC_TIMEOUT)
        for abandoned_id in clean_up:
            run_restic.forget_run_unless_whole(abandoned_id)
        if run.kind == BackupRun.Kind.CHECK:
            run_restic(restic.check_argv())
            _finish(run.id, BackupRun.Status.SUCCEEDED)
            return

        # A run that could not be restored is never recorded as succeeded.
        _require_env_copy()
        conninfo = _database_conninfo()
        require_backup_role(conninfo)
        require_client_for(conninfo)
        if resumed:
            # An earlier attempt of this run may have left snapshots: never two dumps.
            run_restic.forget_run(run.id)
        # One run, one time: both halves carry the run's start, so retention can never
        # keep one half of a run and drop the other.
        started = _started_at(run.id)
        safety = run.requested_by in SAFETY_REQUESTERS
        # The manifest counts in the transaction whose snapshot pg_dump dumps: a letter
        # written or deleted during the dump changes neither. The transaction stays
        # open on its own connection (never Django's) until the dump has ended.
        with counting_transaction(conninfo) as counting:
            snapshot_id = export_snapshot(counting)
            manifest = build_manifest(
                run_id=run.id,
                conn=counting,
                storage_root=Path(settings.BRIEVIE_STORAGE_ROOT),
                authority_dir=Path(settings.BRIEVIE_AUTHORITY_COPY_DIR),
            )
            dump_out = run_restic(
                restic.backup_stdin_argv(
                    run.id,
                    [*DUMP_COMMAND, f"--snapshot={snapshot_id}"],
                    host=host,
                    at=started,
                    safety=safety,
                    label=run.label,
                ),
                extra=libpq_env(conninfo),
            )
        try:
            size = restic.summary_bytes(dump_out)
            write_private(
                Path(settings.BRIEVIE_BACKUP_CONFIG_DIR),
                MANIFEST_NAME,
                manifest_to_json(manifest),
            )
            files = run_restic.result(
                restic.backup_files_argv(
                    run.id,
                    file_paths(),
                    host=host,
                    at=started,
                    safety=safety,
                    excludes=file_excludes(),
                    label=run.label,
                )
            )
            incomplete = restic.classify(files) == "files_incomplete"
            if not incomplete:
                restic.raise_for(files)
                files_size: int | None = restic.summary_bytes(files.stdout)
            else:
                files_size = _summary_or_none(files.stdout)
        except Exception:
            # Retention groups by host and paths: a database snapshot without its
            # files would be kept as if it were a whole back-up.
            run_restic.forget_run(run.id)
            raise
        total = None if files_size is None else size + files_size
        if incomplete:
            # Kept: a file that stays unreadable must not mean no back-up is ever kept.
            if _prunes(run):
                try:
                    _apply_retention(run_restic, run.id)
                except BackupError as error:
                    logger.warning("Backup run %s: retention failed: %s", run.id, error.code)
            raise _IncompleteBackupError(total)
        if fallback:
            # Only this run prunes the fallback, and only down to its newest run.
            warning = _apply_fallback_retention(run_restic, run.id)
        else:
            warning = _apply_retention(run_restic, run.id) if _prunes(run) else None
        fields: dict[str, object] = {"size_bytes": total}
        if warning is not None:
            fields.update(reason_code=warning, reason=stored(REASONS[warning]))
        _finish(run.id, BackupRun.Status.SUCCEEDED, **fields)


# A snapshot dated this far ahead of now means a wrong clock somewhere: retention is
# relative to the newest snapshot, so it would remove almost everything.
CLOCK_TOLERANCE = timedelta(hours=24)
# A run with only one of its halves, older than this, is a leftover (removed first).
HALF_RUN_AGE = timedelta(hours=48)
# How long the safety back-up of a restore is kept, counted from now.
SAFETY_KEEP = timedelta(days=30)


def _started_at(run_id: UUID) -> datetime:
    started = BackupRun.objects.filter(id=run_id).values_list("started_at", flat=True).first()
    return started or timezone.now()


def _require_env_copy() -> None:
    """Refuse (`env_copy_missing`) a back-up without the .env copy: `fetch` needs it."""
    config = safepaths.configured_path(settings.BRIEVIE_BACKUP_CONFIG_DIR)
    safepaths.require_emptiable(config, allowed=[config], fixed=[safepaths.BACKUP_CONFIG])
    try:
        descriptor = safepaths.open_dir_nofollow(config)
    except FileNotFoundError:
        raise BackupError("env_copy_missing") from None
    try:
        info = os.stat(ENV_COPY_NAME, dir_fd=descriptor, follow_symlinks=False)
    except FileNotFoundError:
        raise BackupError("env_copy_missing") from None
    finally:
        os.close(descriptor)
    if not stat.S_ISREG(info.st_mode):
        raise BackupError("env_copy_missing")


def _half_runs(snapshots: list[restic.Snapshot], before: datetime) -> list[UUID]:
    """Runs that have only one of their two snapshots, all of them older than `before`."""
    kinds: dict[UUID, set[str]] = {}
    newest: dict[UUID, datetime] = {}
    for snapshot in snapshots:
        run_id = _run_of(snapshot)
        if run_id is None:
            continue
        kinds.setdefault(run_id, set()).update(
            tag for tag in snapshot.tags if tag in ("kind:db", "kind:files")
        )
        newest[run_id] = max(newest.get(run_id, snapshot.time), snapshot.time)
    return sorted(
        (run_id for run_id, found in kinds.items() if len(found) < 2 and newest[run_id] < before),
        key=str,
    )


def _apply_retention(run_restic: "_Restic", current: UUID) -> str | None:
    """Retention of this installation's snapshots; returns a warning code, or None.

    First the clock: a snapshot more than a day ahead of now stops it (`clock_skew`),
    nothing is removed. Then half runs older than two days and safety back-ups older
    than 30 days go by their run tag, then the ordinary retention (which keeps safety
    snapshots and everything of the last two days).
    """
    listed = restic.parse_snapshots(
        run_restic(restic.snapshots_host_argv(run_restic.host), timeout=SHORT_RESTIC_TIMEOUT)
    )
    now = timezone.now()
    if listed and max(snapshot.time for snapshot in listed) > now + CLOCK_TOLERANCE:
        logger.warning("Backup run %s: a snapshot lies in the future; no retention", current)
        return "clock_skew"
    for half in _half_runs(listed, now - HALF_RUN_AGE):
        if half != current:
            run_restic.forget_run(half)
    # restic's --keep-within counts from the newest snapshot of a group, so a lone safety
    # snapshot would never expire: its age is counted from now, here.
    for expired in _safety_runs(listed, now - SAFETY_KEEP):
        if expired != current:
            run_restic.forget_run(expired)
    # restic >= 0.19 exits 3 when it could not remove some snapshots (0.18 exited 0):
    # the back-up was made, so that is a warning, not `files_incomplete`.
    pruned = run_restic.result(restic.forget_argv(run_restic.host))
    if pruned.returncode == 3:
        logger.warning("Backup run %s: retention could not remove every snapshot", current)
        return "retention_incomplete"
    restic.raise_for(pruned)
    return None


def _safety_runs(snapshots: list[restic.Snapshot], before: datetime) -> list[UUID]:
    """Safety back-ups whose snapshots are all older than `before`."""
    newest: dict[UUID, datetime] = {}
    for snapshot in snapshots:
        if restic.SAFETY_TAG not in snapshot.tags:
            continue
        run_id = _run_of(snapshot)
        if run_id is not None:
            newest[run_id] = max(newest.get(run_id, snapshot.time), snapshot.time)
    return sorted((run_id for run_id, when in newest.items() if when < before), key=str)


def _run_of(snapshot: restic.Snapshot) -> UUID | None:
    for tag in snapshot.tags:
        if tag.startswith("run:"):
            try:
                return UUID(tag.removeprefix("run:"))
            except ValueError:
                return None
    return None


# The safety back-up that a restore makes right before it replaces anything.
RESTORE_SAFETY = "restore"
# The safety back-up an update makes after it stopped the server (`label` names it).
UPDATE_SAFETY = "update"
SAFETY_REQUESTERS = (RESTORE_SAFETY, UPDATE_SAFETY)


def _prunes(run: BackupRun) -> bool:
    """Whether this run applies retention: never in append-only mode, and never for a
    safety back-up (it must not remove the run a restore or the way back will use)."""
    return not settings.BRIEVIE_BACKUP_APPEND_ONLY and run.requested_by not in SAFETY_REQUESTERS


def _apply_fallback_retention(run_restic: "_Restic", current: UUID) -> str | None:
    """The fallback keeps its newest run only; a failure is a warning, never a failed run."""
    pruned = run_restic.result(restic.fallback_forget_argv(run_restic.host))
    if pruned.returncode != 0:
        logger.warning("Backup run %s: the fallback could not remove older runs", current)
        return "retention_incomplete"
    return None


def _record_failure(run_id: UUID, code: str, *, size_bytes: int | None = None) -> None:
    try:
        _finish(
            run_id,
            BackupRun.Status.FAILED,
            reason_code=code,
            reason=stored(REASONS[code]),
            size_bytes=size_bytes,
        )
    except Exception as error:  # noqa: BLE001 - the job must end; request_run recovers the run
        logger.error("Backup run %s: recording the failure raised %s", run_id, type(error).__name__)


def run_update_fallback(*, label: str) -> BackupRun:
    """An update's emergency back-up on a server without a destination, made now, in this
    process (the one-off admin container; no job, no queue), into the fallback folder
    that ./brievie mounted at /backup. Returns the finished run; never raises but for a
    bad label. The run never counts as a back-up (`status_summary`).
    """
    restic.check_label(label)
    run = BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP,
        requested_by=UPDATE_SAFETY,
        label=label,
        destination_kind=UPDATE_FALLBACK_KIND,
    )
    perform_run(run.id)
    run.refresh_from_db()
    return run


def run_update_safety(*, label: str) -> BackupRun:
    """An update's safety back-up to the configured destination, made now in this process
    (the compose `init` container: no keeper runs yet, so no job is queued). Returns the
    finished run; never raises but for a bad label. A destination must be configured:
    without one the caller uses `run_update_fallback`."""
    restic.check_label(label)
    run = BackupRun.objects.create(
        kind=BackupRun.Kind.BACKUP,
        requested_by=UPDATE_SAFETY,
        label=label,
        destination_kind=_kind_or_blank(),
    )
    perform_run(run.id)
    run.refresh_from_db()
    return run


def perform_run(run_id: UUID, *, clean_up: Sequence[UUID] = ()) -> None:
    """Make or check a back-up; the job's whole body. Never raises: no automatic retry.

    Not one transaction: it runs external programs for hours. Each status change is
    its own short transaction. When even recording the end fails, the run stays
    open without a job, and the next `request_run` closes it.
    """
    run = BackupRun.objects.filter(id=run_id).first()
    if run is None or run.status not in OPEN_STATUSES:
        return
    resumed = run.status == BackupRun.Status.RUNNING
    failures: list[str] = []
    try:
        _mark_running(run_id)
        _back_up(run, failures, resumed=resumed, clean_up=clean_up)
    except BackupError as error:
        size = error.size_bytes if isinstance(error, _IncompleteBackupError) else None
        _record_failure(run_id, error.code, size_bytes=size)
        logger.warning("Backup run %s failed: %s", run_id, error.code)
        for stderr in failures:
            # Never stdout: `backup --json` may carry messages there.
            logger.warning("Backup run %s restic stderr: %s", run_id, stderr)
    except Exception as error:  # noqa: BLE001 - every failure must end in a visible status
        # The type only: a message can quote a path or a connection string.
        logger.error("Backup run %s failed with an unexpected %s", run_id, type(error).__name__)
        _record_failure(run_id, "internal_error")


def wait_for_run(
    run_id: UUID,
    *,
    timeout: float,
    pickup_timeout: float = 120.0,
    poll: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> BackupRun:
    """The run once it is finished.

    Raises TimeoutError when it is still queued after `pickup_timeout` (nobody runs
    the queue) or still open after `timeout`.
    """
    start = clock()
    while True:
        run = BackupRun.objects.get(id=run_id)
        if run.status not in OPEN_STATUSES:
            return run
        limit = pickup_timeout if run.status == BackupRun.Status.QUEUED else timeout
        remaining = min(limit, timeout) - (clock() - start)
        if remaining <= 0:
            raise TimeoutError
        sleep(min(poll, remaining))


@dataclass(frozen=True)
class BackupStatus:
    brievie_version: str
    postgres_version: str
    pg_dump_version: str
    restic_version: str
    destination_kind: str
    last_success: BackupRun | None
    last_check: BackupRun | None
    last_failure: BackupRun | None
    # Abandoned, or closed by a restore; only when newer than the last success.
    last_interrupted: BackupRun | None
    open_run: BackupRun | None


def _tool_version(argv: list[str], pattern: re.Pattern[str]) -> str:
    """The version a binary prints, or "?" when it is missing or says something else."""
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no secret
            argv,
            capture_output=True,
            text=True,
            check=True,
            timeout=_VERSION_TIMEOUT,
            env={"PATH": os.environ.get("PATH", _DEFAULT_PATH)},
        )
    except (OSError, subprocess.SubprocessError):
        return "?"
    match = pattern.search(result.stdout)
    return match.group(1) if match else "?"


def _postgres_version() -> str:
    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW server_version")
            row = cursor.fetchone()
    except DatabaseError:
        return "?"
    return str(row[0]).split()[0] if row else "?"


def succeeded_within(hours: int, *, now: datetime | None = None) -> bool:
    """Whether a back-up (never an update's fallback, never a check) succeeded in the last
    `hours` hours, by its end (or, without one, its creation). A run dated after `now` does
    not count: nothing then proves it is recent. `./brievie move` asks this first."""
    moment = now or timezone.now()
    done = Coalesce("finished_at", "created_at")
    return (
        BackupRun.objects.exclude(destination_kind=UPDATE_FALLBACK_KIND)
        .filter(kind=BackupRun.Kind.BACKUP, status=BackupRun.Status.SUCCEEDED)
        .annotate(done=done)
        .filter(done__gte=moment - timedelta(hours=hours), done__lte=moment)
        .exists()
    )


def _destination_kind_for_status() -> str:
    try:
        return destination_kind()
    except BackupError:
        return "?"


def prepared_folders() -> QuerySet[BackupRun]:
    """The times `backup_init` prepared the back-up folder (`_record_prepared_folder`)."""
    return BackupRun.objects.filter(
        kind=BackupRun.Kind.INIT,
        status=BackupRun.Status.SUCCEEDED,
        destination_kind="folder",
    )


def current_failures(runs: QuerySet[BackupRun]) -> QuerySet[BackupRun]:
    """The failed runs among `runs`, without those a later `backup_init` solved: a folder that
    was not ready. No other failure is solved by it. The page and `backup_status` both ask
    this."""
    failed = runs.filter(status=BackupRun.Status.FAILED)
    prepared = prepared_folders().order_by("-finished_at").first()
    if prepared is None:
        return failed
    return failed.exclude(reason_code="destination_not_ready", finished_at__lt=prepared.finished_at)


def status_summary() -> BackupStatus:
    # An update's fallback is no back-up: it never counts, fails or is interrupted here.
    runs = BackupRun.objects.exclude(destination_kind=UPDATE_FALLBACK_KIND).order_by("-created_at")
    last_success = runs.filter(
        kind=BackupRun.Kind.BACKUP, status=BackupRun.Status.SUCCEEDED
    ).first()
    interrupted = runs.filter(status=BackupRun.Status.INTERRUPTED)
    if last_success is not None:
        interrupted = interrupted.filter(created_at__gt=last_success.created_at)
    return BackupStatus(
        brievie_version=brievie_version(),
        postgres_version=_postgres_version(),
        pg_dump_version=_tool_version(["pg_dump", "--version"], _PG_DUMP_VERSION),
        restic_version=_tool_version([settings.BRIEVIE_RESTIC_BINARY, "version"], _RESTIC_VERSION),
        destination_kind=_destination_kind_for_status(),
        last_success=last_success,
        last_check=runs.filter(
            kind=BackupRun.Kind.CHECK, status=BackupRun.Status.SUCCEEDED
        ).first(),
        last_failure=current_failures(runs).first(),
        last_interrupted=interrupted.first(),
        open_run=runs.filter(status__in=OPEN_STATUSES).first(),
    )
