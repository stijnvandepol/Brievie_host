"""Every refusal of a start in one container, each on a prepared volume (job `one-gate`,
one container S 13.1, plan Task 9).

    python3 .github/scripts/one-gate.py GROUP IMAGE LOCALE_IMAGE

GROUP is one of `GROUPS` (the job's matrix). IMAGE is the brievie image under test;
LOCALE_IMAGE is the same image with the locale nl_NL.UTF-8 added (made by the job), used
only to read and prepare a database whose locale the image under test lacks.

A good install is made once (`golden`: a first start to `ready`, seeded with
restore-seed.py, stopped cleanly); every leg starts from a copy of its volumes, breaks
exactly one fact, and starts the image as the user's file does (S 12.1's options). Then:

- the state is `refused:<code>` (a one-off: its exit code is not 0), the container is up,
  not restarted, idle, and no process of uid 999 is left (`one-check.sh
  no-database-process`);
- the container log holds the sentence exactly as the image's catalogue renders it in
  Dutch, and the English catalogue has its own text for it;
- `brievie-manage` refuses (`brievie_not_ready`, its own sentence);
- nothing changed: the files of every volume (owners, modes, contents; PGDATA's own files
  aside for a refusal after the server ran, S 6.2 "what nothing changed means"), and the
  database as `pg_dump --create` and `pg_dumpall --roles-only` print it (every table, row,
  owner, grant, database setting and role), read by a throwaway server before and after.

The table `LEGS` names every code a leg proves; `backend/tests/test_one_gate_codes.py`
compares it with the codes in the source, so a new refusal without a leg fails a test.
Standard library only. Nothing printed holds a key, a password or a digest of one: only
codes, states and verdicts.
"""

import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECK = str(ROOT / ".github" / "scripts" / "one-check.sh")
SEED = ROOT / ".github" / "scripts" / "restore-seed.py"
VOLUMES = {
    "secrets": "/vault",
    "pgdata": "/var/lib/postgresql",
    "documents": "/data/documents",
    "backup-config": "/data/backup-config",
    "caddy-data": "/caddy-data",
    "caddy-authority": "/data/authority",
    "update-backup": "/update-backup",
}
PG_BIN = "/usr/lib/postgresql/18/bin"
CLUSTER = "/var/lib/postgresql/18/docker"
# The options of S 12.1 (as one-check.sh container_options), the file's environment and a
# name a start accepts.
OPTIONS = (
    "--read-only",
    "--tmpfs",
    "/run:exec,mode=0755,size=2g",
    "--tmpfs",
    "/tmp:mode=1777,size=512m",
    "--cap-drop",
    "ALL",
    *[f"--cap-add={cap}" for cap in ("CHOWN", "DAC_OVERRIDE", "FOWNER", "SETUID", "SETGID")],
    *[f"--cap-add={cap}" for cap in ("KILL", "SETPCAP")],
    "--security-opt",
    "no-new-privileges:true",
)
ENVIRONMENT = {
    "BRIEVIE_HOSTNAME": "localhost",
    "BRIEVIE_HTTPS_PORT": "8443",
    "BRIEVIE_COMPOSE_REVISION": "3",
}
# The log is English (0.9.7, apps.common.log_language); the Dutch text stays in the catalogue.
NOTHING_CHANGED = "Nothing has changed."
# A postmaster.pid as the official image's server leaves it when it is killed: socket
# directory /var/run/postgresql and listen address `*` (S 6.3), never Brievie's.
OFFICIAL_PID = (
    "1\n/var/lib/postgresql/18/docker\n1764800000\n5432\n/var/run/postgresql\n*\n"
    "  5432001         0\nready   \n"
)
OTHER_MASTER_KEY = "0" * 63 + "1"


