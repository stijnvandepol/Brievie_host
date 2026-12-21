"""Restore onto an empty machine (D 4.6), in one-off containers.

Part 1, `fetch`: open the back-up with the master key (typed from the recovery sheet)
and, when the back-ups have their own password, that password, and write the restored
.env. Every refusal comes before anything is written: a wrong password, a wrong master
key, a back-up of a newer Brievie, or a run that does not exist leave the output
folder as it was.

Part 2, once the restored .env is in place: `restore_database` loads the dump as the
superuser and closes the runs it brought back as open, `restore_files` puts the
documents and Caddy's authority back. Both hold the back-up lock of the database they
restore (or restore into), so a keeper that still runs cannot start a back-up or a
sweep meanwhile.
"""

import contextlib
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO
from uuid import UUID

import psycopg
from django.conf import settings
from django.utils import timezone
from psycopg.rows import TupleRow

from apps.backup import destination, restic, safepaths
from apps.backup.database import libpq_env, superuser_conninfo
from apps.backup.envcopy import ENV_COPY_NAME, restored_env
from apps.backup.errors import REASONS, BackupError
from apps.backup.locks import backup_lock, database_lock
from apps.backup.manifest import (
    AUTHORITY_FILE,
    MANIFEST_NAME,
    manifest_from_json,
    unknown_migrations,
)
from apps.backup.queue import settle_restored_queue
from apps.backup.services import INSTALLATION_ID_NAME, location_secrets
from apps.common import crypto
from apps.common.layout import supervised
from apps.common.log_language import stored
from apps.installer import freeze, ownership
from apps.workspaces import visibility_sql
from apps.workspaces.context import RAW_CONTEXT_SQL, raw_system_context_params

logger = logging.getLogger(__name__)

KEY_TABLE = "workspaces_workspacekey"
# Reads the custom-format archive from stdin (no file name given) and prints the
# key table's COPY block on stdout. Connects to no database, so it needs no secret.
PG_RESTORE_KEYS_COMMAND = ("pg_restore", "--data-only", f"--table={KEY_TABLE}", "--file=-")
# Loads the archive from stdin as the superuser: only a superuser loads rows into tables
# with forced row-level security. Owners and grants are kept (the roles exist from
# 01-roles.sh); one transaction, so a failure leaves the database as it was. Host, user
# and password come from the environment (libpq_env), never from argv.
PG_RESTORE_COMMAND = ("pg_restore", "--exit-on-error", "--single-transaction", "--no-password")

