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


# The copy's own format (0.9.9): a copy without it was written by 0.9.8 or older, before
# Brievie recorded a prepared back-up destination (`apps.backup.services.ever_prepared`).
COPY_FORMAT_KEY = "BRIEVIE_SETTINGS_COPY_FORMAT"
COPY_FORMAT = "2"


def settings_copy_text(environ: Mapping[str, str]) -> str:
    lines = ["# Written by Brievie at start (compose install): the settings without secrets."]
    lines += [f"{key}={environ[key]}" for key in SETTINGS_COPY_KEYS if environ.get(key)]
    lines.append(f"{COPY_FORMAT_KEY}={COPY_FORMAT}")
    return "\n".join(lines) + "\n"


def older_copy_saw_a_folder(copy: Mapping[str, str]) -> bool | None:
    """Whether a copy of 0.9.8 or older saw a back-up folder mounted at its start (review of
    0.9.8, K1): such a start may have prepared it (0.9.7 auto-init left no record). False for
    a copy of this format or one that says no folder; None for one that says neither (rubbish,
    or a copy older than `BRIEVIE_BACKUP_DIR_SET`): the caller fails closed (review of PR
    #180, K-3)."""
    if COPY_FORMAT_KEY in copy:
        return False
    word = copy.get("BRIEVIE_BACKUP_DIR_SET", "").lower()
    if word in _ON:
        return True
    if word in _OFF:
        return False
    return None


# Entry writes "1" or "0"; a copy of the nine-service form may say "true" (compose's own word).
_ON = frozenset({"1", "true"})
_OFF = frozenset({"0", "false"})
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
