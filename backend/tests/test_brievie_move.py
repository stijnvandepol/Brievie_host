"""./brievie move and stop, and the end of the wrapper (spec S 7.4 and S 9, plan T10).

`move` refuses without a back-up of the last 24 hours, writes a ready two-container file to
deploy/.move/docker-compose.yml (this installation's name, host name, ports and folders, no
secret of deploy/.env), prints the steps and changes nothing else. `stop` stops the old
containers and never removes a volume. `start` and `update` say that this way of installing
ends with the next release, and `update` refuses a version without the wrapper's compose file.
Run against a fake docker in tmp_path, as the other wrapper tests.
"""

import difflib
import hashlib
import re
from pathlib import Path

import pytest

from tests.test_brievie_wrapper import (
    APP_PW,
    BACKUP_DB_PW,
    DERIVED_PW,
    MASTER,
    OWNER_PW,
    POSTGRES_PW,
    S3_SECRET,
    Install,
    current_env,
)
from tests.wrapper_support import UpdateInstall

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "deploy" / "brievie" / "docker-compose.yml"
VERSION = re.search(r"brievie:(\d+\.\d+\.\d+) ", TEMPLATE.read_text())
assert VERSION
FILE_VERSION = VERSION.group(1)
# Made-up values the gitleaks allowlist knows (.gitleaks.toml).
REST_PW = "planted-password-0123456789"
SETUP_TOKEN = "a-plain-key-that-must-reach-nobody-0123456789"
REPOSITORY_PW = "nog-een-ander-wachtwoord-77"
SECRETS = [MASTER, POSTGRES_PW, OWNER_PW, APP_PW, BACKUP_DB_PW, DERIVED_PW, "k" * 60]
LEGACY = "verdwijnt in de volgende versie"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests run only shell and a fake."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def env(extra: str = "", *, version: str = FILE_VERSION) -> str:
    return current_env() + f"BRIEVIE_VERSION={version}\n" + extra


@pytest.fixture
def mover(tmp_path: Path) -> Install:
    install = Install(tmp_path)
    install.write_env(env())
    return install


def moved(install: Install) -> Path:
    return install.root / "deploy" / ".move" / "docker-compose.yml"


def files_under(root: Path) -> set[str]:
    skip = (".brievie-last.log", ".brievie-step.log", ".brievie-lock")
    return {
        str(path.relative_to(root))
        for path in root.rglob("*")
        if not any(part in skip for part in path.parts)
    }


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assert_untouched(install: Install, before_env: str) -> None:
    assert digest(install.dotenv) == before_env
    for command in install.commands():
        words = command.split()
        for word in ("up", "down", "stop", "build", "start", "rm"):
            assert word not in words, command
        assert "psql" not in command
        assert "store_env_copy" not in command
        assert "--volumes" not in words, command
        assert "-v" not in words, command


# --- refusals: nothing is written ---------------------------------------------------------


@pytest.mark.parametrize(
    "fake",
    [
        {"FAKE_RECENT_BACKUP": "recent_backup=no"},
        {"FAKE_RECENT_BACKUP": ""},
        {"FAKE_RECENT_BACKUP": "recent_backup=maybe"},
        {"FAKE_DOCKER_FAIL": "backup_status", "FAKE_DOCKER_FAIL_CODE": "1"},
    ],
)
def test_move_without_a_recent_back_up_refuses_and_writes_no_file(
    mover: Install, fake: dict[str, str]
) -> None:
    before = digest(mover.dotenv)

    result = mover.run("move", **fake)

    assert result.returncode == 1
    assert "./brievie backup" in result.stderr
    assert "Er is niets veranderd." in result.stderr
    assert not moved(mover).parent.exists()
    assert_untouched(mover, before)


def test_move_asks_the_back_up_service_for_the_last_24_hours(mover: Install) -> None:
    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    asked = mover.commands()[mover.index("backup_status")]
    assert "exec -T keeper python manage.py backup_status --recent-hours 24" in asked


def test_move_refuses_while_the_back_up_service_does_not_run(mover: Install) -> None:
    result = mover.run("move", FAKE_DOCKER_RUNNING="postgres api")

    assert result.returncode == 1
    assert "./brievie start" in result.stderr
    assert not moved(mover).parent.exists()


def test_move_refuses_without_settings(mover: Install) -> None:
    mover.dotenv.unlink()

    result = mover.run("move")

    assert result.returncode == 1
    assert "deploy/.env" in result.stderr
    assert not moved(mover).parent.exists()


