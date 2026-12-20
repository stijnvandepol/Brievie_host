"""`prepare_server`: what a compose install does at every start, before the api runs (S 4.5).

`run` judges the database as the superuser, asks the pure gate (`apps.updates.gate`), and
only then changes anything: freeze, emergency back-up, migrate, record. Everything it
touches outside the database it reads comes in through `Deps`, so the tests drive every
branch; `apps.installer.runtime` builds the real ones.

The two-container form runs the same start in three processes (`run_phase`, spec S 6.2):
`check` as `init` (the gate, the roles, the freeze), `backup` as the keeper (the emergency
back-up; it has no superuser password, so `entry` runs `thaw_after_backup` as `init` when it
fails) and `migrate` as `init` (the mark, the migrations, the record, the thaw). They tell
each other only the state file's word (`apps.installer.state`).
"""

import contextlib
import dataclasses
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

import psycopg
from django.utils.functional import Promise
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.common.layout import ONE, supervised
from apps.installer import admin_flags, freeze
from apps.installer.database import (
    Connect,
    Connection,
    DatabaseSetupError,
    Names,
    Passwords,
    ensure_roles_and_database,
)
from apps.installer.restore_install import (
    COMMAND_TWO,
    RELEASE_COMMAND,
    START_COMMAND,
    START_COMMAND_TWO,
    restore_commands,
)
from apps.installer.state import FAILED, OUTCOME, READY, REFUSED, StateFile
from apps.updates import gate
from apps.updates.gate import GateDecision, decide_start, reason_code
from apps.updates.release import Decision, Release, Version, refusal_message

PLACEHOLDER_HOSTNAME = "verander-mij.local"
_VALID = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}")
_LOOPBACK = re.compile(r"(localhost\.?|[A-Za-z0-9.-]*\.localhost\.?|127(\.[0-9]{1,3}){3})")


@dataclass(frozen=True)
class HostnameCheck:
    verdict: Literal["ok", "placeholder", "loopback", "invalid"]

    @property
    def refused(self) -> bool:
        return self.verdict in ("placeholder", "invalid")


def check_hostname(name: str) -> HostnameCheck:
    """The name or address the iPhone uses for this server.

    The example name and anything but letters, digits, dots and dashes are refused (as
    the 0.6.0 init-env.sh refused them); a name that only reaches this computer is allowed
    with a warning, as ./brievie start does.
    """
    if name.strip().lower() == PLACEHOLDER_HOSTNAME:
        return HostnameCheck("placeholder")
    if _VALID.fullmatch(name) is None:
        return HostnameCheck("invalid")
    if _LOOPBACK.fullmatch(name) is not None:
        return HostnameCheck("loopback")
    return HostnameCheck("ok")


# --- the database steps (S 4.5, steps 2 to 6) -------------------------------------


class MigrateError(Exception):
    """A migration failed. `applied_any`: at least one migration of this start was applied
    before it, so the schema is no longer the old version's."""

    def __init__(self, *, applied_any: bool) -> None:
        super().__init__("migrate failed")
        self.applied_any = applied_any


@dataclass(frozen=True)
class BackupResult:
    ok: bool
    run_id: UUID | None = None
    # The code of `apps.backup.errors.REASONS` that stopped it, when one is known.
    reason: str = ""


def _backup_failed(result: BackupResult) -> str:
    """What the start says when the update's back-up failed (0.9.3: the reason, and for a
    back-up folder that Brievie did not prepare, which folder and the ways on; nothing is
    prepared by itself)."""
    from apps.backup.errors import REASONS  # Django's lazy text only

    if result.reason == "destination_not_ready":
        return _(
            "De back-up vóór het bijwerken is mislukt: in de back-upmap /backup staat niet het "
            "kenmerk van Brievie (brievie-backup.json). De map is leeg, nog niet klaargezet, "
            "of het is een andere map dan eerst. Brievie schrijft niets in een map die het "
            "niet zelf heeft klaargezet. Er is niets veranderd. Is het de goede map? Stop "
            "Brievie en typ docker compose run --rm brievie manage backup_init (met "
            "--allow-same-disk als de map op dezelfde schijf staat als de gegevens). "
            'BRIEVIE_BACKUP_AUTO_INIT: "true" zet alleen de eerste back-upmap vanzelf klaar, '
            "als die leeg is en op een andere schijf staat. Is het de verkeerde map? Koppel "
            "de goede map aan /backup en start opnieuw (docs/SELFHOST.md, sectie 24)."
        )
    if result.reason in REASONS:
        return _("De back-up vóór het bijwerken is mislukt: %(reason)s Er is niets veranderd.") % {
            "reason": REASONS[result.reason]
        }
    return _("De back-up vóór het bijwerken is mislukt. Er is niets veranderd.")


