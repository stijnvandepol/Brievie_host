"""Restore a back-up on a compose install, in the admin container (no wrapper, no terminal
on the host beyond one `docker compose run`).

The wrapper's `./brievie restore` stops the services itself; a container has no way to
stop its neighbours, so here the person stops them first and this refuses while any of them
still holds a database session. The steps are those of the wrapper: open the back-up with
the master key of this installation (put the sheet's key in the vault first when this is a
new machine), check the run is complete, make an empty database, load the dump, put the
documents and the certificate authority back, give the data this installation's id, and
check the result against the back-up's manifest.

`run` takes its steps as a `Steps` value, so every refusal and the order are tested without
a database; `apps.installer.restore_runtime` builds the real ones.
"""

import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from django.utils.translation import gettext as _

from apps.backup import safepaths
from apps.common.layout import supervised

STAGING = Path("/out")
# The two files a restore writes to its staging folder (apps.backup.restore.fetch); they hold
# the master key and are removed as soon as they are not needed.
STAGING_FILES = ("env", "manifest.json")
ADMIN = "docker compose --profile admin run --rm admin python manage.py"
COMMAND = f"{ADMIN} restore_install"
STOP_COMMAND = "docker compose stop api worker intake keeper caddy"
START_COMMAND = "docker compose up -d"
# The two-container form (spec S 7.6): one service; the one-off runs in the same image
# (`entry` with a command, apps.installer.oneoff). `up -d`, not `start`: on a new machine
# there is no container yet, and on the way back `start` would run the failed version again.
LAYOUT_TWO = "two"
STOP_COMMAND_TWO = "docker compose stop brievie"
COMMAND_TWO = "docker compose run --rm"
START_COMMAND_TWO = "docker compose up -d"
UPDATE_BACKUP = "update-backup"
# One container S 6.3, S 8.3: the claim line out of the volume's postgresql.conf, so the
# official image of an older file starts on it again (a one-off with the lock held).
RELEASE_COMMAND = f"{COMMAND_TWO} brievie database --release"


def staging(layout: str) -> Path:
    """Where a restore stages the back-up's settings: `/out` (a tmpfs of the old `admin`
    service), or the one-off container's own tmpfs in the two-container form (`/out` is on
    the read-only root there and holds the mount of PostgreSQL's password)."""
    return safepaths.RESTORE_STAGING_TWO if supervised(layout) else STAGING


def restore_commands(
    label: str, backup_dir: str = UPDATE_BACKUP, *, layout: str = "services"
) -> list[str]:
    """The three commands of the way back (or a restore): stop, restore, start again.

    One source for the sentence `init` prints after a failed update and for
    docs/SELFHOST.md (a test compares them). `backup_dir` is where the back-up is: the
    volume `update-backup` for the emergency back-up of an update without a back-up folder.
    `label` empty: the newest run. The two-container form needs no `backup_dir`: without a
    destination of the user's the restore reads the volume `update-backup` (mounted at
    /update-backup) itself, where the update made its back-up (plan T7). The one-container
    form has the same three lines (one container S 10): the one-off runs its own server."""
    if supervised(layout):
        run = " ".join(part for part in ("restore_install", label, "--replace") if part)
        return [STOP_COMMAND_TWO, f"{COMMAND_TWO} brievie {run}", START_COMMAND_TWO]
    return [
        STOP_COMMAND,
        f"BRIEVIE_BACKUP_DIR={backup_dir} {COMMAND} {label} --replace",
        START_COMMAND,
    ]


class StepError(Exception):
    """A step failed; the sentence says what and holds no secret."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


@dataclass(frozen=True)
class Steps:
    open_sessions: Callable[[], int]
    has_data: Callable[[], bool]
    fetch: Callable[[str | None], str]  # the run id of the back-up that was opened
    check: Callable[[str], None]
    reset_database: Callable[[], None]
    load_database: Callable[[str], None]
    load_files: Callable[[str], None]
    adopt_id: Callable[[], None]
    verify: Callable[[], str]  # one sentence about what was checked
    clean_staging: Callable[[], None]


def run(
    steps: Steps,
    *,
    run_id: str | None,
    replace: bool,
    say: Callable[[str], None],
    complain: Callable[[str], None],
    layout: str = "services",
) -> int:
    """0: restored and checked; 1: refused or failed (the sentence says what; before the
    database is reset nothing has changed). `layout` picks the commands the sentences name."""
    if steps.open_sessions():
        # In form one the volume's lock refuses a restore while Brievie runs before this
        # (`entry`, `database_in_use_oneoff`, the same sentence); kept as a second wall.
        if supervised(layout):
            complain(
                _(
                    "Brievie draait nog. Stop het eerst: docker compose stop brievie. "
                    "Er is niets veranderd."
                )
            )
        else:
            complain(
                _(
                    "Brievie draait nog. Stop eerst de services die de database gebruiken: "
                    "docker compose stop api worker intake keeper caddy. Er is niets veranderd."
                )
            )
        return 1
    if steps.has_data() and not replace:
        complain(
            _(
                "Er staan al gegevens in deze installatie. Wil je ze vervangen door de "
                "back-up? Typ het commando opnieuw met --replace. Er is niets veranderd."
            )
        )
        return 1
    try:
        say(_("De back-up wordt geopend…"))
        found = steps.fetch(run_id)
        steps.check(found)
        # From here the old data is replaced: the sentences say how far it got.
        say(_("De database wordt vervangen…"))
        steps.reset_database()
        steps.load_database(found)
        say(_("De documenten worden teruggezet…"))
        steps.load_files(found)
        steps.adopt_id()
        say(_("Het herstel wordt gecontroleerd…"))
        say(steps.verify())
    except StepError as error:
        steps.clean_staging()
        complain(error.sentence)
        return 1
    steps.clean_staging()
    say(
        _(
            "Herstel gelukt. Start Brievie nu weer: docker compose up -d. "
            "Een telefoon die al gekoppeld was, blijft werken."
        )
    )
    return 0


def remove_staging(directory: Path) -> int:
    """Remove the files a restore left in its staging folder, and nothing else.

    Refuses (`unsafe_path`) any folder but `/out`, `/run/restore` or one in the test root,
    a link, and
    every entry that is not a regular file of the fixed list; returns how many it removed.
    """
    safepaths.out_dir_rule(directory)
    descriptor = safepaths.open_dir_nofollow(directory)
    removed = 0
    try:
        for name in STAGING_FILES:
            try:
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                os.unlink(name, dir_fd=descriptor)
                removed += 1
    finally:
        os.close(descriptor)
    return removed
