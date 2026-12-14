"""Creates deploy/.env for development from deploy/.env.example, with random secrets.

    python3 tools/dev/dev-env.py [ENV_FILE]

Only `make dev` and `make test` on a developer's machine read that file (the settings fall
back to it when the environment has no database URL). Leaves an existing file alone: its
master key may be in use. Never prints a secret. Standard library only.
"""

import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "deploy" / ".env.example"


def render(example: str, port: str = "5432") -> str:
    """The example with every placeholder replaced by a fresh secret and the database
    URLs pointing at `port`."""
    passwords = {
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "BRIEVIE_OWNER_PASSWORD": secrets.token_hex(24),
        "BRIEVIE_APP_PASSWORD": secrets.token_hex(24),
        "BRIEVIE_BACKUP_DB_PASSWORD": secrets.token_hex(24),
    }
    urls = {
        "DATABASE_URL": ("change-me-app", passwords["BRIEVIE_APP_PASSWORD"]),
        "DATABASE_OWNER_URL": ("change-me-owner", passwords["BRIEVIE_OWNER_PASSWORD"]),
        "DATABASE_BACKUP_URL": ("change-me-backup", passwords["BRIEVIE_BACKUP_DB_PASSWORD"]),
    }
    lines = []
    for line in example.splitlines():
        key, _, value = line.partition("=")
        if key in urls:
            placeholder, password = urls[key]
            value = value.replace(placeholder, password).replace(":5432/", f":{port}/")
            line = f"{key}={value}"
        elif key == "POSTGRES_PORT":
            line = f"{key}={port}"
        elif key == "SECRET_KEY":
            line = f"{key}={base64.b64encode(secrets.token_bytes(48)).decode()}"
        elif key == "BRIEVIE_MASTER_KEY":
            line = f"{key}={secrets.token_hex(32)}"  # 64 hex characters
        elif key in passwords:
            line = f"{key}={passwords[key]}"
        elif key.isupper() and "change-me" in value:
            line = f"{key}={secrets.token_hex(24)}"
        lines.append(line)
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    target = Path(argv[0]) if argv else ROOT / "deploy" / ".env"
    if target.is_symlink():
        print(f"{target} is a symbolic link; left alone.", file=sys.stderr)
        return 1
    text = render(EXAMPLE.read_text(encoding="utf-8"), os.environ.get("POSTGRES_PORT", "5432"))
    try:
        # O_EXCL: never replace a file that appeared meanwhile.
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print(f"{target.name} exists; left unchanged.")
        return 0
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    print(f"Created {target.name} with new random secrets.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
