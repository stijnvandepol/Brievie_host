"""Text checks on the CI hygiene fixes: the gitleaks range, the CI port, the ZAP ignore.

All three run only on a GitHub runner. These tests read the workflow and the config as
text and keep what is easy to break.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def job(text: str, name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|\Z)", text, re.M | re.S)
    assert match, name
    return match.group(0)


def code(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


# --- gitleaks ---


def test_gitleaks_scans_the_whole_range_not_the_first_page_of_commits() -> None:
    secrets = job(CI, "secrets")
    body = code(secrets)
    assert "uses: gitleaks/" not in CI  # the action ended the range at the 30th commit
    assert "fetch-depth: 0" in body
    assert 'range=(--log-opts="$PR_BASE..$PR_HEAD")' in body
    assert 'range=(--log-opts="$PUSH_BEFORE..$PUSH_AFTER")' in body
    assert "PR_BASE: ${{ github.event.pull_request.base.sha }}" in body
    assert "PR_HEAD: ${{ github.event.pull_request.head.sha }}" in body
    assert "--exit-code 2" in body
    assert "--redact" in body


def test_gitleaks_binary_is_pinned_by_checksum_and_the_job_stays_read_only() -> None:
    body = code(job(CI, "secrets"))
    assert re.search(r"GITLEAKS_SHA256: [0-9a-f]{64}\b", body)
    assert "sha256sum --check --strict" in body
    assert "contents: read" in body
    assert "pull-requests" not in body
    assert "${{" not in re.sub(r"^\s+\w+: \$\{\{.*\}\}$", "", body, flags=re.M)  # none inside run


# --- the published port ---

LOOPBACK = ".github/scripts/publish-on-loopback.sh"
# A start that publishes ports: the jobs' own command lines ($COMPOSE, $OLD, $NEW), the shell
# function old_up and the 0.6.0 command `./brievie start`.
START = re.compile(r"\bup -d\b|\bold_up\b|\./brievie start\b")


def test_every_job_that_starts_a_stack_publishes_on_loopback_first() -> None:
    """GitHub's egress proxy holds 127.0.0.2:443 on part of the runners (DECISIONS 2026-12-23)."""
    names = re.findall(r"^  ([\w-]+):$", CI.split("\njobs:\n", 1)[1], re.M)
    starting = [name for name in names if START.search(code(job(CI, name)))]
    assert {"one-stack", "one-adopt", "one-switch", "one-restore", "dast"} <= set(starting)
    for name in starting:
        body = code(job(CI, name))
        assert f"run: {LOOPBACK}\n" in body, name
        first = START.search(body)
        assert first is not None
        assert body.index(LOOPBACK) < first.start(), name


def test_a_start_that_failed_on_a_port_is_not_retried() -> None:
    """Docker starts the container without any published port on the second try."""
    assert not (ROOT / ".github" / "scripts" / "compose-up.sh").exists()
    assert "compose-up.sh" not in CI


def test_the_loopback_script_leaves_the_proxy_alone_and_checks_the_daemon() -> None:
    path = ROOT / LOOPBACK
    text = code(path.read_text())
    assert path.stat().st_mode & 0o111
    assert 'test "${RUNNER_ENVIRONMENT:-}" = github-hosted' in text
    assert "host_binding_ipv4" in text
    assert 'test "$address" = 127.0.0.1' in text
    assert not re.search(r"\b(kill|pkill|systemctl (stop|disable|mask))\b", text)


def test_ci_still_publishes_443_next_to_the_files_own_8443() -> None:
    override = (ROOT / "deploy" / "brievie" / "ci.override.yml").read_text()
    compose = (ROOT / "deploy" / "brievie" / "docker-compose.yml").read_text()
    assert 'ports: ["443:8443"]' in override
    # S 12.1: the default stays 8443, no HTTP port
    assert '      - "${BRIEVIE_PORT:-8443}:8443"\n' in compose


# --- ZAP ---


def test_zap_sql_injection_is_out_of_scope_for_the_sign_in_code_url_only() -> None:
    rows = [
        line.split("\t")
        for line in (ROOT / ".zap" / "rules.tsv").read_text().splitlines()
        if line and not line.startswith("#")
    ]
    rule = [row for row in rows if row[0] == "40018"]
    assert [row[1] for row in rule] == ["FAIL", "OUTOFSCOPE"]  # still FAIL for every other URL
    pattern = re.compile(rule[1][2])
    base = "https://brievie.test"
    assert pattern.match(f"{base}/api/v1/auth/login/code")
    assert not pattern.match(f"{base}/api/v1/auth/login")
    assert not pattern.match(f"{base}/api/v1/auth/login/code/extra")
    assert not pattern.match(f"{base}/api/v1/documents")


# --- the patch bot's guard ---

PATCH = (ROOT / ".github" / "workflows" / "postgres-patch.yml").read_text()


def test_the_patch_guard_checks_out_the_base_and_fetches_the_head_by_sha_only() -> None:
    guard = code(job(PATCH, "guard"))
    assert "ref: ${{ github.event.pull_request.base.sha }}" in guard
    assert 'git fetch --no-tags origin "$HEAD_SHA"' in guard
    assert "refs/pull" not in PATCH
    assert 'test "$(git rev-parse FETCH_HEAD)" = "$HEAD_SHA"' in guard
    assert 'git diff --no-renames "$BASE_SHA...$HEAD_SHA"' in guard
    assert "python3 .github/scripts/postgres-minor.py guard" in guard
    assert "contents: read" in guard
    assert "pull_request_target" not in PATCH