def run(argv: Sequence[str], *, check: bool = True, stdin: str | None = None) -> str:
    done = subprocess.run(  # noqa: S603 - fixed argv
        list(argv), input=stdin, capture_output=True, text=True, check=False, timeout=900
    )
    if check and done.returncode != 0:
        # The command's name and its error output only (never a value it was given).
        sys.stderr.write(done.stderr[-4000:])
        raise SystemExit(f"one-gate: {argv[0]} {argv[1] if len(argv) > 1 else ''} failed")
    return done.stdout


def say(text: str) -> None:
    print(f"one-gate: {text}", flush=True)


def fail(text: str) -> None:
    raise SystemExit(f"one-gate: FAIL {text}")


# --- volumes ------------------------------------------------------------------------------


def volume(prefix: str, name: str) -> str:
    return f"{prefix}-{name}"


def mounts(prefix: str, *, skip: Sequence[str] = (), read_only: Sequence[str] = ()) -> list[str]:
    result: list[str] = []
    for name, path in VOLUMES.items():
        if name in skip:
            continue
        suffix = ":ro" if name in read_only else ""
        result += ["--volume", f"{volume(prefix, name)}:{path}{suffix}"]
    return result


def as_root(image: str, prefix: str, script: str, *, check: bool = True) -> str:
    """A shell as root in a throwaway container with every volume of `prefix` at /v/<name>."""
    binds: list[str] = []
    for name in VOLUMES:
        binds += ["--volume", f"{volume(prefix, name)}:/v/{name}"]
    return run(
        ["docker", "run", "--rm", "--user", "0", "--network", "none", *binds,
         "--entrypoint", "sh", image, "-euc", script],
        check=check,
    )  # fmt: skip


def copy_volumes(image: str, source: str, target: str) -> None:
    for name in VOLUMES:
        run(["docker", "volume", "create", volume(target, name)])
        run(
            ["docker", "run", "--rm", "--user", "0", "--network", "none",
             "--volume", f"{volume(source, name)}:/s:ro", "--volume", f"{volume(target, name)}:/d",
             "--entrypoint", "sh", image, "-euc",
             "cp -a /s/. /d/ && chown --reference=/s /d && chmod --reference=/s /d"]
        )  # fmt: skip


def remove_volumes(prefix: str) -> None:
    for name in VOLUMES:
        run(["docker", "volume", "rm", "--force", volume(prefix, name)], check=False)


def files_digest(image: str, prefix: str, *, cluster: bool, filled: bool = True) -> str:
    """Owners, modes, sizes, link targets and contents of every volume: the vault, the
    documents, backup-config, Caddy's data, the authority, update-backup and pgdata. `cluster`
    False: the cluster's own files are left out (a server ran on them), but its root, the
    claim's file and every owner and mode on the way to it still count. The lock file is the
    one write S 6.2 allows before the gate. `filled`: the volumes hold an install, so a listing
    without a hashed file outside PGDATA means the digest read nothing (review C1), and fails."""
    prune = "-path ./pgdata/brievie.lock"
    if not cluster:
        prune += " -o -path './pgdata/18/docker/*'"
    # No pipe around `find`: under `sh -eu` its failure stops the script (no pipefail in dash).
    script = f"""
cd /v
find . \\( {prune} \\) -prune -o -printf '%U:%G %m %y %s %p -> %l\\n' > /tmp/listing
find . \\( {prune} \\) -prune -o -type f -print0 > /tmp/files
sort /tmp/listing
sort -z /tmp/files > /tmp/sorted
xargs -0 -r sha256sum < /tmp/sorted
if [ -f pgdata/18/docker/postgresql.conf ]; then sha256sum pgdata/18/docker/postgresql.conf; fi
if [ -f pgdata/18/docker/PG_VERSION ]; then sha256sum pgdata/18/docker/PG_VERSION; fi
"""
    listing = as_root(image, prefix, script)
    for name in VOLUMES:
        if f" ./{name} -> " not in listing:
            fail(f"the digest did not list the volume {name}")
    hashed = [line for line in listing.splitlines() if re.fullmatch(r"[0-9a-f]{64}  \./.+", line)]
    # Some legs empty the vault on purpose (data_without_keys): an install still has files
    # outside PGDATA (backup-config's settings copy and marker at least).
    if filled and not any(not line[66:].startswith("./pgdata/") for line in hashed):
        fail("the digest hashed no file outside PGDATA")
    return subprocess.run(  # noqa: S603
        ["sha256sum"], input=listing, capture_output=True, text=True, check=True
    ).stdout.split()[0]


