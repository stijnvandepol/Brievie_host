"""The real `Deps` of `prepare_server`: Django, the settings and the container's files."""

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from uuid import UUID

import psycopg
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.utils.translation import gettext as _

from apps.backup import destination, safepaths
from apps.backup import services as backup_services
from apps.backup.destination import destination_kind
from apps.backup.envcopy import store_env_copy
from apps.backup.errors import BackupError
from apps.backup.models import BackupRun
from apps.common import secrets as secret_files
from apps.common.layout import ONE, supervised
from apps.common.version import server_version
from apps.installer import admin_flags, freeze
from apps.installer.autoinit import should_auto_init
from apps.installer.database import Connect, Connection, Names, Passwords
from apps.installer.prepare import BackupResult, Deps, MigrateError, Phase
from apps.installer.settings_copy import settings_copy_text
from apps.updates import gate, services
from apps.updates.release import ReleaseError, Version, parse_release


class ConfigurationError(Exception):
    """The container is not set up as `init` needs; the text is a Dutch sentence."""


# How long the check phase waits for PostgreSQL (the two-container form's first start:
# PostgreSQL restarts until `entry` wrote its password).
DATABASE_WAIT = 120.0


def settings_copy_store(layout: str, environ: Mapping[str, str]) -> Callable[[], None]:
    """How `prepare_server` stores the settings copy. In the two-container form `entry`
    wrote it as root for the keeper before any service started; `init`'s uid may not write
    the keeper's back-up config."""
    if supervised(layout):
        return lambda: None
    return lambda: store_env_copy(settings_copy_text(environ))


def release_file() -> Path:
    base = Path(settings.BASE_DIR)
    for candidate in (base / "release.json", base.parent / "deploy" / "release.json"):
        if candidate.is_file():
            return candidate
    raise ConfigurationError(_("Het bestand release.json ontbreekt in dit image."))


def _superuser_connect() -> Connect:
    account = settings.DATABASE_SUPERUSER
    if account is None:
        raise ConfigurationError(_("DATABASE_SUPERUSER_URL ontbreekt: dit is geen compose-start."))

    def connect(dbname: str) -> Connection:
        return psycopg.connect(
            dbname=dbname,
            user=str(account["USER"]),
            password=str(account["PASSWORD"]),
            host=str(account["HOST"]),
            port=str(account["PORT"]),
            autocommit=True,
            # The freeze does not apply to this session (apps.installer.freeze).
            options="-c default_transaction_read_only=off",
        )

    return connect


def _passwords(environ: Mapping[str, str]) -> Passwords | None:
    """The roles' passwords; None in form `one`, where the roles have none (S 5.6)."""
    if gate.layout_of(environ.get("BRIEVIE_LAYOUT", "")) == "one":
        return None
    try:
        found = {
            name: secret_files.read_secret(name, environ)
            for name in (
                "DATABASE_OWNER_PASSWORD",
                "DATABASE_PASSWORD",
                "DATABASE_BACKUP_PASSWORD",
            )
        }
    except secret_files.SecretFileError as error:
        raise ConfigurationError(
            _("Een wachtwoordbestand kan niet worden gebruikt (%(code)s).") % {"code": error.code}
        ) from None
    if not all(found.values()):
        raise ConfigurationError(_("De wachtwoorden van de database ontbreken."))
    return Passwords(
        owner=found["DATABASE_OWNER_PASSWORD"],
        app=found["DATABASE_PASSWORD"],
        backup=found["DATABASE_BACKUP_PASSWORD"],
    )


def _migrate() -> None:
    def pending() -> int:
        executor = MigrationExecutor(connection)
        return len(executor.migration_plan(executor.loader.graph.leaf_nodes()))

    before = pending()
    try:
        call_command("migrate", interactive=False, verbosity=0)
        call_command("createcachetable", verbosity=0)
    except Exception:  # noqa: BLE001 - a failing migration may raise anything; only the fact counts
        connection.close()
        raise MigrateError(applied_any=pending() < before) from None


