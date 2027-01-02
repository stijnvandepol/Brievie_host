from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils.translation import gettext as _

from apps.backup import safepaths, services
from apps.backup.errors import BackupError


class Command(BaseCommand):
    help = "Prepare the back-up destination for the first time (runs in a one-off container)."

    # ./brievie starts this in a new container (run --no-deps), PostgreSQL may be down:
    # no system checks, they read database features (GeneratedField).
    requires_system_checks: list[str] = []  # noqa: RUF012 - Django's own attribute

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--allow-same-disk",
            action="store_true",
            help="Allow the back-up on the same disk as the documents.",
        )
        parser.add_argument(
            "--new-disk",
            action="store_true",
            help=(
                "Prepare an empty folder although a destination was prepared here before "
                "(a new disk; otherwise connect the old one)."
            ),
        )
        parser.add_argument(
            "--update-fallback",
            action="store_true",
            help=(
                "Prepare the Docker volume update-backup, which ./brievie mounts at /backup "
                "for this call: an update's emergency back-up on a server without a "
                "destination (same disk by design)."
            ),
        )

    def handle(self, *args: object, **options: object) -> None:
        try:
            safepaths.require_container()
        except BackupError as error:
            raise CommandError(error.message, returncode=1) from error
        try:
            services.initialise_destination(
                allow_same_disk=bool(options["allow_same_disk"]),
                fallback=bool(options["update_fallback"]),
                new_disk=bool(options["new_disk"]),
                record_run=True,
            )
        except BackupError as error:
            raise CommandError(error.message) from error
        self.stdout.write(_("De back-up is ingesteld."))
