import contextlib
import sys
from typing import cast

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser
from django.utils.translation import gettext as _

from apps.backup.errors import BackupError
from apps.installer import prepare, runtime
from apps.installer.state import FAILED, StateFile


class Command(BaseCommand):
    help = (
        "The start of a compose install (the `init` service): roles and database, the version "
        "gate, the freeze, the emergency back-up, migrations and the record of the version. "
        "Exit 0: ready; 1: refused or failed (the sentence says what). The two-container "
        "form runs it in phases (--phase): check and migrate as init, backup as the keeper; "
        "--thaw (with check) lifts the freeze after a failed back-up."
    )

    # Runs before the database is judged: the system checks would open it.
    requires_system_checks: list[str] = []  # noqa: RUF012 - Django's own attribute

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--phase", choices=prepare.PHASES, default=None)
        parser.add_argument("--thaw", action="store_true")

    def handle(self, *args: object, **options: object) -> None:
        phase = cast("prepare.Phase | None", options.get("phase"))
        thaw = bool(options.get("thaw"))
        if thaw and phase != "check":
            self.stderr.write(_("--thaw hoort bij --phase check."))
            sys.exit(1)
        # The keeper's phase has no owner password: it writes only its own back-up's rows.
        if phase != "backup" and (
            settings.DATABASE_OWNER is None
            or settings.DATABASES["default"] is not settings.DATABASE_OWNER
        ):
            self.stderr.write(
                _("prepare_server draait als schema-eigenaar (BRIEVIE_DB_ROLE=owner).")
            )
            sys.exit(1)
        state = StateFile()
        try:
            deps = runtime.build_deps(
                runtime.own_environ(), self.stdout.write, self.stderr.write, phase=phase
            )
            if phase is None:
                code = prepare.run(deps)
            elif thaw:
                code = prepare.thaw_after_backup(deps)
            else:
                code = prepare.run_phase(phase, deps, state)
        except (runtime.ConfigurationError, BackupError) as error:
            self.stderr.write(str(error.message if isinstance(error, BackupError) else error))
            self._failed(state, phase, thaw)
            code = 1
        except Exception:
            self._failed(state, phase, thaw)
            raise
        if code:
            sys.exit(code)

    @staticmethod
    def _failed(state: StateFile, phase: "prepare.Phase | None", thaw: bool) -> None:
        """`init`'s phases leave a word for the health check; the keeper cannot write the
        state (entry writes `failed:backup`)."""
        if phase in ("check", "migrate") and not thaw:
            with contextlib.suppress(OSError):
                state.write(f"{FAILED}{phase}")
