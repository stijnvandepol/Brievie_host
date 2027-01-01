"""Make backend/tests/shard_weights.json from the logs of CI runs.

    gh run view <run id> --log > run.log          # a green run of ci.yml on main, a few of them
    python3 tools/dev/shard_weights.py run.log [more.log ...]

pytest prints one line per test file and GitHub stamps every line when it is complete, so the
time between two lines is the time of the file on the second one (its fixtures included). A
file that comes back later in the run (pytest-django runs transactional tests last) is added
up. The first file of a shard also carries the creation of the test database, about 10
seconds. With several logs a file gets its median; one that no longer exists is left out.
"""

import json
import re
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
WEIGHTS = BACKEND / "tests" / "shard_weights.json"
# `gh run view --log`: job, step and line, separated by tabs; the line starts with its time.
LINE = re.compile(
    r"^(backend-tests \(\d+/\d+\))\t[^\t]*\t\ufeff?(\d{4}-\d\d-\d\dT[\d:]+)\.(\d+)Z (.*)$"
)
# `tests/test_x.py ..s.  [ 12%]`; a long file goes on without its name on the next lines.
PROGRESS = re.compile(r"^(?:(tests/\S+\.py) )?[.sxXFE]* *\[ *\d+%\]$")


def file_seconds(lines: Iterable[str]) -> dict[str, float]:
    """Seconds per test file in the log of one run."""
    seconds: defaultdict[str, float] = defaultdict(float)
    # Per job: when the last progress line was complete, and the file it was about.
    last: dict[str, tuple[float, str]] = {}
    for line in lines:
        match = LINE.match(line.rstrip("\r\n"))
        if match is None:
            continue
        job, moment, fraction, text = match.groups()
        now = datetime.fromisoformat(f"{moment}+00:00").timestamp() + float(f"0.{fraction}")
        if text.startswith("collected "):
            last[job] = (now, "")
            continue
        progress = PROGRESS.match(text)
        if progress is None or job not in last:
            continue
        before, current = last[job]
        name = progress.group(1) or current
        if name:
            seconds[name] += now - before
        last[job] = (now, name)
    return dict(seconds)


def weights(runs: Iterable[dict[str, float]]) -> dict[str, float]:
    """The median per file, in tenths of a second and never 0, sorted by name."""
    measured: defaultdict[str, list[float]] = defaultdict(list)
    for run in runs:
        for name, value in run.items():
            measured[name].append(value)
    return {
        name: max(round(statistics.median(values), 1), 0.1)
        for name, values in sorted(measured.items())
    }


def main(paths: list[str]) -> int:
    if not paths:
        print("usage: shard_weights.py LOG [LOG ...]", file=sys.stderr)
        return 2
    runs = []
    for path in paths:
        with Path(path).open(encoding="utf-8") as log:
            run = file_seconds(log)
        if not run:
            print(f"{path}: no progress lines of backend-tests", file=sys.stderr)
            return 1
        runs.append(run)
    found = {name: value for name, value in weights(runs).items() if (BACKEND / name).is_file()}
    WEIGHTS.write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
    print(f"{len(found)} files, {sum(found.values()):.0f} seconds")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
