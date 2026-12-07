"""The PostgreSQL patch trigger (one container S 13.2): is there a newer 18.N than the pin?

    python3 .github/scripts/postgres-minor.py fetch OUTDIR
    python3 .github/scripts/postgres-minor.py check --packages FILE [--packages FILE ...]
    python3 .github/scripts/postgres-minor.py bump --server V --libpq V --date YYYY-MM-DD
    python3 .github/scripts/postgres-minor.py guard DIFFFILE

`fetch` reads PGDG's `Packages` index of `trixie-pgdg` for amd64 and arm64 over HTTPS; the
`InRelease` file is checked against the key that deploy/Dockerfile pins by checksum, and the
index against the hash that file names. `check` compares the newest `postgresql-18` that both
architectures have with POSTGRES_PACKAGE_VERSION (printing `key=value` lines for
$GITHUB_OUTPUT). `bump` writes the pin and the next patch version. `guard` reads the unified
diff of a bot pull request and exits 1 unless it is exactly such a bump.

The functions `newest` and `diff_is_patch_only` are the interface the tests hold. Standard
library only (and `gpg`/`gpgv` for the signature, as the build's apt does).
"""

import argparse
import datetime
import gzip
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Sequence
from pathlib import Path

MAJOR = 18
ARCHITECTURES = ("amd64", "arm64")
CODENAME = "trixie-pgdg"
BASE_URL = "https://apt.postgresql.org/pub/repos/apt"
KEY_URL = "https://www.postgresql.org/media/keys/ACCC4CF8.asc"
MAX_DOWNLOAD = 64 * 1024 * 1024

# The only files the bot's pull request may touch (owner decision O1).
ALLOWED_PATHS = frozenset(
    {
        "deploy/Dockerfile",
        "deploy/Dockerfile.brievie",
        "backend/pyproject.toml",
        "deploy/release.json",
        "CHANGELOG.md",
    }
)
# Files that only repeat the version number (pyproject.toml's, never an image's pin): a
# release is one version everywhere (release-check.py, test_version.py,
# test_one_compose_file.py), so the bump of a patch version has to follow it in them. The
# guard accepts them only when every changed line differs by the version alone.
FOLLOWER_PATHS = frozenset(
    {
        "backend/uv.lock",
        "deploy/brievie/docker-compose.yml",
        "deploy/compose/docker-compose.yml",
        "deploy/compose/.env.example",
    }
)
DOCKERFILES = ("deploy/Dockerfile", "deploy/Dockerfile.brievie")

SERVER_VERSION = re.compile(rf"{MAJOR}\.(\d+)-(\d+)\.pgdg(\d+)\+(\d+)")
PLAIN_VERSION = re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
PIN = re.compile(r"^ARG (POSTGRES_PACKAGE_VERSION|POSTGRES_LIBPQ_VERSION)=(\S+)$", re.MULTILINE)
KEY_CHECKSUM = re.compile(
    r"--checksum=sha256:([0-9a-f]{64})[^\n]*\\\n\s*https://www\.postgresql\.org/media/keys/ACCC4CF8\.asc"
)


class MinorError(Exception):
    pass


# --- the index ------------------------------------------------------------------------


def packages(index_text: str) -> list[tuple[str, str]]:
    """(package, version) of every stanza of a Debian `Packages` index."""
    found: list[tuple[str, str]] = []
    for stanza in index_text.split("\n\n"):
        name = version = ""
        for line in stanza.splitlines():
            if line.startswith("Package: "):
                name = line[len("Package: ") :].strip()
            elif line.startswith("Version: "):
                version = line[len("Version: ") :].strip()
        if name and version:
            found.append((name, version))
    return found


def version_key(version: str) -> tuple[int, ...]:
    match = SERVER_VERSION.fullmatch(version)
    if match is None:
        raise MinorError(f"{version!r} is not a PostgreSQL {MAJOR} build of PGDG")
    return tuple(int(part) for part in match.groups())


def server_versions(index_text: str) -> set[str]:
    return {
        version
        for name, version in packages(index_text)
        if name == f"postgresql-{MAJOR}" and SERVER_VERSION.fullmatch(version)
    }


