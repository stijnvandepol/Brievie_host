"""The database server of the one-container form (spec S 6.1 to 6.3; plan Task 4).

The judgements are pure functions over paths and file text; every file lives under
`tmp_path`. No PostgreSQL is started here (Task 6's job proves that).
"""

import ast
import os
import signal
import stat
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from apps.installer import database_server as server
from apps.installer.database_server import (
    CLAIM_LINE,
    DatabaseInUseError,
    DatabaseStartError,
    OldDatabaseRunningError,
    PidFile,
    StartStepServer,
)
from apps.installer.init_secrets import InitSecretsError

MINE = os.getuid()  # stands for uid 999 in a test: the owner the judge is told to expect


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def _volume(root: Path, *, major: str = "18", mode: int = 0o700) -> Path:
    pgdata = root / "18" / "docker"
    pgdata.mkdir(parents=True)
    (pgdata / "PG_VERSION").write_text(f"{major}\n")
    pgdata.chmod(mode)
    return pgdata


def _judge(root: Path, *, data: bool = False, writable: bool = True, mount: bool = True) -> str:
    return server.judge_volume(
        root,
        has_brievie_data=data,
        is_mount=lambda _path: mount,
        writable=lambda _path: writable,
        uid=MINE,
    )


# --- the file rows of S 6.2 ---------------------------------------------------------------


def test_a_healthy_volume_is_not_refused(tmp_path: Path) -> None:
    _volume(tmp_path)
    assert _judge(tmp_path) == ""


def test_a_fresh_volume_is_not_refused(tmp_path: Path) -> None:
    assert _judge(tmp_path) == ""


def test_a_volume_that_is_no_mount_is_refused(tmp_path: Path) -> None:
    assert _judge(tmp_path, mount=False) == "pgdata_not_mounted"


def test_pgdata_owned_by_root_is_refused(tmp_path: Path) -> None:
    _volume(tmp_path)
    refused = server.judge_volume(
        tmp_path,
        has_brievie_data=False,
        is_mount=lambda _path: True,
        writable=lambda _path: True,
        uid=MINE + 1,
    )
    assert refused == "pgdata_owner_differs"


def test_pgdata_with_a_looser_mode_is_refused(tmp_path: Path) -> None:
    _volume(tmp_path, mode=0o750)
    assert _judge(tmp_path) == "pgdata_owner_differs"


def test_the_judge_never_expects_a_wrong_owner_by_default(tmp_path: Path) -> None:
    # The default owner is the postgres uid: this runner (not uid 999) is refused.
    _volume(tmp_path)
    assert server.POSTGRES_UID == 999
    plain = server.judge_volume(
        tmp_path,
        has_brievie_data=False,
        is_mount=lambda _path: True,
        writable=lambda _path: True,
    )
    assert plain == ("" if MINE == 999 else "pgdata_owner_differs")


def test_kept_ro_mount_is_refused(tmp_path: Path) -> None:
    _volume(tmp_path)
    assert _judge(tmp_path, writable=False) == "pgdata_read_only"


def test_pg_version_at_volume_root_is_layout_unknown(tmp_path: Path) -> None:
    (tmp_path / "PG_VERSION").write_text("18\n")
    assert _judge(tmp_path) == "pgdata_layout_unknown"


def test_pg_version_in_another_directory_is_layout_unknown(tmp_path: Path) -> None:
    (tmp_path / "18" / "data").mkdir(parents=True)
    (tmp_path / "18" / "data" / "PG_VERSION").write_text("18\n")
    assert _judge(tmp_path) == "pgdata_layout_unknown"


def test_17_docker_only_is_major_differs(tmp_path: Path) -> None:
    _volume_17 = tmp_path / "17" / "docker"
    _volume_17.mkdir(parents=True)
    (_volume_17 / "PG_VERSION").write_text("17\n")
    assert _judge(tmp_path) == "postgres_major_differs"


def test_a_pg_version_that_does_not_say_18_is_major_differs(tmp_path: Path) -> None:
    _volume(tmp_path, major="17")
    assert _judge(tmp_path) == "postgres_major_differs"


def test_empty_pgdata_with_documents_is_database_missing(tmp_path: Path) -> None:
    (tmp_path / "18" / "docker").mkdir(parents=True)
    assert _judge(tmp_path, data=True) == "database_missing"


def test_no_pgdata_with_documents_is_database_missing(tmp_path: Path) -> None:
    assert _judge(tmp_path, data=True) == "database_missing"


def test_a_database_with_documents_is_fine(tmp_path: Path) -> None:
    _volume(tmp_path)
    assert _judge(tmp_path, data=True) == ""


