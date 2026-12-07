"""Checks that a release is one version everywhere, for the release workflow.

    python3 .github/scripts/release-check.py [--tag vX.Y.Z] [--notes FILE] [--root DIR]
        [--packages FILE ...]

The version lives in backend/pyproject.toml; deploy/release.json, the newest released
entry of CHANGELOG.md, the default version in deploy/compose/docker-compose.yml (both
Brievie image lines) and (when given) the git tag must all say the same; each compose
file's BRIEVIE_COMPOSE_REVISION must be one its layout accepts in ACCEPTED_REVISIONS of
backend/apps/updates/gate.py: the nine-service file "services", the user's file
(deploy/brievie/docker-compose.yml, one container since 0.7.0 Task 9) "one". The user's
file names the brievie image once, on exactly this version (`./brievie move` copies it and
refuses another version). With `--packages` (PGDG's `Packages` index of each architecture,
fetched and verified by postgres-minor.py) the PostgreSQL pin of both Dockerfiles must be the
newest minor those indexes offer (one container S 4.1: a release carries the newest build, so
a volume never meets an older minor than it had). On success it
prints `version=X.Y.Z` (for $GITHUB_OUTPUT) and, with --notes, writes that version's
CHANGELOG section to FILE as the release notes. Anything else: one line on stderr and
exit 1. Standard library only; it reads files and writes nothing but FILE.
"""

import argparse
import ast
import importlib.util
import json
import re
import sys
import tomllib
from pathlib import Path

VERSION = re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
HEADING = re.compile(r"^## \[([^\]]+)\](.*)$", re.MULTILINE)
DATED = re.compile(r" - \d{4}-\d{2}-\d{2}")
UNRELEASED = "Onuitgebracht"


class ReleaseCheckError(Exception):
    pass