@dataclass(frozen=True)
class Deps:
    """Everything `run` touches outside the database it judges; tests pass fakes."""

    connect: Connect
    names: Names
    passwords: Passwords | None
    image: Version
    release: Release
    compose_revision: int
    # The revisions of the compose file this image accepts (apps.updates.gate.accepted_for).
    accepted_revisions: frozenset[int]
    adopt_version: Version | None
    hostname: str
    known_migrations: frozenset[tuple[str, str]]
    own_apps: frozenset[str]
    # Prepares an empty back-up folder when BRIEVIE_BACKUP_AUTO_INIT says so; the sentence
    # to show, or "".
    auto_init: Callable[[], str]
    migrate: Callable[[], None]
    backup: Callable[[str], BackupResult]
    # restic's own check of the back-up just made (a subset of its data, read back); True
    # when it passed. A run that says "succeeded" is not yet proof that it can be read.
    verify_backup: Callable[[UUID | None], bool]
    earlier_backup: Callable[[str], UUID | None]
    record: Callable[[Version | None, Version, UUID | None], None]
    store_settings_copy: Callable[[], None]
    preflight: Callable[[], tuple[int, int]]
    say: Callable[[str], None]
    complain: Callable[[str], None]
    # The image's layout (`BRIEVIE_LAYOUT`): "services" (nine services), "two" or "one".
    layout: str = "services"
    # The back-up phase (the keeper, no superuser password): whether this session sees the
    # migrating mark. None: read it over `connect` (`freeze.is_migrating`).
    migrating_mark: Callable[[], bool] | None = None
    # The check phase waits this long for PostgreSQL (the first start of the two-container
    # form: PostgreSQL restarts until `entry` wrote its password; in form one the start-step
    # server is up already, so this only bridges a slow first connection).
    database_wait: float = 0.0
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    # Where the check phase of form one writes what `entry` turns into flags
    # (`admin_flags.FACTS_PATH`); None: nowhere (the tests, the other forms).
    facts_path: Path | None = None


@dataclass(frozen=True)
class State:
    """What the database says about itself, read as the superuser before anything changes."""

    major: int
    has_data: bool
    installed: Version | None
    unknown_migrations: bool
    # Whether `installed` is recorded (`updates_installedversion`, written only by
    # `prepare_server`), not derived from the update history of `./brievie update`.
    recorded: bool = False
    # A restore of this database did not finish (`freeze.mark_restoring`).
    restoring: bool = False


# What PostgreSQL answers a connection when a database's locale (`datcollate`, `datctype`)
# is not in the image (`CheckMyDatabase`; its messages are English, the server has no
# `lc_messages` of another language). Unproven against the real image until `one-gate`.
_LOCALE_FAILURES = (
    "locale is incompatible with operating system",
    "which is not recognized by setlocale",
)


def locale_missing(message: str) -> bool:
    """Whether a failed connection's message says a database's locale is missing (one
    container S 6.2). Pure; the message is only matched, never shown or logged."""
    return any(failure in message for failure in _LOCALE_FAILURES)


def unknown_migrations(
    applied: Iterable[tuple[str, str]],
    known: frozenset[tuple[str, str]],
    own_apps: frozenset[str],
) -> bool:
    """Whether the database has applied a migration of Brievie's own that this image lacks."""
    return any(app in own_apps and (app, name) not in known for app, name in applied)


def read_state(deps: Deps) -> State:
    with deps.connect("postgres") as server:
        row = server.execute("SHOW server_version_num").fetchone()
        major = int(str(row[0])) // 10000 if row else 0
        exists = server.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", [deps.names.database]
        ).fetchone()
    if exists is None:
        return State(major=major, has_data=False, installed=None, unknown_migrations=False)
    with deps.connect(deps.names.database) as conn:
        have = conn.execute("SELECT to_regclass('public.django_migrations') IS NOT NULL").fetchone()
        applied: list[tuple[str, str]] = []
        if have and have[0]:
            applied = [
                (str(app), str(name))
                for app, name in conn.execute("SELECT app, name FROM django_migrations").fetchall()
            ]
        installed, recorded = _installed_version(conn)
    return State(
        major=major,
        has_data=bool(applied),
        installed=installed,
        unknown_migrations=unknown_migrations(applied, deps.known_migrations, deps.own_apps),
        recorded=recorded,
        restoring=freeze.is_restoring(deps.connect, deps.names),
    )