def test_data_link_is_not_followed(tmp_path: Path) -> None:
    _volume(tmp_path)
    (tmp_path / "data").symlink_to(".")
    assert _judge(tmp_path) == ""
    assert (tmp_path / "data").is_symlink()
    assert os.readlink(tmp_path / "data") == "."


def test_a_pg_version_behind_a_link_is_not_found(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "PG_VERSION").write_text("18\n")
    root = tmp_path / "volume"
    root.mkdir()
    (root / "elsewhere").symlink_to(outside)
    assert _judge(root) == ""


def test_a_leftover_initdb_directory_is_not_a_layout_problem(tmp_path: Path) -> None:
    leftover = tmp_path / "18" / "docker.initdb-ab12"
    leftover.mkdir(parents=True)
    (leftover / "PG_VERSION").write_text("18\n")
    assert _judge(tmp_path) == ""
    assert _judge(tmp_path, data=True) == "database_missing"


# --- postmaster.pid (S 6.3) ---------------------------------------------------------------


def _pid_text(socket_dir: str, listen: str) -> str:
    lines = ["123", "/var/lib/postgresql/18/docker", "1700000000", "5432", socket_dir, listen]
    return "\n".join([*lines, "  5432001      0", "ready   ", ""])


def test_no_pid_file_is_a_start(tmp_path: Path) -> None:
    assert server.read_pid_file(tmp_path / "postmaster.pid") is None
    assert server.judge_pid_file(None) == "start"


def test_official_pid_file_is_old_database_running(tmp_path: Path) -> None:
    path = tmp_path / "postmaster.pid"
    path.write_text(_pid_text("/var/run/postgresql", "*"))
    pid = server.read_pid_file(path)
    assert pid == PidFile("/var/run/postgresql", "*")
    assert server.judge_pid_file(pid) == "old_database_running"


def test_brievie_pid_file_is_removed_then_started(tmp_path: Path) -> None:
    path = tmp_path / "postmaster.pid"
    path.write_text(_pid_text("/run/postgresql", ""))
    pid = server.read_pid_file(path)
    assert pid == PidFile("/run/postgresql", "")
    assert server.judge_pid_file(pid) == "remove_then_start"


def test_empty_listen_but_official_socket_dir_is_old(tmp_path: Path) -> None:
    path = tmp_path / "postmaster.pid"
    path.write_text(_pid_text("/var/run/postgresql", ""))
    assert server.judge_pid_file(server.read_pid_file(path)) == "old_database_running"


def test_brievie_socket_dir_with_a_listen_address_is_old(tmp_path: Path) -> None:
    path = tmp_path / "postmaster.pid"
    path.write_text(_pid_text("/run/postgresql", "*"))
    assert server.judge_pid_file(server.read_pid_file(path)) == "old_database_running"


def test_an_unreadable_pid_file_is_old(tmp_path: Path) -> None:
    short = tmp_path / "short.pid"
    short.write_text("123\n")
    assert server.judge_pid_file(server.read_pid_file(short)) == "old_database_running"
    linked = tmp_path / "linked.pid"
    linked.symlink_to(short)
    assert server.judge_pid_file(server.read_pid_file(linked)) == "old_database_running"
    folder = tmp_path / "folder.pid"
    folder.mkdir()
    assert server.judge_pid_file(server.read_pid_file(folder)) == "old_database_running"


# PostgreSQL 18's first write of postmaster.pid (miscinit.c, CreateLockFile): pid, data
# directory, start time, port and the socket directory, which is empty for the data
# directory's file. The socket directory and the listen line come later
# (AddToDataDirLockFile, after the sockets exist). A server stopped before then leaves this.
_EARLY_PID_TEXT = "123\n/var/lib/postgresql/18/docker\n1700000000\n5432\n\n"


def _claimed_volume(root: Path, *, claimed: bool = True) -> Path:
    pgdata = _volume(root)
    (pgdata / "postgresql.conf").write_text(
        "listen_addresses = '*'\n" + (f"{CLAIM_LINE}\n" if claimed else "")
    )
    return pgdata


def test_the_early_pid_file_reads_as_no_socket_directory(tmp_path: Path) -> None:
    """Review M1, reproduced: the early file is not Brievie's by its lines."""
    path = tmp_path / "postmaster.pid"
    path.write_text(_EARLY_PID_TEXT)
    pid = server.read_pid_file(path)
    assert pid == PidFile("", "")
    assert server.judge_pid_file(pid) == "old_database_running"