def test_move_refuses_when_the_file_is_of_another_version(mover: Install) -> None:
    mover.write_env(env(version="0.1.0"))

    result = mover.run("move")

    assert result.returncode == 1
    assert "0.1.0" in result.stderr
    assert FILE_VERSION in result.stderr
    assert not moved(mover).parent.exists()


@pytest.mark.parametrize(
    "line",
    [
        "BRIEVIE_BACKUP_DIR=/Volumes/Back:up",
        'BRIEVIE_BACKUP_DIR=/Volumes/Back"up',
        "BRIEVIE_BACKUP_DIR=/Volumes/$HOME",
        "BRIEVIE_BACKUP_DIR=/Volumes/Back#up",
        "BRIEVIE_BACKUP_DIR=backup",
        "BRIEVIE_SCAN_DIR=../scans",
        "BRIEVIE_HTTPS_PORT=127.0.0.1:443",
        "BRIEVIE_HTTPS_PORT=0",
        "BRIEVIE_HTTP_PORT=70000",
        "BRIEVIE_HTTP_PORT=80x",
        "BRIEVIE_HOSTNAME=https://brievie.local",
        "BRIEVIE_HOSTNAME=brievie local",
        "BRIEVIE_SCAN_GID=users",
    ],
)
def test_move_refuses_a_value_it_cannot_write_safely(mover: Install, line: str) -> None:
    mover.write_env(env(line + "\n"))
    before = digest(mover.dotenv)

    result = mover.run("move")

    assert result.returncode == 1
    assert line.split("=", 1)[0] in result.stderr
    assert "Er is niets veranderd." in result.stderr
    assert not moved(mover).parent.exists()
    assert_untouched(mover, before)


def test_a_name_of_digits_only_stays_a_name(tmp_path: Path) -> None:
    """`COMPOSE_PROJECT_NAME=2024` is a valid project, but unquoted YAML reads it as a number
    (review of PR #74, lifecycle L6)."""
    install = Install(tmp_path)
    install.write_env(env("COMPOSE_PROJECT_NAME=2024\n"))

    result = install.run("move")

    assert result.returncode == 0, result.stderr
    assert '\nname: "2024"\n' in "\n" + moved(install).read_text()


# (A colon is refused the same way; it cannot be tried here, as the fake docker's folder,
# beside the install, would then break PATH.)
@pytest.mark.parametrize("folder", ["with$dollar", "with`tick", 'with"quote'])
def test_move_refuses_a_folder_it_cannot_print_safely(tmp_path: Path, folder: str) -> None:
    """The printed commands hold this folder's path in double quotes: a `$`, a backquote or a
    `"` would be read by the user's shell, a `:` breaks `-v` (lifecycle L6)."""
    (tmp_path / folder).mkdir()
    install = Install(tmp_path / folder)
    install.write_env(env())
    before = digest(install.dotenv)

    result = install.run("move")

    assert result.returncode == 1
    assert "map van deze installatie" in result.stderr
    assert "Er is niets veranderd." in result.stderr
    assert not moved(install).parent.exists()
    assert_untouched(install, before)


def test_move_takes_no_extra_words(mover: Install) -> None:
    result = mover.run("move", "--now")

    assert result.returncode == 2
    assert mover.calls() == []


# --- the ready file ------------------------------------------------------------------------


def test_the_written_file_differs_from_the_users_file_only_in_marked_lines(
    mover: Install,
) -> None:
    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    written = moved(mover).read_text().splitlines()
    template = TEMPLATE.read_text().splitlines()
    for line in difflib.ndiff(template, written):
        if line.startswith(("- ", "+ ")):
            # The project's name is always written, quoted (review of PR #74, lifecycle L6).
            assert "# <--" in line or line[2:].startswith("name: "), line
    # Exactly one line more than the user's file: the version that is taken over.
    assert len(written) == len(template) + 1
    adopt = [line for line in written if "BRIEVIE_ADOPT_VERSION" in line]
    assert adopt == [
        f'      BRIEVIE_ADOPT_VERSION: "{FILE_VERSION}" '
        "# <-- taken over from ./brievie; may go after the first good start"
    ]
    # Right after the revision, inside the environment of brievie.
    assert written.index(adopt[0]) == written.index('      BRIEVIE_COMPOSE_REVISION: "2"') + 1