def _installed_version(conn: Connection) -> tuple[Version | None, bool]:
    """The recorded version, else the newest finished update's target (as the ORM does);
    and whether it was the recorded one."""
    for table, column, order in (
        ("updates_installedversion", "version", "updated_at"),
        ("updates_serverupdate", "to_version", "finished_at"),
    ):
        present = conn.execute("SELECT to_regclass(%s) IS NOT NULL", [f"public.{table}"]).fetchone()
        if not (present and present[0]):
            continue
        row = conn.execute(
            f"SELECT {column} FROM {table} ORDER BY {order} DESC LIMIT 1"  # noqa: S608 - fixed names
        ).fetchone()
        if row:
            return Version.parse(str(row[0])), table == "updates_installedversion"
    return None, False


# The way out when the start cannot read the documents tree (N4): a one-off skips the check.
OWNERSHIP_COMMAND_TWO = f"{COMMAND_TWO} brievie ownership"


POSTGRES_UP_COMMAND = "docker compose up -d postgres"


def one_way_back(label: str, installed: Version | None = None) -> str:
    """Form one after a migration (one container S 8.3): with this file, stop and release
    the database (the claim line would stop the official image's PostgreSQL of a 0.6.0 file;
    for an earlier one-container version it is harmless, its start claims again); then with
    the previous file, the restore of the update's back-up and the start. The previous file is
    the 0.6.0 two-container one or an earlier one-container one: the same three lines.

    Data of a version before one container (`installed` 0.6.x) may also have come from the
    nine-service file, and nothing on the volume says which (the ownership pass made both
    alike). Its way back is printed too, labelled (Task 9): the old owners back
    (`ownership --legacy`), then that file's own restore and start."""
    stop, restore, start = restore_commands(label, layout=ONE)
    first_one = Version.parse(gate.FIRST_ONE_CONTAINER_VERSION)
    before_one = installed is not None and installed < first_one
    # A 0.6.0 file's restore needs its own PostgreSQL running first (its `postgres` service);
    # an earlier one-container file's restore brings its own server (Task 9, job one-switch).
    then = (POSTGRES_UP_COMMAND, restore, start) if before_one else (restore, start)
    text = _(
        "De database blijft alleen-lezen. Typ eerst, met dit compose-bestand, een voor een:\n"
        "%(now)s\n"
        "Zet dan het vorige compose-bestand terug (met de vorige versie) en typ, een voor een:\n"
        "%(then)s"
    ) % {
        "now": "\n".join(f"  {line}" for line in (stop, RELEASE_COMMAND)),
        "then": "\n".join(f"  {line}" for line in then),
    }
    if not before_one:
        return text
    nine_restore = restore_commands(label, layout="services")[1]
    return (
        text
        + "\n"
        + _(
            "Was je vorige bestand het bestand met negen diensten (een container per dienst)? "
            "Typ dan na de eerste twee regels, nog met dit compose-bestand:\n"
            "%(legacy)s\n"
            "Zet daarna dat bestand terug (met de vorige versie) en typ, een voor een, in plaats "
            "van de laatste drie regels:\n"
            "%(then)s\n"
            "Staat je back-up in een eigen map (BRIEVIE_BACKUP_DIR)? Gebruik die map in plaats "
            "van update-backup."
        )
        % {
            "legacy": f"  {COMMAND_TWO} brievie ownership --legacy",
            "then": "\n".join(
                f"  {line}"
                for line in (POSTGRES_UP_COMMAND, nine_restore, f"{START_COMMAND} --remove-orphans")
            ),
        }
    )