def digest_self_test(image: str) -> None:
    """The digest sees a change it must see: a file added to documents, a vault file's mode
    (review C1). Run once per group on a copy of the good install."""
    copy_volumes(image, "gate-golden", "gate-self")
    try:
        before = files_digest(image, "gate-self", cluster=False)
        as_root(image, "gate-self", "touch /v/documents/ci-self-test")
        added = files_digest(image, "gate-self", cluster=False)
        as_root(image, "gate-self", "rm /v/documents/ci-self-test")
        if files_digest(image, "gate-self", cluster=False) != before:
            fail("the digest is not stable")
        as_root(
            image, "gate-self",
            'set -- $(find /v/secrets -type f); test -n "$1"; chmod 0644 "$1"',
        )  # fmt: skip
        mode = files_digest(image, "gate-self", cluster=False)
        vault = as_root(image, "gate-self", "find /v/secrets -type f | wc -l").strip()
    finally:
        remove_volumes("gate-self")
    if added == before or mode == before:
        fail("the digest does not see a changed file or mode")
    if vault == "0":
        fail("the good install has no vault file to digest")
    say("digest self-test: a new document and a vault mode are seen")


# A throwaway server of the image on the volume (as uid 999, the image's configuration, the
# socket in a tmpfs): the same command line as the start's, so nothing else differs.
SERVER = f"""
{PG_BIN}/postgres -D {CLUSTER} -c listen_addresses= \\
  -c config_file=/etc/brievie/postgres/postgresql.conf \\
  -c hba_file=/etc/brievie/postgres/pg_hba.conf -c ident_file=/etc/brievie/postgres/pg_ident.conf \\
  -c unix_socket_directories=/run/postgresql -c lc_messages=C >/tmp/server.log 2>&1 &
server=$!
ready=no
for _ in $(seq 1 120); do
  if {PG_BIN}/pg_isready -q -h /run/postgresql -U postgres -d postgres; then ready=yes; break; fi
  sleep 1
done
if [ "$ready" != yes ]; then tail -n 20 /tmp/server.log >&2; exit 1; fi
"""
STOP = """
kill -INT "$server"
wait "$server" || true
"""


def database(image: str, prefix: str, body: str) -> str:
    """`body` (shell) runs next to a throwaway server on the volume of `prefix`."""
    return run(
        ["docker", "run", "--rm", "--user", "999:999", "--network", "none",
         "--tmpfs", "/run/postgresql:uid=999,gid=999,mode=0700",
         "--volume", f"{volume(prefix, 'pgdata')}:/var/lib/postgresql",
         "--entrypoint", "sh", image, "-euc", SERVER + body + STOP]
    )  # fmt: skip


def sql(image: str, prefix: str, statement: str) -> str:
    quoted = statement.replace("'", "'\\''")
    return database(
        image,
        prefix,
        f"{PG_BIN}/psql -h /run/postgresql -U postgres -d brievie -v ON_ERROR_STOP=1 -tAq "
        f"-c '{quoted}'\n",
    ).strip()


def database_digest(image: str, prefix: str) -> str:
    """Every table and row, every owner and grant, the database's own settings (a freeze)
    and every role with its password hash: digested, never printed. `\\restrict` lines hold a
    key pg_dump makes anew each time."""
    return database(
        image,
        prefix,
        f"""
{{ {PG_BIN}/pg_dumpall -h /run/postgresql -U postgres --roles-only
   {PG_BIN}/pg_dump -h /run/postgresql -U postgres --create -d brievie; }} |
  grep -v -E '^\\\\(un)?restrict ' | sha256sum | cut -d' ' -f1
""",
    ).strip()