@pytest.mark.parametrize("text", [_EARLY_PID_TEXT, "", "123\n"])
def test_an_early_or_empty_pid_file_on_a_claimed_cluster_is_stale(
    tmp_path: Path, text: str
) -> None:
    """Review M1: a Brievie server killed in its first moments leaves a pid file without its
    socket directory (or an empty one). On a claimed cluster it is Brievie's own: the
    official image stops on the claim before it makes the file. It is removed, not refused
    for ever as `old_database_running`."""
    pgdata = _claimed_volume(tmp_path)
    (pgdata / "postmaster.pid").write_text(text)
    assert server.is_claimed(pgdata)
    server.clear_stale_pid_file(pgdata)
    assert not (pgdata / "postmaster.pid").exists()


def test_the_official_pid_file_on_a_claimed_cluster_stays_refused(tmp_path: Path) -> None:
    # A file that names another socket directory is never taken for Brievie's (one-gate's
    # leg `old_database_running` plants it on a prepared volume).
    pgdata = _claimed_volume(tmp_path)
    (pgdata / "postmaster.pid").write_text(_pid_text("/var/run/postgresql", "*"))
    with pytest.raises(OldDatabaseRunningError):
        server.clear_stale_pid_file(pgdata)
    assert (pgdata / "postmaster.pid").exists()


def test_an_early_pid_file_without_the_claim_stays_refused(tmp_path: Path) -> None:
    # A moved 0.6.0 volume before the claim: the official image's early file looks the same.
    pgdata = _claimed_volume(tmp_path, claimed=False)
    (pgdata / "postmaster.pid").write_text(_EARLY_PID_TEXT)
    assert not server.is_claimed(pgdata)
    with pytest.raises(OldDatabaseRunningError):
        server.clear_stale_pid_file(pgdata)
    assert (pgdata / "postmaster.pid").read_text() == _EARLY_PID_TEXT


def test_the_claim_counts_only_as_its_exact_line(tmp_path: Path) -> None:
    pgdata = _volume(tmp_path)
    (pgdata / "postgresql.conf").write_text(f"# {CLAIM_LINE}\n")
    assert not server.is_claimed(pgdata)
    (pgdata / "postgresql.conf").write_text(f"{CLAIM_LINE}\r\n")
    assert server.is_claimed(pgdata)


def test_a_conf_that_cannot_be_read_is_not_claimed(tmp_path: Path) -> None:
    pgdata = _volume(tmp_path)
    assert not server.is_claimed(pgdata)  # missing
    (tmp_path / "elsewhere.conf").write_text(f"{CLAIM_LINE}\n")
    (pgdata / "postgresql.conf").symlink_to(tmp_path / "elsewhere.conf")
    assert not server.is_claimed(pgdata)  # a link is never followed
    (pgdata / "postmaster.pid").write_text(_EARLY_PID_TEXT)
    with pytest.raises(OldDatabaseRunningError):
        server.clear_stale_pid_file(pgdata)


def test_a_link_or_folder_as_pid_file_stays_refused_on_a_claimed_cluster(tmp_path: Path) -> None:
    pgdata = _claimed_volume(tmp_path)
    (tmp_path / "target.pid").write_text(_EARLY_PID_TEXT)
    (pgdata / "postmaster.pid").symlink_to(tmp_path / "target.pid")
    assert server.judge_pid_file(server.read_pid_file(pgdata / "postmaster.pid"), claimed=True) == (
        "old_database_running"
    )
    (pgdata / "postmaster.pid").unlink()
    (pgdata / "postmaster.pid").mkdir()
    with pytest.raises(OldDatabaseRunningError):
        server.clear_stale_pid_file(pgdata)


# --- the lock (S 6.3) ---------------------------------------------------------------------


def test_lock_refuses_second_taker(tmp_path: Path) -> None:
    path = tmp_path / "brievie.lock"
    first = server.take_lock(path)
    try:
        with pytest.raises(DatabaseInUseError) as raised:
            server.take_lock(path)
        assert raised.value.code == "database_in_use"
    finally:
        os.close(first)
    second = server.take_lock(path)
    os.close(second)


def test_the_lock_descriptor_is_inherited_by_a_child(tmp_path: Path) -> None:
    descriptor = server.take_lock(tmp_path / "brievie.lock")
    try:
        assert os.get_inheritable(descriptor)
    finally:
        os.close(descriptor)


