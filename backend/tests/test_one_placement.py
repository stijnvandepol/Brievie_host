"""placement: each process's own keys, from the vault to memory (S 3.4).

Files only under `tmp_path`; `chown` is injected and recorded (the tests do not run as root).
"""

import os
import stat
from pathlib import Path

import pytest

from apps.common import ids
from apps.installer import placement
from apps.installer.placement import PROCESS_FILES, PlacementError, place, secure_vault

DATABASE_PASSWORDS = ("postgres_password", "owner_password", "app_password", "backup_db_password")
VALUES = {name: f"value-of-{name}-0123456789abcdef" for name in placement.VAULT_NAMES}


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


class Chowns:
    """Records `fchown` calls by the path of the descriptor (Linux: /proc/self/fd)."""

    def __init__(self) -> None:
        self.owners: dict[str, tuple[int, int]] = {}

    def __call__(self, descriptor: int, uid: int, gid: int) -> None:
        self.owners[os.readlink(f"/proc/self/fd/{descriptor}")] = (uid, gid)


def make_vault(root: Path, mode: int = 0o400) -> Path:
    vault = root / "vault"
    vault.mkdir(mode=0o700)
    for name, value in VALUES.items():
        path = vault / name
        path.write_text(f"{value}\n")
        path.chmod(mode)
    return vault


def snapshot(root: Path) -> set[str]:
    return {str(path.relative_to(root)) for path in root.rglob("*")}


def readable(path: Path) -> str:
    path.chmod(0o600)
    try:
        return path.read_text()
    finally:
        path.chmod(0o400)


def test_the_table_is_the_spec() -> None:
    # S 16.1's key column: no process holds a database password in form `one`.
    # S 5.2: postgres gets no entry in placement (no key, no environment file beyond its list).
    assert set(PROCESS_FILES) == set(ids.PROCESSES) - {"entry", "postgres"}
    assert PROCESS_FILES["api"] == ("secret_key", "master_key", "backup_password")
    assert PROCESS_FILES["worker"] == ("secret_key", "master_key")
    assert PROCESS_FILES["intake"] == ("secret_key", "master_key")
    # Export-integration S 5.1: it opens pages to send and seals mail attachments.
    assert PROCESS_FILES["courier"] == ("secret_key", "master_key")
    assert PROCESS_FILES["keeper"] == ("secret_key", "backup_password")
    assert PROCESS_FILES["init"] == ("secret_key",)
    for process in ("caddy", "parser", "publish"):
        assert PROCESS_FILES[process] == ()
    assert "postgres" not in PROCESS_FILES


def test_the_vault_names_are_those_of_init_secrets() -> None:
    from apps.installer import init_secrets

    assert placement.VAULT_NAMES == init_secrets.VAULT_NAMES


