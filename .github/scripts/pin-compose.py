"""Writes brievie-compose.digest.yml: the user's compose file with the image pinned by digest.

    python3 .github/scripts/pin-compose.py FILE OUT --brievie sha256:...

The `image:` line of Brievie's one image (deploy/brievie/docker-compose.yml, `brievie:X.Y.Z`;
in docker-compose.parser.yml with its anchor, which the parser's alias follows)
becomes `image: <name>@sha256:<digest>`, so the file names exactly what the release
published. Anything else in the file stays; a file without exactly one such line, or with a
Brievie image that is still named by a tag afterwards, is an error. Standard library only.
"""

import argparse
import re
import sys
from pathlib import Path

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
# An anchor (`&brievie-image`, the file with the parser container) stays with the line, so
# its alias names the same digest.
IMAGE_LINE = re.compile(
    r"^(?P<lead>\s*image:\s*(?:&[\w-]+\s+)?)(?P<name>ghcr\.io/[^\s/]+/brievie):[^\s@#]+"
    r"(?P<tail>\s*(#.*)?)$"
)


class PinError(Exception):
    pass


def pin(text: str, digest: str) -> str:
    lines = []
    pinned = 0
    for line in text.split("\n"):
        match = IMAGE_LINE.match(line)
        if match is not None:
            lines.append(f"{match['lead']}{match['name']}@{digest}")
            pinned += 1
        else:
            lines.append(line)
    if pinned != 1:
        raise PinError(f"expected the Brievie image once in the file, pinned {pinned}")
    result = "\n".join(lines)
    if re.search(r"/brievie:", result):
        raise PinError("a Brievie image is still named by a tag")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--brievie", required=True)
    args = parser.parse_args(argv)
    try:
        if DIGEST.fullmatch(args.brievie) is None:
            raise PinError("the digest is not sha256:<64 hex characters>")
        args.out.write_text(pin(args.file.read_text(encoding="utf-8"), args.brievie), encoding="utf-8")
    except (PinError, OSError) as error:
        print(f"pin-compose: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