# --- a leg ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Leg:
    """One refusal on a prepared volume.

    `prepare` breaks the fact before the database is read; `plant` after it (a file the
    throwaway server would itself remove), `unplant` undoes `plant` before it is read again.
    `cluster`: whether the server can read the database at all (False: the leg broke the
    cluster itself, and the files of PGDATA prove the rest). `server_ran`: the refusal comes
    after the start-step server ran (the check), so PGDATA's own files may change."""

    code: str
    group: str
    sentence: str  # how the sentence is rendered: see `render` in SENTENCES_SCRIPT
    params: dict[str, str] = field(default_factory=dict)
    prepare: str = ""  # shell as root on /v/<volume>
    prepare_sql: str = ""  # SQL as the superuser on the prepared copy
    plant: str = ""
    unplant: str = ""
    environment: dict[str, str] = field(default_factory=dict)
    skip: tuple[str, ...] = ()
    read_only: tuple[str, ...] = ()
    cluster: bool = True
    server_ran: bool = False
    locale: bool = False  # read the database with the image that has nl_NL
    fresh: bool = False  # empty volumes, not the good install
    kind: str = "start"  # start | one-off | second-start


GATE = "refusal"

LEGS: tuple[Leg, ...] = (
    # Before the key step (one container S 8.1, S 14.2): the file is judged first.
    Leg("compose_too_old", "files", "say", environment={"BRIEVIE_COMPOSE_REVISION": "2"}),
    Leg("compose_too_new", "files", "say", environment={"BRIEVIE_COMPOSE_REVISION": "4"}),
    Leg(
        "external_database_unsupported",
        "files",
        "say",
        environment={"BRIEVIE_DATABASE_URL": "postgres://brievie@db.example.invalid/brievie"},
    ),
    # The key step: the volume must be there to see data (S 5.2).
    Leg("pgdata_not_mounted", "files", "say", skip=("pgdata",)),
    # The volume, judged by files before PostgreSQL starts (S 6.2).
    Leg("pgdata_read_only", "files", "say", read_only=("pgdata",)),
    Leg(
        "pgdata_layout_unknown",
        "files",
        "say",
        prepare="printf '18\\n' > /v/pgdata/PG_VERSION && chown 999:999 /v/pgdata/PG_VERSION",
    ),
    Leg(
        "postgres_major_differs",
        "files",
        "say",
        # Only a cluster of another major: 17/docker, as an older install's.
        prepare="mv /v/pgdata/18 /v/pgdata/17 && printf '17\\n' > /v/pgdata/17/docker/PG_VERSION",
        cluster=False,
    ),
    Leg(
        "pgdata_owner_differs",
        "files",
        "say",
        # What a NAS back-up tool restoring as root leaves (review focus 5).
        prepare="chown 0:0 /v/pgdata/18/docker",
        cluster=False,
    ),
    Leg(
        "database_missing",
        "files",
        "say",
        # A removed or other pgdata next to existing letters and the cluster's marker (E5).
        prepare="find /v/pgdata -mindepth 1 -delete",
        cluster=False,
    ),
    Leg(
        "old_database_running",
        "files",
        "say",
        # The official image's server killed rather than stopped: its pid file is left.
        plant=f"printf '{OFFICIAL_PID}' > /v/pgdata/18/docker/postmaster.pid && "
        "chown 999:999 /v/pgdata/18/docker/postmaster.pid && "
        "chmod 0600 /v/pgdata/18/docker/postmaster.pid",
        unplant="rm /v/pgdata/18/docker/postmaster.pid",
    ),
    # The key step (S 5.2): never a new key over data, never another installation's keys.
    Leg("data_without_keys", "keys", "say", prepare="find /v/secrets -mindepth 1 -delete"),
    Leg(
        "installation_differs",
        "keys",
        "say",
        prepare="printf '%s\\n' 0123456789abcdef0123456789abcdef "
        "> /v/backup-config/installation-id",
    ),
    Leg(
        "vault_unsafe",
        "keys",
        "say",
        prepare="cd /v/secrets && mv master_key master_key.moved "
        "&& ln -s master_key.moved master_key",
    ),
    Leg(
        "backup_password_invalid",
        "keys",
        "say",
        environment={"BRIEVIE_BACKUP_PASSWORD_FILE": "/run/secrets/not-there"},
        fresh=True,
    ),
    Leg("import_unreadable", "keys", "say", params={"file": ""}, kind="one-off"),
    Leg(
        "import_invalid", "keys", "say", params={"file": "BRIEVIE_MASTER_KEY=zz\n"}, kind="one-off"
    ),
    Leg(
        "import_differs",
        "keys",
        "say",
        params={"file": f"BRIEVIE_MASTER_KEY={OTHER_MASTER_KEY}\n"},
        kind="one-off",
    ),
    # The lock (S 6.3): a second start and a one-off while Brievie runs on the volume.
    Leg("database_in_use", "keys", "say", kind="second-start"),
    # After the start-step server: the check (S 6.2, the gate of S 4.6).
    Leg(
        "hostname",
        "check",
        "sentences",
        environment={"BRIEVIE_HOSTNAME": "verander-mij.local"},
        server_ran=True,
    ),
    Leg(
        "locale_missing",
        "check",
        "sentences",
        # A database whose locale the image lacks (pg_database.datcollate, which
        # pg_controldata does not report): readable only with the locale image.
        prepare_sql="update pg_database set datcollate = 'nl_NL.UTF-8', datctype = 'nl_NL.UTF-8' "
        "where datname = 'brievie'",
        server_ran=True,
        locale=True,
    ),
    # A restore stopped between the load and the pause of the grants (review of PR #130,
    # I2): the mark the restore sets before it loads refuses every start, and stays.
    Leg(
        "restore_incomplete",
        "check",
        "sentences",
        prepare_sql="alter database brievie set brievie.restoring = 'on'",
        server_ran=True,
    ),
    Leg(
        "jump_too_large",
        "check",
        "gate",
        params={"installed": "0.1.0", "go_first": "min_upgrade_from"},
        prepare_sql="update updates_installedversion set version = '0.1.0'",
        server_ran=True,
    ),
    Leg(
        "unknown_migrations",
        "check",
        "gate",
        params={"installed": "image"},
        prepare_sql="insert into django_migrations (app, name, applied) "
        "values ('updates', '9999_ci_future', now())",
        server_ran=True,
    ),
    Leg(
        "downgrade",
        "check",
        "gate",
        params={"installed": "9.9.9"},
        prepare_sql="update updates_installedversion set version = '9.9.9'",
        server_ran=True,
    ),
    Leg(
        "adopt_needed",
        "check",
        "gate",
        params={"installed": "image"},
        prepare_sql="delete from updates_installedversion; delete from updates_serverupdate",
        server_ran=True,
    ),
    Leg(
        "adopt_differs",
        "check",
        "gate",
        params={"installed": "image"},
        prepare_sql="delete from updates_installedversion; delete from updates_serverupdate",
        environment={"BRIEVIE_ADOPT_VERSION": "0.0.1"},
        server_ran=True,
    ),
)
GROUPS = tuple(dict.fromkeys(leg.group for leg in LEGS))
# Codes a leg proves besides its own: the one-off's sentence of the lock, the file's sentence
# of a missing volume, the sentence shown for an old file, and every leg's brievie-manage.
ALSO_PROVED = {
    "database_in_use_oneoff": "database_in_use",
    "pgdata_not_mounted_one": "pgdata_not_mounted",
    "compose_too_old_one": "compose_too_old",
    "brievie_not_ready": "every leg",
}

