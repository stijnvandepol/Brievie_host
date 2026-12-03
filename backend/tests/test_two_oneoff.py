"""One-off commands of the brievie image (spec S 7.6, plan T8): a closed list, each run as
root with an environment like the old `admin` service's, then the owners of the volumes.
`import-keys` is the key step itself. Files only under `tmp_path`; nothing is started."""

import dataclasses
import os
import secrets
from collections.abc import Mapping
from pathlib import Path

import pytest

from apps.installer import entry, oneoff, placement
from apps.installer.init_secrets import VAULT_NAMES
from tests.test_two_entry import ENVIRON, Recorder, make_layout, no_chown


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


MANAGE = [oneoff.PYTHON, oneoff.MANAGE]


# --- the list -----------------------------------------------------------------------------


def test_restore_install_runs_the_management_command_and_settles_every_volume() -> None:
    found = oneoff.resolve(["restore_install", "pre-update-0.5.0", "--replace"])
    assert found.argv == [*MANAGE, "restore_install", "pre-update-0.5.0", "--replace"]
    # The restore makes Caddy's authority chain as root: every tree is walked afterwards,
    # also where a volume's root already looks right.
    assert found.settle == oneoff.SETTLE_ALL


def test_manage_runs_any_management_command_then_the_usual_ownership_step() -> None:
    found = oneoff.resolve(["manage", "set_server_admin", "--email", "a@example.invalid"])
    assert found.argv == [*MANAGE, "set_server_admin", "--email", "a@example.invalid"]
    assert found.settle == oneoff.SETTLE


def test_ownership_legacy_is_not_undone_afterwards() -> None:
    found = oneoff.resolve(["ownership", "--legacy"])
    assert found.argv == [oneoff.PYTHON, "-I", "-c", oneoff.OWNERSHIP_CODE, "--legacy"]
    assert found.settle == oneoff.SETTLE_NONE


def test_ownership_finds_the_app_although_python_is_isolated() -> None:
    """`-I` leaves the working directory off the path (found by two-switch, plan T9: `-m
    apps.installer.ownership` failed with ModuleNotFoundError): the code puts /app first."""
    code = oneoff.OWNERSHIP_CODE
    assert code.index(f"sys.path.insert(0, {oneoff.WORKDIR!r})") < code.index("apps.installer")
    assert "ownership import main" in code
    assert "sys.argv[1:]" in code
    compile(code, "<ownership>", "exec")


def test_import_keys_takes_exactly_one_file() -> None:
    found = oneoff.resolve(["import-keys", "/import/env"])
    assert found.import_file == "/import/env"
    assert found.argv == []


@pytest.mark.parametrize(
    "argv",
    [
        ["sh"],
        ["/bin/sh", "-c", "id"],
        ["python", "manage.py", "check"],
        ["manage"],
        ["import-keys"],
        ["import-keys", "/a", "/b"],
        ["ownership", "--other"],
        ["/init"],
    ],
)
def test_anything_else_is_refused(argv: list[str]) -> None:
    with pytest.raises(oneoff.OneOffError):
        oneoff.resolve(argv)


# --- the environment ------------------------------------------------------------------------