def backup_for(layout: str) -> Callable[[str], BackupResult]:
    """The emergency back-up of an update, in this process. Without a destination of the
    user's it goes to the volume `update-backup`, prepared now: mounted at /backup in the
    nine-service form's container, at /update-backup in the two-container form (where
    /backup is the user's folder or nothing)."""

    def backup(label: str) -> BackupResult:
        try:
            if destination_kind() == "":
                settings.BRIEVIE_BACKUP_DIR_SET = True
                if supervised(layout):
                    settings.BRIEVIE_BACKUP_MOUNT = str(safepaths.UPDATE_BACKUP_MOUNT)
                try:
                    backup_services.initialise_destination(allow_same_disk=True, fallback=True)
                except BackupError as error:
                    if error.code != "already_initialised":
                        # Not the user's /backup: the sentence of that one would mislead.
                        code = error.code
                        if code == "destination_not_ready":
                            code = "update_backup_unavailable"
                        return BackupResult(ok=False, reason=code)
                run = backup_services.run_update_fallback(label=label)
            else:
                run = backup_services.run_update_safety(label=label)
        except BackupError as error:
            return BackupResult(ok=False, reason=error.code)
        ok = run.status == BackupRun.Status.SUCCEEDED
        return BackupResult(ok=ok, run_id=run.id, reason="" if ok else run.reason_code)

    return backup


def _no_backup(label: str) -> BackupResult:
    """`init`'s phases: it has no restic password and may not write the back-up folder."""
    return BackupResult(ok=False)


def _no_superuser(dbname: str) -> Connection:
    """The keeper's phase: it has no superuser password and never needs one."""
    raise ConfigurationError(_("Deze stap heeft geen beheerder van de database."))


def _session_migrating() -> bool:
    """The migrating mark as the keeper's own session sees it (`freeze.SESSION_MIGRATING`)."""
    with connection.cursor() as cursor:
        cursor.execute(freeze.SESSION_MIGRATING)
        row = cursor.fetchone()
    return bool(row) and str(row[0] or "").strip().lower() == "on"


def _auto_init() -> str:
    """The back-up folder, prepared once when it is safe (apps.installer.autoinit): only
    while no back-up destination was ever prepared here (0.9.8). A ready folder is recorded
    as prepared (installs prepared before 0.9.8 have no record yet)."""
    backup_services.keep_older_evidence()
    if not settings.BRIEVIE_BACKUP_AUTO_INIT:
        return ""
    try:
        kind = destination_kind()
    except BackupError:
        return ""
    if kind != "folder":
        return ""
    if destination.folder_is_ready():
        if not backup_services.prepared_is_recorded():
            backup_services.remember_prepared()
        return ""
    mount = Path(settings.BRIEVIE_BACKUP_MOUNT)
    if not should_auto_init(enabled=True, kind=kind, mount=mount):
        return ""
    if backup_services.ever_prepared():
        # No command here (review of PR #180, K-1): after a stopped update only the
        # `run --rm` form works, on a normal start the `exec` form. The line that follows (the
        # update's failure, or the start block) names the one that works then.
        return _(
            "De back-upmap /backup is leeg, maar hier was eerder al een back-upmap gekoppeld. "
            "Brievie zet deze lege map niet vanzelf klaar: misschien is de back-upschijf niet "
            "aangesloten. Er is niets in de map geschreven, en er komen geen back-ups tot de "
            "goede map er weer is. Sluit de schijf aan en herstart Brievie. Is het een nieuwe, "
            "lege schijf, of zette Brievie de map nooit klaar? Verderop in het log staat wat "
            "je dan typt (backup_init --new-disk)."
        )
    try:
        backup_services.initialise_destination(allow_same_disk=False)
    except BackupError as error:
        if error.code == "already_initialised":
            return ""
        return _("De back-upmap is niet vanzelf klaargezet: %(reason)s") % {"reason": error.message}
    return _("De back-upmap is klaargezet voor de back-ups.")