def not_migrated_way_back(installed: Version | None) -> str:
    """Form one, a migration failed before any was applied: the data is unchanged, but the
    claim and the owners are this form's. The previous file starts after the release; data of
    a version before one container may have come from the nine-service file, whose services
    need their old owners back first (`ownership --legacy`, as `one_way_back`)."""
    text = _(
        "De database kon niet worden bijgewerkt; je gegevens zijn niet veranderd. "
        "Start opnieuw, of ga terug naar het vorige compose-bestand: typ eerst, met "
        "dit compose-bestand, een voor een:\n%(now)s\n"
        "Zet dan het vorige compose-bestand terug en start het."
    ) % {
        "now": "\n".join(
            f"  {line}" for line in (restore_commands("", layout=ONE)[0], RELEASE_COMMAND)
        )
    }
    first_one = Version.parse(gate.FIRST_ONE_CONTAINER_VERSION)
    if installed is None or installed >= first_one:
        return text
    return (
        text
        + "\n"
        + _(
            "Was je vorige bestand het bestand met negen diensten (een container per dienst)? "
            "Typ dan na de eerste twee regels, nog met dit compose-bestand:\n%(legacy)s\n"
            "Zet daarna dat bestand terug en start het."
        )
        % {"legacy": f"  {COMMAND_TWO} brievie ownership --legacy"}
    )


def way_back(
    image: Version,
    label: str = "",
    layout: str = "services",
    installed: Version | None = None,
) -> str:
    """Printed after a migration failed halfway: the same commands as docs/SELFHOST.md, of
    the running layout. The image is always `one` (`one_way_back`); the nine-service lines
    are what the unit tests run without the image's `BRIEVIE_LAYOUT` (final review I4 cut 2
    removes them with the `services` default)."""
    label = label or f"pre-update-{image}"
    if layout == ONE:
        return one_way_back(label, installed)
    lines = restore_commands(label, layout=layout)
    commands = "\n".join(f"  {line}" for line in lines)
    return _(
        "De database blijft alleen-lezen. Zet de versie in het compose-bestand terug op de "
        "vorige versie en typ dan, een voor een:\n%(commands)s\n"
        "Staat je back-up in een eigen map (BRIEVIE_BACKUP_DIR)? Gebruik die map in plaats van "
        "update-backup."
    ) % {"commands": commands}


# The check's own refusals that have no sentence elsewhere, by code (the gate's are in
# `apps.updates.release.REASONS`, the key step's and the volume's in `init_secrets.REASONS`).
# One place, so `one-gate` (CI) compares the container log with exactly this text.
SENTENCES: dict[str, Promise] = {
    # A placeholder host name (the user's file as pasted); an invalid one says its own.
    "hostname": gettext_lazy(
        "Zet BRIEVIE_HOSTNAME op de naam of het IP-adres waarmee je iPhone deze server "
        "bereikt, bijvoorbeeld mijnnas.local. Er is niets veranderd."
    ),
    # A restore stopped after the dump was loaded and before every grant to post it brought
    # back was paused (`freeze.mark_restoring`, B13): the data must not serve. Layout-free:
    # the restore command is the one the person typed.
    "restore_incomplete": gettext_lazy(
        "Het herstel van een back-up is niet afgemaakt. Start Brievie nog niet: typ hetzelfde "
        "herstelcommando opnieuw, met dezelfde back-up, en wacht tot het herstel gelukt is. "
        "Er is niets veranderd."
    ),
    "locale_missing": gettext_lazy(
        "De database gebruikt een taalinstelling die deze versie van Brievie niet "
        "heeft, dus kan PostgreSQL de database niet openen. Zet het vorige "
        "compose-bestand terug en meld dit bij Brievie. Er is niets veranderd."
    ),
}


@dataclass(frozen=True)
class Judged:
    """What the check found: the database's state and the gate's outcome."""

    state: State
    outcome: Literal["fresh", "same", "update", "adopt"]