def newest(index_text: str) -> str:
    """The newest `postgresql-18` build of a `Packages` index (version 18.N-1.pgdgNN+B)."""
    versions = server_versions(index_text)
    if not versions:
        raise MinorError(f"the index has no postgresql-{MAJOR} build")
    return max(versions, key=version_key)


def newest_common(index_texts: Sequence[str]) -> str:
    """The newest build that every index (every architecture) has."""
    if not index_texts:
        raise MinorError("no index given")
    common = set.intersection(*(server_versions(text) for text in index_texts))
    if not common:
        raise MinorError(f"no postgresql-{MAJOR} build is in every index")
    return max(common, key=version_key)


def newest_libpq(index_texts: Sequence[str], server: str) -> str:
    """libpq5 has build numbers of its own (the unpinned one is PostgreSQL 19's): the newest
    one that every index has of the same sources as `server` (the text before the `-`)."""
    prefix = server.split("-", 1)[0] + "-"
    sets = [
        {
            version
            for name, version in packages(text)
            if name == "libpq5" and version.startswith(prefix) and SERVER_VERSION.fullmatch(version)
        }
        for text in index_texts
    ]
    common = set.intersection(*sets) if sets else set()
    if not common:
        raise MinorError(f"no libpq5 of the sources {prefix[:-1]} is in every index")
    return max(common, key=version_key)


# --- the pin --------------------------------------------------------------------------


def read_pins(root: Path) -> dict[str, str]:
    """POSTGRES_PACKAGE_VERSION and POSTGRES_LIBPQ_VERSION, equal in both Dockerfiles."""
    seen: dict[str, set[str]] = {}
    for name in DOCKERFILES:
        text = (root / name).read_text(encoding="utf-8")
        found = {key: value for key, value in PIN.findall(text)}
        if set(found) != {"POSTGRES_PACKAGE_VERSION", "POSTGRES_LIBPQ_VERSION"}:
            raise MinorError(f"{name}: expected both ARG POSTGRES_*_VERSION lines")
        for key, value in found.items():
            seen.setdefault(key, set()).add(value)
    for key, values in seen.items():
        if len(values) != 1:
            raise MinorError(f"{key} differs between the two Dockerfiles")
    return {key: next(iter(values)) for key, values in seen.items()}


def pin_is_newest(root: Path, index_texts: Sequence[str]) -> bool:
    """For release-check.py: the release carries the newest PostgreSQL minor."""
    pins = read_pins(root)
    server = newest_common(index_texts)
    return pins["POSTGRES_PACKAGE_VERSION"] == server and pins[
        "POSTGRES_LIBPQ_VERSION"
    ] == newest_libpq(index_texts, server)


def next_patch(version: str) -> str:
    match = PLAIN_VERSION.fullmatch(version)
    if match is None:
        raise MinorError(f"{version!r} is not a version X.Y.Z")
    major, minor, patch = (int(part) for part in match.groups())
    return f"{major}.{minor}.{patch + 1}"


