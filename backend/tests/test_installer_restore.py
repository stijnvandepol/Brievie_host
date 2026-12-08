"""The compose restore: its order, its refusals, and the one place it removes files."""

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from pytest_django import Settings

from apps.backup import safepaths
from apps.backup.errors import BackupError
from apps.installer import init_secrets, restore_install
from apps.installer.restore_install import StepError, Steps, remove_staging, run

SELFHOST = (Path(__file__).resolve().parents[2] / "docs" / "SELFHOST.md").read_text()


@pytest.fixture(autouse=True)
def _test_root(tmp_path: Path) -> Iterator[None]:
    """The only place a test may remove files (the suite installs the same in conftest)."""
    safepaths.allow_test_root(tmp_path)
    yield
    safepaths.clear_test_root()


RUN = "11111111-1111-4111-8111-111111111111"


class Log:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.said: list[str] = []
        self.complained: list[str] = []
        self.sessions = 0
        self.data = False
        self.fail_at = ""

    def step(self, name: str) -> None:
        self.calls.append(name)
        if self.fail_at == name:
            raise StepError(f"{name} mislukt.")

    def steps(self) -> Steps:
        def fetch(wanted: str | None) -> str:
            self.step(f"fetch:{wanted}")
            return RUN

        def verify() -> str:
            self.step("verify")
            return "Het herstel is gecontroleerd."

        return Steps(
            open_sessions=lambda: self.sessions,
            has_data=lambda: self.data,
            fetch=fetch,
            check=lambda found: self.step(f"check:{found}"),
            reset_database=lambda: self.step("reset"),
            load_database=lambda found: self.step(f"database:{found}"),
            load_files=lambda found: self.step(f"files:{found}"),
            adopt_id=lambda: self.step("adopt_id"),
            verify=verify,
            clean_staging=lambda: self.calls.append("clean"),
        )

    def go(self, *, run_id: str | None = None, replace_data: bool = False) -> int:
        return run(
            self.steps(),
            run_id=run_id,
            replace=replace_data,
            say=self.said.append,
            complain=self.complained.append,
        )


def test_the_steps_run_in_the_order_of_the_wrapper() -> None:
    log = Log()
    assert log.go() == 0
    assert log.calls == [
        "fetch:None",
        f"check:{RUN}",
        "reset",
        f"database:{RUN}",
        f"files:{RUN}",
        "adopt_id",
        "verify",
        "clean",
    ]
    assert log.said[-1].startswith("Herstel gelukt.")
    assert "docker compose up -d" in log.said[-1]


def test_a_chosen_run_is_the_one_fetched() -> None:
    log = Log()
    log.go(run_id="pre-update-0.5.0")
    assert log.calls[0] == "fetch:pre-update-0.5.0"


def test_running_services_refuse_before_anything_changes() -> None:
    log = Log()
    log.sessions = 2
    assert log.go(replace_data=True) == 1
    assert log.calls == []
    assert "docker compose stop api worker intake keeper caddy" in log.complained[0]
    assert log.complained[0].endswith("Er is niets veranderd.")


def test_data_is_replaced_only_when_asked() -> None:
    log = Log()
    log.data = True
    assert log.go() == 1
    assert log.calls == []
    assert "--replace" in log.complained[0]
    assert log.go(replace_data=True) == 0


@pytest.mark.parametrize(
    ("failing", "later"),
    [
        ("fetch:None", ["check", "reset", "database", "files"]),
        (f"check:{RUN}", ["reset", "database", "files"]),
        ("reset", ["database", "files", "adopt_id"]),
        (f"database:{RUN}", ["files", "adopt_id", "verify"]),
        (f"files:{RUN}", ["adopt_id", "verify"]),
        ("verify", []),
    ],
)
def test_a_failing_step_stops_the_rest_and_cleans_up(failing: str, later: list[str]) -> None:
    log = Log()
    log.fail_at = failing
    assert log.go() == 1
    assert log.complained == [f"{failing} mislukt."]
    assert log.calls[-1] == "clean"
    for name in later:
        assert not any(call.startswith(name) for call in log.calls)
    assert log.said[-1] != "Herstel gelukt."