def test_the_written_file_holds_this_installations_values(mover: Install) -> None:
    mover.write_env(
        env(
            "BRIEVIE_HTTP_PORT=8080\nBRIEVIE_HTTPS_PORT=8443\n"
            "BRIEVIE_SCAN_DIR=/volume1/scans/brievie\nBRIEVIE_SCAN_GID=101\n"
        ).replace("BRIEVIE_HOSTNAME=brievie.local", "BRIEVIE_HOSTNAME=nas.local")
    )

    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    text = moved(mover).read_text()
    assert 'name: "brievie"\n' in text
    assert f"    image: ghcr.io/stijnvandepol/brievie:{FILE_VERSION} # <--" in text
    assert '      BRIEVIE_HOSTNAME: "nas.local" # <--' in text
    assert '      BRIEVIE_HTTPS_PORT: "8443" # <--' in text
    assert '      BRIEVIE_SCAN_GID: "101" # <--' in text
    assert "      # BRIEVIE_SCAN_GID:" not in text
    assert '    ports: ["8080:8080", "8443:8443"] # <--' in text
    assert '      - "/Volumes/Backup/brievie:/backup" # <--' in text
    assert '      - "/volume1/scans/brievie:/scan" # <--' in text
    assert '      BRIEVIE_COMPOSE_REVISION: "2"\n' in text


def test_without_folders_the_folder_lines_stay_comments(mover: Install) -> None:
    mover.write_env(env().replace("BRIEVIE_BACKUP_DIR=/Volumes/Backup/brievie\n", ""))

    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    text = moved(mover).read_text()
    assert "      # - /volume1/brievie-backup:/backup # <--" in text
    assert "      # - /volume1/scans/brievie:/scan # <--" in text
    assert '    ports: ["80:8080", "443:8443"] # <--' in text
    assert '      BRIEVIE_HTTPS_PORT: "443" # <--' in text
    # Group 100 is the image's default: the scan group's line stays a comment too.
    assert '      # BRIEVIE_SCAN_GID: "100" # <--' in text
    assert "\n      BRIEVIE_SCAN_GID:" not in text


def test_the_default_scan_group_stays_a_comment(mover: Install) -> None:
    mover.write_env(env("BRIEVIE_SCAN_DIR=/volume1/scans/brievie\nBRIEVIE_SCAN_GID=100\n"))

    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    text = moved(mover).read_text()
    assert '      # BRIEVIE_SCAN_GID: "100" # <--' in text
    assert "\n      BRIEVIE_SCAN_GID:" not in text
    assert '      - "/volume1/scans/brievie:/scan" # <--' in text


def test_another_installation_keeps_its_own_name_and_so_its_volumes(tmp_path: Path) -> None:
    install = Install(tmp_path)
    install.write_env(env("COMPOSE_PROJECT_NAME=thuis2\n"))

    result = install.run("move")

    assert result.returncode == 0, result.stderr
    assert '\nname: "thuis2"\n' in "\n" + moved(install).read_text()


def test_no_secret_of_deploy_env_reaches_the_file_or_the_screen(mover: Install) -> None:
    mover.write_env(
        env(
            "BRIEVIE_BACKUP_REPOSITORY=rest:https://user:"
            + REPOSITORY_PW
            + "@nas:8000/brievie\n"
            + f"BRIEVIE_BACKUP_REST_PASSWORD={REST_PW}\n"
            + f"BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY={S3_SECRET}\n"
            + f"BRIEVIE_SETUP_TOKEN={SETUP_TOKEN}\n"
            + "BRIEVIE_PUBLIC_HOSTNAME=post.voorbeeld.nl\n"
        )
    )

    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    text = moved(mover).read_text()
    shown = result.stdout + result.stderr
    argv = " ".join(mover.commands())
    for secret in [*SECRETS, REST_PW, S3_SECRET, SETUP_TOKEN, REPOSITORY_PW, "nas:8000"]:
        assert secret not in text, secret[:6]
        assert secret not in shown, secret[:6]
        assert secret not in argv, secret[:6]
    # What is not copied is named, never its value.
    not_copied = next(line for line in result.stdout.splitlines() if "niet in het nieuwe" in line)
    for name in (
        "BRIEVIE_BACKUP_REPOSITORY",
        "BRIEVIE_BACKUP_REST_PASSWORD",
        "BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY",
        "BRIEVIE_SETUP_TOKEN",
        "BRIEVIE_PUBLIC_HOSTNAME",
    ):
        assert name in not_copied
    # The keys go into the vault by import-keys, so they are not named as missing.
    for name in ("BRIEVIE_MASTER_KEY", "POSTGRES_PASSWORD", "SECRET_KEY", "DATABASE_URL"):
        assert name not in not_copied


def test_move_changes_nothing_else(mover: Install) -> None:
    before_env = digest(mover.dotenv)
    before_files = files_under(mover.root)

    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    assert files_under(mover.root) - before_files == {
        "deploy/.move",
        "deploy/.move/docker-compose.yml",
    }
    assert_untouched(mover, before_env)
    mover.assert_no_secret_in_argv()


