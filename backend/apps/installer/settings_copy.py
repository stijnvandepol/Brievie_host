"""The settings copy for a restore on a new machine: which settings, as which text.

Pure: no Django. `apps.installer.runtime` writes it from `init` in the nine-service form,
`apps.installer.entry` (root, before any service) in the two-container form, where `init`'s
uid may not write the keeper's back-up config.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass

# The settings (not secrets) that a restore on a new machine needs from the old one; the
# back-up refuses without this copy (`env_copy_missing`).
SETTINGS_COPY_KEYS = (
    "BRIEVIE_HOSTNAME",
    "BRIEVIE_HTTP_PORT",
    "BRIEVIE_HTTPS_PORT",
    "BRIEVIE_VERSION",
    "BRIEVIE_HSTS_SECONDS",
    "BRIEVIE_MAX_BODY_BYTES",
    "BRIEVIE_MAX_UPLOAD_BYTES",
    "BRIEVIE_AUDIT_RETENTION_DAYS",
    "BRIEVIE_SESSION_IDLE_DAYS",
    "BRIEVIE_SESSION_MAX_DAYS",
    "BRIEVIE_AI_AUTOPILOT_ALLOWED",
    # Two-step verification: who must use it, and the days to switch it on.
    "BRIEVIE_REQUIRE_SECOND_FACTOR",
    "BRIEVIE_SECOND_FACTOR_GRACE_DAYS",
    # Whether `/backup` was a mount at this start ("1" or "0"; written by `entry` from what it
    # sees, never from the environment): the next start warns when the folder is gone (E6).
    "BRIEVIE_BACKUP_DIR_SET",
)


def settings_copy_text(environ: Mapping[str, str]) -> str:
    lines = ["# Written by Brievie at start (compose install): the settings without secrets."]
    lines += [f"{key}={environ[key]}" for key in SETTINGS_COPY_KEYS if environ.get(key)]
    return "\n".join(lines) + "\n"


# Entry writes "1" or "0"; a copy of the nine-service form may say "true" (compose's own word).
_ON = frozenset({"1", "true"})
_LINE = re.compile(r"([A-Z][A-Z0-9_]{0,63})=([^\s#]{0,256})")


def parse_settings_copy(text: str) -> dict[str, str]:
    """The `KEY=value` lines of a copy written by `settings_copy_text`; comments and anything
    else are skipped."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        match = _LINE.fullmatch(line.strip())
        if match is not None:
            found[match[1]] = match[2]
    return found


@dataclass(frozen=True)
class Changes:
    """What differs from the last start and that an admin should hear of (owner decision E6)."""

    https_port: bool = False
    backup_folder: bool = False


def changes_since(
    old: Mapping[str, str], now: Mapping[str, str], *, backup_mounted: bool
) -> Changes:
    """The HTTPS port that is not the last start's, and a back-up folder that was mounted
    then and is not now. A copy without a value (a first start, or the copy of 0.6.0, which
    had no `BRIEVIE_BACKUP_DIR_SET`) says nothing."""
    before = old.get("BRIEVIE_HTTPS_PORT", "")
    after = now.get("BRIEVIE_HTTPS_PORT", "")
    return Changes(
        https_port=bool(before) and bool(after) and before != after,
        backup_folder=old.get("BRIEVIE_BACKUP_DIR_SET", "").lower() in _ON and not backup_mounted,
    )
