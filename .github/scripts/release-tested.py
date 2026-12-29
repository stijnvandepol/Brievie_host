"""Is the checked-out commit one that may be released, and did CI pass on exactly it?

    GH_TOKEN=... python3 .github/scripts/release-tested.py --repo OWNER/NAME [--wait MINUTES]

The first step to publishing (job `check` of release.yml, only on a tag). Exit 1 and one line
on stderr unless both hold for the commit of HEAD:

- it is on `main` or on a branch `release/...` of origin (a full checkout: fetch-depth 0). The
  PostgreSQL bot's `release/postgres-patch` does not count: its commit is released from main;
- the workflow CI (ci.yml) has a completed, successful run of a PUSH of exactly this commit. A
  scheduled run or one by hand skips the jobs that judge the code, and a pull request's run
  tests the merge with its base, so neither counts, however green.

A run that still goes is waited for: the bot pushes its tag minutes after the merge. A push
whose run does not show up is waited for a few minutes only. This is a script of its own and
not a rule of release-check.py, which also runs where there is no token and no run to ask for
(a check before the tag, the bot's `tag` job, the tests). Standard library only; reads git and
the GitHub API (`actions: read`), writes nothing.
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

API = "https://api.github.com"
MAIN = "refs/remotes/origin/main"
RELEASE = "refs/remotes/origin/release/"
BOT = "refs/remotes/origin/release/postgres-patch"

PASSED = "passed"
RUNNING = "running"
FAILED = "failed"
MISSING = "missing"

POLL_SECONDS = 30
# How long a push run may take to show up (or the API to answer).
SHOW_UP_SECONDS = 5 * 60


class NotTestedError(Exception):
    pass


def may_release_from(refs: Iterable[str]) -> bool:
    """`refs`: the remote branches that contain the commit."""
    return any(ref == MAIN or (ref.startswith(RELEASE) and ref != BOT) for ref in refs)


def verdict(runs: Sequence[Mapping[str, object]], sha: str) -> str:
    """What the CI runs (as the API gives them) say about the commit `sha`."""
    own = [run for run in runs if run.get("head_sha") == sha and run.get("event") == "push"]
    if any(run.get("status") == "completed" and run.get("conclusion") == "success" for run in own):
        return PASSED
    if any(run.get("status") != "completed" for run in own):
        return RUNNING
    return FAILED if own else MISSING


def wait_for_ci(
    ask: Callable[[], Sequence[Mapping[str, object]]],
    sha: str,
    *,
    wait_seconds: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Return when CI passed on `sha`; `NotTestedError` when it did not, or not in time. `ask`
    gives the runs now; an `OSError` (no answer) is asked again, as a run not there yet."""
    start = last_seen = clock()
    while True:
        try:
            found = verdict(ask(), sha)
        except OSError as error:
            print(f"release-tested: no answer ({type(error).__name__})", file=sys.stderr)
            found = MISSING
        now = clock()
        if found == PASSED:
            return
        if found == FAILED:
            raise NotTestedError(
                f"CI did not pass on {sha}: re-run its failed jobs, then this job"
            )
        if found == RUNNING:
            last_seen = now
        elif now - last_seen >= SHOW_UP_SECONDS:
            raise NotTestedError(
                f"no CI run of a push of {sha}: tag a commit that was pushed to main or release/..."
            )
        if now - start >= wait_seconds:
            raise NotTestedError(f"CI is not done on {sha}: re-run this job when it is green")
        sleep(POLL_SECONDS)


def _runs(repo: str, sha: str, token: str) -> list[dict[str, object]]:
    query = urllib.parse.urlencode({"head_sha": sha, "event": "push", "per_page": 100})
    request = urllib.request.Request(
        f"{API}/repos/{repo}/actions/workflows/ci.yml/runs?{query}",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 404):
            raise NotTestedError(f"GitHub refused the question about CI ({error.code})") from None
        raise
    runs = data.get("workflow_runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        raise NotTestedError("GitHub's answer about CI has no workflow_runs")
    return runs


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)
    return done.stdout


def check(root: Path, repo: str, token: str, *, wait_seconds: float) -> str:
    sha = _git(root, "rev-parse", "HEAD").strip()
    refs = _git(root, "for-each-ref", f"--contains={sha}", "--format=%(refname)", "refs/remotes/origin")
    if not may_release_from(refs.splitlines()):
        raise NotTestedError(f"{sha} is not on main or a release/... branch of origin")
    wait_for_ci(lambda: _runs(repo, sha, token), sha, wait_seconds=wait_seconds)
    return sha


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True)
    parser.add_argument("--wait", type=float, default=0, metavar="MINUTES")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    token = os.environ.get("GH_TOKEN", "")
    try:
        if not token:
            raise NotTestedError("GH_TOKEN is not set")
        sha = check(args.root, args.repo, token, wait_seconds=args.wait * 60)
    except (NotTestedError, subprocess.CalledProcessError, ValueError) as error:
        print(f"release-tested: {error}", file=sys.stderr)
        return 1
    print(f"CI passed on {sha}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