def test_who_holds_what_never_crosses_the_lines_of_the_spec() -> None:
    assert "master_key" not in PROCESS_FILES["keeper"]
    assert not {"master_key", "backup_password"} & set(PROCESS_FILES["init"])
    holders = {p for p, names in PROCESS_FILES.items() if "master_key" in names}
    assert holders == {"api", "worker", "intake", "courier"}
    # installation_id is the data's, not a process's key.
    assert all("installation_id" not in names for names in PROCESS_FILES.values())


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="Linux only (CI)")
def test_each_process_directory_holds_exactly_its_files(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    keys = tmp_path / "run" / "keys"
    chowns = Chowns()
    written = place(vault, keys, chown=chowns)

    assert written == sum(len(names) for names in PROCESS_FILES.values())
    assert sorted(p.name for p in keys.iterdir()) == sorted(PROCESS_FILES)
    assert stat.S_IMODE(keys.stat().st_mode) == 0o711
    assert chowns.owners[str(keys)] == (0, 0)
    for process, names in PROCESS_FILES.items():
        directory = keys / process
        row = ids.PROCESSES[process]
        assert sorted(p.name for p in directory.iterdir()) == sorted(names), process
        assert stat.S_IMODE(directory.stat().st_mode) == 0o500, process
        assert chowns.owners[str(directory)] == (row.uid, row.gid), process
        for name in names:
            path = directory / name
            assert stat.S_IMODE(path.stat().st_mode) == 0o400
            assert chowns.owners[str(path)] == (row.uid, row.gid)
            assert readable(path) == f"{VALUES[name]}\n"


def test_the_keeper_init_and_api_miss_what_they_must_miss(tmp_path: Path) -> None:
    keys = tmp_path / "keys"
    place(make_vault(tmp_path), keys, chown=lambda *_: None)
    assert not (keys / "keeper" / "master_key").exists()
    for process in PROCESS_FILES:
        for name in DATABASE_PASSWORDS:
            assert not (keys / process / name).exists()
    assert not (keys / "init" / "master_key").exists()
    assert not (keys / "init" / "backup_password").exists()
    assert all(list((keys / p).iterdir()) == [] for p in ("caddy", "parser", "publish"))


def test_a_file_from_an_earlier_start_that_is_no_longer_listed_is_removed(
    tmp_path: Path,
) -> None:
    vault = make_vault(tmp_path)
    keys = tmp_path / "keys"
    place(vault, keys, chown=lambda *_: None)
    keeper = keys / "keeper"
    keeper.chmod(0o700)
    (keeper / "master_key").write_text("an old copy\n")
    (keeper / "leftover").write_text("x\n")
    os.symlink(vault / "master_key", keeper / "link")
    keeper.chmod(0o500)

    place(vault, keys, chown=lambda *_: None)

    assert sorted(p.name for p in keeper.iterdir()) == sorted(PROCESS_FILES["keeper"])
    assert stat.S_IMODE(keeper.stat().st_mode) == 0o500


def test_a_second_place_writes_the_same_values(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    keys = tmp_path / "keys"
    place(vault, keys, chown=lambda *_: None)
    first = {p: readable(keys / "api" / p) for p in PROCESS_FILES["api"]}
    place(vault, keys, chown=lambda *_: None)
    assert {p: readable(keys / "api" / p) for p in PROCESS_FILES["api"]} == first


@pytest.mark.parametrize("mode", [0o440, 0o600, 0o404, 0o644])
def test_a_vault_file_of_another_mode_refuses_and_writes_nothing(tmp_path: Path, mode: int) -> None:
    vault = make_vault(tmp_path)
    (vault / "master_key").chmod(mode)
    keys = tmp_path / "keys"
    with pytest.raises(PlacementError) as caught:
        place(vault, keys, chown=lambda *_: None)
    assert caught.value.code == "vault_unsafe"
    assert not keys.exists()


def test_a_link_in_the_vault_refuses_and_writes_nothing(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    outside = tmp_path / "outside"
    outside.write_text("planted\n")
    outside.chmod(0o400)
    (vault / "backup_password").unlink()
    os.symlink(outside, vault / "backup_password")
    keys = tmp_path / "keys"
    with pytest.raises(PlacementError) as caught:
        place(vault, keys, chown=lambda *_: None)
    assert caught.value.code == "vault_unsafe"
    assert not keys.exists()


@pytest.mark.parametrize("content", ["", "\n", "  \n"])
def test_an_empty_vault_file_refuses(tmp_path: Path, content: str) -> None:
    vault = make_vault(tmp_path)
    path = vault / "secret_key"
    path.chmod(0o600)
    path.write_text(content)
    path.chmod(0o400)
    with pytest.raises(PlacementError) as caught:
        place(vault, tmp_path / "keys", chown=lambda *_: None)
    assert caught.value.code == "vault_unsafe"


def test_a_missing_vault_file_refuses(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    (vault / "backup_password").unlink()
    with pytest.raises(PlacementError) as caught:
        place(vault, tmp_path / "keys", chown=lambda *_: None)
    assert caught.value.code == "vault_unsafe"
    assert not (tmp_path / "keys").exists()


def test_a_vault_that_is_a_link_refuses(tmp_path: Path) -> None:
    real = make_vault(tmp_path)
    os.symlink(real, tmp_path / "linked")
    with pytest.raises(PlacementError) as caught:
        place(tmp_path / "linked", tmp_path / "keys", chown=lambda *_: None)
    assert caught.value.code == "directory_missing"


def test_a_process_directory_that_is_a_link_refuses(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    keys = tmp_path / "keys"
    keys.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, keys / "api")
    with pytest.raises(PlacementError):
        place(vault, keys, chown=lambda *_: None)
    assert list(elsewhere.iterdir()) == []


def test_the_error_never_holds_a_value(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    (vault / "master_key").chmod(0o644)
    with pytest.raises(PlacementError) as caught:
        place(vault, tmp_path / "keys", chown=lambda *_: None)
    assert all(value not in str(caught.value) for value in VALUES.values())


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="Linux only (CI)")
def test_secure_vault_gives_every_file_and_the_directory_to_root(tmp_path: Path) -> None:
    vault = make_vault(tmp_path, mode=0o600)
    vault.chmod(0o755)
    chowns = Chowns()
    secure_vault(vault, chown=chowns)
    assert stat.S_IMODE(vault.stat().st_mode) == 0o700
    assert chowns.owners[str(vault)] == (0, 0)
    for name in placement.VAULT_NAMES:
        assert stat.S_IMODE((vault / name).stat().st_mode) == 0o400
        assert chowns.owners[str(vault / name)] == (0, 0)


def test_secure_vault_refuses_an_open_file_and_a_link(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    (vault / "master_key").chmod(0o440)
    with pytest.raises(PlacementError):
        secure_vault(vault, chown=lambda *_: None)
    (vault / "master_key").chmod(0o400)
    (vault / "secret_key").unlink()
    os.symlink(vault / "master_key", vault / "secret_key")
    with pytest.raises(PlacementError):
        secure_vault(vault, chown=lambda *_: None)


def test_file_variables_name_each_key_path() -> None:
    root = Path("/run/brievie/keys")
    assert placement.file_variables("keeper") == {
        "SECRET_KEY_FILE": "/run/brievie/keys/keeper/secret_key",
        "BRIEVIE_BACKUP_PASSWORD_FILE": "/run/brievie/keys/keeper/backup_password",
    }
    assert placement.file_variables("parser", root) == {}
    assert set(placement.FILE_VARIABLES) == {"secret_key", "master_key", "backup_password"}
    assert not any("DATABASE" in variable for variable in placement.FILE_VARIABLES.values())


def test_a_dormant_password_in_the_vault_is_never_placed(tmp_path: Path) -> None:
    keys = tmp_path / "keys"
    place(make_vault(tmp_path), keys, chown=lambda *_: None)
    placed = {path.name for path in keys.rglob("*") if path.is_file()}
    assert not placed & set(DATABASE_PASSWORDS)