def judge(deps: Deps) -> Judged | str:
    """The host name, the database as it is, the gate, then the roles (only when the start
    may go on). Returns what was found, or the word of a refusal (`refused:<code>`) or a
    failure (`failed:check`), after saying why; a refusal changes nothing."""
    hostname = check_hostname(deps.hostname)
    if hostname.verdict == "placeholder":
        deps.complain(str(SENTENCES["hostname"]))
        return f"{REFUSED}hostname"
    if hostname.verdict == "invalid":
        deps.complain(
            _(
                "BRIEVIE_HOSTNAME mag alleen letters, cijfers, punten en streepjes hebben. "
                "Er is niets veranderd."
            )
        )
        return f"{REFUSED}hostname"
    if hostname.verdict == "loopback":
        deps.say(
            _(
                "Let op: met de naam %(name)s kan een iPhone deze server niet bereiken. Zet "
                "BRIEVIE_HOSTNAME op de naam of het IP-adres van deze server."
            )
            % {"name": deps.hostname}
        )

    # The gate judges the database as it is, before the roles are touched: a refusal then
    # really changes nothing (not even a password).
    try:
        state = read_state(deps)
    except psycopg.Error as error:
        if locale_missing(str(error)):
            deps.complain(str(SENTENCES["locale_missing"]))
            return f"{REFUSED}locale_missing"
        deps.complain(_("De database is niet bereikbaar. Er is niets veranderd."))
        return f"{FAILED}check"
    except DatabaseSetupError:
        deps.complain(_("De database is niet bereikbaar. Er is niets veranderd."))
        return f"{FAILED}check"
    if state.restoring:
        deps.complain(str(SENTENCES["restore_incomplete"]))
        return f"{REFUSED}restore_incomplete"

    # Space only matters for an update or an adoption (both make a back-up first); a new
    # server has no data.
    backs_up = state.installed is not None or (state.has_data and deps.adopt_version is not None)
    try:
        free, needed = deps.preflight() if backs_up else (0, 0)
    except OSError:
        if supervised(deps.layout):
            # One-offs skip the check, so the ownership pass sets the root right and the next
            # start can measure (re-review of PR #74, N4).
            deps.complain(
                _(
                    "De ruimte voor de back-up kon niet worden gemeten: de map met de "
                    "documenten is niet te lezen. Er is niets veranderd. Geef de mappen hun "
                    "eigenaars terug met %(command)s en start daarna opnieuw met %(start)s."
                )
                % {"command": OWNERSHIP_COMMAND_TWO, "start": START_COMMAND_TWO}
            )
            return f"{FAILED}check"
        deps.complain(
            _(
                "De ruimte voor de back-up kon niet worden gemeten: de map met de documenten is "
                "niet te lezen. Er is niets veranderd."
            )
        )
        return f"{FAILED}check"
    decision: GateDecision = decide_start(
        image=deps.image,
        installed=state.installed,
        release=deps.release,
        database_major=state.major,
        unknown_migrations=state.unknown_migrations,
        compose_revision=deps.compose_revision,
        accepted_revisions=deps.accepted_revisions,
        adopt_version=deps.adopt_version,
        has_data=state.has_data,
        free_bytes=free,
        needed_bytes=needed,
        # Review of PR #74 (lifecycle M1): the two- and one-container forms take over data
        # whose version only `./brievie update` wrote, with the adoption's back-up and mark
        # (one container S 8.4).
        derived=not state.recorded and supervised(deps.layout),
    )
    if decision.outcome != "refused":
        try:
            ensure_roles_and_database(deps.connect, deps.passwords, deps.names)
        except DatabaseSetupError:
            deps.complain(_("De database kon niet worden ingericht. Er is niets veranderd."))
            return f"{FAILED}check"
    if decision.outcome == "refused":
        code = reason_code(decision.code, deps.layout)
        deps.complain(
            refusal_message(
                Decision("refused", code, go_first=decision.go_first),
                installed=state.installed or deps.image,
                target=deps.image,
                postgres_major=deps.release.postgres_major,
            )
        )
        return f"{REFUSED}{code}"
    return Judged(state, decision.outcome)


def run(deps: Deps) -> int:
    """The start of a compose install. 0: ready for the api; 1: refused or failed (the
    sentence says what; a refusal before the freeze changes nothing)."""
    judged = judge(deps)
    if isinstance(judged, str):
        return 1
    note = deps.auto_init()
    if note:
        deps.say(note)
    return _apply(deps, judged.state, judged.outcome)


def _checked(deps: Deps, run_id: UUID | None) -> bool:
    try:
        return deps.verify_backup(run_id)
    except Exception:  # noqa: BLE001 - a check that cannot run is a check that failed
        return False