_COPY_HEADER = re.compile(
    r'^COPY (?:"?public"?\.)?"?' + KEY_TABLE + r'"? \((?P<columns>[^)]*)\) FROM stdin;$'
)
_COPY_END = "\\."
_COPY_ESCAPES = {"b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}
_COPY_ESCAPE = re.compile(r"\\(.)")
# restic failures a restore reports as such; anything else is "the restore failed".
# Never `files_incomplete` (exit 3): its sentence says a back-up was made.
_RESTORE_CODES = frozenset({"wrong_password", "repository_missing", "destination_unreachable"})
_KEY_NOISE = re.compile(r"[\s-]+")
_KEY_HEX = re.compile(rf"[0-9a-f]{{{2 * crypto.KEY_BYTES}}}")
_CHUNK = 1 << 16
_STDERR_TAIL = 500
_STDERR_HEAD = 300
_DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"
# What caddy-publish-root.sh copies of Caddy's authority (never its temporary files).
_AUTHORITY_FILES = (AUTHORITY_FILE, "root.key", "intermediate.crt", "intermediate.key")
# A certificate or key of Caddy's authority is a few KiB; anything larger is not one.
_AUTHORITY_LIMIT = 64 * 1024
# The fixed paths of the three restored directories, in the order of
# `_configured_directories`: who owns each comes from `ownership.owner_of`.
_FIXED_DIRECTORIES = (safepaths.DOCUMENTS, safepaths.AUTHORITY_COPY, safepaths.BACKUP_CONFIG)


@dataclass(frozen=True)
class RunSnapshots:
    run_id: UUID
    db: restic.Snapshot
    files: restic.Snapshot


def _secrets(repository: restic.Repository, password: str, extra: Sequence[str] = ()) -> list[str]:
    return [password, *extra, *destination.secrets(), *location_secrets(repository)]


def _failure(returncode: int, stderr: str) -> BackupError:
    """The error of a failed restic call on the restore side; its stderr goes to the log."""
    # restic prints the error first and a stack after it: both ends reach the log.
    first = stderr.lstrip().split("\n", 1)[0][:_STDERR_HEAD]
    tail = stderr[-_STDERR_TAIL:]
    logger.warning("Restore: restic exited with %s: %s [...] %s", returncode, first, tail)
    code = restic.classify(restic.ResticResult(returncode=returncode, stdout=b"", stderr=stderr))
    return BackupError(code if code in _RESTORE_CODES else "restore_failed")


def _restic_output(
    repository: restic.Repository,
    password: str,
    argv: Sequence[str],
    extra_secrets: Sequence[str] = (),
    tolerated: Callable[[str], bool] | None = None,
) -> bytes:
    """restic's stdout; any failure raises, except an exit 1 whose stderr `tolerated` accepts."""
    env = restic.restic_env(repository, password)
    try:
        result = restic.run(argv, env, secrets=_secrets(repository, password, extra_secrets))
    except BackupError as error:
        raise BackupError("restore_failed") from error
    if result.returncode == 1 and tolerated is not None and tolerated(result.stderr):
        return result.stdout
    if result.returncode != 0:
        raise _failure(result.returncode, result.stderr)
    return result.stdout


_READ_ONLY_PARENT = re.compile(
    r"ignoring error for (?P<path>/[^:]*): (?:lchown|chown|chmod|lchmod|chtimes|utimes|lutimes)"
    r" (?P=path): read-only file system"
)
_ERROR_COUNT = re.compile(r"(?:Fatal: )?There were \d+ errors")


def only_read_only_parents(stderr: str, directories: Sequence[Path]) -> bool:
    """True when every line restic wrote is about the metadata of a folder ABOVE the restored
    ones on a read-only file system (`/data` is the image's read-only root in the
    two-container form; the folders below it are volumes), or its count of errors."""
    parents = {str(parent) for directory in directories for parent in directory.parents}
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if not any(_READ_ONLY_PARENT.fullmatch(line) for line in lines):
        return False
    for line in lines:
        match = _READ_ONLY_PARENT.fullmatch(line)
        if match is not None and match.group("path") in parents:
            continue
        if _ERROR_COUNT.fullmatch(line):
            continue
        return False
    return True


def reads_without_lock(repository: restic.Repository) -> bool:
    """A folder source is mounted read-only for a restore and is read with --no-lock; a
    remote one (rest:, s3:) is read with restic's shared lock, so another server that
    prunes it meanwhile cannot remove what the restore is reading."""
    return repository.kind == "folder"


def _newest_by_run(snapshots: list[restic.Snapshot]) -> dict[UUID, restic.Snapshot]:
    """The newest snapshot of each run; a resumed run can have more than one."""
    newest: dict[UUID, restic.Snapshot] = {}
    for snapshot in snapshots:
        for tag in snapshot.tags:
            if not tag.startswith("run:"):
                continue
            try:
                run_id = UUID(tag.removeprefix("run:"))
            except ValueError:
                continue
            current = newest.get(run_id)
            if current is None or snapshot.time > current.time:
                newest[run_id] = snapshot
    return newest


def _snapshots_of_kind(
    repository: restic.Repository, password: str, kind: str, extra_secrets: Sequence[str]
) -> dict[UUID, restic.Snapshot]:
    argv = restic.snapshots_argv(f"kind:{kind}", no_lock=reads_without_lock(repository))
    stdout = _restic_output(repository, password, argv, extra_secrets)
    try:
        snapshots = restic.parse_snapshots(stdout)
    except BackupError as error:
        raise BackupError("restore_failed") from error
    return _newest_by_run(snapshots)


def find_run(
    repository: restic.Repository,
    password: str,
    run: str | None,
    *,
    extra_secrets: Sequence[str] = (),
) -> RunSnapshots:
    """The snapshots of run `run`, or of the newest run that has both kinds.

    `run` is a run id, or the label of an update's safety back-up (`pre-update-X.Y.Z`):
    then the newest complete run whose database snapshot carries that label.
    A run whose files step ended incomplete (restic exit 3) has both and is restorable.
    `extra_secrets` are hidden from the log too (the typed master key).
    """
    wanted: UUID | None = None
    label: str | None = None
    if run is not None:
        if restic.LABEL_PATTERN.fullmatch(run):
            label = run
        else:
            try:
                wanted = UUID(run)
            except ValueError:
                raise BackupError("run_not_found") from None
    db = _snapshots_of_kind(repository, password, "db", extra_secrets)
    files = _snapshots_of_kind(repository, password, "files", extra_secrets)
    complete = [
        run_id
        for run_id in db
        if run_id in files
        and wanted in (None, run_id)
        and (label is None or f"label:{label}" in db[run_id].tags)
    ]
    if not complete:
        raise BackupError("run_not_found")
    chosen = max(complete, key=lambda run_id: db[run_id].time)
    return RunSnapshots(run_id=chosen, db=db[chosen], files=files[chosen])


@dataclass(frozen=True)
class ListedRun:
    run_id: UUID
    created_at: datetime  # of its database snapshot (or its files, when that is missing)
    complete: bool  # both snapshots exist: it can be restored
    # An update's safety back-up (`pre-update-X.Y.Z`, `pre-adopt-X.Y.Z`); "" for others.
    label: str = ""


def _label(snapshot: restic.Snapshot | None) -> str:
    for tag in snapshot.tags if snapshot is not None else ():
        name = tag.removeprefix("label:")
        if tag.startswith("label:") and restic.LABEL_PATTERN.fullmatch(name):
            return name
    return ""


def list_runs(repository: restic.Repository, password: str) -> list[ListedRun]:
    """Every run on the destination, newest first (read with --no-lock; no paths)."""
    db = _snapshots_of_kind(repository, password, "db", ())
    files = _snapshots_of_kind(repository, password, "files", ())
    runs = [
        ListedRun(
            run_id=run_id,
            created_at=(db.get(run_id) or files[run_id]).time,
            complete=run_id in db and run_id in files,
            label=_label(db.get(run_id) or files.get(run_id)),
        )
        for run_id in {*db, *files}
    ]
    return sorted(runs, key=lambda run: run.created_at, reverse=True)


def check_run(run: str) -> RunSnapshots:
    """`run` when it still has both snapshots (`run_not_found` otherwise). Changes nothing:
    for ./brievie right before a step that replaces something."""
    repository = destination.configured_repository()
    return find_run(repository, destination.backup_password(), run)


def _pump(source: IO[bytes], sink: IO[bytes]) -> None:
    """Copy `source` into `sink`, then read `source` to its end.

    A consumer may stop reading once it has what it wants; restic must still be able
    to write the whole dump, so its exit code says whether the dump was readable.
    """
    sink_open = True
    while chunk := source.read(_CHUNK):
        if sink_open:
            try:
                sink.write(chunk)
            except OSError:  # BrokenPipeError: the consumer has stopped reading
                sink_open = False
    with contextlib.suppress(OSError):
        sink.close()


def _collect(stream: IO[bytes], into: list[bytes]) -> None:
    into.append(stream.read())


def _tool_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    return {"PATH": os.environ.get("PATH", _DEFAULT_PATH), **(extra or {})}


def _tool_messages(stderr: str, tool: str) -> str:
    """Only the tool's own message lines: DETAIL, CONTEXT and the failing command can
    quote rows of the dump (names, document text), and never reach the log."""
    prefix = f"{os.path.basename(tool)}:"
    return "\n".join(line for line in stderr.splitlines() if line.startswith(prefix))


def _dump_through(
    repository: restic.Repository,
    password: str,
    snapshot: restic.Snapshot,
    consumer: Sequence[str],
    extra_secrets: Sequence[str] = (),
    consumer_env: Mapping[str, str] | None = None,
) -> bytes:
    """`restic dump <snapshot> brievie.pgdump | <consumer>`; the consumer's stdout.

    Both run as child processes joined by a pipe through this process: the dump is
    never written to disk. Both exit codes count, so a dump that broke off is not
    passed off by a consumer that read a truncated archive without complaint. On any
    error neither process is left running. `consumer_env` is added to the consumer's
    environment only (libpq settings); its passwords are hidden from the log as well.
    """
    passwords = [value for name, value in (consumer_env or {}).items() if "PASSWORD" in name]
    secrets = _secrets(repository, password, [*extra_secrets, *passwords])
    processes: list[subprocess.Popen[bytes]] = []
    threads: list[threading.Thread] = []
    dump_err: list[bytes] = []
    consumer_err: list[bytes] = []
    try:
        try:
            dump_argv = restic.dump_argv(
                snapshot.id, restic.DB_FILENAME, no_lock=reads_without_lock(repository)
            )
            dump = subprocess.Popen(  # noqa: S603 - argv without secrets
                [settings.BRIEVIE_RESTIC_BINARY, *dump_argv],
                env=restic.restic_env(repository, password),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            processes.append(dump)
            reader = subprocess.Popen(  # noqa: S603 - fixed argv
                list(consumer),
                env=_tool_env(consumer_env),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            processes.append(reader)
        except OSError as error:
            raise BackupError("restore_failed") from error
        dump_out, dump_stderr = dump.stdout, dump.stderr
        reader_in, reader_out, reader_stderr = reader.stdin, reader.stdout, reader.stderr
        if not (dump_out and dump_stderr and reader_in and reader_out and reader_stderr):
            raise BackupError("restore_failed")  # unreachable: every stream is a pipe
        threads = [
            threading.Thread(target=_pump, args=(dump_out, reader_in), daemon=True),
            threading.Thread(target=_collect, args=(dump_stderr, dump_err), daemon=True),
            threading.Thread(target=_collect, args=(reader_stderr, consumer_err), daemon=True),
        ]
        for thread in threads:
            thread.start()
        output = reader_out.read()
        reader_code = reader.wait()
        if reader_code != 0:
            # Nothing more is wanted from the dump; never wait for all of it.
            dump.kill()
        dump_code = dump.wait()
        for thread in threads:
            thread.join()
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
        for thread in threads:
            thread.join(timeout=5)
        for process in processes:
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    with contextlib.suppress(OSError):
                        stream.close()
    if dump_code > 0:
        dump_stderr_text = b"".join(dump_err).decode(errors="replace")
        raise _failure(dump_code, restic.redact(dump_stderr_text, secrets))
    if dump_code != 0 or reader_code != 0:
        stderr = _tool_messages(b"".join(consumer_err).decode(errors="replace"), consumer[0])
        stderr = restic.redact(stderr, secrets)
        logger.warning("Restore: %s exited with %s: %s", consumer[0], reader_code, stderr)
        raise BackupError("restore_failed")
    return output


def _copy_text(field: str) -> str:
    """One field of a COPY text row, unescaped (a NULL is refused)."""
    if field == "\\N":
        raise BackupError("restore_failed")
    return _COPY_ESCAPE.sub(lambda m: _COPY_ESCAPES.get(m[1], m[1]), field)


def _first_key_row(text: str) -> tuple[UUID, bytes] | None:
    """Workspace id and wrapped key of the first row of the key table's COPY block.

    None when the table has no rows. Columns are found by name in the block's header.
    """
    lines = text.splitlines()
    index, header = next(
        (
            (number, match)
            for number, line in enumerate(lines)
            if (match := _COPY_HEADER.match(line)) is not None
        ),
        (0, None),
    )
    if header is None:
        raise BackupError("restore_failed")
    columns = [column.strip().strip('"') for column in header["columns"].split(",")]
    if index + 1 >= len(lines) or "workspace_id" not in columns or "wrapped_key" not in columns:
        raise BackupError("restore_failed")
    row = lines[index + 1]
    if row == _COPY_END:
        return None
    fields = row.split("\t")
    if len(fields) != len(columns):
        raise BackupError("restore_failed")
    workspace = _copy_text(fields[columns.index("workspace_id")])
    wrapped = _copy_text(fields[columns.index("wrapped_key")])
    if not wrapped.startswith("\\x"):
        raise BackupError("restore_failed")
    try:
        return UUID(workspace), bytes.fromhex(wrapped[2:])
    except ValueError:
        raise BackupError("restore_failed") from None


def check_master_key_against_dump(
    *,
    repository: restic.Repository,
    password: str,
    db_snapshot: restic.Snapshot,
    master_key: bytes,
) -> bool:
    """Refuse a master key that cannot unwrap the dump's first workspace key.

    The password alone does not prove the key: with a separate back-up password the
    repository opens with any master key. Returns True when the key unwrapped a workspace
    key, and False when the dump holds none: then nothing was verified, and the caller
    must not treat the key as correct.
    """
    output = _dump_through(
        repository, password, db_snapshot, PG_RESTORE_KEYS_COMMAND, _key_spellings(master_key)
    )
    row = _first_key_row(output.decode("utf-8", errors="replace"))
    if row is None:
        return False
    workspace_id, wrapped = row
    try:
        crypto.open_sealed(master_key, wrapped, aad=workspace_id.bytes)
    except crypto.DecryptionError:
        raise BackupError("wrong_master_key") from None
    return True


def parse_master_key(master_key_hex: str) -> bytes:
    """The key as typed from the recovery sheet: spaces, dashes and capitals allowed."""
    cleaned = _KEY_NOISE.sub("", master_key_hex).lower()
    if _KEY_HEX.fullmatch(cleaned) is None:
        raise BackupError("master_key_malformed")
    return bytes.fromhex(cleaned)


def _key_spellings(master_key: bytes, typed: str = "") -> list[str]:
    """The master key as it could appear in a message: hidden from every log line."""
    text = master_key.hex()
    return [value for value in (text, text.upper(), typed.strip()) if value]


def _text(data: bytes, code: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise BackupError(code) from None


def _configured_directories() -> list[Path]:
    """The documents, the authority copy and the config folder: absolute or refused."""
    return [
        safepaths.configured_path(settings.BRIEVIE_STORAGE_ROOT),
        safepaths.configured_path(settings.BRIEVIE_AUTHORITY_COPY_DIR),
        safepaths.configured_path(settings.BRIEVIE_BACKUP_CONFIG_DIR),
    ]


def _backup_mount() -> Path:
    return safepaths.configured_path(settings.BRIEVIE_BACKUP_MOUNT)


def _open_out_dir(out_dir: Path) -> tuple[int, int | None]:
    """A descriptor of `out_dir`, made (0700) when it does not exist, and of its parent
    when this call made it (for the roll-back); refused unless new or empty."""
    expected = safepaths.identity(out_dir)
    if expected is not None:
        descriptor = safepaths.open_dir_nofollow(out_dir, expect=expected)
        with os.scandir(descriptor) as entries:
            empty = next(iter(entries), None) is None
        if not empty:
            os.close(descriptor)
            raise BackupError("out_dir_not_empty")
        return descriptor, None
    parent = safepaths.open_dir_nofollow(out_dir.parent)
    try:
        os.mkdir(out_dir.name, 0o700, dir_fd=parent)
        descriptor = os.open(
            out_dir.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent
        )
    except BaseException:
        os.close(parent)
        raise
    return descriptor, parent


def _write_out(out_dir: Path, files: dict[str, str], owner: tuple[int, int] | None) -> None:
    """Write every file (0600) or none into a new or empty folder.

    Refuses (`unsafe_path`) a folder that is `/`, a home directory or above one, is
    reached through a link, or is, contains or lies inside a configured directory, a
    production directory or the back-up mount; and (`out_dir_not_empty`) a folder
    that holds anything. Files are created relative to the folder's descriptor and
    never replace anything, so the roll-back of a failure removes only files this call
    created (and the folder, when it made it). A folder this call creates (0700) is
    handed to `owner` as well, so the host user can open it.
    """
    avoid = [*_configured_directories(), *safepaths.PRODUCTION_VOLUMES, _backup_mount()]
    safepaths.require_out_dir(out_dir, avoid=avoid)
    names = [safepaths.require_plain_name(name) for name in files]
    try:
        descriptor, parent = _open_out_dir(out_dir)
    except OSError as error:
        raise BackupError("restore_failed") from error
    created: list[str] = []
    try:
        for name in names:
            handle = safepaths.write_new_at(descriptor, name, files[name].encode("utf-8"))
            created.append(name)
            try:
                if owner is not None:
                    os.fchown(handle, *owner)
            finally:
                os.close(handle)
        if parent is not None and owner is not None:
            os.fchown(descriptor, *owner)
    except BaseException as error:
        for name in created:
            with contextlib.suppress(OSError):
                os.unlink(name, dir_fd=descriptor)
        if parent is not None:
            with contextlib.suppress(OSError):
                os.rmdir(out_dir.name, dir_fd=parent)
        if isinstance(error, OSError):
            raise BackupError("restore_failed") from error
        raise
    finally:
        os.close(descriptor)
        if parent is not None:
            os.close(parent)


@dataclass(frozen=True)
class Fetched:
    snapshots: RunSnapshots
    dropped_keys: tuple[str, ...]  # host keys of the back-up's .env that were left out

    @property
    def run_id(self) -> UUID:
        return self.snapshots.run_id


def fetch(
    *,
    run: str | None,
    master_key_hex: str,
    separate_password: str | None,
    backup_dir_host: str | None,
    out_dir: Path,
    out_owner: tuple[int, int] | None,
    accept_unverified_key: bool = False,
) -> Fetched:
    """Open the back-up, find the run, refuse what cannot be restored, then write.

    Writes `out_dir/manifest.json` and `out_dir/env` (the restored deploy/.env), and
    nothing at all when any check fails. The password is the separate one when given,
    else the one derived from the master key. The output folder is judged first.

    A derived password that opens the back-up proves the key. A separate one does not:
    then the key must unwrap a workspace key of the dump, and a dump without one is
    refused (`master_key_unverified`) unless the user confirmed the key another way
    (`accept_unverified_key`, after typing it twice). A key that does not fit is
    refused whatever was confirmed.
    """
    avoid = [*_configured_directories(), *safepaths.PRODUCTION_VOLUMES, _backup_mount()]
    safepaths.require_out_dir(out_dir, avoid=avoid)
    master_key = parse_master_key(master_key_hex)
    hidden = _key_spellings(master_key, master_key_hex)
    password = separate_password or crypto.derive_backup_password(master_key)
    repository = destination.configured_repository()
    found = find_run(repository, password, run, extra_secrets=hidden)

    config_dir = safepaths.configured_path(settings.BRIEVIE_BACKUP_CONFIG_DIR)
    manifest_argv = restic.dump_argv(
        found.files.id, str(config_dir / MANIFEST_NAME), no_lock=reads_without_lock(repository)
    )
    manifest_out = _restic_output(repository, password, manifest_argv, hidden)
    manifest_text = _text(manifest_out, "manifest_unreadable")
    manifest = manifest_from_json(manifest_text)
    if manifest.run_id != found.run_id:
        raise BackupError("manifest_unreadable")
    if unknown_migrations(manifest):
        raise BackupError("newer_backup")
    env_argv = restic.dump_argv(
        found.files.id, str(config_dir / ENV_COPY_NAME), no_lock=reads_without_lock(repository)
    )
    env_copy = _text(_restic_output(repository, password, env_argv, hidden), "restore_failed")
    verified = check_master_key_against_dump(
        repository=repository, password=password, db_snapshot=found.db, master_key=master_key
    )
    if not verified and separate_password and not accept_unverified_key:
        raise BackupError("master_key_unverified")
    env = restored_env(
        env_copy,
        master_key_hex=master_key.hex(),
        backup_password=password,
        backup_dir_host=backup_dir_host,
    )
    _write_out(out_dir, {MANIFEST_NAME: manifest_text, ENV_COPY_NAME: env.text}, out_owner)
    return Fetched(snapshots=found, dropped_keys=env.dropped)


# --- part 2: the database and the files ------------------------------------------------


def suspend_restored_grants(conn: psycopg.Connection[TupleRow]) -> int:
    """Pause every open grant to post the dump brought back (spec 2026-12-09 B13, plan
    Task 17), on `conn`, in the caller's transaction; returns how many.

    A restored back-up may hold a grant that was ended or removed since: none gives sight
    again until the person confirms it. Per workspace as the system, so it works for the
    superuser of a restore and for the table's owner alike. Sets only the pause and
    `suspension_recorded = false`: the audit row and the notices are written afterwards by
    the bookkeeping job (only `record()` writes audit rows, ruling P4). A dump without the
    table (a Brievie before grants) pauses nothing.
    """
    present = conn.execute(visibility_sql.GRANT_TABLE_PRESENT).fetchone()
    if present is None or not present[0]:
        return 0
    suspended = 0
    for (workspace_id,) in conn.execute(visibility_sql.GRANT_WORKSPACES).fetchall():
        conn.execute(RAW_CONTEXT_SQL, raw_system_context_params(workspace_id))
        suspended += conn.execute(visibility_sql.SUSPEND_OPEN_GRANTS, [workspace_id]).rowcount
    return suspended


def close_interrupted_runs(conninfo: str) -> int:
    """Close the runs the dump brought back as open, settle its queue and pause every open
    grant to post; returns how many runs were closed.

    Done straight after pg_restore, before any service starts, in one transaction: the
    keeper would otherwise resume a restored `running` run, and the dump's own
    `run_backup` job (`doing`, holding the lock `backup`) would keep every new back-up
    job from being fetched until the stalled-job retry (`apps.backup.queue`). A grant
    brought back open would give sight that may have ended since (B13).
    """
    try:
        with psycopg.connect(conninfo) as conn:
            cursor = conn.execute(
                "UPDATE backup_backuprun"
                " SET status = 'interrupted', reason_code = 'interrupted_by_restore',"
                " reason = %s, finished_at = %s, updated_at = %s"
                " WHERE status IN ('queued', 'running')",
                [stored(REASONS["interrupted_by_restore"]), timezone.now(), timezone.now()],
            )
            closed = cursor.rowcount
            settled = settle_restored_queue(conn)
            paused = suspend_restored_grants(conn)
            # Last, in the same transaction: only a database whose grants are paused may
            # start again (`prepare.judge`, review of PR #130, I2).
            freeze.clear_restoring(conn)
            logger.info(
                "Restore: %s runs closed; queue: %s back-up jobs failed, %s jobs requeued;"
                " %s grants to post paused",
                closed,
                settled.failed,
                settled.requeued,
                paused,
            )
            return closed
    except psycopg.Error:
        raise BackupError("restore_failed") from None


def mark_restoring(conninfo: str) -> None:
    """Before anything is loaded, as the superuser: until `close_interrupted_runs` paused
    every grant the dump brings back, no start serves this database (`freeze.RESTORING`,
    review of PR #130, I2)."""
    try:
        with psycopg.connect(conninfo, autocommit=True) as conn:
            freeze.mark_restoring(conn)
    except psycopg.Error:
        raise BackupError("restore_failed") from None


def restore_database(*, run: str | None, dbname: str = "brievie") -> int:
    """Load the run's dump into the empty database `dbname`; returns the runs closed.

    `restic dump | pg_restore` as the superuser, under the back-up lock of `dbname`
    (held on a connection of its own: the default connection's database is the one
    being replaced). The dump is never on disk. The database carries the mark of a restore
    that did not finish (`freeze.RESTORING`) from before the load until the grants are
    paused.
    """
    repository = destination.configured_repository()
    password = destination.backup_password()
    found = find_run(repository, password, run)
    conninfo = superuser_conninfo(dbname=dbname)
    with database_lock(conninfo):
        mark_restoring(conninfo)
        _dump_through(
            repository,
            password,
            found.db,
            [*PG_RESTORE_COMMAND, f"--dbname={dbname}"],
            consumer_env=libpq_env(conninfo),
        )
        return close_interrupted_runs(conninfo)


def _judge(directory: Path) -> Path:
    """`directory` when it is one of the three configured directories, on the fixed list
    (or in the test root), with no glob and no overlap with the others or the mount."""
    directories = _configured_directories()
    others = [other for other in directories if other != directory]
    return safepaths.require_emptiable(
        directory, allowed=directories, avoid=[*others, _backup_mount()]
    )


def _judged_directories() -> list[Path]:
    """The three restored directories, each judged (`_judge`) before anything else."""
    return [_judge(directory) for directory in _configured_directories()]


def _backup_disk_identities() -> set[tuple[int, int]]:
    """The identity of the back-up mount: when BRIEVIE_BACKUP_DIR is (a folder in) a data
    volume's host path, the same directory also appears inside that volume."""
    found = safepaths.identity(_backup_mount())
    return set() if found is None else {found}


def _empty(directory: Path) -> None:
    """Remove what is in `directory` (a volume's mount point stays); links are not followed.

    Refuses anything but one of the three configured directories on the fixed list,
    whoever calls it. The directory is opened component by component without
    following a link, checked to be the one judged, and emptied through descriptors.
    """
    _judge(directory)
    expected = safepaths.identity(directory)
    if expected is None:
        return
    # The installation id stays: it belongs to this machine, not to any back-up.
    config = _configured_directories()[2]
    keep = frozenset({INSTALLATION_ID_NAME}) if directory == config else frozenset()
    descriptor = safepaths.open_dir_nofollow(directory, expect=expected)
    try:
        safepaths.require_not_holding(descriptor, _backup_disk_identities())
        safepaths.empty_dir(descriptor, keep=keep)
    finally:
        os.close(descriptor)


def _check_target(directory: Path) -> None:
    """Refuse (`restore_target_unsafe`) a target that holds anything but directories and
    regular files with one name; a missing target is fine (restic makes it)."""
    _judge(directory)
    expected = safepaths.identity(directory)
    if expected is None:
        return
    descriptor = safepaths.open_dir_nofollow(directory, expect=expected)
    try:
        safepaths.require_not_holding(descriptor, _backup_disk_identities())
        safepaths.check_tree(descriptor)
    finally:
        os.close(descriptor)


def _clean_restored(directory: Path, fixed: Path | None) -> int:
    """After restic: remove what is no regular file or directory, clear setuid bits and,
    with `fixed` (the production path `directory` stands for; only as root), hand the tree
    to its owner (`ownership.owner_of`). In the two-container form the tree also gets the
    rule's modes, root directory last: a back-up of the old form holds `0600` pages, which
    the worker could not read. Returns how many entries were removed."""
    _judge(directory)
    expected = safepaths.identity(directory)
    if expected is None:
        return 0
    layout = str(settings.BRIEVIE_LAYOUT)
    owner = None if fixed is None else ownership.owner_of(fixed, layout)
    descriptor = safepaths.open_dir_nofollow(directory, expect=expected)
    try:
        cleaned = safepaths.clean_tree(descriptor, owner=owner)
        if fixed is not None and supervised(layout):
            ownership.settle_open(descriptor, ownership.rule_for(fixed))
    finally:
        os.close(descriptor)
    return cleaned.removed


def _place_authority(source: Path, target: Path) -> bool:
    """Make `target` an exact copy of the restored authority, root-owned, 0700/0600.

    Returns False, and leaves Caddy's own pki alone, when the back-up has no authority
    (a public certificate). Caddy's leaf certificates are removed, so it issues new ones
    from the restored authority. Every refusal comes before anything is changed. The
    source files are read without following a link, must be regular and small; the
    target and the leaf directory are worked on through descriptors only. Only the chain
    `caddy/pki/authorities/local` below Caddy's volume is ever made (`caddy_not_ready`
    when the volume itself is missing); the leaf directory is never made.
    """
    target = safepaths.require_caddy_authority_dir(target)
    leaf = safepaths.leaf_dir(target)
    # The source is read only, but it is opened: it must be the configured authority copy.
    safepaths.require_emptiable(
        source,
        allowed=[_configured_directories()[1]],
        fixed=[safepaths.AUTHORITY_COPY],
    )
    try:
        source_fd = safepaths.open_dir_nofollow(source)
    except FileNotFoundError:
        return False  # nothing restored there: the back-up has no authority
    try:
        contents = {
            name: data
            for name in _AUTHORITY_FILES
            if (data := safepaths.read_regular_at(source_fd, name, limit=_AUTHORITY_LIMIT))
            is not None
        }
    finally:
        os.close(source_fd)
    if AUTHORITY_FILE not in contents:
        return False
    # On a fresh machine Caddy has not started yet (it must not: it would make an
    # authority of its own), so only its volume exists. Exactly the chain
    # caddy/pki/authorities/local is made below it (0700, each through its parent's
    # descriptor, no link followed); a missing volume is refused.
    volume = target.parents[3]
    expected = safepaths.identity(volume)
    if expected is None:
        raise BackupError("caddy_not_ready")
    volume_fd = safepaths.open_dir_nofollow(volume, expect=expected)
    try:
        target_fd = safepaths.open_subdirs(volume_fd, safepaths.CADDY_AUTHORITY_TAIL, create=0o700)
    finally:
        os.close(volume_fd)
    try:
        os.fchown(target_fd, 0, 0)
        os.fchmod(target_fd, 0o700)
        with os.scandir(target_fd) as entries:
            stale = [
                entry.name
                for entry in entries
                if entry.name not in contents and not entry.is_dir(follow_symlinks=False)
            ]
        for name in stale:
            os.unlink(name, dir_fd=target_fd)
        for name, data in contents.items():
            temporary = f".{name}.tmp"
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=target_fd)
            handle = safepaths.write_new_at(target_fd, temporary, data)
            try:
                os.fchown(handle, 0, 0)
            finally:
                os.close(handle)
            os.replace(temporary, name, src_dir_fd=target_fd, dst_dir_fd=target_fd)
    finally:
        os.close(target_fd)
    _remove_leaf(leaf)
    return True


def settle_caddy_volume(target: Path) -> None:
    """In the two-container form, as root: Caddy's volume (the one holding `target`) walked
    whole and given to Caddy by its rule in `ownership.PLAN`, root directory last.

    `_place_authority` makes the chain as root (in the old form Caddy is root); here Caddy is
    10005 and the volume's root already looks right, so the ownership step of the next start
    would skip it. Done before the restore says it succeeded, so an interrupted one-off leaves
    nothing for a start to miss."""
    if not supervised(str(settings.BRIEVIE_LAYOUT)):
        return
    volume = safepaths.require_caddy_authority_dir(target).parents[3]
    expected = safepaths.identity(volume)
    if expected is None:
        return
    descriptor = safepaths.open_dir_nofollow(volume, expect=expected)
    try:
        ownership.settle_open(descriptor, ownership.rule_for(ownership.CADDY_DATA))
    finally:
        os.close(descriptor)


def _remove_leaf(leaf: Path) -> None:
    """Remove Caddy's leaf directory `<caddy>/certificates/local` through descriptors."""
    certificates = leaf.parent
    try:
        parent = safepaths.open_dir_nofollow(certificates)
    except FileNotFoundError:
        return
    try:
        safepaths.remove_tree_at(parent, leaf.name)
    except FileNotFoundError:
        pass
    finally:
        os.close(parent)


@dataclass(frozen=True)
class FilesRestored:
    authority_placed: bool  # False: the back-up has none; Caddy keeps its own
    removed: int  # links and special files removed after the restore


def restore_files(
    *, run: str | None, authority_target: Path, clear_documents: bool
) -> FilesRestored:
    """Put the run's files back, then Caddy's authority (before Caddy starts).

    The three directories are judged first, before any restic call, with or without
    `clear_documents`: on the fixed list, no glob, no overlap with each other or the
    back-up mount. restic restores exactly those three at their own paths.
    `clear_documents` (a restore with --replace) first empties them, so no page,
    authority or manifest of the replaced installation stays behind or is taken for the
    back-up's. Afterwards the three trees are cleaned (`safepaths.clean_tree`): only
    regular files and directories stay, without setuid bits, owned by uid 10001 when
    this runs as root (`ownership.owner_of`: in the two-container form each directory's
    own owner and modes).
    """
    directories = _judged_directories()
    safepaths.require_caddy_authority_dir(authority_target)
    repository = destination.configured_repository()
    password = destination.backup_password()
    found = find_run(repository, password, run)
    authority_copy = directories[1]
    settle = os.geteuid() == 0
    with backup_lock():
        if clear_documents:
            try:
                for directory in directories:
                    _empty(directory)
            except OSError:
                raise BackupError("documents_incomplete") from None
        # Whatever restic does with what is already there: a link, a special file or a
        # hard link in a target is refused before restic writes anything.
        for directory in directories:
            _check_target(directory)
        argv = restic.restore_argv(
            found.files.id, "/", restore_includes(), no_lock=reads_without_lock(repository)
        )
        try:
            _restic_output(
                repository,
                password,
                argv,
                tolerated=lambda stderr: only_read_only_parents(stderr, directories),
            )
        except BackupError as error:
            # Also after a failed restore, whatever it left behind is cleaned up; a
            # failing clean-up never hides restic's own error.
            try:
                _clean_all(directories, settle=settle)
            except (OSError, BackupError) as cleaning:
                logger.warning(
                    "Restore: the clean-up after a failed restore failed: %s",
                    type(cleaning).__name__,
                )
            if clear_documents:
                raise BackupError("documents_incomplete") from error
            raise
        try:
            removed = _clean_all(directories, settle=settle)
            placed = _place_authority(authority_copy, authority_target)
            if placed and settle:
                settle_caddy_volume(authority_target)
        except OSError:
            raise BackupError("restore_failed") from None
    return FilesRestored(authority_placed=placed, removed=removed)


def restore_includes() -> list[str]:
    """What restic restores: the documents, the authority copy, and of the config folder
    only its manifest and .env copy (never an installation id an older back-up holds)."""
    documents, authority, config = _configured_directories()
    return [
        str(documents),
        str(authority),
        str(config / MANIFEST_NAME),
        str(config / ENV_COPY_NAME),
    ]


def _clean_all(directories: list[Path], *, settle: bool) -> int:
    return sum(
        _clean_restored(directory, fixed if settle else None)
        for directory, fixed in zip(directories, _FIXED_DIRECTORIES, strict=True)
    )