def test_the_environment_is_the_old_admins_with_the_keys_read_from_the_vault() -> None:
    environment = oneoff.environment(
        {
            **ENVIRON,
            "BRIEVIE_HOSTNAME": "nas.local",
            "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY": "planted-s3-secret-0123456789",
            "DATABASE_URL": "postgres://someone@elsewhere/x",
            "DATABASE_PASSWORD": "planted-password-0123456789",
            "BRIEVIE_DB_ROLE": "owner",
        }
    )
    for name, variable in placement.FILE_VARIABLES.items():
        assert environment[variable] == f"/vault/{name}"
    assert environment["DATABASE_URL"] == "postgres://brievie_app@/brievie?host=/run/postgresql"
    assert (
        environment["DATABASE_SUPERUSER_URL"] == "postgres://postgres@/brievie?host=/run/postgresql"
    )
    assert (
        environment["DATABASE_BACKUP_URL"]
        == "postgres://brievie_backup@/brievie?host=/run/postgresql"
    )
    assert environment["BRIEVIE_STRICT_SECRET_FILES"] == "true"
    # The root file system is read-only: restic's cache and Python's files go to the tmpfs.
    assert environment["HOME"] == "/tmp"  # noqa: S108
    # The user's settings reach it, as they reached `admin` (a remote back-up's secret too).
    assert environment["BRIEVIE_HOSTNAME"] == "nas.local"
    assert environment["BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY"] == "planted-s3-secret-0123456789"
    # What would point it at another database or role is not taken from the container.
    assert "DATABASE_PASSWORD" not in environment
    assert "BRIEVIE_DB_ROLE" not in environment


# --- entry with a command -------------------------------------------------------------------


class OneOffRecorder(Recorder):
    def __init__(
        self,
        *,
        code: int = 0,
        settled: bool = True,
        refusal: str = "",
        key_result: str = entry.KEY_STEP_OK,
    ) -> None:
        super().__init__(refusal=refusal, key_result=key_result)
        self.code = code
        self.settled = settled
        self.ran: list[tuple[list[str], dict[str, str]]] = []

    def steps(self) -> entry.Steps:
        def run_command(argv: list[str], environment: dict[str, str]) -> int:
            self.calls.append("run")
            self.ran.append((argv, environment))
            return self.code

        def ownership() -> bool:
            self.calls.append("ownership")
            return self.settled

        def ownership_all() -> bool:
            self.calls.append("ownership_all")
            return self.settled

        def import_keys(environ: Mapping[str, str], path: str) -> str:
            self.calls.append(f"import_keys:{path}")
            return self.key_result

        return dataclasses.replace(
            super().steps(),
            run_command=run_command,
            ownership=ownership,
            ownership_all=ownership_all,
            import_keys=import_keys,
        )


