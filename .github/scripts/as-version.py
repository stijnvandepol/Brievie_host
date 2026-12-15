"""Gives this checkout another version before an image is built from it (CI only, plan
Task 9): the jobs that move 0.6.0 data need an image newer than 0.6.0, and the branch may
still carry 0.6.0 itself.

    python3 .github/scripts/as-version.py X.Y.Z [MIN_UPGRADE_FROM]

Changes backend/pyproject.toml, backend/uv.lock (the package's own entry), deploy/release.json
(version, and min_upgrade_from when given) and the image line of the user's compose file.
Refuses a checkout without .git. Standard library only.
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 2 or not all(VERSION.fullmatch(v) for v in argv):
        print(__doc__, file=sys.stderr)
        return 2
    if not (ROOT / ".git").exists():
        print("not a checkout", file=sys.stderr)
        return 2
    new = argv[0]
    pyproject = ROOT / "backend" / "pyproject.toml"
    text = pyproject.read_text()
    found = re.search(r'^version = "([^"]+)"$', text, re.M)
    if not found:
        print("no version in pyproject.toml", file=sys.stderr)
        return 1
    old = found.group(1)
    pyproject.write_text(text.replace(f'version = "{old}"', f'version = "{new}"', 1))
    lock = ROOT / "backend" / "uv.lock"
    before = lock.read_text()
    after = before.replace(
        f'name = "brievie"\nversion = "{old}"', f'name = "brievie"\nversion = "{new}"', 1
    )
    if after == before and old != new:
        print("no entry of brievie in uv.lock", file=sys.stderr)
        return 1
    lock.write_text(after)
    release = ROOT / "deploy" / "release.json"
    data = json.loads(release.read_text())
    data["version"] = new
    if len(argv) == 2:
        data["min_upgrade_from"] = argv[1]
    release.write_text(json.dumps(data, indent=2) + "\n")
    # Both user files: the standard one and the one with the parser container.
    for name in ("docker-compose.yml", "docker-compose.parser.yml"):
        compose = ROOT / "deploy" / "brievie" / name
        compose.write_text(
            re.sub(
                r"(ghcr\.io/stijnvandepol/brievie:)\d+\.\d+\.\d+$",
                rf"\g<1>{new}",
                compose.read_text(),
                flags=re.M,
            )
        )
    print(f"{old} -> {new}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