def _apply(deps: Deps, state: State, outcome: str) -> int:
    # An adoption (data without a recorded version, taken over at this version) gets the
    # same emergency back-up, freeze and resume as an update, under its own label.
    label = f"pre-{'adopt' if outcome == 'adopt' else 'update'}-{deps.image}"
    migrating = freeze.is_migrating(deps.connect, deps.names)
    backup_run: UUID | None = None
    if outcome in ("update", "adopt"):
        if migrating:
            # An earlier start made its back-up and went on to migrate: finish that, but
            # only when its back-up exists (a new one would back up a half-migrated schema).
            backup_run = deps.earlier_backup(label)
            if backup_run is None:
                deps.complain(
                    _(
                        "Een eerdere start van dit bijwerken is afgebroken tijdens het "
                        "migreren en er is geen back-up %(label)s. Herstel eerst een back-up. "
                        "Er is niets veranderd."
                    )
                    % {"label": label}
                )
                return 1
            deps.say(_("Het bijwerken wordt afgemaakt; de back-up van de eerdere start is er."))
        else:
            # Frozen without the migrating mark: an earlier start stopped during its
            # back-up, before any migration. Nothing changed; the back-up is made again.
            if freeze.is_frozen(deps.connect, deps.names):
                deps.say(
                    _("Een eerdere start brak af tijdens de back-up; die wordt opnieuw gemaakt.")
                )
            freeze.freeze(deps.connect, deps.names)
            if outcome == "adopt":
                deps.say(
                    _("Brievie neemt deze gegevens over: eerst een back-up (%(label)s).")
                    % {"label": label}
                )
            else:
                deps.say(
                    _("Brievie wordt bijgewerkt: eerst een back-up (%(label)s).") % {"label": label}
                )
            try:
                result = deps.backup(label)
            except Exception:  # noqa: BLE001 - whatever stopped it, nothing was migrated yet
                result = BackupResult(ok=False)
            if not result.ok:
                freeze.thaw(deps.connect, deps.names)
                deps.complain(_backup_failed(result))
                return 1
            if not _checked(deps, result.run_id):
                freeze.thaw(deps.connect, deps.names)
                deps.complain(
                    _(
                        "De back-up vóór het bijwerken is gemaakt, maar de controle erop is "
                        "mislukt. Er is niets veranderd."
                    )
                )
                return 1
            backup_run = result.run_id
        freeze.mark_migrating(deps.connect, deps.names)
    elif migrating or freeze.is_frozen(deps.connect, deps.names):
        # No update to make (same version or fresh), yet the freeze is on: lift it at the end.
        deps.say(
            _("Een eerdere start liet de database op alleen-lezen staan; dat wordt opgeheven.")
        )
    return _finish(deps, state.installed, label, migrating, backup_run)


def _finish(
    deps: Deps,
    installed: Version | None,
    label: str,
    migrating: bool,
    backup_run: UUID | None,
) -> int:
    """The migrations, the record of the version, the thaw. `migrating`: an earlier start
    already began to migrate (its mark stood before this one set it)."""
    try:
        deps.migrate()
    except MigrateError as failure:
        # `migrating`: an earlier start already changed the schema, so a resume that fails at
        # once (nothing applied this time) is still a half-migrated database: it stays frozen
        # with its mark, and the back-up of the first start stays the one to restore.
        if failure.applied_any or migrating:
            deps.complain(
                _("Het bijwerken is halverwege mislukt.")
                + " "
                + way_back(deps.image, label, deps.layout, installed)
            )
        elif deps.layout == ONE:
            # Form one claimed the volume and set its owners before migrating: the data is
            # as it was, but the previous file starts only after the release (S 8.3; Task 9).
            freeze.thaw(deps.connect, deps.names)
            deps.complain(not_migrated_way_back(installed))
        else:
            freeze.thaw(deps.connect, deps.names)
            deps.complain(_("De database kon niet worden bijgewerkt. Er is niets veranderd."))
        return 1
    except Exception:  # noqa: BLE001 - unknown: the schema may have changed, so stay read-only
        deps.complain(
            _("Het bijwerken is halverwege mislukt.")
            + " "
            + way_back(deps.image, label, deps.layout, installed)
        )
        return 1
    try:
        deps.record(installed, deps.image, backup_run)
    except Exception:  # noqa: BLE001 - migrated but not recorded: stay read-only, resume next start
        deps.complain(
            _(
                "De nieuwe versie kon niet worden vastgelegd. De database blijft alleen-lezen; "
                "start opnieuw, dan wordt het bijwerken afgemaakt."
            )
        )
        return 1
    freeze.thaw(deps.connect, deps.names)
    deps.store_settings_copy()
    # Not "ready to start" right after the block's "is starting" (0.9.7 test report).
    deps.say(
        _("Brievie %(version)s: de database is klaar, nu starten de diensten.")
        % {"version": deps.image}
    )
    return 0


# --- the three phases of the two-container form (spec S 6.2, plan T7) -----------------------

Phase = Literal["check", "backup", "migrate"]
PHASES: tuple[Phase, ...] = ("check", "backup", "migrate")


def _label(deps: Deps, outcome: str) -> str:
    return f"pre-{'adopt' if outcome == 'adopt' else 'update'}-{deps.image}"