def test_a_restore_runs_after_the_key_step_and_before_the_owners_never_s6() -> None:
    recorder = OneOffRecorder()
    assert entry.main(["restore_install", "--replace"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == [
        "no_new_privs",
        "revision:3",
        "forget_wiped",
        "key_step",
        "run",
        "ownership_all",
    ]
    argv, environment = recorder.ran[0]
    assert argv == [*MANAGE, "restore_install", "--replace"]
    assert environment == oneoff.environment(ENVIRON)


def test_a_failed_command_still_settles_the_owners_and_returns_its_code() -> None:
    recorder = OneOffRecorder(code=1)
    assert entry.main(["restore_install"], ENVIRON, recorder.steps()) == 1
    assert recorder.calls[-2:] == ["run", "ownership_all"]


def test_an_ownership_pass_that_stopped_fails_a_good_command() -> None:
    recorder = OneOffRecorder(settled=False)
    assert entry.main(["manage", "check"], ENVIRON, recorder.steps()) == 1
    assert recorder.calls[-2:] == ["run", "ownership"]


def test_the_way_back_of_the_ownership_is_not_undone() -> None:
    recorder = OneOffRecorder()
    assert entry.main(["ownership", "--legacy"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == ["no_new_privs", "revision:3", "forget_wiped", "key_step", "run"]


def test_an_unknown_command_runs_nothing() -> None:
    recorder = OneOffRecorder()
    assert entry.main(["sh", "-c", "id"], ENVIRON, recorder.steps()) == 2
    assert recorder.calls == []


def test_a_refused_start_runs_no_command() -> None:
    recorder = OneOffRecorder(key_result="vault_unsafe")
    assert entry.main(["restore_install"], ENVIRON, recorder.steps()) == 1
    assert "run" not in recorder.calls
    assert not [c for c in recorder.calls if c.startswith("ownership")]


def test_a_wrong_compose_file_runs_no_command_and_makes_no_key() -> None:
    recorder = OneOffRecorder(refusal="compose_too_old")
    assert entry.main(["import-keys", "/import/env"], ENVIRON, recorder.steps()) == 1
    assert recorder.calls == ["no_new_privs", "revision:3", "say:compose_too_old"]


def test_import_keys_is_the_key_step_and_nothing_else() -> None:
    # Never the plain key step first: on an empty vault it would make a master key, and the
    # sheet's key would then be refused as different (Review Focus 1).
    recorder = OneOffRecorder()
    assert entry.main(["import-keys", "/import/env"], ENVIRON, recorder.steps()) == 0
    assert recorder.calls == [
        "no_new_privs",
        "revision:3",
        "forget_wiped",
        "import_keys:/import/env",
    ]


def test_a_refused_import_says_so_with_exit_1() -> None:
    recorder = OneOffRecorder(key_result="import_differs")
    assert entry.main(["import-keys", "/import/env"], ENVIRON, recorder.steps()) == 1


# --- the import, for real, under tmp_path ------------------------------------------------------


def write_sheet(path: Path, key: str) -> Path:
    path.write_text(f"BRIEVIE_MASTER_KEY={key}\n")
    path.chmod(0o600)
    return path


def test_the_sheets_key_becomes_the_vaults_on_an_empty_machine(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    key = secrets.token_hex(32)
    sheet = write_sheet(tmp_path / "sheet.env", key)
    result = entry.key_step(
        {}, layout=layout, keys_root=tmp_path / "keys", chown=no_chown, import_path=str(sheet)
    )
    assert result == "ok"
    assert (layout.vault / "master_key").read_text().strip() == key
    assert sorted(p.name for p in layout.vault.iterdir()) == sorted(VAULT_NAMES)
    # A start afterwards keeps the imported key.
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "k2", chown=no_chown) == "ok"
    assert (layout.vault / "master_key").read_text().strip() == key


def test_another_key_than_the_vaults_is_refused_and_changes_nothing(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    assert entry.key_step({}, layout=layout, keys_root=tmp_path / "k", chown=no_chown) == "ok"
    before = {n: (layout.vault / n).read_bytes() for n in VAULT_NAMES}
    sheet = write_sheet(tmp_path / "sheet.env", secrets.token_hex(32))
    result = entry.key_step(
        {}, layout=layout, keys_root=tmp_path / "k2", chown=no_chown, import_path=str(sheet)
    )
    assert result == "import_differs"
    assert {n: (layout.vault / n).read_bytes() for n in VAULT_NAMES} == before


@pytest.mark.parametrize(
    ("content", "code"),
    [("BRIEVIE_MASTER_KEY=short\n", "import_invalid"), (None, "import_unreadable")],
)
def test_a_bad_sheet_is_refused_and_makes_no_key(
    tmp_path: Path, content: str | None, code: str
) -> None:
    layout = make_layout(tmp_path)
    sheet = tmp_path / "sheet.env"
    if content is None:
        os.symlink(tmp_path / "nowhere", sheet)
    else:
        sheet.write_text(content)
    result = entry.key_step(
        {}, layout=layout, keys_root=tmp_path / "k", chown=no_chown, import_path=str(sheet)
    )
    assert result == code
    assert list(layout.vault.iterdir()) == []


def test_a_one_off_runs_in_the_images_layout_whatever_the_container_says() -> None:
    """Review of PR #74, runtime L5: a restore reads `BRIEVIE_LAYOUT` for the owners and
    modes it gives; the image's value wins over a pasted line."""
    environment = oneoff.environment({"BRIEVIE_LAYOUT": "services", "BRIEVIE_IN_CONTAINER": ""})
    assert environment["BRIEVIE_LAYOUT"] == "one"
    assert environment["BRIEVIE_IN_CONTAINER"] == "1"
