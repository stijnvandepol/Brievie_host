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
    assert "gitleaks-action" not in CI  # it ended the range at the 30th commit of the pull request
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
