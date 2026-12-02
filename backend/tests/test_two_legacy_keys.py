"""legacy_keys: the old role volumes' key copies, wiped after a move (spec S 7.2, plan T9).

Files only under `tmp_path`; whether a role directory is a mount point is injected (the
tests do not run in the container). Nothing here reads a key: the "keys" are made-up text.
"""

import errno
import os
import stat
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from apps.installer import init_secrets, legacy_keys, placement
from apps.installer.legacy_keys import ROLES

VALUE = "made-up-value-0123456789abcdef\n"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def make_vault(root: Path, names: Iterable[str] = placement.VAULT_NAMES) -> Path:
    vault = root / "vault"
    vault.mkdir(mode=0o700)
    for name in names:
        (vault / name).write_text(VALUE)
        (vault / name).chmod(0o400)
    return vault


def make_roles(root: Path, roles: Iterable[str] = ROLES) -> Path:
    """The four old role volumes as the nine-service `init-secrets` left them."""
    legacy = root / "legacy-keys"
    legacy.mkdir()
    for role in roles:
        directory = legacy / role
        directory.mkdir(mode=0o700)
        for name in init_secrets.ROLE_FILES[role]:
            (directory / name).write_text(VALUE)
            (directory / name).chmod(0o400)
    return legacy


def mounted(legacy: Path, roles: Iterable[str] = ROLES) -> Callable[[str], bool]:
    wanted = {str(legacy / role) for role in roles}
    return lambda path: str(path) in wanted


def key_files(directory: Path) -> set[str]:
    return {p.name for p in directory.iterdir()} & set(placement.VAULT_NAMES)


def test_the_names_and_roles_are_those_of_the_old_form() -> None:
    assert Path("/legacy-keys") == legacy_keys.ROOT
    assert ROLES == ("api", "keeper", "init", "intake")
    assert set(ROLES) == set(init_secrets.ROLE_FILES) - {"postgres"}
    assert legacy_keys.VAULT_NAMES == init_secrets.VAULT_NAMES
    # The old init-secrets' own temporary files hold a key too (an interrupted write).
    assert legacy_keys.TEMPORARY.pattern == init_secrets._TEMPORARY.pattern


def test_only_listed_names_go_and_an_unknown_file_stays(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path)
    (legacy / "api" / "notes.txt").write_text("not a key")
    (legacy / "init" / ".master_key.tmp-0123456789abcdef").write_text(VALUE)

    removed = legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))

    assert removed == sum(len(init_secrets.ROLE_FILES[role]) for role in ROLES) + 1
    for role in ROLES:
        assert key_files(legacy / role) == set()
        assert (legacy / role / legacy_keys.EMPTIED).is_file()
    assert (legacy / "api" / "notes.txt").read_text() == "not a key"
    assert not (legacy / "init" / ".master_key.tmp-0123456789abcdef").exists()
    # The vault itself is never touched, apart from the marker.
    assert key_files(vault) == set(placement.VAULT_NAMES)


def test_a_link_named_master_key_is_unlinked_and_its_target_untouched(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path)
    target = tmp_path / "elsewhere"
    target.write_text(VALUE)
    (legacy / "keeper" / "master_key").symlink_to(target)

    legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))

    assert not os.path.lexists(legacy / "keeper" / "master_key")
    assert target.read_text() == VALUE
    # Nor is a key in the vault followed through a link in a role directory.
    assert (vault / "master_key").read_text() == VALUE


def test_an_incomplete_vault_removes_nothing(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path)
    before = {role: key_files(legacy / role) for role in ROLES}

    removed = legacy_keys.wipe(legacy, vault_complete=False, vault=vault, is_mount=mounted(legacy))
    assert removed == 0

    assert {role: key_files(legacy / role) for role in ROLES} == before
    assert not (legacy / "api" / legacy_keys.EMPTIED).exists()
    assert not legacy_keys.is_marked(vault)


@pytest.mark.parametrize("missing", ["master_key", "app_password", "installation_id"])
def test_the_vault_is_complete_only_with_all_eight_regular_files(
    tmp_path: Path, missing: str
) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    complete = make_vault(tmp_path / "a")
    assert legacy_keys.vault_is_complete(complete)
    partial = make_vault(tmp_path / "b", [n for n in placement.VAULT_NAMES if n != missing])
    assert not legacy_keys.vault_is_complete(partial)
    # An empty file, a link or a directory in place of a key is no key.
    (partial / missing).write_text("")
    assert not legacy_keys.vault_is_complete(partial)
    (partial / missing).unlink()
    (partial / missing).symlink_to(complete / missing)
    assert not legacy_keys.vault_is_complete(partial)
    (partial / missing).unlink()
    (partial / missing).mkdir()
    assert not legacy_keys.vault_is_complete(partial)
    assert not legacy_keys.vault_is_complete(tmp_path / "no-vault")


def test_unmounted_roles_are_skipped_and_no_marker_is_written(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path)
    only = ("api", "keeper", "init")

    legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy, only))

    for role in only:
        assert key_files(legacy / role) == set()
    # A directory that is not a mount point (an image directory, not the old volume) stays.
    assert key_files(legacy / "intake") == set(init_secrets.ROLE_FILES["intake"])
    assert not legacy_keys.is_marked(vault)


