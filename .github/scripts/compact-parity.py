"""The compact form in docs/SELFHOST.md (section 24b) is the file with the parser container.

    python3 .github/scripts/compact-parity.py

Runs `docker compose config --format json` on the yaml block under "Compact form" and on
deploy/brievie/docker-compose.parser.yml (with the example values the block has) and fails
unless the services and volumes are equal. Standard library and Docker only.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PARSER_FILE = ROOT / "deploy" / "brievie" / "docker-compose.parser.yml"
SELFHOST = ROOT / "docs" / "SELFHOST.md"
# The values the compact block has where the long file has variables.
ENV = {"BRIEVIE_HOSTNAME": "192.168.1.2", "BRIEVIE_PORT": "8443"}
HEADING = "### Compact form"


def compact_block(selfhost: str) -> str:
    start = selfhost.index(HEADING)
    found = re.search(r"```yaml\n(.*?)\n```", selfhost[start:], re.DOTALL)
    if found is None:
        raise SystemExit("no yaml block under the compact form")
    return found.group(1) + "\n"


def differences(left: dict, right: dict) -> list[str]:
    out = []
    for part in ("services", "volumes"):
        a, b = left.get(part, {}), right.get(part, {})
        for name in sorted(set(a) | set(b)):
            if a.get(name) != b.get(name):
                out.append(f"{part}.{name}: {a.get(name)!r} != {b.get(name)!r}")
    return out


def load(path: Path) -> dict:
    done = subprocess.run(
        ["docker", "compose", "-f", str(path), "config", "--format", "json"],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **ENV},
    )
    return json.loads(done.stdout)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        compact = Path(tmp) / "docker-compose.yml"
        compact.write_text(compact_block(SELFHOST.read_text()))
        problems = differences(load(compact), load(PARSER_FILE))
    for line in problems:
        print(line, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
