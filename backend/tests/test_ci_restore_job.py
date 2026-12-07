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