def _verify_backup(run_id: UUID | None) -> bool:
    """restic's check of the repository the back-up went to (a subset of its data is read
    back), as a run of its own next to the back-up's."""
    made = BackupRun.objects.filter(id=run_id).first() if run_id else None
    if made is None:
        return False
    check = BackupRun.objects.create(
        kind=BackupRun.Kind.CHECK,
        requested_by=backup_services.UPDATE_SAFETY,
        destination_kind=made.destination_kind,
    )
    backup_services.perform_run(check.id)
    check.refresh_from_db()
    return check.status == BackupRun.Status.SUCCEEDED


def _earlier_backup(label: str) -> UUID | None:
    run = (
        BackupRun.objects.filter(
            label=label,
            requested_by=backup_services.UPDATE_SAFETY,
            status=BackupRun.Status.SUCCEEDED,
        )
        .order_by("-created_at")
        .first()
    )
    return run.id if run else None


def _record(installed: Version | None, image: Version, run_id: UUID | None) -> None:
    services.set_installed_version(image)
    if installed is not None and installed != image:
        services.record_update(
            from_version=str(installed), to_version=str(image), backup_run_id=run_id
        )


def _preflight() -> tuple[int, int]:
    result = services.preflight()
    return result.free_bytes, result.needed_bytes


def build_deps(
    environ: Mapping[str, str],
    say: Callable[[str], None],
    complain: Callable[[str], None],
    *,
    phase: Phase | None = None,
) -> Deps:
    """The real `Deps`. `phase` (the two-container form): `check` and `migrate` run as
    `init` (the superuser and the database passwords, no back-up); `backup` runs as the
    keeper (no superuser, no owner password: its own session and the back-up)."""
    try:
        release = parse_release(release_file().read_text("utf-8"))
        adopt_text = environ.get("BRIEVIE_ADOPT_VERSION", "").strip()
        adopt = Version.parse(adopt_text) if adopt_text else None
    except (ReleaseError, OSError):
        raise ConfigurationError(_("De versiegegevens van dit image kloppen niet.")) from None
    revision_text = environ.get("BRIEVIE_COMPOSE_REVISION", "")
    revision = int(revision_text) if revision_text.isdigit() else 0
    # The image says which form it is (deploy/Dockerfile.brievie sets "one"); the backend
    # image of the nine services sets nothing.
    layout = gate.layout_of(environ.get("BRIEVIE_LAYOUT", ""))
    loader = MigrationLoader(None, ignore_no_migrations=True)
    own = frozenset(
        config.label for config in apps.get_app_configs() if config.name.startswith("apps.")
    )
    keeper = phase == "backup"
    in_init = phase in ("check", "migrate")
    return Deps(
        connect=_no_superuser if keeper else _superuser_connect(),
        names=Names(),
        passwords=Passwords(owner="", app="", backup="") if keeper else _passwords(environ),
        image=Version.parse(server_version()),
        release=release,
        compose_revision=revision,
        accepted_revisions=gate.accepted_for(layout),
        adopt_version=adopt,
        hostname=environ.get("BRIEVIE_HOSTNAME", ""),
        known_migrations=frozenset(loader.disk_migrations),
        own_apps=own,
        auto_init=(lambda: "") if in_init else _auto_init,
        migrate=_migrate,
        backup=_no_backup if in_init else backup_for(layout),
        verify_backup=_verify_backup,
        earlier_backup=_earlier_backup,
        record=_record,
        store_settings_copy=settings_copy_store(layout, environ),
        preflight=_preflight,
        say=say,
        complain=complain,
        layout=layout,
        migrating_mark=_session_migrating if keeper else None,
        database_wait=DATABASE_WAIT if phase == "check" else 0.0,
        facts_path=admin_flags.FACTS_PATH if phase == "check" and layout == ONE else None,
    )


def own_environ() -> Mapping[str, str]:
    return os.environ