# Run as the api in the good install (Django set up, the image's catalogue): prints, per
# leg, the sentence in Dutch and in English; the log holds the English one (0.9.7).
SENTENCES_SCRIPT = r"""
import contextlib, io, json
from django.utils import translation
from apps.installer import entry, init_secrets, manage_exec, prepare
from apps.installer.runtime import release_file
from apps.updates.release import Decision, Version, parse_release, refusal_message

legs = json.loads(PAYLOAD)
release = parse_release(release_file().read_text("utf-8"))
image = release.version
out = {}
for language in ("nl", "en"):
    with translation.override(language):
        for leg in legs:
            code, how, params = leg["code"], leg["sentence"], leg["params"]
            if how == "say":
                buffer = io.StringIO()
                # The start's own environment holds no BRIEVIE_VERSION (the image's version
                # comes from its release.json): the same sentence as the log's.
                with contextlib.redirect_stderr(buffer):
                    entry.say(code, {})
                text = buffer.getvalue().strip()
            elif how == "sentences":
                text = str(prepare.SENTENCES[code])
            else:
                installed = image if params["installed"] == "image" else Version.parse(params["installed"])
                go_first = release.min_upgrade_from if params.get("go_first") else None
                text = refusal_message(
                    Decision("refused", code, go_first=go_first),
                    installed=installed, target=image, postgres_major=release.postgres_major,
                )
            out.setdefault(code, {})[language] = text
        extra = {
            "database_in_use_oneoff": str(init_secrets.REASONS["database_in_use_oneoff"]),
            "brievie_not_ready": manage_exec._sentence(manage_exec.NOT_READY),
        }
        for code, text in extra.items():
            out.setdefault(code, {})[language] = text
print("SENTENCES " + json.dumps(out))
"""


