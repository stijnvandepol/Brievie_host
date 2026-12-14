"""The state of a start in the two-container form (`/run/brievie/state`, plan T7, S 6.3).

One short word: `ready`, `outcome:<fresh|same|update|adopt>`, `refused:<code>` or
`failed:<step>`; never a value or a path. Files only under `tmp_path`.
"""

import os
import stat
from pathlib import Path

import pytest

from apps.installer import state as start_state
from apps.installer.state import READY, StateFile


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_a_state_is_written_and_read_back(tmp_path: Path) -> None:
    state = StateFile(tmp_path / "state")
    assert state.read() == ""
    for value in ("outcome:update", "refused:compose_too_old_one", "failed:migrate", READY):
        state.write(value)
        assert state.read() == value
    assert stat.S_IMODE((tmp_path / "state").stat().st_mode) == 0o644


def test_the_outcome_is_read_from_the_state(tmp_path: Path) -> None:
    state = StateFile(tmp_path / "state")
    assert state.outcome() == ""
    state.write("outcome:adopt")
    assert state.outcome() == "adopt"
    for value in ("refused:no_space", READY, "outcome:sideways"):
        state.write(value)
        assert state.outcome() == ""


def test_a_write_keeps_the_file_and_its_owner(tmp_path: Path) -> None:
    """entry hands the file to `init` (its two phases write it); a later write, also root's,
    must not replace it by a file `init` can no longer write."""
    state = StateFile(tmp_path / "state")
    state.write("outcome:fresh")
    before = (tmp_path / "state").stat().st_ino
    state.write(READY)
    assert (tmp_path / "state").stat().st_ino == before


def test_the_file_is_prepared_for_its_writer(tmp_path: Path) -> None:
    owners: list[tuple[int, int]] = []

    def chown(handle: int, uid: int, gid: int) -> None:
        assert stat.S_ISREG(os.fstat(handle).st_mode)
        owners.append((uid, gid))

    path = tmp_path / "run" / "state"
    start_state.prepare(path, 10007, chown=chown)
    assert owners == [(10007, 10007)]
    assert path.read_text() == ""
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    StateFile(path).write("refused:hostname")
    start_state.prepare(path, 10007, chown=chown)
    assert StateFile(path).read() == ""


@pytest.mark.parametrize(
    "value",
    ["", "Ready", "outcome:", "refused:/data/documents", "failed:a b", "x" * 80, "ok\nready"],
)
def test_a_state_is_one_plain_word_never_a_value_or_a_path(tmp_path: Path, value: str) -> None:
    with pytest.raises(ValueError, match="not a state"):
        StateFile(tmp_path / "state").write(value)


def test_a_link_in_place_of_the_state_is_refused(tmp_path: Path) -> None:
    (tmp_path / "elsewhere").write_text("")
    (tmp_path / "state").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError, match=r"symbolic links|Too many levels"):
        StateFile(tmp_path / "state").write(READY)
    with pytest.raises(OSError, match=r"symbolic links|Too many levels"):
        start_state.prepare(tmp_path / "state", 10007, chown=lambda *_: None)
    assert (tmp_path / "elsewhere").read_text() == ""