def test_nothing_is_reset_when_the_back_up_does_not_open() -> None:
    log = Log()
    log.fail_at = "fetch:None"
    log.go()
    assert "reset" not in log.calls


def test_no_sentence_holds_a_key_or_password() -> None:
    log = Log()
    log.go()
    text = " ".join(log.said + log.complained)
    assert "BRIEVIE_MASTER_KEY" not in text
    assert "postgres://" not in text


# --- the staging folder ---


def make_staging(tmp_path: Path) -> Path:
    staging = tmp_path / "staging"
    staging.mkdir()
    return staging


def test_the_staging_files_of_the_list_are_removed(tmp_path: Path) -> None:
    staging = make_staging(tmp_path)
    (staging / "env").write_text("BRIEVIE_MASTER_KEY=x\n")
    (staging / "manifest.json").write_text("{}")
    (staging / "other.txt").write_text("keep")
    assert remove_staging(staging) == 2
    assert sorted(entry.name for entry in staging.iterdir()) == ["other.txt"]


def test_a_missing_file_and_a_second_call_are_fine(tmp_path: Path) -> None:
    staging = make_staging(tmp_path)
    assert remove_staging(staging) == 0
    assert remove_staging(staging) == 0


def test_a_link_in_place_of_a_staging_file_is_removed_not_followed(tmp_path: Path) -> None:
    staging = make_staging(tmp_path)
    victim = tmp_path / "victim"
    victim.write_text("keep me")
    os.symlink(victim, staging / "env")
    assert remove_staging(staging) == 1
    assert victim.read_text() == "keep me"


def test_a_folder_that_is_not_the_staging_folder_is_refused(tmp_path: Path) -> None:
    outside = Path("/etc")
    with pytest.raises(BackupError) as caught:
        remove_staging(outside)
    assert caught.value.code == "unsafe_path"
    elsewhere = Path("/data/documents")
    with pytest.raises(BackupError):
        remove_staging(elsewhere)


def test_a_link_as_the_staging_folder_is_refused(tmp_path: Path) -> None:
    real = make_staging(tmp_path)
    (real / "env").write_text("x")
    link = tmp_path / "linked"
    os.symlink(real, link)
    with pytest.raises(BackupError):
        remove_staging(link)
    assert (real / "env").exists()


def test_the_default_staging_folder_is_the_one_the_restore_allows() -> None:
    assert restore_install.STAGING == safepaths.RESTORE_STAGING
    assert replace(Log().steps()) is not None


# --- the installation id ---


