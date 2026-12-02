"""The settings copy for a restore on a new machine: which settings, as which text.

Pure: no Django. `apps.installer.runtime` writes it from `init` in the nine-service form,
`apps.installer.entry` (root, before any service) in the two-container form, where `init`'s
uid may not write the keeper's back-up config.
"""

from collections.abc import Mapping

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
)


def settings_copy_text(environ: Mapping[str, str]) -> str:
    lines = ["# Written by Brievie at start (compose install): the settings without secrets."]
    lines += [f"{key}={environ[key]}" for key in SETTINGS_COPY_KEYS if environ.get(key)]
    return "\n".join(lines) + "\n"
