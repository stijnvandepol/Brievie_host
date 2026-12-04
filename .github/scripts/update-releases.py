"""Makes throwaway releases for the CI jobs `update`, `compose-update`, `two-update`,
`two-switch` and `two-adopt`.

    python3 .github/scripts/update-releases.py [--layout two] [--base X.Y.Z] SOURCE

SOURCE is a throwaway git clone (never this checkout: the script refuses a directory
without its own .git, and one whose origin is not a local path). On its HEAD, at
version X.Y.Z (backend/pyproject.toml), it tags vX.Y.Z, then commits and tags two
releases on top:

- vX.Y.(Z+1): only the version moves (pyproject, uv.lock, release.json, CHANGELOG and the
  image line of the two-container files);
- vX.Y.(Z+2): the same, plus two migrations of the `updates` app: one that does nothing
  (so a migration is applied) and one that fails, so its update fails after the switch and
  the way back has to be taken.

With `--layout two` (job two-update, plan T7) a release sits between those two:

- vX.Y.(Z+2) "slow": one migration that sleeps for minutes, so the job can stop the
  container while it migrates; the failing release becomes vX.Y.(Z+3), on top of it.
  Its `min_upgrade_from` is the installed release, so the job two-switch (plan T9) can move
  to it straight from the nine-service form; the failing one stays a jump too large.
- vX.Y.(Z+4) "broken": the failing release's code, but reachable from the installed one, so
  two-switch moves straight from the nine-service form into a migration that fails after
  others were applied, and takes the printed way back (review of PR #74, lifecycle M2).

With `--base X.Y.Z` the installed release is X.Y.Z whatever the repository's version is (a
commit that only moves the version, tagged vX.Y.Z), and the others count up from it. Jobs
whose proof depends on which side of `FIRST_TWO_CONTAINER_VERSION` (0.6.0) the data is set
it explicitly (re-review of PR #74, N3): two-switch below the border (a first move, whose
way back is the old file), two-update above it (an install that is two containers already),
so both still prove what they say on the release commit that bumps the version.

It prints `installed=`, `good=`, (`slow=`), `bad=` (and `broken=`) lines for $GITHUB_OUTPUT.
Nothing is pushed.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

VERSION = re.compile(r'^version = "(\d+)\.(\d+)\.(\d+)"$', re.MULTILINE)
MIGRATION_TEMPLATE = '''"""%(doc)s"""

from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.migrations.state import StateApps


def run(apps: StateApps, schema_editor: BaseDatabaseSchemaEditor) -> None:
    %(body)s


class Migration(migrations.Migration):
    dependencies = [("updates", "%(previous)s")]
    operations = [migrations.RunPython(run, migrations.RunPython.noop)]
'''
OK_BODY = "return None"
FAILING_BODY = 'raise RuntimeError("This release fails its migration on purpose.")'
# Long enough to stop the container while it migrates (two-update waits for the mark first).
SLOW_SECONDS = 150
SLOW_BODY = f'__import__("time").sleep({SLOW_SECONDS})'
LAYOUTS = ("services", "two")


def git(source: Path, *args: str) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(source), *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def set_version(source: Path, old: str, new: str, *, minimum: str) -> None:
    pyproject = source / "backend" / "pyproject.toml"
    pyproject.write_text(
        pyproject.read_text().replace(f'version = "{old}"', f'version = "{new}"', 1)
    )
    lock = source / "backend" / "uv.lock"
    lock.write_text(
        lock.read_text().replace(
            f'name = "brievie"\nversion = "{old}"', f'name = "brievie"\nversion = "{new}"', 1
        )
    )
    # The user's file names the image's version (the one-container file of Task 9 ends the
    # line there; 0.6.0's two-container file had a comment after it). `./brievie move`
    # refuses another than the one that runs.
    compose = source / "deploy" / "brievie" / "docker-compose.yml"
    if compose.is_file():
        image = re.escape(f"ghcr.io/stijnvandepol/brievie:{old}")
        compose.write_text(
            re.sub(
                rf"{image}(?= |$)",
                f"ghcr.io/stijnvandepol/brievie:{new}",
                compose.read_text(),
                flags=re.M,
            )
        )
    release = source / "deploy" / "release.json"
    data = json.loads(release.read_text())
    data.update(version=new, min_upgrade_from=minimum)
    release.write_text(json.dumps(data) + "\n")
    changelog = source / "CHANGELOG.md"
    text = changelog.read_text()
    first = text.index("\n## [") + 1
    entry = f"## [{new}] - 2026-01-01\n\n### Gewijzigd\n\n- Een proefversie voor CI.\n\n"
    changelog.write_text(text[:first] + entry + text[first:])


def add_migrations(source: Path, migrations: tuple[tuple[str, str, str], ...]) -> None:
    """After the newest migration of the `updates` app, in order: (name, doc, body)."""
    folder = source / "backend" / "apps" / "updates" / "migrations"
    stems = sorted(path.stem for path in folder.glob("[0-9][0-9][0-9][0-9]_*.py"))
    previous = stems[-1]
    number = int(previous[:4])
    for offset, (name, doc, body) in enumerate(migrations, start=1):
        stem = f"{number + offset:04d}_{name}"
        (folder / f"{stem}.py").write_text(
            MIGRATION_TEMPLATE % {"doc": doc, "body": body, "previous": previous}
        )
        git(source, "add", str(folder / f"{stem}.py"))
        previous = stem


OK = ("ci_ok", "A migration that does nothing (CI jobs `update` only).", OK_BODY)
FAILS = ("ci_fails", "A migration that fails on purpose (CI jobs `update` only).", FAILING_BODY)
SLOW = ("ci_slow", "A migration that takes minutes (CI job `two-update` only).", SLOW_BODY)


def release(
    source: Path,
    old: str,
    new: str,
    *,
    migrations: tuple[tuple[str, str, str], ...],
    minimum: str = "",
) -> None:
    set_version(source, old, new, minimum=minimum or old)
    if migrations:
        add_migrations(source, migrations)
    git(source, "commit", "-q", "-am", f"release {new} (CI)")
    git(source, "tag", f"v{new}")


BASE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def main(argv: list[str]) -> int:
    layout = "services"
    base = ""
    while argv[:1] in (["--layout"], ["--base"]) and len(argv) > 1:
        if argv[0] == "--layout":
            layout = argv[1]
        else:
            base = argv[1]
        argv = argv[2:]
    if len(argv) != 1 or layout not in LAYOUTS or (base and not BASE.match(base)):
        print(__doc__, file=sys.stderr)
        return 2
    source = Path(argv[0]).resolve()
    if not (source / ".git").is_dir():
        print("update-releases: SOURCE must be a clone with its own .git", file=sys.stderr)
        return 1
    origin = git(source, "remote", "get-url", "origin")
    if not origin.startswith("/"):
        print("update-releases: SOURCE must be a clone of a local repository", file=sys.stderr)
        return 1
    match = VERSION.search((source / "backend" / "pyproject.toml").read_text())
    if match is None:
        print("update-releases: no version in backend/pyproject.toml", file=sys.stderr)
        return 1
    major, minor, patch = (int(part) for part in match.groups())
    current = f"{major}.{minor}.{patch}"
    if base and base != current:
        set_version(source, current, base, minimum=base)
        git(source, "commit", "-q", "-am", f"version {base} (CI)")
        major, minor, patch = (int(part) for part in base.split("."))
    two = layout == "two"
    names = ["installed", "good", *(["slow"] if two else []), "bad", *(["broken"] if two else [])]
    versions = {name: f"{major}.{minor}.{patch + step}" for step, name in enumerate(names)}
    git(source, "tag", f"v{versions['installed']}")
    previous = versions["installed"]
    for name in names[1:]:
        migrations = {"good": (), "slow": (SLOW,), "bad": (OK, FAILS), "broken": ()}[name]
        minimum = versions["installed"] if name in ("slow", "broken") else previous
        release(source, previous, versions[name], migrations=migrations, minimum=minimum)
        previous = versions[name]
    print("\n".join(f"{name}={versions[name]}" for name in names))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