def test_a_lock_file_is_made_private_and_never_a_link(tmp_path: Path) -> None:
    path = tmp_path / "brievie.lock"
    server.ensure_lock_file(path, uid=MINE, gid=os.getgid())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_bytes() == b""
    server.ensure_lock_file(path, uid=MINE, gid=os.getgid())
    link = tmp_path / "other.lock"
    link.symlink_to(path)
    with pytest.raises(OSError, match=r"Errno 40"):
        server.ensure_lock_file(link, uid=MINE, gid=os.getgid())
    with pytest.raises(OSError, match=r"Errno 40"):
        server.take_lock(link)


# --- initdb (S 6.1) -----------------------------------------------------------------------


class _Chown:
    """Records what `initdb` hands to uid 999 (a test runner may not chown)."""

    def __init__(self) -> None:
        self.calls: list[tuple[Path, int, int]] = []
        self.modes: dict[Path, int] = {}

    def __call__(self, path: Path, uid: int, gid: int) -> None:
        self.calls.append((path, uid, gid))
        self.modes[path] = stat.S_IMODE(path.stat().st_mode)


def _target(argv: Sequence[str]) -> Path:
    return Path(argv[argv.index("-D") + 1])


def test_initdb_argv_uses_builtin_provider_and_checksums(tmp_path: Path) -> None:
    argv = server.initdb_argv(tmp_path / "x")
    assert argv[0] == "/usr/lib/postgresql/18/bin/initdb"
    assert _target(argv) == tmp_path / "x"
    for flag in (
        "--username=postgres",
        "--auth-local=peer",
        "--auth-host=reject",
        "--locale-provider=builtin",
        "--builtin-locale=C.UTF-8",
        "--encoding=UTF8",
        "--data-checksums",
    ):
        assert flag in argv
    assert not any(part.startswith("--pwfile") or part == "-W" for part in argv)


def test_initdb_makes_the_cluster_in_one_rename(tmp_path: Path) -> None:
    seen: list[Path] = []

    def run(argv: Sequence[str]) -> int:
        target = _target(argv)
        seen.append(target)
        assert target.parent == tmp_path / "18"
        assert target.name.startswith("docker.initdb-")
        (target / "PG_VERSION").write_text("18\n")
        (target / "postgresql.conf").write_text("# conf\n")
        return 0

    server.initdb(tmp_path, run, chown=_Chown())
    assert (tmp_path / "18" / "docker" / "PG_VERSION").read_text() == "18\n"
    assert not seen[0].exists()
    assert [p.name for p in (tmp_path / "18").iterdir()] == ["docker"]


def test_initdb_refuses_an_existing_cluster(tmp_path: Path) -> None:
    _volume(tmp_path)
    with pytest.raises(DatabaseStartError):
        server.initdb(tmp_path, lambda _argv: 0, chown=_Chown())
    assert (tmp_path / "18" / "docker" / "PG_VERSION").read_text() == "18\n"


def test_a_failed_initdb_leaves_no_cluster(tmp_path: Path) -> None:
    with pytest.raises(DatabaseStartError):
        server.initdb(tmp_path, lambda _argv: 1, chown=_Chown())
    assert not (tmp_path / "18" / "docker").exists()


def test_interrupted_initdb_leaves_no_pg_version(tmp_path: Path) -> None:
    def run(argv: Sequence[str]) -> int:
        (_target(argv) / "PG_VERSION").write_text("18\n")
        raise RuntimeError("the power went")

    with pytest.raises(RuntimeError):
        server.initdb(tmp_path, run, chown=_Chown())
    assert not (tmp_path / "18" / "docker").exists()
    left = [p.name for p in (tmp_path / "18").iterdir()]
    assert len(left) == 1
    assert left[0].startswith("docker.initdb-")
    assert _judge(tmp_path, data=True) == "database_missing"

    assert server.remove_stale_initdb(tmp_path) == 1
    assert list((tmp_path / "18").iterdir()) == []


def test_remove_stale_initdb_removes_only_its_own_names(tmp_path: Path) -> None:
    base = tmp_path / "18"
    for name in ("docker.initdb-aa", "docker.initdb-bb"):
        (base / name / "base").mkdir(parents=True)
        (base / name / "PG_VERSION").write_text("18\n")
    for keep in ("docker", "docker.initdb", "docker.other", "initdb-aa"):
        (base / keep).mkdir()
        (base / keep / "file").write_text("keep")
    (base / "docker.initdb-link").symlink_to(base / "docker")

    assert server.remove_stale_initdb(tmp_path) == 3

    assert sorted(p.name for p in base.iterdir()) == [
        "docker",
        "docker.initdb",
        "docker.other",
        "initdb-aa",
    ]
    assert (base / "docker" / "file").read_text() == "keep"


def test_remove_stale_initdb_without_a_directory_is_zero(tmp_path: Path) -> None:
    assert server.remove_stale_initdb(tmp_path) == 0


