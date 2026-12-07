"""The commands that run outside the running server need no database for their checks.

The `./brievie` wrapper started them in a new container (0.6.0); the one-container image
runs some of them in a one-off while PostgreSQL is down on purpose (restore). Django's
system checks read database features for some fields (`GeneratedField` asks the server
version), so a command that runs them would stop with a connection error before doing its
work.
"""

import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
# The commands the wrapper started in a new container, kept as a list now it is gone.
OFFLINE = (
    "backup_init",
    "backup_status",
    "derive_backup_password",
    "recovery_sheet",
    "restore_check",
    "restore_database",
    "restore_fetch",
    "restore_files",
    "sweep_storage",
    "update_backup",
    "update_plan",
    "update_preflight",
    "verify_restore",
)
# A port nobody listens on: any connection attempt is refused at once.
CLOSED_DATABASE = "postgres://nobody:nothing@127.0.0.1:1/nothing"

# Runs each command's own check step exactly as BaseCommand.execute does.
_CHECK_SCRIPT = """
import sys
import django
django.setup()
from django.core.management import get_commands, load_command_class
commands = get_commands()
for name in sys.argv[1:]:
    command = load_command_class(commands[name], name)
    if command.requires_system_checks:
        command.check(**command.get_check_kwargs({}))
    print("ok", name)
"""


def test_the_list_names_real_commands() -> None:
    for name in ("restore_check", "restore_fetch", "update_preflight"):
        assert name in OFFLINE
        assert list(BACKEND.glob(f"apps/*/management/commands/{name}.py")), name
    assert "backup" not in OFFLINE  # runs with exec in the keeper


def test_their_checks_need_no_database() -> None:
    names = sorted(OFFLINE)
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "brievie.settings",
        "DATABASE_URL": CLOSED_DATABASE,
        "BRIEVIE_DB_ROLE": "app",
    }
    result = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", _CHECK_SCRIPT, *names],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    assert result.stdout.split() == [word for name in names for word in ("ok", name)]