def _wait_for_database(deps: Deps) -> None:
    """Until PostgreSQL takes a connection, at most `deps.database_wait` seconds; whether it
    did is then `judge`'s to say. A missing locale does not go away by waiting."""
    deadline = deps.clock() + deps.database_wait
    while True:
        try:
            with deps.connect("postgres"):
                return
        except psycopg.Error as error:
            if locale_missing(str(error)) or deps.clock() >= deadline:
                return
            deps.sleep(1.0)


# Counts only: a setting's name or value, a role or a database name never reaches the log.
_ROLE_SETTINGS = "SELECT count(*) FROM pg_db_role_setting"
_COLLATION_DIFFERS = (
    "SELECT count(*) FROM pg_database WHERE datcollversion IS NOT NULL"
    " AND datcollversion IS DISTINCT FROM pg_database_collation_actual_version(oid)"
)


def _count(server: Connection, query: str) -> int:
    row = server.execute(query).fetchone()
    return int(row[0]) if row else 0


def report_server_settings(connect: Connect, say: Callable[[str], None]) -> admin_flags.ServerFacts:
    """Form one, after the gate (one container S 5.3, S 4.1, S 16.9): how many settings per
    role or per database a superuser stored (`ALTER ROLE/DATABASE ... SET` beats the
    command line, `synchronous_commit` included), and how many databases sort by another
    collation version than the image's. Counts only; never refuses, never fails the check.
    Returns what the status page shows (the version and the collation count), nothing known
    when the server cannot be asked."""
    try:
        with connect("postgres") as server:
            settings = _count(server, _ROLE_SETTINGS)
            collations = _count(server, _COLLATION_DIFFERS)
            version_num = _count(server, "SHOW server_version_num")
    except psycopg.Error:
        return admin_flags.ServerFacts()
    if settings:
        say(
            _(
                "Let op: in de database staan %(count)d instellingen per gebruiker of per "
                "database (pg_db_role_setting). Brievie maakt die zelf niet. Kijk of ze nodig "
                "zijn."
            )
            % {"count": settings}
        )
    if collations:
        say(
            _(
                "Let op: %(count)d databases sorteren tekst met een andere versie van de "
                "sorteerregels dan dit image. De gegevens zijn leesbaar, maar een index op "
                "tekst kan onbetrouwbaar zijn; een REINDEX lost dat op."
            )
            % {"count": collations}
        )
    return admin_flags.ServerFacts(version_num=version_num, collations=collations)


def _accounts(connect: Connect, database: str) -> int:
    """Whether anyone has set Brievie up (an account exists): 1, 0, or -1 when not known
    (for the start block, `admin_flags`). Never stops the check."""
    try:
        with connect(database) as conn:
            present = conn.execute(
                "SELECT to_regclass('public.accounts_user') IS NOT NULL"
            ).fetchone()
            if not present or not present[0]:
                return 0
            row = conn.execute("SELECT EXISTS (SELECT 1 FROM accounts_user)").fetchone()
    except psycopg.Error:
        return -1
    return 1 if row and row[0] else 0


def _check_phase(deps: Deps, state: StateFile) -> int:
    """As `init`: the gate; for an update or an adoption the freeze. Writes the outcome."""
    _wait_for_database(deps)
    judged = judge(deps)
    if isinstance(judged, str):
        state.write(judged)
        return 1
    if deps.layout == ONE:
        facts = dataclasses.replace(
            report_server_settings(deps.connect, deps.say),
            accounts=_accounts(deps.connect, deps.names.database),
        )
        if deps.facts_path is not None:
            # For `entry`, which makes flags of it (the status page); never stops the check.
            with contextlib.suppress(OSError):
                admin_flags.write_facts(deps.facts_path, facts)
    if judged.outcome in ("update", "adopt") and not freeze.is_migrating(deps.connect, deps.names):
        # Frozen without the migrating mark: an earlier start stopped during its back-up,
        # before any migration. Nothing changed; the back-up is made again. With the mark
        # the database stays as it is: `migrate` resumes on the first start's back-up.
        if freeze.is_frozen(deps.connect, deps.names):
            deps.say(_("Een eerdere start brak af tijdens de back-up; die wordt opnieuw gemaakt."))
        freeze.freeze(deps.connect, deps.names)
    state.write(f"{OUTCOME}{judged.outcome}")
    return 0


def _migrating(deps: Deps) -> bool:
    if deps.migrating_mark is not None:
        return deps.migrating_mark()
    return freeze.is_migrating(deps.connect, deps.names)


