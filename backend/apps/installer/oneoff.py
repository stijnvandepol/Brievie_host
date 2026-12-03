"""One-off commands of the brievie image (spec S 7.6, plan T8).

`docker compose run --rm brievie <command>` starts `entry` with arguments. After the
revision check and the key step it runs one command of a closed list as root, with the
container's six capabilities, as the `admin` service of the nine-service file did; it never
starts the supervisor. Afterwards the owners of the volumes are set (`ownership`), because a
command as root writes files as root:

- `restore_install [<run>] [--replace]`: the restore (`apps.installer.restore_install`). It
  refuses while `brievie` runs (a database session of the app role), and every volume is
  walked afterwards, also one whose root already looks right: the restore makes Caddy's
  authority chain as root inside a volume whose root is Caddy's.
- `manage <command> [...]`: any other management command (`set_server_admin`,
  `reset_password`, `sweep`, ...).
- `ownership [--legacy]`: the way back of S 7.5; not undone afterwards.
- `import-keys <file>`: the sheet's (or a `deploy/.env`'s) keys into the vault. This is the
  key step itself (`init_secrets --import`, in the child without sockets), never a command
  after it: the plain key step would make a master key on an empty vault first.

Pure standard library: `entry` imports it before Django exists. Nothing here prints a value.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from apps.installer import placement

PYTHON = "/opt/venv/bin/python"
MANAGE = "/app/manage.py"
WORKDIR = "/app"
VAULT = "/vault"
# PostgreSQL's socket directory as a URL host (S 5.5): root connects as itself, by peer
# authentication, so no URL holds a password.
SOCKET_QUERY = "?host=/run/postgresql"
# `-I` keeps PYTHON* variables and the working directory off the path, so the code puts the
# app there itself (as deploy/brievie/entry does); `-m` alone would not find it.
OWNERSHIP_CODE = (
    f"import sys; sys.path.insert(0, {WORKDIR!r}); "
    "from apps.installer.ownership import main; sys.exit(main(sys.argv[1:]))"
)

SETTLE_NONE = "none"
SETTLE = "settle"  # the ownership step of every start: roots already right are skipped
SETTLE_ALL = "all"  # every tree walked

USAGE = (
    "brievie: unknown command. Use: restore_install [<run>] [--replace], "
    "import-keys <file>, manage <command> or ownership [--legacy]."
)

# What the old `admin` service had as literal values (deploy/compose/docker-compose.yml),
# with every key file read from the vault (root's) instead of a role volume, and the
# database reached over its socket without a password (form `one`).
FIXED: dict[str, str] = {
    "DATABASE_URL": f"postgres://brievie_app@/brievie{SOCKET_QUERY}",
    "DATABASE_BACKUP_URL": f"postgres://brievie_backup@/brievie{SOCKET_QUERY}",
    "DATABASE_SUPERUSER_URL": f"postgres://postgres@/brievie{SOCKET_QUERY}",
    "BRIEVIE_STRICT_SECRET_FILES": "true",
    # The image's layout, whatever the container says (review of PR #74, runtime L5).
    "BRIEVIE_LAYOUT": "one",
    "BRIEVIE_IN_CONTAINER": "1",
    # The root file system is read-only: restic's cache (and anything else that writes below
    # HOME) goes to the one-off container's tmpfs, as for the services (no HOME: /tmp).
    "HOME": "/tmp",  # noqa: S108
    **{variable: f"{VAULT}/{name}" for name, variable in placement.FILE_VARIABLES.items()},
}
# Names of the container that could point the command at another database, role or key:
# never taken over (the plain form of each key file's variable included).
_DROPPED_PREFIXES = ("DATABASE_",)
_DROPPED = frozenset(
    {
        "BRIEVIE_DB_ROLE",
        "BRIEVIE_INIT_WRITABLE",
        *(variable.removesuffix("_FILE") for variable in placement.FILE_VARIABLES.values()),
    }
)


class OneOffError(Exception):
    """Not a command of the list, or the wrong arguments; `USAGE` says what is."""


@dataclass(frozen=True)
class OneOff:
    argv: list[str] = field(default_factory=list)
    settle: str = SETTLE
    import_file: str = ""  # import-keys: the file; no command runs


def resolve(argv: Sequence[str]) -> OneOff:
    """The command for `argv`, or OneOffError."""
    if not argv:
        raise OneOffError(USAGE)
    name, rest = argv[0], list(argv[1:])
    if name == "restore_install":
        return OneOff([PYTHON, MANAGE, "restore_install", *rest], SETTLE_ALL)
    if name == "manage" and rest:
        return OneOff([PYTHON, MANAGE, *rest], SETTLE)
    if name == "ownership" and rest in ([], ["--legacy"]):
        return OneOff([PYTHON, "-I", "-c", OWNERSHIP_CODE, *rest], SETTLE_NONE)
    if name == "import-keys" and len(rest) == 1 and rest[0]:
        return OneOff(settle=SETTLE_NONE, import_file=rest[0])
    raise OneOffError(USAGE)


def environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The container's settings (the user's file), as `admin` had them, plus the fixed
    addresses and key files; the fixed values win."""
    kept = {
        name: value
        for name, value in environ.items()
        if not name.startswith(_DROPPED_PREFIXES) and name not in _DROPPED
    }
    return {**kept, **FIXED}
