"""What `entry` tells the status page beyond `legacy-wiped` (one container S 8.2, S 9.3).

Flags are files in `/run/brievie/flags/` that `entry` (root) makes and the api only reads:
`https-port-changed` and `backup-folder-gone` (the settings copy of the last start differs,
`settings_copy.changes_since`), `collation-differs` and `postgres-version` (the check phase
saw them). The check runs as `init`, which may not write the flags directory: it writes
`/run/brievie/facts` (made for it by `entry`), and `entry` turns that into flags.

Counts and a version number only: never a name, a setting or a path. Pure standard library
(no Django, no database): `entry` imports it before anything else runs.
"""

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from apps.installer import legacy_keys

FLAGS = legacy_keys.FLAGS
HTTPS_PORT_CHANGED = "https-port-changed"
BACKUP_FOLDER_GONE = "backup-folder-gone"
# 0.9.9 (Synology test of 0.9.8, B3): `/backup` is mounted at this start but holds no marker
# (an unplugged disk, a folder not prepared). The back-up status says so from the start.
BACKUP_NOT_READY = "backup-not-ready"
COLLATION_DIFFERS = "collation-differs"
POSTGRES_VERSION = "postgres-version"
FACTS_PATH = Path("/run/brievie/facts")

_VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,5}")
# `accounts` since 0.9.7 (whether anyone has set Brievie up, for the start block).
_FACTS = re.compile(r"postgres=([0-9]{5,7})\ncollation=([0-9]{1,4})\n(?:accounts=([01])\n)?")
_MAX_READ = 128


@dataclass(frozen=True)
class ServerFacts:
    """What the check phase saw: `server_version_num` (180004 is 18.4) and how many databases
    sort by another collation version than the image's. All zero: nothing known."""

    version_num: int = 0
    collations: int = 0
    # Whether an account exists: 1 yes, 0 no, -1 not known (an older check, a failed query).
    accounts: int = -1

    @property
    def version(self) -> str:
        if self.version_num < 10_000:
            return ""
        return f"{self.version_num // 10_000}.{self.version_num % 10_000}"


def _open_regular(path: Path, flags: int) -> int | None:
    """`path` opened without following a link, only when it is a regular file."""
    try:
        descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            os.close(descriptor)
            return None
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def write_facts(path: Path, facts: ServerFacts) -> None:
    """As `init`: into the file `entry` made for it (never created here, never through a
    link). Raises `OSError` when it is not there."""
    descriptor = _open_regular(path, os.O_WRONLY)
    if descriptor is None:
        raise OSError("the facts file is not there")
    try:
        os.ftruncate(descriptor, 0)
        text = f"postgres={facts.version_num}\ncollation={facts.collations}\n"
        if facts.accounts in (0, 1):
            text += f"accounts={facts.accounts}\n"
        data = text.encode("ascii")
        os.write(descriptor, data)
    finally:
        os.close(descriptor)


def read_facts(path: Path = FACTS_PATH) -> ServerFacts:
    """As `entry`: what the check wrote, or nothing known (a missing, linked, long or odd
    file)."""
    descriptor = _open_regular(path, os.O_RDONLY)
    if descriptor is None:
        return ServerFacts()
    try:
        data = os.read(descriptor, _MAX_READ + 1)
    except OSError:
        return ServerFacts()
    finally:
        os.close(descriptor)
    if len(data) > _MAX_READ:
        return ServerFacts()
    try:
        match = _FACTS.fullmatch(data.decode("ascii"))
    except UnicodeDecodeError:
        return ServerFacts()
    if match is None:
        return ServerFacts()
    accounts = int(match[3]) if match[3] is not None else -1
    return ServerFacts(version_num=int(match[1]), collations=int(match[2]), accounts=accounts)


def publish_facts(facts: ServerFacts, flags: Path = FLAGS) -> None:
    """At every start: `postgres-version` holds the version word, `collation-differs` is
    there while a database sorts by another version. Raises `OSError` (the caller says so)."""
    version = facts.version
    legacy_keys.set_flag(POSTGRES_VERSION, bool(version), flags, text=version.encode("ascii"))
    legacy_keys.set_flag(COLLATION_DIFFERS, facts.collations > 0, flags)


def read_text_flag(flag: Path) -> str:
    """The word of a flag with text, only when it is a version number; else ""."""
    descriptor = _open_regular(flag, os.O_RDONLY)
    if descriptor is None:
        return ""
    try:
        text = os.read(descriptor, 16).decode("ascii").strip()
    except (OSError, UnicodeDecodeError):
        return ""
    finally:
        os.close(descriptor)
    return text if _VERSION.fullmatch(text) else ""
