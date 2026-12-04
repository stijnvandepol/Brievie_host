"""Every refusal code of a start in one container has a CI leg that proves it end to end, or a
reason why form one never says it (plan Task 9, job `one-gate`).

The codes are read from the source, never listed by hand only: a new code without a leg or a
reason fails here.
"""

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

from apps.installer import entry, init_secrets, manage_exec, prepare
from apps.updates import release

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
SOURCE = ROOT / "backend" / "apps"

# Proven by a job other than one-gate (the job's name is asserted to name the code).
OTHER_JOBS = {
    "no_space": "one-update",  # needs a disk that fills: the documents on a small one
    "command_not_listed": "one-stack",  # brievie-manage on a running server
    "restore_interrupted": "one-shutdown",  # a restore stopped during its command
}

# Codes form one never says, each with why. The wrapper's own (`./brievie update`) are gone
# with it in Task 11.
NOT_IN_FORM_ONE = {
    "directory_missing": "every key directory is a mount point or made by entry in a tmpfs; "
    "a mount point is always a directory, never a link",
    "data_unreadable": "entry reads the volumes as root with DAC_OVERRIDE; only a network "
    "share squashing root could refuse it, and S 6.3 does not support one",
    "import_incomplete": "form one requires no database password (CONTAINER_LAYOUT_ONE)",
    "compose_too_old_two": "the sentence of the two-container image",
    "version_invalid": "./brievie update only",
    "before_versions": "./brievie update only",
    "release_missing": "./brievie update only",
    "release_invalid": "./brievie update only",
    "release_mismatch": "./brievie update only",
    "release_format_unknown": "./brievie update only",
    "postgres_major_changed": "./brievie update only",
    "go_first": "./brievie update only",
    "no_path": "./brievie update only",
}


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def one_gate() -> ModuleType:
    path = ROOT / ".github" / "scripts" / "one-gate.py"
    spec = importlib.util.spec_from_file_location("one_gate", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["one_gate"] = module
    spec.loader.exec_module(module)
    return module


def literal_returns(path: Path, function: str) -> set[str]:
    text = path.read_text()
    body = text.split(f"\ndef {function}(", 1)[1].split("\ndef ", 1)[0]
    return set(re.findall(r'return "([a-z_]+)"', body))


def codes_in_the_source() -> set[str]:
    gate = (SOURCE / "updates" / "gate.py").read_text()
    found = set(init_secrets.REASONS) | set(release.REASONS) | set(prepare.SENTENCES)
    found |= set(entry.KEY_STEP_CODES) | set(entry.DATABASE_REFUSALS)
    found |= {entry.EXTERNAL_DATABASE_REFUSAL, entry.ONE_OFF_IN_USE}
    found |= {manage_exec.NOT_READY, manage_exec.NOT_LISTED}
    found |= set(re.findall(r'_refused\(\s*"([a-z_]+)"', gate))
    for first, second in re.findall(r'_refused\("([a-z_]+)" if \w+ else "([a-z_]+)"\)', gate):
        found |= {first, second}
    found |= literal_returns(SOURCE / "updates" / "gate.py", "revision_refusal")
    found |= literal_returns(SOURCE / "installer" / "database_server.py", "judge_volume")
    found |= set(
        re.findall(r'REFUSED\}([a-z_]+)"', (SOURCE / "installer" / "prepare.py").read_text())
    )
    return found


def test_every_code_has_a_leg_or_a_reason() -> None:
    gate = one_gate()
    legs = {leg.code for leg in gate.LEGS}
    proved = legs | set(gate.ALSO_PROVED) | set(OTHER_JOBS)
    source = codes_in_the_source()
    assert len(source) > 30  # the reading itself works
    missing = source - proved - set(NOT_IN_FORM_ONE)
    assert not missing, f"a refusal without a leg in one-gate.py or a reason: {sorted(missing)}"
    stale = (proved | set(NOT_IN_FORM_ONE)) - source - {"every leg"}
    assert not stale, f"a leg or a reason for a code that no longer exists: {sorted(stale)}"
    assert not legs & set(NOT_IN_FORM_ONE)


def test_the_codes_of_global_constraints_each_have_a_leg() -> None:
    """Plan Task 9: every code of Global Constraints on a prepared volume."""
    legs = {leg.code for leg in one_gate().LEGS}
    for code in (
        "pgdata_not_mounted",
        "pgdata_read_only",
        "pgdata_layout_unknown",
        "postgres_major_differs",
        "pgdata_owner_differs",
        "database_missing",
        "database_in_use",
        "old_database_running",
        "external_database_unsupported",
        "locale_missing",
        "compose_too_old",
    ):
        assert code in legs, code
    assert one_gate().ALSO_PROVED["brievie_not_ready"] == "every leg"


def test_every_group_runs_in_the_job_matrix() -> None:
    gate = one_gate()
    block = CI.split("\n  one-gate:\n", 1)[1].split("\n  # ", 1)[0]
    for group in gate.GROUPS:
        assert (
            re.search(rf"^\s+- {group}$", block, re.M)
            or f"[{group}" in block
            or (f", {group}" in block)
        ), group
    assert ".github/scripts/one-gate.py" in block
    # Carry-forward of Task 5 (review item 5) and Task 6: both checks run in this job.
    assert ".github/scripts/one-check.sh refusals" in block
    assert "no-database-process" in (ROOT / ".github" / "scripts" / "one-gate.py").read_text()
    assert "fail-fast: false" in block


@pytest.mark.parametrize("code", sorted(OTHER_JOBS))
def test_a_code_proven_elsewhere_is_named_by_that_job(code: str) -> None:
    name = OTHER_JOBS[code]
    block = CI.split(f"\n  {name}:\n", 1)[1].split("\n  # ", 1)[0]
    script = (ROOT / ".github" / "scripts" / "one-check.sh").read_text()
    assert code in block or (code == "command_not_listed" and "manage" in block), code
    if code == "command_not_listed":
        assert "command_not_listed" in script or "kan niet met brievie-manage" in script
