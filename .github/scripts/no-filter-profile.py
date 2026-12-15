"""Writes a Docker seccomp profile under which a process cannot install a seccomp filter of
its own (CI job `one-parser`): `seccomp(2)` and `prctl(PR_SET_SECCOMP)` fail with EPERM, as on
a kernel without seccomp filters (a Synology on DSM 7) as far as `apps.common.nosocket` can
tell. Everything else is allowed: a CI-only profile, never one for a user.

    python3 .github/scripts/no-filter-profile.py OUT.json
"""

import json
import sys
from pathlib import Path

PR_SET_SECCOMP = 22

PROFILE = {
    "defaultAction": "SCMP_ACT_ALLOW",
    "syscalls": [
        {"names": ["seccomp"], "action": "SCMP_ACT_ERRNO"},
        {
            "names": ["prctl"],
            "action": "SCMP_ACT_ERRNO",
            "args": [{"index": 0, "value": PR_SET_SECCOMP, "valueTwo": 0, "op": "SCMP_CMP_EQ"}],
        },
    ],
}

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: no-filter-profile.py OUT.json")
    Path(sys.argv[1]).write_text(json.dumps(PROFILE, indent=2) + "\n", encoding="utf-8")