def _sub_once(text: str, pattern: str, replacement: str, name: str) -> str:
    result, count = re.subn(pattern, lambda _m: replacement, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise MinorError(f"{name}: the place of the version was not found")
    return result


def changelog_entry(version: str, upstream: str, date: str) -> str:
    """The one CHANGELOG entry of a bot release. bump() writes it and the guard accepts
    nothing else, so the notes that users read are the bot's own words."""
    return (
        f"## [{version}] - {date}\n\n"
        "### Opgelost\n\n"
        f"- PostgreSQL {upstream}: beveiligings- en foutoplossingen. De server en `pg_dump` in de\n"
        f"  image zijn nu {upstream}. Verder verandert er niets.\n\n"
    )


def bump(root: Path, server: str, libpq: str, date: str) -> str:
    """Writes the new pin and the next patch version everywhere the release check looks.
    Returns the new version. Refuses a pin that is not newer than the present one."""
    pins = read_pins(root)
    if version_key(server) <= version_key(pins["POSTGRES_PACKAGE_VERSION"]):
        raise MinorError(f"{server} is not newer than {pins['POSTGRES_PACKAGE_VERSION']}")
    version_key(libpq)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise MinorError("the date must be YYYY-MM-DD")
    project = root / "backend" / "pyproject.toml"
    old = re.search(r'^version = "([^"]+)"$', project.read_text(encoding="utf-8"), re.MULTILINE)
    if old is None:
        raise MinorError("backend/pyproject.toml has no version")
    new = next_patch(old.group(1))
    for name in DOCKERFILES:
        path = root / name
        text = path.read_text(encoding="utf-8")
        text = _sub_once(text, r"^ARG POSTGRES_PACKAGE_VERSION=\S+$", f"ARG POSTGRES_PACKAGE_VERSION={server}", name)
        text = _sub_once(text, r"^ARG POSTGRES_LIBPQ_VERSION=\S+$", f"ARG POSTGRES_LIBPQ_VERSION={libpq}", name)
        path.write_text(text, encoding="utf-8")
    old_version = re.escape(old.group(1))
    places = (
        ("backend/pyproject.toml", rf'^version = "{old_version}"$', f'version = "{new}"'),
        ("deploy/release.json", rf'"version": "{old_version}"', f'"version": "{new}"'),
        ("backend/uv.lock", rf'(?<=^name = "brievie"\n)version = "{old_version}"', f'version = "{new}"'),
        ("deploy/brievie/docker-compose.yml", rf"/brievie:{old_version}$", f"/brievie:{new}"),
        ("deploy/compose/.env.example", rf"^#BRIEVIE_VERSION={old_version}$", f"#BRIEVIE_VERSION={new}"),
    )
    for name, pattern, replacement in places:
        path = root / name
        path.write_text(
            _sub_once(path.read_text(encoding="utf-8"), pattern, replacement, name),
            encoding="utf-8",
        )
    compose = root / "deploy" / "compose" / "docker-compose.yml"
    if compose.exists():  # the nine-service file goes with plan Task 11
        text = compose.read_text(encoding="utf-8")
        marker = f":-{old.group(1)}}}"
        if text.count(marker) < 1:
            raise MinorError("deploy/compose/docker-compose.yml: no version default found")
        compose.write_text(text.replace(marker, f":-{new}}}"), encoding="utf-8")
    upstream = server.split("-", 1)[0]
    changelog = root / "CHANGELOG.md"
    entry = changelog_entry(new, upstream, date)
    text = changelog.read_text(encoding="utf-8")
    heading = re.search(r"^## \[(?!Onuitgebracht\])[^\]]+\]", text, re.MULTILINE)
    if heading is None:
        raise MinorError("CHANGELOG.md has no released version")
    changelog.write_text(text[: heading.start()] + entry + text[heading.start() :], encoding="utf-8")
    return new


# --- the guard ------------------------------------------------------------------------


def diff_is_patch_only(paths: Sequence[str], *, followers: bool = False) -> bool:
    """True when the diff touches something, and only the five places of the bot's pull
    request (with `followers`, also the files that repeat the version number)."""
    allowed = ALLOWED_PATHS | FOLLOWER_PATHS if followers else ALLOWED_PATHS
    return bool(paths) and all(path in allowed for path in paths)


def _changed(lines: Sequence[str]) -> tuple[list[str], list[str]]:
    removed = [line[1:] for line in lines if line.startswith("-")]
    added = [line[1:] for line in lines if line.startswith("+")]
    return removed, added


def split_diff(diff_text: str) -> dict[str, list[str]]:
    """The changed lines (with their + or -) of each file of a `git diff --no-renames`;
    every hunk adds one `@@` entry, so a change in two places can be told from one."""
    files: dict[str, list[str]] = {}
    current: list[str] | None = None
    in_hunk = False
    for line in diff_text.splitlines():
        header = re.fullmatch(r"diff --git a/(\S+) b/(\S+)", line)
        if header is not None:
            in_hunk = False
            if header.group(1) != header.group(2):
                raise MinorError("a rename or a path with a space is not part of a bump")
            current = files.setdefault(header.group(2), [])
        elif line.startswith("diff --git "):
            raise MinorError("a path with a space is not part of a bump")
        elif current is None:
            continue
        elif line.startswith("@@"):
            in_hunk = True
            current.append("@@")
        elif in_hunk and line[:1] in ("+", "-"):
            current.append(line)
        elif not in_hunk and line.startswith(
            ("new file", "deleted file", "old mode", "new mode", "Binary")
        ):
            raise MinorError("a new, deleted or binary file is not part of a bump")
    return files


PIN_LINE = re.compile(r"ARG (POSTGRES_PACKAGE_VERSION|POSTGRES_LIBPQ_VERSION)=(\S+)")
CHANGELOG_DATE = re.compile(r"## \[([^\]]+)\] - (\d{4}-\d{2}-\d{2})")


def _pin_pairs(lines: Sequence[str]) -> dict[str, tuple[str, str]] | None:
    """name -> (old, new) of the pin lines of one Dockerfile diff, or None when the diff
    is anything but each pin line replaced by itself with a newer build of the same major."""
    removed, added = _changed(lines)
    if len(removed) != 2 or len(added) != 2 or lines.count("@@") > 2:
        return None
    pairs: dict[str, tuple[str, str]] = {}
    for old_line, new_line in zip(removed, added, strict=True):
        old, new = PIN_LINE.fullmatch(old_line), PIN_LINE.fullmatch(new_line)
        if old is None or new is None or old[1] != new[1] or old[1] in pairs:
            return None
        try:
            if version_key(new[2]) <= version_key(old[2]):
                return None
        except MinorError:
            return None
        pairs[old[1]] = (old[2], new[2])
    if set(pairs) != {"POSTGRES_PACKAGE_VERSION", "POSTGRES_LIBPQ_VERSION"}:
        return None
    return pairs


def _follows(lines: Sequence[str], old: str, new: str) -> bool:
    """The version number and nothing else changed: every removed line holds the old
    version and its added line (in the same order) is that line with the new one."""
    removed, added = _changed(lines)
    return (
        bool(removed)
        and len(removed) == len(added)
        and all(old in r and r.replace(old, new) == a for r, a in zip(removed, added, strict=True))
    )


def release_patch(diff_text: str) -> tuple[str, str] | None:
    """(old, new) version when `git diff --no-renames` of a pull request is exactly a
    PostgreSQL patch release, else None: both Dockerfiles change only their two pins, to
    the same newer build of the same major; pyproject.toml, release.json and the follower
    files only the version number, line for line; the CHANGELOG gains the bot's own entry
    (changelog_entry) in one hunk and loses nothing."""
    try:
        files = split_diff(diff_text)
    except MinorError:
        return None
    if not diff_is_patch_only(list(files), followers=True):
        return None
    if set(files) - FOLLOWER_PATHS != ALLOWED_PATHS:
        return None  # every one of the five places changes, followers may be missing
    project = files["backend/pyproject.toml"]
    removed, added = _changed(project)
    old = re.fullmatch(r'version = "([^"]+)"', removed[0]) if len(removed) == 1 else None
    new = re.fullmatch(r'version = "([^"]+)"', added[0]) if len(added) == 1 else None
    if old is None or new is None or project.count("@@") != 1:
        return None
    if PLAIN_VERSION.fullmatch(old[1]) is None or next_patch(old[1]) != new[1]:
        return None
    pins = [_pin_pairs(files[name]) for name in DOCKERFILES]
    if pins[0] is None or pins[0] != pins[1]:
        return None
    server_new = pins[0]["POSTGRES_PACKAGE_VERSION"][1]
    libpq_new = pins[0]["POSTGRES_LIBPQ_VERSION"][1]
    if server_new.split("-", 1)[0] != libpq_new.split("-", 1)[0]:
        return None  # libpq5 of other sources than the server
    for name, lines in files.items():
        removed, added = _changed(lines)
        if name == "CHANGELOG.md":
            # A diff may slide the blank line around the inserted block: compare the text.
            core = "\n".join(added).strip("\n").split("\n")
            heading = CHANGELOG_DATE.fullmatch(core[0])
            if removed or lines.count("@@") != 1 or heading is None or heading[1] != new[1]:
                return None
            entry = changelog_entry(new[1], server_new.split("-", 1)[0], heading[2])
            if core != entry.strip("\n").split("\n") or len(added) - len(core) > 2:
                return None
        elif name not in DOCKERFILES and name != "backend/pyproject.toml":
            if not _follows(lines, old[1], new[1]):
                return None
            if name == "deploy/release.json" and len(removed) != 1:
                return None
    return old[1], new[1]


def diff_is_release_patch(diff_text: str) -> bool:
    return release_patch(diff_text) is not None


# --- the release must be nothing but the bump --------------------------------------


def unreleased_empty(changelog: str) -> bool:
    """True when the `## [Onuitgebracht]` section has no text (or there is none)."""
    match = re.search(r"^## \[Onuitgebracht\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.M | re.S)
    return match is None or not match.group(1).strip()


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


def main_is_the_release(root: Path, version: str, ref: str) -> None:
    """The bot only releases when nothing else is waiting (owner decision O1: a tag of
    "only PostgreSQL" must not carry other work): `ref` has exactly the tree of the tag
    v<version> and its CHANGELOG has nothing under Onuitgebracht. Raises MinorError."""
    if PLAIN_VERSION.fullmatch(version) is None:
        raise MinorError(f"{version!r} is not a version X.Y.Z")
    tag = f"v{version}"
    if _git(root, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}").returncode:
        raise MinorError(f"the tag {tag} does not exist here: nothing to compare with")
    if _git(root, "diff", "--quiet", tag, ref).returncode:
        raise MinorError(
            f"{ref} is not the tree of {tag}: other work is waiting for a release, "
            "release first or move the pin by hand"
        )
    shown = _git(root, "show", f"{ref}:CHANGELOG.md")
    if shown.returncode:
        raise MinorError(f"{ref} has no CHANGELOG.md")
    if not unreleased_empty(shown.stdout):
        raise MinorError("the CHANGELOG still has unreleased text: release first")


def author_names(login: str) -> set[str]:
    """How the App `<slug>[bot]` is named where the pull request is read: the REST API says
    `<slug>[bot]`, `gh pr list --json author` says `app/<slug>`."""
    names = {login}
    if login.endswith("[bot]") and len(login) > len("[bot]"):
        names.add(f"app/{login[: -len('[bot]')]}")
    return names


def bot_pr(prs: object, login: str, branch: str = "release/postgres-patch") -> dict[str, object] | None:
    """The open pull request that is the bot's: from a branch of this repository (never a
    fork's), of that name, opened by the App (a bot account, named as `author_names` says).
    `prs` is `gh pr list --json number,title,headRefName,isCrossRepository,author`."""
    if not login or not isinstance(prs, list):
        return None
    names = author_names(login)
    for pr in prs:
        author = pr.get("author") if isinstance(pr, dict) else None
        if (
            isinstance(pr, dict)
            and pr.get("isCrossRepository") is False
            and pr.get("headRefName") == branch
            and isinstance(author, dict)
            and author.get("login") in names
            and author.get("is_bot") is not False
            and isinstance(pr.get("number"), int)
        ):
            return pr
    return None


# --- fetching -------------------------------------------------------------------------


def _get(url: str) -> bytes:
    if not url.startswith("https://"):
        raise MinorError("only https is fetched")
    with urllib.request.urlopen(url, timeout=60) as response:  # noqa: S310
        data: bytes = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise MinorError(f"{url} is larger than {MAX_DOWNLOAD} bytes")
    return data


def pinned_key_checksum(dockerfile: str) -> str:
    match = KEY_CHECKSUM.search(dockerfile)
    if match is None:
        raise MinorError("deploy/Dockerfile: the checksum of the PGDG key was not found")
    return match.group(1)


def release_hashes(release_text: str) -> dict[str, tuple[str, int]]:
    """path -> (sha256, size) of the SHA256 section of a `Release` file."""
    hashes: dict[str, tuple[str, int]] = {}
    inside = False
    for line in release_text.splitlines():
        if not line.startswith(" "):
            inside = line.strip() == "SHA256:"
            continue
        parts = line.split()
        if inside and len(parts) == 3 and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            hashes[parts[2]] = (parts[0], int(parts[1]))
    return hashes


def check_download(data: bytes, path: str, hashes: dict[str, tuple[str, int]]) -> None:
    if path not in hashes:
        raise MinorError(f"the Release file does not list {path}")
    digest, size = hashes[path]
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise MinorError(f"{path} does not match the signed Release file")


def verified_release(root: Path, work: Path) -> str:
    key = _get(KEY_URL)
    expected = pinned_key_checksum((root / "deploy" / "Dockerfile").read_text(encoding="utf-8"))
    if hashlib.sha256(key).hexdigest() != expected:
        raise MinorError("the PGDG key is not the one deploy/Dockerfile pins")
    (work / "pgdg.asc").write_bytes(key)
    keyring = work / "pgdg.gpg"
    subprocess.run(  # noqa: S603
        ["gpg", "--batch", "--yes", "--dearmor", "--output", str(keyring), str(work / "pgdg.asc")],  # noqa: S607
        check=True,
        capture_output=True,
        timeout=60,
    )
    (work / "InRelease").write_bytes(_get(f"{BASE_URL}/dists/{CODENAME}/InRelease"))
    verified = subprocess.run(  # noqa: S603
        ["gpgv", "--keyring", str(keyring), "--output", str(work / "Release"), str(work / "InRelease")],  # noqa: S607
        check=False,
        capture_output=True,
        timeout=60,
    )
    if verified.returncode != 0:
        raise MinorError("the signature of InRelease is not the pinned PGDG key's")
    return (work / "Release").read_text(encoding="utf-8")


def fetch(root: Path, outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        hashes = release_hashes(verified_release(root, Path(work)))
    for arch in ARCHITECTURES:
        path = f"main/binary-{arch}/Packages.gz"
        data = _get(f"{BASE_URL}/dists/{CODENAME}/{path}")
        check_download(data, path, hashes)
        (outdir / f"Packages-{arch}").write_text(
            gzip.decompress(data).decode("utf-8"), encoding="utf-8"
        )


# --- the command line -----------------------------------------------------------------


def _run_check(root: Path, files: Sequence[Path]) -> dict[str, str]:
    texts = [path.read_text(encoding="utf-8") for path in files]
    pins = read_pins(root)
    server = newest_common(texts)
    libpq = newest_libpq(texts, server)
    pinned = pins["POSTGRES_PACKAGE_VERSION"]
    newer = version_key(server) > version_key(pinned)
    return {
        "pinned": pinned,
        "server": server,
        "libpq": libpq,
        "newer": "true" if newer else "false",
        "current": "true" if not newer and pin_is_newest(root, texts) else "false",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("fetch").add_argument("outdir", type=Path)
    check = commands.add_parser("check")
    check.add_argument("--packages", type=Path, action="append", required=True)
    make = commands.add_parser("bump")
    make.add_argument("--server", required=True)
    make.add_argument("--libpq", required=True)
    make.add_argument("--date", default=datetime.date.today().isoformat())
    commands.add_parser("guard").add_argument("diff", type=Path)
    clean = commands.add_parser("clean")
    clean.add_argument("--version", required=True)
    clean.add_argument("--ref", default="HEAD")
    pr = commands.add_parser("bot-pr")
    pr.add_argument("--login", required=True)
    pr.add_argument("--upstream", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            fetch(args.root, args.outdir)
        elif args.command == "check":
            for key, value in _run_check(args.root, args.packages).items():
                print(f"{key}={value}")
        elif args.command == "bump":
            print(f"version={bump(args.root, args.server, args.libpq, args.date)}")
        elif args.command == "clean":
            main_is_the_release(args.root, args.version, args.ref)
        elif args.command == "bot-pr":
            found = bot_pr(json.load(sys.stdin), args.login)
            if found is not None:
                print(f"number={found['number']}")
                print(f"current={'true' if f'PostgreSQL {args.upstream}' in str(found.get('title')) else 'false'}")
        else:
            versions = release_patch(args.diff.read_text(encoding="utf-8"))
            if versions is None:
                raise MinorError("the diff is not a PostgreSQL patch release and nothing else")
            print(f"old={versions[0]}")
            print(f"new={versions[1]}")
    except (MinorError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"postgres-minor: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
