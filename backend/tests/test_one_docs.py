"""The documentation of one container (0.7.0, plan Task 12): what SELFHOST shows is what the
code and the file do, and nothing live still names a form that is gone.

Text only: no database, no YAML parser, files under the repository root.
"""

import re
import tomllib
from pathlib import Path

import pytest

from apps.installer import manage_exec

ROOT = Path(__file__).resolve().parents[2]
SELFHOST = (ROOT / "docs" / "SELFHOST.md").read_text()
COMPOSE = (ROOT / "deploy" / "brievie" / "docker-compose.yml").read_text()
VERSION = re.compile(r"brievie:\d+\.\d+\.\d+$", re.M)
INSTALL = SELFHOST.split("\n## 24. ", 1)[1].split("\n## ", 1)[0]
MOVING = SELFHOST.split("\n## 24a. ", 1)[1].split("\n## ", 1)[0]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_selfhost_shows_the_compose_file_once_and_byte_for_byte() -> None:
    blocks = [block[len("yaml\n") :] for block in INSTALL.split("```")[1::2]]
    blocks = [block for block in blocks if block.startswith("name: brievie\n")]
    assert len(blocks) == 1, "section 24 shows the file once, as ```yaml"
    assert VERSION.sub("brievie:X", blocks[0]) == VERSION.sub("brievie:X", COMPOSE)
    # Nothing but that file is shown as a compose file anywhere else in SELFHOST.
    others = [b for b in SELFHOST.split("```")[1::2] if b.startswith("yaml\nname: brievie\n")]
    assert len(others) == 1


def test_the_file_in_selfhost_is_the_deployed_file_with_its_image_version() -> None:
    """Audit ops #3: the version of the pasted file is not exempt, or section 24 lags a release
    and an admin who pastes it gets the old image."""
    blocks = [block[len("yaml\n") :] for block in INSTALL.split("```")[1::2]]
    (shown,) = [block for block in blocks if block.startswith("name: brievie\n")]
    assert shown == COMPOSE
    version = tomllib.loads((ROOT / "backend" / "pyproject.toml").read_text())["project"]["version"]
    assert f"    image: ghcr.io/stijnvandepol/brievie:{version}\n" in shown


def test_the_stop_text_does_not_promise_more_than_the_kill_timeouts_allow() -> None:
    """Audit ops #8: the worker and the keeper are killed 60 s after the stop signal."""
    for name in ("worker", "keeper"):
        assert (ROOT / "deploy/brievie/s6-rc.d" / name / "timeout-kill").read_text() == "60000\n"
    stop = SELFHOST.split("`docker compose stop` takes a minute and more.**", 1)[1]
    stop = stop.split("\n- **", 1)[0].split("\n\n", 1)[0]
    assert "finishes its back-up" not in stop
    assert "60 seconds" in stop
    assert "100s" in stop


def test_every_synology_portainer_unraid_or_container_manager_line_says_not_tried() -> None:
    # Nobody has run Brievie on such hardware or such a screen yet (spec S 12.2, owner decision
    # O5). Every paragraph or list item of the whole file.
    def paragraphs(text: str) -> list[str]:
        prose = "".join(text.split("```")[0::2])
        parts = re.split(r"\n\s*\n|\n(?=\s*[-|0-9]+[.)]? )", prose)
        return [part for part in parts if part.strip()]

    for part in paragraphs(SELFHOST):
        if re.search(r"synology|portainer|unraid|container manager|dsm\b", part, re.I):
            assert "Niet getest" in part, part


def test_the_brievie_manage_lines_are_the_list_of_the_code() -> None:
    shown = set(re.findall(r"`brievie-manage ([a-z_]+)", SELFHOST))
    assert shown == set(manage_exec.COMMANDS), shown ^ set(manage_exec.COMMANDS)
    # The table of section 24 has one row per command, and says which process it runs as.
    table = INSTALL.split("### Commands on a running server", 1)[1].split("###", 1)[0]
    for command, process in manage_exec.COMMANDS.items():
        row = next(line for line in table.splitlines() if f"`brievie-manage {command}" in line)
        assert f"| `{process}` |" in row, row
    # What `docker compose exec` takes: the closed list, never a command it refuses.
    for line in SELFHOST.splitlines():
        match = re.search(r"docker compose exec brievie brievie-manage ([a-z_]+)", line)
        if match:
            assert match.group(1) in manage_exec.COMMANDS, line