# --- network file systems (S 6.3) ---------------------------------------------------------


def test_a_network_file_system_is_recognised(tmp_path: Path) -> None:
    assert server.network_filesystem(tmp_path, statfs=lambda _path: 0x6969)  # nfs
    assert server.network_filesystem(tmp_path, statfs=lambda _path: 0xFF534D42)  # cifs
    assert server.network_filesystem(tmp_path, statfs=lambda _path: 0xFE534D42)  # smb2
    assert not server.network_filesystem(tmp_path, statfs=lambda _path: 0xEF53)  # ext4


def test_an_unreadable_file_system_is_not_a_refusal(tmp_path: Path) -> None:
    def broken(_path: Path) -> int:
        raise OSError("no statfs")

    assert server.network_filesystem(tmp_path, statfs=broken) is False
    assert isinstance(server.network_filesystem(tmp_path), bool)


# --- the claim (S 6.3) --------------------------------------------------------------------

OFFICIAL = "# official\nlisten_addresses = '*'\nmax_connections = 100\n"


def _conf(tmp_path: Path, text: str = OFFICIAL) -> Path:
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    conf = pgdata / "postgresql.conf"
    conf.write_text(text)
    conf.chmod(0o600)
    return pgdata


def test_claim_line_is_exact() -> None:
    assert CLAIM_LINE == "include '/etc/brievie/postgres/claimed'  # brievie: one container"


def test_claim_is_written_whole_or_not_at_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pgdata = _conf(tmp_path)

    def failing(_source: object, _target: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "rename", failing)
    with pytest.raises(OSError, match=r"Errno 28"):
        server.write_claim(pgdata)
    assert (pgdata / "postgresql.conf").read_text() == OFFICIAL
    assert [p.name for p in pgdata.iterdir()] == ["postgresql.conf"]


def test_claim_appends_one_line_and_keeps_the_mode(tmp_path: Path) -> None:
    pgdata = _conf(tmp_path)
    server.write_claim(pgdata)
    conf = pgdata / "postgresql.conf"
    assert conf.read_text() == OFFICIAL + CLAIM_LINE + "\n"
    assert stat.S_IMODE(conf.stat().st_mode) == 0o600
    assert [p.name for p in pgdata.iterdir()] == ["postgresql.conf"]


def test_claim_after_a_file_without_a_final_newline(tmp_path: Path) -> None:
    pgdata = _conf(tmp_path, "max_connections = 100")
    server.write_claim(pgdata)
    assert (pgdata / "postgresql.conf").read_text() == "max_connections = 100\n" + CLAIM_LINE + "\n"


def test_claim_twice_is_one_line(tmp_path: Path) -> None:
    pgdata = _conf(tmp_path)
    server.write_claim(pgdata)
    after_first = (pgdata / "postgresql.conf").read_bytes()
    server.write_claim(pgdata)
    assert (pgdata / "postgresql.conf").read_bytes() == after_first
    assert after_first.decode().count(CLAIM_LINE) == 1


def test_claim_refuses_a_linked_configuration(tmp_path: Path) -> None:
    pgdata = _conf(tmp_path)
    (pgdata / "postgresql.conf").rename(tmp_path / "real.conf")
    (pgdata / "postgresql.conf").symlink_to(tmp_path / "real.conf")
    with pytest.raises(OSError, match=r"Errno 40"):
        server.write_claim(pgdata)
    assert (tmp_path / "real.conf").read_text() == OFFICIAL


def test_release_claim_removes_only_that_line(tmp_path: Path) -> None:
    pgdata = _conf(tmp_path)
    server.write_claim(pgdata)
    conf = pgdata / "postgresql.conf"
    conf.write_text(
        "# before\n" + CLAIM_LINE + "\n# include '/etc/brievie/postgres/claimed'\nlast = 1\n"
    )
    assert server.release_claim(pgdata) is True
    assert conf.read_text() == "# before\n# include '/etc/brievie/postgres/claimed'\nlast = 1\n"
    assert server.release_claim(pgdata) is False


def test_release_claim_after_write_gives_the_official_file(tmp_path: Path) -> None:
    pgdata = _conf(tmp_path)
    server.write_claim(pgdata)
    assert server.release_claim(pgdata) is True
    assert (pgdata / "postgresql.conf").read_text() == OFFICIAL


# --- the command line (S 5.3) -------------------------------------------------------------


def _settings(argv: Sequence[str]) -> list[str]:
    return [argv[i + 1] for i, part in enumerate(argv) if part == "-c"]


