"""Text checks on the restore seed (`restore-seed.py`) and check (`restore-check.sh`).

The CI jobs `one-switch`, `one-adopt` and `one-restore` seed a 0.6.0 server with the first
and judge the moved or restored one with the second. They run only on a GitHub runner;
these tests read the two scripts and compile the seed script. Nothing here starts docker, a
shell or the seed (which needs the api container).
"""

import base64
import re
from pathlib import Path

from apps.documents.jpeg import jpeg_size

ROOT = Path(__file__).resolve().parents[2]
SEED_PATH = ROOT / ".github" / "scripts" / "restore-seed.py"
CHECK_PATH = ROOT / ".github" / "scripts" / "restore-check.sh"
SEED = SEED_PATH.read_text()
CHECK = CHECK_PATH.read_text()


def code(text: str) -> str:
    """The text without comment lines (a comment may name what the code never does)."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def test_the_scripts_are_executable_where_the_job_runs_them_directly() -> None:
    assert CHECK_PATH.stat().st_mode & 0o111


def test_the_seed_script_compiles_and_prints_one_line() -> None:
    # Only compiled: it needs the api container's settings and database.
    code = compile(SEED, str(SEED_PATH), "exec")
    assert code
    assert SEED.count("sys.stdout.write") == 1
    assert "print(" not in SEED


def test_the_seed_goes_through_the_apps_own_services() -> None:
    for name in (
        "create_workspace",
        "create_document_from_upload",
        "create_pairing_code",
        "pair_device",
        "settings_service.configure",
        "workspace_context",
    ):
        assert name in SEED, name
    # AI stays off: no external call, no consent for an external service.
    assert '"external"' not in SEED


def test_the_seed_page_is_a_valid_jpeg_of_its_own() -> None:
    encoded = "".join(re.findall(r'^\s+"([A-Za-z0-9+/=]+)"$', SEED.split("_BASE_JPEG", 1)[1], re.M))
    data = base64.b64decode(encoded)
    assert jpeg_size(data) == (1, 1)  # what the intake checks
    assert data.endswith(b"\xff\xd9") or data.endswith(b"?\x10")  # the 1x1 file, whole
    assert len(data) == 134


# --- the grant to post that a restore must pause (plan Task 17, spec 2026-12-09 B13) ---

GRANT_PATH = ROOT / ".github" / "scripts" / "restore-grant.py"
GRANT_CHECK_PATH = ROOT / ".github" / "scripts" / "restore-grant-check.py"
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()


def test_the_grant_scripts_compile_and_print_one_line() -> None:
    for path in (GRANT_PATH, GRANT_CHECK_PATH):
        text = path.read_text()
        assert compile(text, str(path), "exec")
        assert text.count("sys.stdout.write") == 1, path.name
        assert "print(" not in text, path.name


def test_the_grant_is_given_through_the_service_with_its_preview() -> None:
    text = code(GRANT_PATH.read_text())
    for name in ("create_workspace", "post_grants.preview", "post_grants.give", "confirmed=True"):
        assert name in text, name
    # Never written around the service.
    assert "PostGrant.objects.create" not in text


def test_the_check_asks_the_arm_as_the_receiver() -> None:
    text = code(GRANT_CHECK_PATH.read_text())
    assert "brievie_my_post_ids" in text
    assert "actor=grant.grantee_id" in text
    assert 'suspended_reason == "restore"' in text


def test_one_restore_gives_before_the_second_back_up_and_checks_after_the_restore_over_it() -> None:
    start = CI.index("\n  one-restore:\n")
    block = CI[start : CI.index("\n  dast:\n", start)]
    given = block.index(".github/scripts/restore-grant.py")
    # The check first proves the grant gives sight before the back-up, so "no sight" after
    # the restore is not vacuous.
    before = block.index(".github/scripts/restore-grant-check.py", given)
    backup = block.index("run-as keeper python manage.py backup\n", given)
    restored = block.index("Restore over the data with the three lines")
    after = block.index(".github/scripts/restore-grant-check.py", restored)
    assert given < before < backup < restored < after
    assert block.index('{"grants":1,"paused":0,"open_sight":1}') < backup
    assert block.index('{"grants":1,"paused":1,"open_sight":0}') > restored
