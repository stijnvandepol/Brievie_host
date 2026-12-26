"""Text checks on the job `visibility-perf` (.github/workflows/visibility-perf.yml).

The measurement itself runs only on a GitHub runner (plan Task 2, P1). These tests read
the workflow as text: when it runs, with which rights, against which database, and
where its report goes. It lives in its own workflow, so a pull request that does not
touch the visibility code does not start it and the required checks of ci.yml stay as
they are.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
PERF = (WORKFLOWS / "visibility-perf.yml").read_text()
CI = (WORKFLOWS / "ci.yml").read_text()

# Everything the measurement imports or runs on: a change here can change its result.
WATCHED = [
    "backend/brievie/settings.py",  # the connection settings (jit=off)
    "backend/apps/workspaces/visibility_sql.py",
    "backend/apps/workspaces/rls.py",
    "backend/apps/workspaces/context.py",
    "backend/apps/documents/services.py",
    "backend/apps/documents/visibility.py",
    "backend/apps/people/services.py",
    "backend/apps/labels/services.py",
    "backend/apps/tasks/services.py",
    "backend/apps/tasks/facts.py",  # Mijn taken's facts, read once per list
    # Toegang tot je post (plan Task 9): who may be given a task (`editors`), and the
    # grants the measured world holds.
    "backend/apps/tasks/assignment.py",
    "backend/apps/people/post_grants.py",
    "backend/apps/pipeline/send_log.py",  # the log checks every row's letter
    "backend/apps/*/migrations/**",
    "backend/tests/perf/**",
    "backend/uv.lock",
    ".github/workflows/visibility-perf.yml",
]


def code(text: str) -> str:
    """The text without comment lines (a comment may name what the code never does)."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def trigger(name: str) -> str:
    on = PERF.split("\npermissions:", 1)[0].split("\non:\n", 1)[1]
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [\w-]+:|\Z)", on, re.M | re.S)
    assert match, name
    return match.group(1)


def paths(block: str) -> list[str]:
    return re.findall(r'^      - "([^"]+)"$', block, re.M)


def job() -> str:
    return PERF.split("\n  visibility-perf:\n", 1)[1]


def test_the_job_runs_on_changes_to_the_visibility_code_on_demand_and_weekly() -> None:
    assert paths(trigger("pull_request")) == WATCHED
    push = trigger("push")
    assert "branches: [main]" in push
    assert paths(push) == WATCHED
    assert "workflow_dispatch:" in PERF.split("\npermissions:", 1)[0]
    crons = re.findall(r'- cron: "(\d+) (\d+) \* \* (\d)"', PERF)
    assert len(crons) == 1
    minute, hour, _ = crons[0]
    assert minute != "0"
    assert int(hour) < 7
    # Not a job of ci.yml: nothing there waits for it or is slowed down by it.
    assert "visibility-perf" not in CI


def test_every_watched_file_exists() -> None:
    for pattern in WATCHED:
        if "*" in pattern or pattern == "backend/apps/documents/visibility.py":
            continue  # a glob, or the module Task 8 creates
        assert (ROOT / pattern).is_file(), pattern


def test_the_job_has_a_timeout_and_default_permissions() -> None:
    header = job().split("steps:", 1)[0]
    assert "timeout-minutes: 30" in header
    assert "runs-on: ubuntu-latest" in header
    assert "\npermissions:\n  contents: read\n" in PERF
    assert "permissions:" not in job()
    assert "continue-on-error" not in code(job())
    for line in PERF.splitlines():
        if "uses:" in line:
            assert re.search(r"uses: [\w./-]+@[0-9a-f]{40} # v\d", line), line


def test_a_newer_push_to_a_pull_request_cancels_the_older_run() -> None:
    group = re.search(r"^  group: (.+)$", PERF, re.M)
    assert group
    assert "github.event_name" in group.group(1)
    assert "github.ref" in group.group(1)
    assert "cancel-in-progress: ${{ github.event_name == 'pull_request' }}" in PERF


def test_it_sets_brievie_perf_and_runs_only_tests_perf() -> None:
    text = code(job())
    assert (
        'BRIEVIE_PERF=1 BRIEVIE_PERF_REPORT="$RUNNER_TEMP/perf-report.md"'
        " uv run pytest tests/perf -p no:cacheprovider"
    ) in text
    assert text.count("uv run pytest") == 1
    assert "working-directory: backend" in text


def test_it_measures_on_the_images_server_with_the_images_configuration() -> None:
    """One container S 13.1 (plan Task 9): the server of the brievie image, its configuration
    and its initdb arguments; only TCP on loopback and a superuser password differ."""
    text = code(job())
    assert "services:" not in text
    assert "image: postgres" not in text
    assert "--tag brievie/brievie:ci" in text
    assert "--user 999:999" in text
    assert "config_file=/etc/brievie/postgres/postgresql.conf" in text
    assert "--publish 127.0.0.1:5432:5432" in text
    # The data directory is on the runner's disk, never in RAM (review M4).
    assert '--volume "$RUNNER_TEMP/pgdata:/var/lib/postgresql/18"' in text
    assert "--tmpfs /var/lib/postgresql" not in text
    for argument in ("--locale-provider=builtin", "--builtin-locale=C.UTF-8", "--data-checksums"):
        assert argument in text, argument
    assert "bash ../tools/dev/create-roles.sh" in text
    # No literal secret in the file: the role passwords are generated per job and masked.
    assert "openssl rand -hex 24" in text
    assert "::add-mask::" in text
    assert "DATABASE_OWNER_URL=postgres://brievie_owner:$owner@localhost:5432/brievie" in text
    assert "uv sync --frozen" in text
    for forbidden in ("docker compose", "./brievie", "make dev"):
        assert forbidden not in text, forbidden


def test_it_publishes_the_report_to_the_step_summary() -> None:
    text = code(job())
    report = text.split("- name: Report", 1)[1].split("- ", 1)[0]
    assert "if: ${{ !cancelled() }}" in report
    assert 'cat "$RUNNER_TEMP/perf-report.md" >> "$GITHUB_STEP_SUMMARY"' in report
    upload = text.split("uses: actions/upload-artifact@", 1)[1]
    assert "if: ${{ !cancelled() }}" in text.split("uses: actions/upload-artifact@", 1)[0][-200:]
    assert "${{ runner.temp }}/perf-report.md" in upload
    assert "${{ runner.temp }}/perf-explain/" in upload