# --- the good install ---------------------------------------------------------------------


def start(name: str, image: str, prefix: str, leg: Leg | None = None) -> None:
    environment = dict(ENVIRONMENT)
    skip: Sequence[str] = ()
    read_only: Sequence[str] = ()
    if leg is not None:
        environment.update(leg.environment)
        skip, read_only = leg.skip, leg.read_only
    env = [f"--env={key}={value}" for key, value in environment.items()]
    run(
        ["docker", "run", "--detach", "--name", name, *OPTIONS, *env,
         *mounts(prefix, skip=skip, read_only=read_only), image]
    )  # fmt: skip


def state_of(name: str) -> str:
    return run(["docker", "exec", name, "cat", "/run/brievie/state"], check=False).strip()


def wait_state(name: str, want: Callable[[str], bool], seconds: int = 600) -> str:
    state = ""
    for _ in range(seconds):
        state = state_of(name)
        if want(state):
            return state
        subprocess.run(["sleep", "1"], check=True)  # noqa: S607
    return state


def golden(image: str, legs: Sequence[Leg]) -> dict[str, dict[str, str]]:
    """The good install: a first start to `ready`, the sentences read from its catalogue,
    the seed, a clean stop."""
    remove_volumes("gate-golden")
    start("gate-golden", image, "gate-golden")
    state = wait_state("gate-golden", lambda s: s == "ready")
    if state != "ready":
        print(run(["docker", "logs", "gate-golden"], check=False)[-3000:], file=sys.stderr)
        fail(f"the good install did not become ready ({state})")
    shell = ["docker", "exec", "-i", "gate-golden", "/app/deploy/brievie/run-as", "api",
             "python", "manage.py", "shell"]  # fmt: skip
    payload = json.dumps(
        [{"code": leg.code, "sentence": leg.sentence, "params": leg.params} for leg in legs]
    )
    script = f"PAYLOAD = {payload!r}\n" + SENTENCES_SCRIPT
    found = [
        line for line in run(shell, stdin=script).splitlines() if line.startswith("SENTENCES ")
    ]
    if len(found) != 1:
        fail("the sentences could not be read from the image")
    sentences: dict[str, dict[str, str]] = json.loads(found[0][len("SENTENCES ") :])
    seeded = run([*shell, "-c", SEED.read_text()])
    if '{"token"' not in seeded:
        fail("the good install could not be seeded")
    run(["docker", "stop", "--time", "100", "gate-golden"])
    run(["docker", "rm", "gate-golden"])
    return sentences


# --- one leg --------------------------------------------------------------------------------