def test_move_runs_again_over_its_own_file(mover: Install) -> None:
    assert mover.run("move").returncode == 0
    first = moved(mover).read_text()

    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    assert moved(mover).read_text() == first
    assert sorted(p.name for p in moved(mover).parent.iterdir()) == ["docker-compose.yml"]


def test_move_prints_the_five_steps_with_this_installations_paths(mover: Install) -> None:
    result = mover.run("move")

    assert result.returncode == 0, result.stderr
    out = result.stdout
    target = f'"{mover.root}/deploy/.move/docker-compose.yml"'
    assert "Er is nog niets veranderd." in out
    assert "./brievie stop" in out
    assert (
        f"docker compose -f {target} run --rm --no-deps "
        f'-v "{mover.root}/deploy/.env:/import/env:ro" brievie import-keys /import/env'
    ) in out
    assert f"docker compose -f {target} up -d --remove-orphans" in out
    assert f"pre-adopt-{FILE_VERSION}" in out
    assert "nooit -v" in out
    assert "herstelblad" in out.lower()
    # In this order: stop, import, start.
    assert out.index("./brievie stop") < out.index("import-keys") < out.index("--remove-orphans")


# --- stop ----------------------------------------------------------------------------------


def test_stop_takes_the_containers_down_and_never_a_volume(mover: Install) -> None:
    result = mover.run("stop")

    assert result.returncode == 0, result.stderr
    downs = [c for c in mover.commands() if c.split()[-1:] == ["down"]]
    assert len(downs) == 1
    assert "-f " + str(mover.root / "deploy" / "docker-compose.yml") in downs[0]
    for command in mover.commands():
        assert "--volumes" not in command.split()
        assert "-v" not in command.split()
    assert "./brievie start" in result.stdout


def test_stop_takes_no_extra_words(mover: Install) -> None:
    result = mover.run("stop", "-v")

    assert result.returncode == 2
    assert mover.calls() == []


def test_help_names_move_and_stop(mover: Install) -> None:
    result = mover.run("help")

    lines = result.stdout.splitlines()
    for command in ("move", "stop"):
        starting = [line for line in lines if line.strip().startswith(f"./brievie {command}")]
        assert starting, command
        assert all(len(line) <= 100 for line in starting)


# --- the end of this way of installing -------------------------------------------------------


def test_start_says_that_this_way_of_installing_ends(mover: Install) -> None:
    result = mover.run("start")

    assert result.returncode == 0, result.stderr
    said = [line for line in result.stderr.splitlines() if LEGACY in line]
    assert len(said) == 1
    assert "./brievie move" in said[0]


@pytest.fixture
def update_install(tmp_path: Path) -> UpdateInstall:
    return UpdateInstall(tmp_path)


def test_update_says_once_that_this_way_of_installing_ends(update_install: UpdateInstall) -> None:
    result = update_install.run("update", "0.2.0", FAKE_PLAN="already")

    assert result.returncode == 0, result.stderr
    said = [line for line in result.stderr.splitlines() if LEGACY in line]
    assert len(said) == 1
    assert "./brievie move" in said[0]


def test_update_refuses_a_version_without_the_wrappers_compose_file(
    update_install: UpdateInstall,
) -> None:
    update_install.release("0.4.0", minimum="0.2.0", legacy=False)
    update_install.publish()
    before = update_install.tracked_state()

    result = update_install.run("update", "0.4.0", FAKE_PLAN_TARGET="0.4.0")

    assert result.returncode == 1
    assert "./brievie move" in result.stderr
    assert "Er is niets veranderd." in result.stderr
    assert update_install.tracked_state() == before
    assert not update_install.marker.exists()
    assert not update_install.has("build --file")
    assert not update_install.has(" stop ")
    assert not update_install.has("update_preflight")


def test_update_to_a_version_with_the_wrappers_compose_file_goes_on(
    update_install: UpdateInstall,
) -> None:
    # The same tag check passes for 0.3.0 (it has the file): the update reaches its preflight.
    update_install.run("update", "0.3.0")

    assert update_install.has("update_preflight")


def test_update_checks_out_the_new_version_readable_for_the_image() -> None:
    """The wrapper runs with umask 077; a checkout under it leaves the changed files `0600`,
    and the image a later `./brievie start` builds from them cannot read them (found by CI
    job two-adopt while proving the way back of review PR #74, lifecycle L4)."""
    script = (Path(__file__).resolve().parents[2] / "brievie").read_text()
    assert (
        '(umask 022 && quietly git -C "${here:?}" -c advice.detachedHead=false checkout' in script
    )