def test_the_vault_id_replaces_the_one_of_the_restored_data(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    config = tmp_path / "config"
    vault.mkdir()
    config.mkdir()
    (vault / "installation_id").write_text("ab" * 16 + "\n")
    (config / "installation-id").write_text("cd" * 16 + "\n")
    (config / "manifest.json").write_text("{}")
    owner = (os.getuid(), os.getgid())
    assert init_secrets.adopt_installation_id(vault, config, owner) == "ab" * 16
    assert (config / "installation-id").read_text().strip() == "ab" * 16
    assert (config / "manifest.json").read_text() == "{}"


def test_a_vault_without_an_id_changes_nothing(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    config = tmp_path / "config"
    vault.mkdir()
    config.mkdir()
    (config / "installation-id").write_text("cd" * 16 + "\n")
    with pytest.raises(init_secrets.InitSecretsError):
        init_secrets.adopt_installation_id(vault, config, (os.getuid(), os.getgid()))
    assert (config / "installation-id").read_text().strip() == "cd" * 16


def test_the_printed_way_back_is_the_documented_one() -> None:
    from apps.installer.prepare import way_back
    from apps.installer.restore_install import restore_commands
    from apps.updates.release import Version

    selfhost = (Path(__file__).resolve().parents[2] / "docs" / "SELFHOST.md").read_text()
    printed = way_back(Version.parse("0.5.0"))
    for line in restore_commands("pre-update-0.5.0"):
        assert line in printed
    for line in restore_commands("pre-update-<version>"):
        assert line in selfhost
    # The old, wrong form must not come back.
    assert "admin restore" not in printed
    assert "--profile admin" in printed
    assert "restore_install pre-update-0.5.0 --replace" in printed
    assert "docker compose stop api worker intake keeper caddy" in printed


# --- the two-container form (plan T8) ------------------------------------------------------


def test_the_two_container_restore_is_three_lines() -> None:
    from apps.installer.restore_install import restore_commands

    # The plan's three lines; the third is `up -d`, not `start`: on a new machine there is no
    # container to start, and on the way back `start` would run the failed version again.
    assert restore_commands("", "", layout="two") == [
        "docker compose stop brievie",
        "docker compose run --rm brievie restore_install --replace",
        "docker compose up -d",
    ]


def test_the_two_container_way_back_is_the_same_line_with_the_name() -> None:
    from apps.installer.restore_install import restore_commands

    # The restore finds the emergency back-up in /update-backup itself (as the update made it
    # there, plan T7): no extra mount on the line.
    assert restore_commands("pre-update-0.5.0", layout="two") == [
        "docker compose stop brievie",
        "docker compose run --rm brievie restore_install pre-update-0.5.0 --replace",
        "docker compose up -d",
    ]


def test_without_a_destination_the_restore_reads_the_update_backup_volume(
    settings: Settings,
) -> None:
    from apps.installer import restore_runtime

    settings.BRIEVIE_LAYOUT = "two"
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = ""
    settings.BRIEVIE_BACKUP_MOUNT = "/backup"
    restore_runtime.use_update_backup_without_destination()
    assert settings.BRIEVIE_BACKUP_DIR_SET is True
    assert str(safepaths.UPDATE_BACKUP_MOUNT) == settings.BRIEVIE_BACKUP_MOUNT


@pytest.mark.parametrize(
    ("layout", "folder", "repository"),
    [
        ("two", True, ""),
        ("two", False, "rest:https://backup.example.invalid/x"),
        ("services", False, ""),
    ],
)
def test_a_destination_of_the_users_or_the_old_form_is_left_alone(
    settings: Settings, layout: str, folder: bool, repository: str
) -> None:
    from apps.installer import restore_runtime

    settings.BRIEVIE_LAYOUT = layout
    settings.BRIEVIE_BACKUP_DIR_SET = folder
    settings.BRIEVIE_BACKUP_REPOSITORY = repository
    settings.BRIEVIE_BACKUP_MOUNT = "/backup"
    restore_runtime.use_update_backup_without_destination()
    assert settings.BRIEVIE_BACKUP_DIR_SET is folder
    assert settings.BRIEVIE_BACKUP_MOUNT == "/backup"


def test_every_role_of_a_running_brievie_counts_as_a_session() -> None:
    from apps.installer import restore_runtime

    # Also the superuser: init's check phase and a migration that is still running.
    assert set(restore_runtime.session_roles("postgres")) == {
        "brievie_app",
        "brievie_backup",
        "brievie_owner",
        "postgres",
    }


def test_both_forms_are_the_documented_ones() -> None:
    from apps.installer.restore_install import restore_commands

    selfhost = (Path(__file__).resolve().parents[2] / "docs" / "SELFHOST.md").read_text()
    blocks = selfhost.split("```")[1::2]
    for lines in (
        restore_commands("pre-update-<version>"),
        restore_commands("pre-update-<version>", layout="two"),
        restore_commands("", "", layout="two"),
    ):
        # Each list is one fenced block, in this order, as a person types it.
        assert "\n".join(lines) in [block.strip() for block in blocks], lines


def test_the_printed_way_back_of_the_two_container_form() -> None:
    from apps.installer.prepare import way_back
    from apps.installer.restore_install import restore_commands
    from apps.updates.release import Version

    printed = way_back(Version.parse("0.5.0"), layout="two")
    for line in restore_commands("pre-update-0.5.0", layout="two"):
        assert line in printed
    assert "--profile admin" not in printed
    assert "api worker" not in printed
    assert "BRIEVIE_BACKUP_DIR" not in printed


def test_the_old_forms_way_back_is_the_documented_one() -> None:
    """After a first move whose migration failed (data before the two-container form), the
    printed lines are the ones SELFHOST 24a gives under "The way back" (PR #74, M2)."""
    from apps.installer.prepare import old_form_way_back, way_back
    from apps.updates.release import Version

    printed = way_back(
        Version.parse("0.6.1"), "pre-update-0.6.1", layout="two", installed=Version.parse("0.5.3")
    )
    first, then = old_form_way_back("pre-update-<version>")
    # Every line is a line of a fenced block, without the indent of the list item it stands
    # in. The order of the one-container move (stop, release the claim, give the owners back)
    # is the code's `one_way_back`; this old function's two lines are parts of those blocks
    # (Task 12 of 0.7.0 rewrote 24a for the one container).
    lines_in_blocks = {
        line.strip()
        for block in SELFHOST.split("```")[1::2]
        for line in block.splitlines()
        if line.strip()
    }
    for lines in (first, then):
        for line in lines:
            assert line in lines_in_blocks, line
    for line in [
        *old_form_way_back("pre-update-0.6.1")[0],
        *old_form_way_back("pre-update-0.6.1")[1],
    ]:
        assert f"  {line}\n" in printed + "\n", line
    # Data of a two-container version keeps the two-container way back.
    same_form = way_back(
        Version.parse("0.6.1"), "pre-update-0.6.1", layout="two", installed=Version.parse("0.6.0")
    )
    assert "--profile admin" not in same_form


def test_a_restore_over_a_running_brievie_names_the_one_service() -> None:
    log = Log()
    log.sessions = 2
    assert (
        run(
            log.steps(),
            run_id=None,
            replace=True,
            say=log.said.append,
            complain=log.complained.append,
            layout="two",
        )
        == 1
    )
    assert log.calls == []
    assert "docker compose stop brievie" in log.complained[0]
    assert "api worker" not in log.complained[0]


def test_a_restore_in_the_two_container_form_says_how_to_start_again() -> None:
    log = Log()
    assert (
        run(
            log.steps(),
            run_id=None,
            replace=False,
            say=log.said.append,
            complain=log.complained.append,
            layout="two",
        )
        == 0
    )
    assert "docker compose up -d" in log.said[-1]


def test_the_staging_folder_of_each_form_is_one_the_restore_allows() -> None:
    # In the two-container form /out is on the read-only root and holds the mount of
    # PostgreSQL's password: the restore stages on the one-off container's tmpfs instead.
    assert restore_install.staging("services") == safepaths.RESTORE_STAGING
    assert restore_install.staging("two") == safepaths.RESTORE_STAGING_TWO
    assert safepaths.out_dir_rule(safepaths.RESTORE_STAGING_TWO) == Path("/run/restore")


def test_the_vault_of_each_form() -> None:
    from apps.installer import restore_runtime

    # The installation id is read from where the vault is: /run/brievie in the old admin
    # container, /vault (root's) in the two-container form.
    assert restore_runtime.vault_for("services") == Path("/run/brievie")
    assert restore_runtime.vault_for("two") == Path("/vault")


# --- the one-container form (one container S 8.3, S 10; plan Task 7) -------------------------


def test_the_one_container_restore_is_the_two_container_forms_three_lines() -> None:
    from apps.installer.restore_install import restore_commands

    for label in ("", "pre-update-0.7.0"):
        assert restore_commands(label, layout="one") == restore_commands(label, layout="two")


def test_a_restore_over_a_running_brievie_names_the_one_service_in_form_one() -> None:
    log = Log()
    log.sessions = 1
    assert (
        run(
            log.steps(),
            run_id=None,
            replace=True,
            say=log.said.append,
            complain=log.complained.append,
            layout="one",
        )
        == 1
    )
    assert "docker compose stop brievie" in log.complained[0]
    assert "api worker" not in log.complained[0]


def test_way_back_after_migration_starts_with_release() -> None:
    """S 8.3: after a migration the way back is the old file's restore of
    `pre-update-0.7.0`, after `database --release` (the claim line would stop the official
    image's PostgreSQL). Stop first (the release takes the volume's lock), then the release,
    then with the previous file the restore and the start."""
    from apps.installer.prepare import way_back
    from apps.installer.restore_install import RELEASE_COMMAND, restore_commands
    from apps.updates.release import Version

    assert RELEASE_COMMAND == "docker compose run --rm brievie database --release"
    full = way_back(Version.parse("0.7.0"), layout="one", installed=Version.parse("0.6.0"))
    # The two-container way back first; the nine-service one follows, labelled (Task 9).
    printed, nine = full.split("negen diensten", 1)
    assert nine
    stop, restore, start = restore_commands("pre-update-0.7.0", layout="one")
    # A 0.6.0 file's restore needs its PostgreSQL first (Task 9, job one-switch).
    up = "docker compose up -d postgres"
    positions = [printed.index(f"  {line}\n") for line in (stop, RELEASE_COMMAND, up, restore)]
    positions.append(printed.index(f"  {start}\n"))
    assert positions == sorted(positions)
    # The first one-off is the release; the restore comes after the old file is back.
    assert printed.index("docker compose run --rm brievie") == printed.index(RELEASE_COMMAND)
    assert printed.index("compose-bestand terug") < printed.index(restore)
    assert "--profile admin" not in printed
    assert "api worker" not in printed
    assert "BRIEVIE_BACKUP_DIR" not in printed


def test_the_restore_says_how_to_reach_the_database_in_each_form() -> None:
    from apps.installer.restore_runtime import unreachable_sentence

    assert "docker compose up -d postgres" in unreachable_sentence("two")
    assert "postgres" not in unreachable_sentence("one").replace("PostgreSQL", "")
    assert "Er is niets veranderd." in unreachable_sentence("one")


def test_the_way_back_of_data_from_the_nine_service_file_is_printed_after_it() -> None:
    """Task 9 (Task 7 review): data of 0.6.x in one container may have come from the
    nine-service file, which has no `brievie` service. Its way back is printed too: with this
    file the stop and the release, then `ownership --legacy` (the old owners back); then with
    that file its own restore of the same back-up and its start. Data of a one-container
    version gets only the one-container lines."""
    from apps.installer.prepare import way_back
    from apps.installer.restore_install import RELEASE_COMMAND, restore_commands
    from apps.updates.release import Version

    full = way_back(Version.parse("0.7.0"), layout="one", installed=Version.parse("0.6.0"))
    _, nine = full.split("negen diensten", 1)
    legacy = "  docker compose run --rm brievie ownership --legacy\n"
    restore = restore_commands("pre-update-0.7.0", layout="services")[1]
    assert restore == (
        "BRIEVIE_BACKUP_DIR=update-backup docker compose --profile admin run --rm admin "
        "python manage.py restore_install pre-update-0.7.0 --replace"
    )
    up = "  docker compose up -d postgres\n"
    lines = [legacy, up, f"  {restore}\n", "  docker compose up -d --remove-orphans\n"]
    positions = [nine.index(line) for line in lines]
    assert positions == sorted(positions)
    # The stop and the release come first, once, for both files.
    assert full.index(RELEASE_COMMAND) < full.index("negen diensten")
    assert full.count(RELEASE_COMMAND) == 1
    assert "brievie restore_install" not in nine

    later = way_back(Version.parse("0.7.1"), layout="one", installed=Version.parse("0.7.0"))
    assert "negen diensten" not in later
    assert "--profile admin" not in later
    assert "up -d postgres" not in later  # an earlier one-container file has no such service
