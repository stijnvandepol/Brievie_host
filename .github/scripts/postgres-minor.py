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
    entry = (
        f"## [{new}] - {date}\n\n"
        "### Opgelost\n\n"
        f"- PostgreSQL {upstream}: beveiligings- en foutoplossingen. De server en `pg_dump` in de\n"
        f"  image zijn nu {upstream}. Verder verandert er niets.\n\n"
    )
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
    """The changed lines (with their + or -) of each file of a `git diff --no-renames`."""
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
        elif in_hunk and line[:1] in ("+", "-"):
            current.append(line)
        elif not in_hunk and line.startswith(("new file", "deleted file", "old mode", "new mode", "Binary")):
            raise MinorError("a new, deleted or binary file is not part of a bump")
    return files


def diff_is_release_patch(diff_text: str) -> bool:
    """True when `git diff --no-renames` of a pull request is exactly a PostgreSQL patch
    release: both Dockerfiles change only their pins, pyproject.toml and release.json only
    the version, the follower files only the version in the same places, and the CHANGELOG
    only gains the entry of the new version."""
    try:
        files = split_diff(diff_text)
    except MinorError:
        return False
    if not diff_is_patch_only(list(files), followers=True):
        return False
    project = files.get("backend/pyproject.toml", [])
    removed, added = _changed(project)
    old = re.fullmatch(r'version = "([^"]+)"', removed[0]) if len(removed) == 1 else None
    new = re.fullmatch(r'version = "([^"]+)"', added[0]) if len(added) == 1 else None
    if old is None or new is None or len(project) != 2:
        return False
    if PLAIN_VERSION.fullmatch(old[1]) is None or next_patch(old[1]) != new[1]:
        return False
    if set(files) - FOLLOWER_PATHS != ALLOWED_PATHS:
        return False  # every one of the five places changes, followers may be missing
    for name, lines in files.items():
        removed, added = _changed(lines)
        if name in DOCKERFILES:
            pins = re.compile(r"ARG POSTGRES_(PACKAGE|LIBPQ)_VERSION=\S+")
            if not (
                len(removed) == len(added) and len(lines) in (2, 4)
                and all(pins.fullmatch(x) for x in removed + added)
            ):
                return False
        elif name == "CHANGELOG.md":
            if removed or len(added) > 20:
                return False
            if not any(x.startswith(f"## [{new[1]}] - ") for x in added):
                return False
        elif name != "backend/pyproject.toml":
            masked = [x.replace(old[1], "VERSION") for x in removed]
            if masked != [x.replace(new[1], "VERSION") for x in added] or not removed:
                return False
            if name == "deploy/release.json" and len(lines) != 2:
                return False
    return True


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
    args = parser.parse_args(argv)
    try:
        if args.command == "fetch":
            fetch(args.root, args.outdir)
        elif args.command == "check":
            for key, value in _run_check(args.root, args.packages).items():
                print(f"{key}={value}")
        elif args.command == "bump":
            print(f"version={bump(args.root, args.server, args.libpq, args.date)}")
        elif not diff_is_release_patch(args.diff.read_text(encoding="utf-8")):
            raise MinorError("the diff is not a PostgreSQL patch release and nothing else")
    except (MinorError, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"postgres-minor: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