def test_a_command_that_needs_a_stopped_server_is_not_given_as_exec() -> None:
    for line in SELFHOST.splitlines():
        if "create_workspace" in line or "clear_second_factor" in line:
            assert "docker compose exec" not in line, line
    assert "docker compose run --rm brievie manage create_workspace" in SELFHOST
    assert "docker compose run --rm brievie manage clear_second_factor" in SELFHOST


def test_the_one_offs_are_named_in_the_install_section() -> None:
    for name in ("restore_install", "import-keys", "manage", "database --release", "ownership"):
        assert name in INSTALL, name


def test_the_https_port_is_8443_and_there_is_no_http_port() -> None:
    assert '"${BRIEVIE_PORT:-8443}:8443"' in INSTALL
    assert 'BRIEVIE_HTTPS_PORT: "${BRIEVIE_PORT:-8443}"' in INSTALL
    assert "no http port" in INSTALL.lower()
    assert '"443:8443"' not in INSTALL
    assert '"80:8080"' not in INSTALL


# --- nothing live names a path that is gone ------------------------------------------------

GONE_PATHS = re.compile(
    r"deploy/docker-compose\.yml|deploy/compose/|Dockerfile\.proxy|init-env\.sh|postgres-init"
)
LIVE = [
    "README.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CLAUDE.md",
    "docs/SPEC.md",
    "docs/SELFHOST.md",
    "docs/PRIVACY.md",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    ".gitignore",
    "web/src/routes/setup-summary.tsx",
    "deploy/.env.example",
]


@pytest.mark.parametrize("path", LIVE)
def test_live_files_name_no_removed_path(path: str) -> None:
    for number, line in enumerate((ROOT / path).read_text().splitlines(), 1):
        assert not GONE_PATHS.search(line), f"{path}:{number}: {line}"


@pytest.mark.parametrize("path", [p for p in LIVE if p not in ("docs/SELFHOST.md", ".gitignore")])
def test_live_files_do_not_tell_to_run_the_wrapper(path: str) -> None:
    for number, line in enumerate((ROOT / path).read_text().splitlines(), 1):
        if re.search(r"\./brievie (?:start|update|backup|restore|status|stop)", line):
            # A sentence that says it is gone is no instruction.
            assert re.search(r"gone|ended|no longer|not any more", line, re.I), (
                f"{path}:{number}: {line}"
            )


def test_selfhost_runs_the_wrapper_only_in_the_move_of_a_0_6_0_checkout() -> None:
    # `./brievie` ended with 0.6.0: its commands appear in section 24a (and the notes that it is
    # gone), never in the install or the update.
    for section in (INSTALL, SELFHOST.split("\n## 21. ", 1)[1].split("\n## 22. ", 1)[0]):
        for line in section.splitlines():
            if re.search(r"\./brievie [a-z-]+", line):
                assert re.search(r"any more|ended|0\.6\.0|install", line), line
    for command in re.findall(r"\./brievie ([a-z-]+)", SELFHOST):
        assert command in {"move", "stop", "start", "update", "backup", "restore"}, command


def test_the_https_port_is_documented_as_8443() -> None:
    for path in ("README.md", "docs/SELFHOST.md"):
        assert "8443" in (ROOT / path).read_text(), path


def test_selfhost_puts_the_separate_password_before_the_import() -> None:
    """Review I1: "On a new machine" names the password line before the import-keys command."""
    part = SELFHOST.split("**On a new machine**", 1)[1].split("**Other one-off", 1)[0]
    assert part.index("BRIEVIE_BACKUP_PASSWORD=") < part.index("brievie import-keys")


def test_the_wrapper_way_back_keeps_its_env_file() -> None:
    """Review I2: the way back runs `./brievie start`, which reads deploy/.env."""
    leg = SELFHOST.split("### From a `./brievie` install", 1)[1].split("**The way back.**", 1)[0]
    assert "Keep `deploy/.env` as long as you may" in leg
    assert "then remove it" not in leg