def test_postgres_argv_has_s_5_3_flags() -> None:
    argv = server.postgres_argv()
    settings = _settings(argv)
    assert argv[0] == "/usr/lib/postgresql/18/bin/postgres"
    assert "listen_addresses=" in settings
    for wanted in (
        "config_file=/etc/brievie/postgres/postgresql.conf",
        "hba_file=/etc/brievie/postgres/pg_hba.conf",
        "ident_file=/etc/brievie/postgres/pg_ident.conf",
        "unix_socket_directories=/run/postgresql",
        "unix_socket_permissions=0770",
        "fsync=on",
        "full_page_writes=on",
        "synchronous_commit=on",
        "allow_alter_system=off",
        "lc_messages=C",
    ):
        assert wanted in settings
    assert not any("unix_socket_group" in part for part in argv)
    assert argv[argv.index("-D") + 1] == "/var/lib/postgresql/18/docker"


def test_the_constants_are_the_spec_values() -> None:
    assert Path("/var/lib/postgresql") == server.PGROOT
    assert Path("/var/lib/postgresql/18/docker") == server.PGDATA
    assert Path("/var/lib/postgresql/brievie.lock") == server.LOCK
    assert Path("/run/postgresql") == server.SOCKET_DIR
    assert (server.POSTGRES_UID, server.DB_GID) == (999, 10014)


# --- the refusal sentences ----------------------------------------------------------------


def test_database_server_is_free_of_django() -> None:
    tree = ast.parse(Path(server.__file__).read_text())
    imported = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    } | {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert not [name for name in imported if name.split(".")[0] == "django"]


def test_every_refusal_of_the_judge_has_a_dutch_sentence() -> None:
    for code in (
        "pgdata_read_only",
        "pgdata_layout_unknown",
        "pgdata_owner_differs",
        "database_missing",
        "database_in_use",
        "old_database_running",
        "pgdata_not_mounted",
        "postgres_major_differs",
    ):
        assert InitSecretsError(code).sentence()
    assert "999" in InitSecretsError("pgdata_owner_differs").sentence()


# --- the start-step server ----------------------------------------------------------------


class FakeProcess:
    def __init__(self, *, exit_code: int | None = 0, hangs: bool = False) -> None:
        self.signals: list[int] = []
        self.returncode: int | None = None
        self._exit_code = exit_code
        self._hangs = hangs

    def poll(self) -> int | None:
        return self.returncode

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)

    def kill(self) -> None:
        self.signals.append(signal.SIGKILL)
        self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self._hangs and signal.SIGKILL not in self.signals:
            raise subprocess.TimeoutExpired("postgres", timeout or 0)
        if self.returncode is None:
            self.returncode = self._exit_code if self._exit_code is not None else 0
        return self.returncode


class Spawner:
    def __init__(self, process: FakeProcess) -> None:
        self.process = process
        self.calls: list[dict[str, object]] = []

    def __call__(self, argv: Sequence[str], **options: object) -> FakeProcess:
        self.calls.append({"argv": list(argv), **options})
        return self.process


def _start_step(
    tmp_path: Path,
    process: FakeProcess,
    *,
    ready: bool = True,
    pid_text: str | None = None,
) -> tuple[StartStepServer, Spawner]:
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir(exist_ok=True)
    if pid_text is not None:
        (pgdata / "postmaster.pid").write_text(pid_text)
    spawner = Spawner(process)
    started = StartStepServer(
        lock_path=tmp_path / "brievie.lock",
        pgdata=pgdata,
        spawn=spawner,
        is_ready=lambda: ready,
        wait_seconds=0.05,
        stop_seconds=0.05,
        poll_seconds=0.01,
    )
    return started, spawner


def test_the_start_step_server_starts_as_postgres_with_the_lock_passed(tmp_path: Path) -> None:
    process = FakeProcess()
    step, spawner = _start_step(tmp_path, process)
    with step:
        (call,) = spawner.calls
        assert call["argv"] == server.postgres_argv()
        assert call["user"] == 999
        assert call["extra_groups"] == []
        fds = call["pass_fds"]
        assert isinstance(fds, tuple)
        assert len(fds) == 1
    assert process.signals == [signal.SIGINT]
    # The parent let go of the lock: a taker is not refused once the server is gone.
    os.close(server.take_lock(tmp_path / "brievie.lock"))