def no_database_process(name: str) -> None:
    run([CHECK, "no-database-process", name])


def manage_refused(name: str, sentence: str) -> None:
    done = subprocess.run(  # noqa: S603, S607
        ["docker", "exec", name, "brievie-manage", "backup_status"],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode == 0 or sentence not in done.stdout + done.stderr:
        fail(f"{name}: brievie-manage was not refused with brievie_not_ready")


def expect_logged(name: str, text: str, code: str) -> None:
    for _ in range(30):
        # Read whole: the sentence is on stderr, and `docker logs` keeps the two apart.
        done = subprocess.run(  # noqa: S603, S607
            ["docker", "logs", name], capture_output=True, text=True, check=False
        )
        if text in done.stdout + done.stderr:
            return
        subprocess.run(["sleep", "1"], check=True)  # noqa: S607
    fail(f"{code}: the log does not hold the sentence")


def check_sentence(code: str, sentences: dict[str, dict[str, str]]) -> str:
    dutch, english = sentences[code]["nl"], sentences[code]["en"]
    if not dutch or not english or dutch == english:
        fail(f"{code}: no English text in the catalogue")
    return english


def run_start(leg: Leg, image: str, prefix: str, sentences: dict[str, dict[str, str]]) -> None:
    name = f"gate-{leg.code.replace('_', '-')}"
    start(name, image, prefix, leg)
    state = wait_state(name, lambda s: s.startswith(("refused:", "failed:", "ready")))
    # The compose revision's word stays `compose_too_old` (its sentence: the one-container one).
    if state != f"refused:{leg.code}":
        print(run(["docker", "logs", name], check=False)[-3000:], file=sys.stderr)
        fail(f"{leg.code}: state '{state}'")
    sentence = check_sentence(leg.code, sentences)
    expect_logged(name, sentence, leg.code)
    if NOTHING_CHANGED not in sentence:
        fail(f"{leg.code}: the sentence does not say that nothing changed")
    subprocess.run(["sleep", "5"], check=True)  # noqa: S607
    status = run(["docker", "inspect", "--format", "{{.State.Status}} {{.RestartCount}}", name])
    if status.strip() != "running 0":
        fail(f"{leg.code}: not up, or restarted ({status.strip()})")
    no_database_process(name)
    manage_refused(name, sentences["brievie_not_ready"]["en"])
    if subprocess.run(["docker", "exec", name, "/app/deploy/brievie/health"],  # noqa: S603, S607
                      capture_output=True, check=False).returncode == 0:  # fmt: skip
        fail(f"{leg.code}: healthy after a refusal")
    run(["docker", "rm", "--force", name])


def run_one_off(leg: Leg, image: str, prefix: str, sentences: dict[str, dict[str, str]]) -> None:
    with tempfile.TemporaryDirectory() as folder:
        extra: list[str] = []
        path = "/import/missing"
        if leg.params["file"]:
            target = Path(folder) / "env"
            target.write_text(leg.params["file"])
            target.chmod(0o644)
            extra = ["--volume", f"{target}:/import/env:ro"]
            path = "/import/env"
        env = [f"--env={key}={value}" for key, value in ENVIRONMENT.items()]
        done = subprocess.run(  # noqa: S603, S607
            ["docker", "run", "--rm", *OPTIONS, *env, *mounts(prefix), *extra, image,
             "import-keys", path],
            capture_output=True, text=True, check=False, timeout=600,
        )  # fmt: skip
    if done.returncode == 0:
        fail(f"{leg.code}: the one-off succeeded")
    sentence = check_sentence(leg.code, sentences)
    if sentence not in done.stdout + done.stderr:
        print((done.stdout + done.stderr)[-2000:], file=sys.stderr)
        fail(f"{leg.code}: the one-off does not say why")


def run_second_start(
    leg: Leg, image: str, prefix: str, sentences: dict[str, dict[str, str]]
) -> None:
    """Brievie runs on the volume; a second start and a one-off on it are refused by the lock,
    and the running one goes on unchanged."""
    first = "gate-running"
    start(first, image, prefix)
    if wait_state(first, lambda s: s == "ready") != "ready":
        fail("database_in_use: the running install did not become ready")
    vault = as_root(image, prefix, "cd /v/secrets && sha256sum * | sha256sum")
    run_start(leg, image, prefix, sentences)
    env = [f"--env={key}={value}" for key, value in ENVIRONMENT.items()]
    done = subprocess.run(  # noqa: S603, S607
        ["docker", "run", "--rm", *OPTIONS, *env, *mounts(prefix), image,
         "manage", "backup_status"],
        capture_output=True, text=True, check=False, timeout=600,
    )  # fmt: skip
    oneoff = check_sentence("database_in_use_oneoff", sentences)
    if done.returncode == 0 or oneoff not in done.stdout + done.stderr:
        print((done.stdout + done.stderr)[-2000:], file=sys.stderr)
        fail("database_in_use: the one-off was not refused by the lock")
    if state_of(first) != "ready":
        fail("database_in_use: the running install changed state")
    status = run(["docker", "inspect", "--format", "{{.RestartCount}}", first]).strip()
    if status != "0":
        fail("database_in_use: the running install restarted")
    if as_root(image, prefix, "cd /v/secrets && sha256sum * | sha256sum") != vault:
        fail("database_in_use: the vault changed")
    run(["docker", "stop", "--time", "100", first])
    run(["docker", "rm", first])


def run_leg(leg: Leg, image: str, locale_image: str, sentences: dict[str, dict[str, str]]) -> None:
    prefix = f"gate-{leg.code.replace('_', '-')}"
    remove_volumes(prefix)
    if leg.fresh:
        # Volumes as a first start finds them: made from the image, nothing in them yet.
        for name in VOLUMES:
            run(["docker", "volume", "create", volume(prefix, name)])
        run(["docker", "run", "--rm", "--network", "none", *mounts(prefix),
             "--entrypoint", "true", image])  # fmt: skip
    else:
        copy_volumes(image, "gate-golden", prefix)
    reader = locale_image if leg.locale else image
    if leg.prepare_sql:
        sql(reader, prefix, leg.prepare_sql)
    if leg.prepare:
        as_root(image, prefix, leg.prepare)
    if leg.kind == "second-start":
        run_second_start(leg, image, prefix, sentences)
        remove_volumes(prefix)
        say(f"{leg.code}: refused while another start runs; the running one unchanged")
        return
    readable = leg.cluster and not leg.fresh
    before_db = database_digest(reader, prefix) if readable else ""
    if leg.plant:
        as_root(image, prefix, leg.plant)
    whole = not leg.server_ran
    before = files_digest(image, prefix, cluster=whole, filled=not leg.fresh)
    if leg.kind == "one-off":
        run_one_off(leg, image, prefix, sentences)
    else:
        run_start(leg, image, prefix, sentences)
    if files_digest(image, prefix, cluster=whole, filled=not leg.fresh) != before:
        fail(f"{leg.code}: a file, an owner or a mode changed")
    if leg.unplant:
        as_root(image, prefix, leg.unplant)
    if readable and database_digest(reader, prefix) != before_db:
        fail(f"{leg.code}: a table, a row, an owner, a setting or a role changed")
    remove_volumes(prefix)
    what = "files" + (" and database" if readable else "")
    say(f"{leg.code}: refused, said in Dutch (English in the catalogue), {what} unchanged")


def main(argv: Sequence[str]) -> int:
    if len(argv) != 3 or argv[0] not in GROUPS:
        print(__doc__, file=sys.stderr)
        return 2
    group, image, locale_image = argv
    legs = [leg for leg in LEGS if leg.group == group]
    sentences = golden(image, LEGS)
    try:
        digest_self_test(image)
        for leg in legs:
            say(f"{leg.code}: start")
            run_leg(leg, image, locale_image, sentences)
    finally:
        remove_volumes("gate-golden")
    say(f"group {group}: {len(legs)} refusals proven")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