def _backup_phase(deps: Deps, state: StateFile) -> int:
    """As the keeper: the back-up folder's own preparation, then for an update or an
    adoption the emergency back-up and restic's check of it. Never a second back-up while
    the migrating mark stands. 1 when it failed (then `entry` thaws as `init`)."""
    outcome = state.outcome()
    if not outcome:
        deps.complain(_("De back-up vóór het bijwerken is niet gemaakt: de controle ontbreekt."))
        return 1
    note = deps.auto_init()
    if note:
        deps.say(note)
    if outcome not in ("update", "adopt"):
        return 0
    if _migrating(deps):
        # A start that went on to migrate: its back-up is the one to keep (`migrate` looks
        # for it); a new one would back up a half-migrated schema.
        return 0
    label = _label(deps, outcome)
    if outcome == "adopt":
        deps.say(
            _("Brievie neemt deze gegevens over: eerst een back-up (%(label)s).") % {"label": label}
        )
    else:
        deps.say(_("Brievie wordt bijgewerkt: eerst een back-up (%(label)s).") % {"label": label})
    try:
        result = deps.backup(label)
    except Exception:  # noqa: BLE001 - whatever stopped it, nothing was migrated yet
        result = BackupResult(ok=False)
    if not result.ok:
        deps.complain(_backup_failed(result))
        return 1
    if not _checked(deps, result.run_id):
        deps.complain(
            _(
                "De back-up vóór het bijwerken is gemaakt, maar de controle erop is "
                "mislukt. Er is niets veranderd."
            )
        )
        return 1
    return 0


def thaw_after_backup(deps: Deps) -> int:
    """As `init`, after the keeper's phase failed: lift the freeze. Never while the
    migrating mark stands (the schema may have changed; the way back is a restore)."""
    if freeze.is_migrating(deps.connect, deps.names):
        return 1
    freeze.thaw(deps.connect, deps.names)
    return 0


def _migrate_phase(deps: Deps, state: StateFile) -> int:
    """As `init`, the s6 one-shot: the mark, the migrations, the record, the thaw. Runs only
    after a check that let the start go on; an update or an adoption only on the back-up of
    this update (made by the keeper now, or by the start that began to migrate)."""
    outcome = state.outcome()
    if not outcome:
        return 1
    if _migrate(deps, outcome) != 0:
        state.write(f"{FAILED}migrate")
        return 1
    state.write(READY)
    return 0


def _migrate(deps: Deps, outcome: str) -> int:
    label = _label(deps, outcome)
    # The version the data had before this start: read again (it is recorded only at the end).
    try:
        installed = read_state(deps).installed
    except (psycopg.Error, DatabaseSetupError):
        deps.complain(_("De database is niet bereikbaar."))
        return 1
    migrating = freeze.is_migrating(deps.connect, deps.names)
    backup_run: UUID | None = None
    if outcome in ("update", "adopt"):
        backup_run = deps.earlier_backup(label)
        if backup_run is None:
            if migrating:
                deps.complain(
                    _(
                        "Een eerdere start van dit bijwerken is afgebroken tijdens het "
                        "migreren en er is geen back-up %(label)s. Herstel eerst een back-up. "
                        "Er is niets veranderd."
                    )
                    % {"label": label}
                )
                return 1
            # Nothing migrated yet and no back-up: lift the freeze and stop.
            freeze.thaw(deps.connect, deps.names)
            deps.complain(
                _(
                    "Er is geen back-up %(label)s, dus er wordt niets bijgewerkt. "
                    "Er is niets veranderd."
                )
                % {"label": label}
            )
            return 1
        if migrating:
            deps.say(_("Het bijwerken wordt afgemaakt; de back-up van de eerdere start is er."))
        freeze.mark_migrating(deps.connect, deps.names)
    elif migrating or freeze.is_frozen(deps.connect, deps.names):
        deps.say(
            _("Een eerdere start liet de database op alleen-lezen staan; dat wordt opgeheven.")
        )
    return _finish(deps, installed, label, migrating, backup_run)


def run_phase(phase: Phase, deps: Deps, state: StateFile) -> int:
    """One phase of the two-container form's start. 0: done; 1: refused or failed (the
    sentence says what; `check` and `migrate` write it in the state file as a word)."""
    if phase == "check":
        return _check_phase(deps, state)
    if phase == "backup":
        return _backup_phase(deps, state)
    return _migrate_phase(deps, state)