def test_a_lock_taken_before_initdb_is_handed_to_the_server(tmp_path: Path) -> None:
    """`entry` takes the lock before `initdb` (one container S 6.1) and gives the server that
    same descriptor; taking it a second time would refuse itself (`flock` per description)."""
    held = server.take_lock(tmp_path / "brievie.lock")
    process = FakeProcess()
    pgdata = tmp_path / "pgdata"
    pgdata.mkdir()
    spawner = Spawner(process)
    step = StartStepServer(
        lock_descriptor=held,
        lock_path=tmp_path / "brievie.lock",
        pgdata=pgdata,
        spawn=spawner,
        is_ready=lambda: True,
        wait_seconds=0.05,
        stop_seconds=0.05,
        poll_seconds=0.01,
    )
    with step:
        (call,) = spawner.calls
        assert call["pass_fds"] == (held,)
    # Closed by the server's start, like a lock it took itself.
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(held)
    os.close(server.take_lock(tmp_path / "brievie.lock"))


def test_stop_is_idempotent_and_exit_stops_on_every_path(tmp_path: Path) -> None:
    process = FakeProcess()
    step, _spawner = _start_step(tmp_path, process)
    with pytest.raises(RuntimeError), step:
        raise RuntimeError("the check refused")
    assert process.signals == [signal.SIGINT]
    step.stop()
    step.stop()
    assert process.signals == [signal.SIGINT]


def test_a_server_that_never_answers_fails_as_database(tmp_path: Path) -> None:
    process = FakeProcess()
    step, _spawner = _start_step(tmp_path, process, ready=False)
    with pytest.raises(DatabaseStartError) as raised, step:
        pass
    assert raised.value.code == "database"
    assert signal.SIGINT in process.signals


def test_a_server_that_does_not_stop_fails_as_database(tmp_path: Path) -> None:
    process = FakeProcess(hangs=True)
    step, _spawner = _start_step(tmp_path, process)
    with pytest.raises(DatabaseStartError) as raised, step:
        pass
    assert raised.value.code == "database"
    assert process.signals == [signal.SIGINT, signal.SIGKILL]


def test_a_server_that_stops_with_an_error_fails_as_database(tmp_path: Path) -> None:
    step, _spawner = _start_step(tmp_path, FakeProcess(exit_code=2))
    with pytest.raises(DatabaseStartError), step:
        pass


def test_a_second_server_is_refused_before_anything_starts(tmp_path: Path) -> None:
    held = server.take_lock(tmp_path / "brievie.lock")
    try:
        step, spawner = _start_step(tmp_path, FakeProcess())
        with pytest.raises(DatabaseInUseError), step:
            pass
        assert spawner.calls == []
    finally:
        os.close(held)


def test_an_official_pid_file_stops_the_start(tmp_path: Path) -> None:
    step, spawner = _start_step(
        tmp_path, FakeProcess(), pid_text=_pid_text("/var/run/postgresql", "*")
    )
    with pytest.raises(OldDatabaseRunningError) as raised, step:
        pass
    assert raised.value.code == "old_database_running"
    assert spawner.calls == []
    assert (tmp_path / "pgdata" / "postmaster.pid").exists()
    os.close(server.take_lock(tmp_path / "brievie.lock"))


def test_a_stale_brievie_pid_file_is_removed_and_the_server_starts(tmp_path: Path) -> None:
    process = FakeProcess()
    step, spawner = _start_step(tmp_path, process, pid_text=_pid_text("/run/postgresql", ""))
    with step:
        assert len(spawner.calls) == 1
        assert not (tmp_path / "pgdata" / "postmaster.pid").exists()


# --- review fixes: a real cluster tree, ownership, an empty 18/docker --------------------


def _cluster(root: Path, major: str) -> Path:
    pgdata = root / major / "docker"
    for sub in ("base/1", "base/16384", "global", "pg_wal", "pg_tblspc"):
        (pgdata / sub).mkdir(parents=True)
    (pgdata / "PG_VERSION").write_text(f"{major}\n")
    (pgdata / "base" / "1" / "PG_VERSION").write_text(f"{major}\n")
    (pgdata / "base" / "16384" / "PG_VERSION").write_text(f"{major}\n")
    (pgdata / "postgresql.conf").write_text("# conf\n")
    pgdata.chmod(0o700)
    return pgdata


def test_a_real_18_cluster_is_not_a_layout_problem(tmp_path: Path) -> None:
    _cluster(tmp_path, "18")
    assert _judge(tmp_path, data=True) == ""


def test_a_real_17_cluster_is_major_differs(tmp_path: Path) -> None:
    _cluster(tmp_path, "17")
    assert _judge(tmp_path) == "postgres_major_differs"
    assert _judge(tmp_path, data=True) == "postgres_major_differs"


