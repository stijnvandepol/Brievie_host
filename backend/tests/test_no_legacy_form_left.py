"""Task 11 of 0.7.0: the form `one` is the only deployment form left."""

import re
from pathlib import Path

import pytest

from apps.updates.gate import ACCEPTED_REVISIONS, GateDecision, decide_start
from apps.updates.release import Version, parse_release

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()

REMOVED_PATHS = (
    "brievie",
    "deploy/docker-compose.yml",
    "deploy/compose",
    "deploy/Dockerfile.proxy",
    "deploy/init-env.sh",
    "deploy/ensure-backup-role.sh",
    "deploy/postgres-init",
    ".github/scripts/two-check.sh",
    "backend/tests/test_compose_parity.py",
    # The wrapper's own commands (final review I4 cut 1).
    "backend/apps/updates/management/commands/update_plan.py",
    "backend/apps/updates/management/commands/update_preflight.py",
    "backend/apps/updates/management/commands/update_status.py",
    "backend/apps/updates/management/commands/record_update.py",
)
REMOVED_JOBS = (
    "two-proof",
    "two-scan",
    "two-update",
    "two-switch",
    "two-adopt",
    "stack",
    "compose-stack",
    "compose-oldest",
    "compose-update",
    "compose-restore",
    "adopt",
    "update",
    "restore",
    "scan-folder-proof",
)


@pytest.mark.parametrize("path", REMOVED_PATHS)
def test_no_legacy_form_left(path: str) -> None:
    assert not (ROOT / path).exists(), path


def test_only_the_one_container_revisions_are_accepted() -> None:
    assert set(ACCEPTED_REVISIONS) == {"one"}


@pytest.mark.parametrize("job", REMOVED_JOBS)
def test_no_job_of_a_removed_form_is_left(job: str) -> None:
    assert re.search(rf"^  {re.escape(job)}:$", CI, re.M) is None, job


def test_the_release_workflow_publishes_one_image_only() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "brievie-proxy" not in text
    assert "ghcr.io/stijnvandepol/brievie-backend" not in text


def test_jump_from_05_names_060() -> None:
    release = parse_release((ROOT / "deploy" / "release.json").read_text())
    assert release.min_upgrade_from == Version.parse("0.6.0")
    decision = decide_start(
        image=Version.parse("0.7.0"),
        installed=Version.parse("0.5.3"),
        release=release,
        database_major=18,
        unknown_migrations=False,
        compose_revision=3,
        accepted_revisions=ACCEPTED_REVISIONS["one"],
        adopt_version=None,
        has_data=True,
        free_bytes=10,
        needed_bytes=10,
    )
    assert decision == GateDecision("refused", "jump_too_large", Version.parse("0.6.0"))


def test_no_code_reads_the_wrappers_variable() -> None:
    """`BRIEVIE_WRAPPER=1` was set by ./brievie only (final review I4 cut 1)."""
    found = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "backend" / "apps").rglob("*.py")
        if "BRIEVIE_WRAPPER" in path.read_text()
    ]
    assert not found
