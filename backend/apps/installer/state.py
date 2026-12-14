"""The state of a start in the supervised forms (two containers S 6.2, 6.3; one container
S 6.2, 6.4).

One word in `/run/brievie/state` (tmpfs: gone when the container stops), read by the
services' run scripts (`entry.become`), the health check and the phases:

- `outcome:<fresh|same|update|adopt>`: the check let the start go on; `init-migrate` may run;
- `ready`: migrated and recorded; the services start;
- `refused:<code>`: the gate, the key step or (form one) the judgement of the database volume
  refused; nothing was changed;
- `failed:<step>`: a step failed (`check`, `backup`, `migrate`, or one of `entry`'s own:
  `keys`, `ownership`, `settings`, `environment`, `capabilities`, `entry`, and in form one
  `database` (`initdb`, the start-step server or its stop) and `claim`).

Never a value of a setting, a key or a path: a state is a plain word (`write` refuses
anything else). `entry` (root) makes the file and hands it to `init`, whose two phases write
it; the keeper only reads it, and no service can write it.

Pure: no Django, no database.
"""

import contextlib
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path

STATE_PATH = Path("/run/brievie/state")
READY = "ready"
OUTCOME = "outcome:"
REFUSED = "refused:"
FAILED = "failed:"
OUTCOMES = frozenset({"fresh", "same", "update", "adopt"})
_WORD = re.compile(r"[a-z]{1,16}(:[a-z0-9_]{1,48})?")
_MAX_READ = 256


def _check(value: str) -> str:
    if _WORD.fullmatch(value) is None or (value.endswith(":")):
        raise ValueError("not a state")
    return value


def _open_for_writing(path: Path, *, create: bool) -> int:
    """`path` opened for writing without following a link; a regular file only."""
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        handle = os.open(path, flags)
    except FileNotFoundError:
        if not create:
            raise
        handle = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError(f"{path.name} is not a plain file")
    except BaseException:
        os.close(handle)
        raise
    return handle


class StateFile:
    """The state file. `write` writes in place (the file keeps its owner, so `init` can
    write what `entry` prepared for it); a reader may see it empty for a moment, which every
    reader takes as "not ready"."""

    def __init__(self, path: Path = STATE_PATH) -> None:
        self.path = path

    def write(self, value: str) -> None:
        data = f"{_check(value)}\n".encode("ascii")
        self.path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        handle = _open_for_writing(self.path, create=True)
        try:
            os.ftruncate(handle, 0)
            view = memoryview(data)
            while view:
                view = view[os.write(handle, view) :]
        finally:
            os.close(handle)

    def read(self) -> str:
        """The state, or "" when there is none (yet) or it cannot be read."""
        try:
            with open(self.path, encoding="ascii") as handle:
                return handle.read(_MAX_READ).strip()
        except (OSError, UnicodeDecodeError):
            return ""

    def outcome(self) -> str:
        """The check's outcome (`fresh`, `same`, `update`, `adopt`), or ""."""
        current = self.read()
        if not current.startswith(OUTCOME):
            return ""
        outcome = current[len(OUTCOME) :]
        return outcome if outcome in OUTCOMES else ""


def prepare(path: Path, uid: int, *, chown: Callable[[int, int, int], None] = os.fchown) -> None:
    """Empties the state file (made when missing, `0644`, parents `0755`) and gives it to
    `uid` and its group: `entry` does this as root before it runs the check as `init`."""
    path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    handle = _open_for_writing(path, create=True)
    try:
        os.ftruncate(handle, 0)
        os.fchmod(handle, 0o644)
        chown(handle, uid, uid)
    finally:
        with contextlib.suppress(OSError):
            os.close(handle)