def project_version(root: Path) -> str:
    data = tomllib.loads((root / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
    version = data.get("project", {}).get("version", "")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ReleaseCheckError(f"backend/pyproject.toml: {version!r} is not a version X.Y.Z")
    return version


RELEASE_KEYS = {"format", "version", "min_upgrade_from", "postgres_major"}


def _plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _version_key(text: object) -> tuple[int, int, int]:
    if not isinstance(text, str) or not VERSION.fullmatch(text):
        raise ReleaseCheckError(f"deploy/release.json: {text!r} is not a version X.Y.Z")
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def check_release_json(root: Path, version: str) -> None:
    """The rules of apps.updates.release.parse_release (held equal by a test): every
    updater must be able to read what this release publishes."""
    try:
        data = json.loads((root / "deploy" / "release.json").read_text(encoding="utf-8"))
    except ValueError:
        raise ReleaseCheckError("deploy/release.json is not JSON") from None
    if not isinstance(data, dict) or not _plain_int(data.get("format")) or data["format"] != 1:
        raise ReleaseCheckError("deploy/release.json: format must be 1")
    if set(data) != RELEASE_KEYS:
        raise ReleaseCheckError(f"deploy/release.json: keys must be {sorted(RELEASE_KEYS)}")
    current = _version_key(data["version"])
    minimum = _version_key(data["min_upgrade_from"])
    major = data["postgres_major"]
    if not _plain_int(major) or not 10 <= major <= 99:
        raise ReleaseCheckError("deploy/release.json: postgres_major must be a number 10-99")
    if minimum > current:
        raise ReleaseCheckError("deploy/release.json: min_upgrade_from is above version")
    if data["version"] != version:
        raise ReleaseCheckError(
            f"deploy/release.json says {data['version']!r}, pyproject says {version!r}"
        )


COMPOSE_FILE = Path("deploy") / "compose" / "docker-compose.yml"
TWO_FILE = Path("deploy") / "brievie" / "docker-compose.yml"
GATE_FILE = Path("backend") / "apps" / "updates" / "gate.py"
_VERSION_DEFAULT = re.compile(r"\$\{BRIEVIE_VERSION:-([^}]*)\}")
_BRIEVIE_IMAGE = re.compile(r"^\s*image:\s*(ghcr\.io/\S+/brievie-(?:backend|proxy):\S+)", re.MULTILINE)
# `/brievie:` and no other name: brievie-backend and brievie-proxy do not match.
_TWO_IMAGE = re.compile(r"^\s*image:\s*ghcr\.io/[^/\s]+/brievie:(\S+)", re.MULTILINE)
# The layout the user's file belongs to (one container S 8.1).
USER_FILE_LAYOUT = "one"
_FILE_REVISION = re.compile(r"^\s*BRIEVIE_COMPOSE_REVISION:\s*\"?(\d+)\"?\s*$", re.MULTILINE)


def accepted_revisions(gate: str) -> dict[str, set[int]]:
    """ACCEPTED_REVISIONS of gate.py, read without importing it (standard library only):
    a dict of layout names to `frozenset({...})` of numbers, assigned once."""
    found: list[ast.expr] = []
    for node in ast.parse(gate).body:
        if isinstance(node, ast.AnnAssign | ast.Assign) and node.value is not None:
            targets = [node.target] if isinstance(node, ast.AnnAssign) else node.targets
            if any(isinstance(t, ast.Name) and t.id == "ACCEPTED_REVISIONS" for t in targets):
                found.append(node.value)
    if len(found) != 1 or not isinstance(found[0], ast.Dict):
        raise ReleaseCheckError(f"{GATE_FILE}: ACCEPTED_REVISIONS must be assigned once, as a dict")
    shape = ReleaseCheckError(
        f"{GATE_FILE}: ACCEPTED_REVISIONS must map names to frozenset({{numbers}})"
    )
    result: dict[str, set[int]] = {}
    for key, value in zip(found[0].keys, found[0].values, strict=True):
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            raise shape
        if not (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "frozenset"
            and len(value.args) == 1
            and isinstance(value.args[0], ast.Set)
        ):
            raise shape
        numbers = [item.value for item in value.args[0].elts if isinstance(item, ast.Constant)]
        if len(numbers) != len(value.args[0].elts) or not all(_plain_int(n) for n in numbers):
            raise shape
        result[key.value] = {int(n) for n in numbers}
    return result


def check_revision(text: str, name: Path, layout: str, accepted: dict[str, set[int]]) -> None:
    revisions = set(_FILE_REVISION.findall(text))
    if len(revisions) != 1:
        raise ReleaseCheckError(f"{name}: BRIEVIE_COMPOSE_REVISION must be set once")
    revision = int(revisions.pop())
    allowed = accepted.get(layout, set())
    if revision not in allowed:
        raise ReleaseCheckError(
            f"BRIEVIE_COMPOSE_REVISION is {revision} in {name}, but ACCEPTED_REVISIONS[{layout!r}] "
            f"in {GATE_FILE} is {sorted(allowed)}"
        )


def check_two_image(text: str, name: Path, version: str) -> None:
    tags = _TWO_IMAGE.findall(text)
    if len(tags) != 1:
        raise ReleaseCheckError(f"{name}: expected one line `image: ghcr.io/<owner>/brievie:X.Y.Z`")
    if tags[0] != version:
        raise ReleaseCheckError(f"{name} names brievie:{tags[0]}, pyproject says {version!r}")


def _read(root: Path, name: Path) -> str:
    try:
        return (root / name).read_text(encoding="utf-8")
    except OSError:
        raise ReleaseCheckError(f"{name} cannot be read") from None


def check_compose(root: Path, version: str) -> None:
    """The compose file of the release names this version, in both Brievie image lines,
    and its structure revision is one its layout accepts (apps.updates.gate); both
    user's file names the brievie image on this version, with a revision of "one"."""
    text = _read(root, COMPOSE_FILE)
    gate = _read(root, GATE_FILE)
    twos = {TWO_FILE: _read(root, TWO_FILE)}
    lines = _BRIEVIE_IMAGE.findall(text)
    if len(lines) != 2:
        raise ReleaseCheckError(f"{COMPOSE_FILE}: expected the two Brievie image lines")
    defaults = {m for line in lines for m in _VERSION_DEFAULT.findall(line)}
    if len(defaults) != 1 or any("${BRIEVIE_VERSION:-" not in line for line in lines):
        raise ReleaseCheckError(f"{COMPOSE_FILE}: the two images must share one version default")
    if defaults != {version}:
        raise ReleaseCheckError(
            f"{COMPOSE_FILE} defaults to {sorted(defaults)[0]!r}, pyproject says {version!r}"
        )
    try:
        accepted = accepted_revisions(gate)
    except (SyntaxError, ValueError):
        raise ReleaseCheckError(f"{GATE_FILE} cannot be parsed") from None
    check_revision(text, COMPOSE_FILE, "services", accepted)
    for name, two in twos.items():
        check_two_image(two, name, version)
        check_revision(two, name, USER_FILE_LAYOUT, accepted)


def changelog_notes(root: Path, version: str) -> str:
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    headings = [m for m in HEADING.finditer(text) if m.group(1) != UNRELEASED]
    if not headings:
        raise ReleaseCheckError("CHANGELOG.md has no released version")
    top = headings[0]
    if top.group(1) != version:
        raise ReleaseCheckError(
            f"the newest entry of CHANGELOG.md is {top.group(1)!r}, pyproject says {version!r}"
        )
    if not DATED.fullmatch(top.group(2)):
        raise ReleaseCheckError(f"CHANGELOG.md: the entry {version} has no date (- YYYY-MM-DD)")
    following = HEADING.search(text, top.end())
    notes = text[top.end() : following.start() if following else len(text)].strip()
    if not notes:
        raise ReleaseCheckError(f"CHANGELOG.md: the entry {version} is empty")
    return notes + "\n"


def check_pin_is_newest(root: Path, packages: list[Path]) -> None:
    """The pin of both Dockerfiles is the newest PostgreSQL minor of the given indexes."""
    path = Path(__file__).resolve().with_name("postgres-minor.py")
    spec = importlib.util.spec_from_file_location("postgres_minor", path)
    if spec is None or spec.loader is None:
        raise ReleaseCheckError("postgres-minor.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    try:
        texts = [file.read_text(encoding="utf-8") for file in packages]
        if module.pin_is_newest(root, texts):
            return
        pins = module.read_pins(root)
        newest = module.newest_common(texts)
    except module.MinorError as error:
        raise ReleaseCheckError(f"the PostgreSQL pin: {error}") from None
    raise ReleaseCheckError(
        f"the PostgreSQL pin is {pins['POSTGRES_PACKAGE_VERSION']} (libpq5 "
        f"{pins['POSTGRES_LIBPQ_VERSION']}), the newest build is {newest}: "
        "the patch trigger (postgres-minor.py bump) has to land first"
    )


def check(root: Path, tag: str | None, packages: list[Path] | None = None) -> tuple[str, str]:
    version = project_version(root)
    check_release_json(root, version)
    check_compose(root, version)
    notes = changelog_notes(root, version)
    if tag is not None and tag != f"v{version}":
        raise ReleaseCheckError(f"the tag {tag!r} is not v{version}")
    if packages:
        check_pin_is_newest(root, packages)
    return version, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag")
    parser.add_argument("--notes", type=Path)
    parser.add_argument("--packages", type=Path, action="append")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    try:
        version, notes = check(args.root, args.tag, args.packages)
    except (ReleaseCheckError, OSError, ValueError) as error:
        print(f"release-check: {error}", file=sys.stderr)
        return 1
    if args.notes is not None:
        args.notes.write_text(notes, encoding="utf-8")
    print(f"version={version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