def test_nothing_mounted_changes_nothing(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    assert legacy_keys.wipe(tmp_path / "absent", vault_complete=True, vault=vault) == 0
    assert not legacy_keys.is_marked(vault)


def test_the_marker_is_written_only_when_all_four_are_empty(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path)
    # A directory named like a key cannot be removed here: it keeps the marker away.
    (legacy / "intake" / "secret_key").unlink()
    (legacy / "intake" / "secret_key").mkdir()

    legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))
    assert not legacy_keys.is_marked(vault)

    (legacy / "intake" / "secret_key").rmdir()
    legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))
    assert legacy_keys.is_marked(vault)
    marker = os.lstat(vault / legacy_keys.MARKER)
    assert stat.S_ISREG(marker.st_mode)
    assert stat.S_IMODE(marker.st_mode) == 0o400
    assert marker.st_size == 0


def test_a_second_wipe_finds_nothing_and_keeps_the_marker(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path)
    legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))
    assert legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy)) == 0
    assert legacy_keys.is_marked(vault)


def test_a_link_in_place_of_a_role_directory_is_not_followed(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    legacy = make_roles(tmp_path, ("keeper", "init", "intake"))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "master_key").write_text(VALUE)
    (legacy / "api").symlink_to(elsewhere)

    with pytest.raises(OSError, match=r"symbolic links|Not a directory") as caught:
        legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))
    assert caught.value.errno in (errno.ELOOP, errno.ENOTDIR)

    assert (elsewhere / "master_key").read_text() == VALUE
    assert not legacy_keys.is_marked(vault)


def test_a_role_directory_that_is_the_vault_wipes_nothing(tmp_path: Path) -> None:
    """A wrong line in the moving variant (`- secrets:/legacy-keys/api`) mounts the vault a
    second time: the wipe must not empty the only vault, nor any other role first (review
    of PR #74, lifecycle L1). Here the vault directory itself stands at the role's place."""
    legacy = make_roles(tmp_path, ("keeper", "init", "intake"))
    vault = make_vault(tmp_path).rename(legacy / "api")
    before = {role: key_files(legacy / role) for role in ("keeper", "init", "intake")}

    with pytest.raises(OSError, match="is the vault"):
        legacy_keys.wipe(legacy, vault_complete=True, vault=vault, is_mount=mounted(legacy))

    assert key_files(vault) == set(placement.VAULT_NAMES)
    assert {role: key_files(legacy / role) for role in before} == before
    assert not (legacy / "keeper" / legacy_keys.EMPTIED).exists()
    assert not legacy_keys.is_marked(vault)


def test_a_marker_that_is_a_link_does_not_count(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    (tmp_path / "file").write_text("")
    (vault / legacy_keys.MARKER).symlink_to(tmp_path / "file")
    assert not legacy_keys.is_marked(vault)


def test_the_marker_goes_when_the_old_form_ran_again(tmp_path: Path) -> None:
    """The old init-secrets gives the vault to 10001 at every run and refills the role
    volumes: a marker then says something that is no longer true."""
    vault = make_vault(tmp_path)
    legacy_keys.mark_wiped(vault)
    own = os.getuid()

    # Owned as the new form leaves it: the marker stays.
    assert not legacy_keys.forget_if_old_form_ran(vault, new_form_owner=own)
    assert legacy_keys.is_marked(vault)
    # Owned by anybody else (the old form): it goes.
    assert legacy_keys.forget_if_old_form_ran(vault, new_form_owner=own + 1)
    assert not legacy_keys.is_marked(vault)
    assert key_files(vault) == set(placement.VAULT_NAMES)
    # No vault, or no marker: nothing to do.
    assert not legacy_keys.forget_if_old_form_ran(vault, new_form_owner=own + 1)
    assert not legacy_keys.forget_if_old_form_ran(tmp_path / "none", new_form_owner=own + 1)


def test_the_flag_is_published_for_the_api_at_every_start(tmp_path: Path) -> None:
    vault = make_vault(tmp_path)
    flags = tmp_path / "run" / "flags"

    assert not legacy_keys.publish(vault, flags)
    assert not legacy_keys.flag_is_set(flags / legacy_keys.MARKER)

    legacy_keys.mark_wiped(vault)
    assert legacy_keys.publish(vault, flags)
    flag = flags / legacy_keys.MARKER
    assert legacy_keys.flag_is_set(flag)
    info = os.lstat(flag)
    assert (stat.S_IMODE(info.st_mode), info.st_size) == (0o644, 0)
    assert stat.S_IMODE(os.lstat(flags).st_mode) == 0o755

    # The marker gone (the old form ran again): the flag goes at the next start.
    (vault / legacy_keys.MARKER).unlink()
    assert not legacy_keys.publish(vault, flags)
    assert not legacy_keys.flag_is_set(flag)


def test_a_flag_that_is_a_link_does_not_count(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("")
    (tmp_path / "flag").symlink_to(tmp_path / "file")
    assert not legacy_keys.flag_is_set(tmp_path / "flag")
    assert not legacy_keys.flag_is_set(tmp_path / "missing")


def test_mounted_roles_lists_mount_points_only(tmp_path: Path) -> None:
    legacy = make_roles(tmp_path)
    assert legacy_keys.mounted_roles(legacy, is_mount=mounted(legacy)) == ROLES
    assert legacy_keys.mounted_roles(legacy, is_mount=mounted(legacy, ["init"])) == ("init",)
    assert legacy_keys.mounted_roles(legacy, is_mount=lambda path: False) == ()


def test_the_module_stays_free_of_django() -> None:
    source = Path(legacy_keys.__file__).read_text()
    assert "django" not in source.lower().replace("no django", "")
    assert "import apps.backup" not in source
    assert "from apps.backup" not in source