def test_a_17_and_an_18_cluster_side_by_side_start_on_18(tmp_path: Path) -> None:
    _cluster(tmp_path, "17")
    _cluster(tmp_path, "18")
    assert _judge(tmp_path) == ""


def test_a_cluster_at_the_volume_root_is_layout_unknown(tmp_path: Path) -> None:
    (tmp_path / "base" / "1").mkdir(parents=True)
    (tmp_path / "PG_VERSION").write_text("18\n")
    (tmp_path / "base" / "1" / "PG_VERSION").write_text("18\n")
    assert _judge(tmp_path) == "pgdata_layout_unknown"


def test_initdb_hands_the_directories_to_postgres_with_mode_0700(tmp_path: Path) -> None:
    chown = _Chown()
    temporary: list[Path] = []

    def run(argv: Sequence[str]) -> int:
        temporary.append(_target(argv))
        return 0

    server.initdb(tmp_path, run, chown=chown)
    owned = {path: (uid, gid) for path, uid, gid in chown.calls}
    assert owned[tmp_path / "18"] == (999, 999)
    assert owned[temporary[0]] == (999, 999)
    assert chown.modes[tmp_path / "18"] == 0o755
    assert chown.modes[temporary[0]] == 0o700
    # The chown came before `run`: the recorder saw the temporary directory when it was empty.
    assert [p for p, _u, _g in chown.calls].index(temporary[0]) >= 0


def test_initdb_chowns_before_it_runs(tmp_path: Path) -> None:
    order: list[str] = []

    def chown(path: Path, _uid: int, _gid: int) -> None:
        order.append(f"chown {path.name}")

    def run(argv: Sequence[str]) -> int:
        order.append("run")
        return 0

    server.initdb(tmp_path, run, chown=chown)
    assert order[-1] == "run"
    assert order[0] == "chown 18"
    assert order[1].startswith("chown docker.initdb-")


def test_initdb_leaves_an_existing_directory_18_alone(tmp_path: Path) -> None:
    (tmp_path / "18").mkdir()
    chown = _Chown()
    server.initdb(tmp_path, lambda argv: 0, chown=chown)
    assert tmp_path / "18" not in [p for p, _u, _g in chown.calls]


def test_an_empty_18_docker_without_data_is_initialised(tmp_path: Path) -> None:
    (tmp_path / "18" / "docker").mkdir(parents=True)
    assert _judge(tmp_path) == ""

    def run(argv: Sequence[str]) -> int:
        (_target(argv) / "PG_VERSION").write_text("18\n")
        return 0

    server.initdb(tmp_path, run, chown=_Chown())
    assert (tmp_path / "18" / "docker" / "PG_VERSION").read_text() == "18\n"
    assert [p.name for p in (tmp_path / "18").iterdir()] == ["docker"]


def test_an_empty_18_docker_with_data_is_still_database_missing(tmp_path: Path) -> None:
    (tmp_path / "18" / "docker").mkdir(parents=True)
    assert _judge(tmp_path, data=True) == "database_missing"


def test_a_filled_or_linked_18_docker_is_never_replaced(tmp_path: Path) -> None:
    filled = tmp_path / "a"
    (filled / "18" / "docker").mkdir(parents=True)
    (filled / "18" / "docker" / "junk").write_text("x")
    with pytest.raises(DatabaseStartError):
        server.initdb(filled, lambda _argv: 0, chown=_Chown())
    assert (filled / "18" / "docker" / "junk").read_text() == "x"

    linked = tmp_path / "b"
    (linked / "18").mkdir(parents=True)
    (linked / "18" / "docker").symlink_to(filled)
    with pytest.raises(DatabaseStartError):
        server.initdb(linked, lambda _argv: 0, chown=_Chown())
    assert (linked / "18" / "docker").is_symlink()


def test_the_readiness_probe_names_a_role_root_is_mapped_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Task 9: `pg_isready` as root without `-U` asked for the role "root" and the server
    logged "Peer authentication failed for user "root"" once per start. The probe names
    `postgres`, which pg_ident.conf maps root to; no new mapping is needed."""
    seen: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert server._pg_isready()
    argv = seen[0]
    assert argv[argv.index("-U") + 1] == "postgres"
    assert argv[argv.index("-d") + 1] == "postgres"
    ident = (
        Path(__file__).resolve().parents[2] / "deploy/brievie/postgres/pg_ident.conf"
    ).read_text()
    mapped = {tuple(line.split()[1:]) for line in ident.splitlines() if line.startswith("brievie")}
    assert ("root", "postgres") in mapped
    assert not any(system == "root" and role == "root" for system, role in mapped)
