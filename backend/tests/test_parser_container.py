"""The optional parser container (design 2026-12-15): which parser the brievie container asks,
and what the parser container does on a kernel without the socket filter. No kernel filter is
needed: `available` is a fake, as is the list of network interfaces."""

import os
import socket
from pathlib import Path

import pytest

from apps import parser
from apps.common import ids, nosocket
from apps.intake import sandbox
from apps.intake.sandbox import ParserUnavailableError
from apps.parser import client, external, server


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use no database."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


class StopError(Exception):
    pass


def _waits() -> None:
    raise StopError


# --- which parser: `client.choose` -----------------------------------------------------------


@pytest.mark.parametrize(
    ("builtin", "outside", "expected"),
    [
        (parser.READY, parser.READY, "builtin"),
        (parser.READY, "", "builtin"),
        (parser.UNFILTERED, parser.READY, "builtin"),
        (parser.UNAVAILABLE, parser.READY, "external"),
        ("", parser.READY, "external"),
        (parser.UNAVAILABLE, parser.UNAVAILABLE, ""),
        (parser.UNAVAILABLE, parser.UNFILTERED, ""),
        (parser.UNAVAILABLE, "", ""),
        ("", "", ""),
    ],
)
def test_the_built_in_parser_first_then_the_parser_container(
    builtin: str, outside: str, expected: str
) -> None:
    assert client.choose(builtin, outside) == expected


def test_the_parser_container_lives_in_its_own_volume() -> None:
    assert parser.EXTERNAL == "/parser-io"
    assert Path(parser.EXTERNAL_SOCKET).parent == Path(parser.EXTERNAL)
    assert Path(parser.EXTERNAL_STATE).parent == Path(parser.EXTERNAL)
    assert not parser.EXTERNAL_SOCKET.startswith("/run/")


def _states(monkeypatch: pytest.MonkeyPatch, builtin: str, outside: str) -> None:
    def state(path: str | None = None, **_: object) -> str:
        return outside if path == parser.EXTERNAL_STATE else builtin

    monkeypatch.setattr(client, "state", state)


def test_the_socket_follows_the_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    _states(monkeypatch, parser.UNAVAILABLE, parser.READY)
    assert client.where() == "external"
    assert client.socket_path() == parser.EXTERNAL_SOCKET
    _states(monkeypatch, parser.READY, parser.READY)
    assert client.socket_path() == parser.SOCKET
    # Neither serves: the built-in path, which answers "unavailable" as before.
    _states(monkeypatch, parser.UNAVAILABLE, "")
    assert client.socket_path() == parser.SOCKET


def test_the_worker_asks_the_chosen_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")
    _states(monkeypatch, parser.UNAVAILABLE, parser.READY)
    asked: list[object] = []

    def ask(header: dict[str, object], data: bytes, **options: object) -> dict[str, object]:
        asked.append((options.get("path"), options.get("peer")))
        return {"ok": True, "text": "x"}

    monkeypatch.setattr(client, "ask", ask)
    assert sandbox.read_text(b"\xff\xd8", timeout=5) == "x"
    assert asked == [(parser.EXTERNAL_SOCKET, client.EXTERNAL_UID)]


def test_each_socket_has_its_own_expected_server(monkeypatch: pytest.MonkeyPatch) -> None:
    """Threat model (design S 4): the built-in server runs as uid parser, the parser
    container's as root of that container; its children are uid parser and never pass."""
    assert client.BUILTIN_UID == ids.PARSER
    assert client.EXTERNAL_UID == 0
    _states(monkeypatch, parser.UNAVAILABLE, parser.READY)
    assert client.target() == (parser.EXTERNAL_SOCKET, 0)
    _states(monkeypatch, parser.READY, parser.READY)
    assert client.target() == (parser.SOCKET, ids.PARSER)


@pytest.mark.parametrize(
    ("expected", "found", "allowed"),
    [
        (0, 0, True),
        (ids.PARSER, ids.PARSER, True),
        (0, ids.PARSER, False),  # a child of the parser container
        (ids.PARSER, 0, False),
        (0, None, False),  # the kernel cannot say: never sent
        (ids.PARSER, ids.API, False),
    ],
)
def test_the_peer_must_be_exactly_the_expected_uid(
    expected: int, found: int | None, allowed: bool
) -> None:
    assert client.peer_is(expected, found) is allowed


def test_the_external_state_is_read_only_when_root_wrote_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owners: list[object] = []

    def state(path: str | None = None, **options: object) -> str:
        owners.append((path, options.get("owner")))
        return parser.READY

    monkeypatch.setattr(client, "state", state)
    assert client.external_state() == parser.READY
    assert owners == [(parser.EXTERNAL_STATE, client.EXTERNAL_UID)]


def test_a_socket_of_another_uid_is_sent_nothing(tmp_path: Path) -> None:
    """A socket planted by anyone but the expected server (here: this test's own uid, the
    expected one another): `SO_PEERCRED` refuses it before the header goes out. Where the
    kernel cannot say (macOS) it is refused too."""
    path = tmp_path / "parser.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    try:
        header = {"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 5, "size": 1}
        other = os.getuid() + 1
        with pytest.raises(ParserUnavailableError):
            client.ask(header, b"x", timeout=5, answer_limit=1024, path=str(path), peer=other)
        accepted, _ = listener.accept()
        try:
            accepted.settimeout(1)
            assert accepted.recv(64) == b""
        finally:
            accepted.close()
    finally:
        listener.close()


def test_the_peer_uid_is_the_kernels_word() -> None:
    left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        found = client.peer_uid(left)
        if hasattr(socket, "SO_PEERCRED"):
            assert found == os.getuid()
        else:
            assert found is None
    finally:
        left.close()
        right.close()


def test_only_a_socket_is_connected_to(tmp_path: Path) -> None:
    """The parser owns the directory: a file or a link planted at the socket's name is no
    parser, and nothing is sent to it."""
    target = tmp_path / "elsewhere.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(target))
    listener.listen(1)
    try:
        link = tmp_path / "parser.sock"
        link.symlink_to(target)
        plain = tmp_path / "plain"
        plain.write_text("x")
        header = {"op": "count", "kind": "pdf", "max_pages": 1, "timeout": 5, "size": 1}
        for path in (link, plain, tmp_path / "missing"):
            with pytest.raises(ParserUnavailableError):
                client.ask(header, b"x", timeout=5, answer_limit=1024, path=str(path))
        listener.setblocking(False)
        with pytest.raises(BlockingIOError):
            listener.accept()
    finally:
        listener.close()


# --- the server's isolated mode ----------------------------------------------------------------


def test_without_a_filter_but_without_a_network_the_server_serves(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def serve(path: Path, **options: object) -> None:
        seen.update(options, path=path)
        ready = options["ready"]
        assert callable(ready)
        ready()

    server.run(
        tmp_path / "p.sock",
        tmp_path / "state",
        available=lambda: False,
        serve=serve,
        temporary=tmp_path / "none",
        isolated=lambda: True,
        child_ids=(ids.PARSER, ids.PARSER),
    )

    assert seen["path"] == tmp_path / "p.sock"
    assert seen["child_ids"] == (ids.PARSER, ids.PARSER)
    assert seen["deny"] is not nosocket.deny_sockets
    # `ready`, not `unfiltered`: the network the filter keeps out is not there.
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.READY


def test_a_stopped_server_says_unavailable_at_once(tmp_path: Path) -> None:
    """K14 of the e2e test of 0.9.0: `docker stop` (SIGTERM, `SystemExit`) leaves no `ready`
    behind for two minutes while every reading fails."""

    def serve(path: Path, **options: object) -> None:
        ready = options["ready"]
        assert callable(ready)
        ready()
        assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.READY
        raise SystemExit(0)

    with pytest.raises(SystemExit):
        server.run(
            tmp_path / "p.sock",
            tmp_path / "state",
            available=lambda: False,
            serve=serve,
            temporary=tmp_path / "none",
            isolated=lambda: True,
        )
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNAVAILABLE


def test_without_a_filter_and_with_a_network_the_server_refuses(tmp_path: Path) -> None:
    served: list[Path] = []
    with pytest.raises(StopError):
        server.run(
            tmp_path / "p.sock",
            tmp_path / "state",
            available=lambda: False,
            wait=_waits,
            serve=lambda path, **_: served.append(path),
            temporary=tmp_path / "none",
            isolated=lambda: False,
        )
    assert served == []
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNAVAILABLE


def test_with_the_filter_the_server_uses_it_whatever_the_network(tmp_path: Path) -> None:
    seen: dict[str, object] = {}
    asked: list[str] = []

    def isolated() -> bool:
        asked.append("asked")
        return True

    server.run(
        tmp_path / "p.sock",
        tmp_path / "state",
        available=lambda: True,
        serve=lambda path, **options: seen.update(options),
        temporary=tmp_path / "none",
        isolated=isolated,
    )
    assert seen["deny"] is nosocket.deny_sockets
    assert asked == []


def test_the_image_s_own_parser_never_serves_without_the_filter(tmp_path: Path) -> None:
    """O3 holds in the brievie container: its service passes no `isolated`."""
    assert server.WITHOUT_FILTER == "refuse"
    with pytest.raises(StopError):
        server.run(
            tmp_path / "p.sock",
            tmp_path / "state",
            available=lambda: False,
            wait=_waits,
            serve=lambda path, **_: None,
            temporary=tmp_path / "none",
        )
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.UNAVAILABLE


# --- the parser container's entrypoint ---------------------------------------------------------


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["lo"], True),
        ([], True),
        (["eth0", "lo"], False),
        (["lo", "wg0"], False),
        (["docker0"], False),
        (None, False),
    ],
)
def test_isolated_is_the_loopback_device_only(names: list[str] | None, expected: bool) -> None:
    assert external.isolated(names) is expected


ROUTE_HEADER = "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
LOOPBACK_ONLY_TRIE = """Main:
  +-- 127.0.0.0/8 2 0 2
Local:
  +-- 127.0.0.0/8 2 0 2
     +-- 127.0.0.0/31 1 0 0
        |-- 127.0.0.0
           /8 host LOCAL
        |-- 127.0.0.1
           /32 host LOCAL
        |-- 127.255.255.255
           /32 link BROADCAST
"""
# What Docker Desktop's kernel puts in every new namespace (e2e test of 0.9.0, B1).
FALLBACK_DEVICES = (
    "erspan0", "gre0", "gretap0", "ip6_vti0", "ip6gre0", "ip6tnl0", "ip_vti0", "sit0", "tunl0",
)  # fmt: skip


def _device(net: Path, name: str, *, flags: str, operstate: str) -> None:
    (net / name).mkdir()
    (net / name / "flags").write_text(f"{flags}\n")
    (net / name / "operstate").write_text(f"{operstate}\n")


def _namespace(tmp_path: Path, *, fallback: bool = False) -> tuple[Path, Path]:
    """A faked /sys/class/net and /proc/net with only `lo` up (and, asked, the fallback
    devices down and `bonding_masters`)."""
    net, proc = tmp_path / "net", tmp_path / "proc"
    net.mkdir()
    proc.mkdir()
    _device(net, "lo", flags="0x9", operstate="unknown")
    if fallback:
        for name in FALLBACK_DEVICES:
            _device(net, name, flags="0x80", operstate="down")
        (net / "bonding_masters").write_text("\n")
    (proc / "route").write_text(ROUTE_HEADER)
    (proc / "if_inet6").write_text("00000000000000000000000000000001 01 80 10 80       lo\n")
    (proc / "fib_trie").write_text(LOOPBACK_ONLY_TRIE)
    return net, proc


def test_only_the_loopback_device_is_isolated(tmp_path: Path) -> None:
    net, proc = _namespace(tmp_path)
    assert external.interfaces(net, proc) == ["lo"]
    assert external.isolated(external.interfaces(net, proc))


def test_fallback_devices_that_are_down_without_an_address_do_not_count(tmp_path: Path) -> None:
    """B1 of the e2e test: `network_mode: none` on a kernel with tunnel and bonding modules."""
    net, proc = _namespace(tmp_path, fallback=True)
    assert external.interfaces(net, proc) == ["lo"]
    # No IPv6 in the kernel at all: no file, still isolated.
    (proc / "if_inet6").unlink()
    assert external.interfaces(net, proc) == ["lo"]


@pytest.mark.parametrize("how", ["up", "operstate", "route", "ipv6", "ipv4"])
def test_a_device_that_can_carry_traffic_counts(tmp_path: Path, how: str) -> None:
    net, proc = _namespace(tmp_path, fallback=True)
    if how == "up":
        _device(net, "eth0", flags="0x1003", operstate="up")
    elif how == "operstate":
        _device(net, "eth0", flags="0x1002", operstate="unknown")
    else:
        _device(net, "eth0", flags="0x1002", operstate="down")
    if how == "route":
        (proc / "route").write_text(
            ROUTE_HEADER + "eth0\t00000000\t010011AC\t0003\t0\t0\t0\t00000000\n"
        )
    if how == "ipv6":
        (proc / "if_inet6").write_text("fe800000000000000000000000000001 02 40 20 80 eth0\n")
    if how == "ipv4":
        (proc / "fib_trie").write_text(
            LOOPBACK_ONLY_TRIE + "     |-- 172.17.0.2\n        /32 host LOCAL\n"
        )
    found = external.interfaces(net, proc)
    assert found is not None
    assert not external.isolated(found)
    if how != "ipv4":
        assert "eth0" in found


@pytest.mark.parametrize("broken", ["net", "flags", "operstate", "route", "fib_trie", "ipv6"])
def test_what_cannot_be_read_is_not_isolated(tmp_path: Path, broken: str) -> None:
    net, proc = _namespace(tmp_path, fallback=True)
    if broken == "net":
        net = tmp_path / "missing"
    elif broken == "flags":
        (net / "tunl0" / "flags").unlink()
    elif broken == "operstate":
        (net / "sit0" / "operstate").write_text("")
        (net / "sit0" / "flags").write_text("not hex\n")
    elif broken == "ipv6":
        (proc / "if_inet6").unlink()
        (proc / "if_inet6").mkdir()  # there, but not readable as a file
    else:
        (proc / broken).unlink()
    assert external.interfaces(net, proc) is None
    assert Path("/sys/class/net") == external.NETWORK
    assert Path("/proc/net") == external.PROC_NET


def test_only_root_of_group_parse_with_three_capabilities_may_serve() -> None:
    good = external.CAPABILITIES
    assert external.refusal(0, ids.PARSE_GID, good) == ""
    for uid, gid in ((ids.PARSER, ids.PARSE_GID), (0, 0), (ids.API, ids.PARSE_GID)):
        assert "SETUID" in external.refusal(uid, gid, good)
    # Every capability of root (no cap_drop), none at all, one missing, or unknown.
    for caps in ((1 << 41) - 1, 0, good & ~(1 << external.CAP_KILL), None):
        assert external.refusal(0, ids.PARSE_GID, caps) != ""


def test_the_capabilities_are_read_from_proc(tmp_path: Path) -> None:
    status = tmp_path / "status"
    status.write_text("Name:\tpython\nCapInh:\t0000000000000000\nCapEff:\t00000000000000e0\n")
    assert external.effective_capabilities(status) == external.CAPABILITIES == 0xE0
    status.write_text("Name:\tpython\n")
    assert external.effective_capabilities(status) is None
    assert external.effective_capabilities(tmp_path / "missing") is None


def test_the_health_check_is_the_external_state() -> None:
    assert external.health(lambda: parser.READY, lambda: True) == 0
    assert external.health(lambda: parser.UNAVAILABLE, lambda: True) == 1
    assert external.health(lambda: "", lambda: True) == 1


def test_the_health_check_fails_while_tmp_has_no_room() -> None:
    """Security review of 0.9.0, K1: a full /tmp fails every reading, so the container
    says so instead of staying healthy."""
    assert external.health(lambda: parser.READY, lambda: False) == 1


def _statvfs(*, free: int, names: int, files: int = 1000) -> os.statvfs_result:
    # f_bsize, f_frsize, f_blocks, f_bfree, f_bavail, f_files, f_ffree, f_favail, f_flag,
    # f_namemax
    return os.statvfs_result((4096, 1, free, free, free, files, names, names, 0, 255))


def test_room_is_bytes_and_names_and_no_answer_is_no_room(tmp_path: Path) -> None:
    def stat(free: int, names: int, files: int = 1000) -> bool:
        return external.room(
            tmp_path, stat=lambda _p: _statvfs(free=free, names=names, files=files)
        )

    assert stat(external.ROOM_BYTES, external.ROOM_NAMES)
    assert not stat(external.ROOM_BYTES - 1, external.ROOM_NAMES)
    assert not stat(external.ROOM_BYTES, external.ROOM_NAMES - 1)
    # A file system that counts no names at all is not short of them.
    assert stat(external.ROOM_BYTES, 0, files=0)

    def broken(_path: str) -> os.statvfs_result:
        raise OSError("gone")

    assert not external.room(tmp_path, stat=broken)
    assert external.room(tmp_path)  # a real directory with room


def test_the_temporary_directory_is_closed_to_every_child(tmp_path: Path) -> None:
    """K1: the compose file mounts /tmp `1777`; the server, its owner, makes it its own."""
    folder = tmp_path / "tmp"
    folder.mkdir()
    folder.chmod(0o1777)
    assert external.close_temporary(folder) == ""
    assert folder.stat().st_mode & 0o7777 == 0o700
    link = tmp_path / "link"
    link.symlink_to(folder)
    assert "could not be closed" in external.close_temporary(link)
    assert "could not be closed" in external.close_temporary(tmp_path / "missing")


def test_main_does_not_serve_when_tmp_cannot_be_closed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def run(*args: object, **options: object) -> int:
        raise AssertionError("never served with an open /tmp")

    with pytest.raises(StopError):
        external.main(
            [],
            uid=lambda: 0,
            gid=lambda: ids.PARSE_GID,
            capabilities=lambda: external.CAPABILITIES,
            run=run,
            wait=_waits,
            on_term=lambda: None,
            close=lambda: "the temporary directory could not be closed",
        )
    assert "could not be closed; not serving" in capsys.readouterr().err


# --- every child another user ----------------------------------------------------------------


class _FakeIds:
    def __init__(self, *, hold: bool = True, fail: str = "") -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.ids = (0, 0, 0)
        self.gids = (0, 0, 0)
        self.hold = hold
        self.fail = fail

    def _note(self, name: str, *args: object) -> None:
        self.calls.append((name, args))
        if name == self.fail:
            raise PermissionError(1, "refused")

    def setgroups(self, groups: list[int], /) -> None:
        self._note("setgroups", groups)

    def setresgid(self, rgid: int, egid: int, sgid: int, /) -> None:
        self._note("setresgid", rgid, egid, sgid)
        if self.hold:
            self.gids = (rgid, egid, sgid)

    def setresuid(self, ruid: int, euid: int, suid: int, /) -> None:
        self._note("setresuid", ruid, euid, suid)
        if self.hold:
            self.ids = (ruid, euid, suid)

    def getresuid(self) -> tuple[int, int, int]:
        return self.ids

    def getresgid(self) -> tuple[int, int, int]:
        return self.gids


def test_a_child_drops_groups_then_gid_then_uid_for_good() -> None:
    fake = _FakeIds()
    server.drop_to(ids.PARSER, ids.PARSER, system=fake)
    assert fake.calls == [
        ("setgroups", ([],)),
        ("setresgid", (ids.PARSER,) * 3),
        ("setresuid", (ids.PARSER,) * 3),
    ]


@pytest.mark.parametrize("ids_", [(0, ids.PARSER), (ids.PARSER, 0)])
def test_a_child_never_stays_root(ids_: tuple[int, int]) -> None:
    fake = _FakeIds()
    with pytest.raises(server.DropError):
        server.drop_to(*ids_, system=fake)
    assert fake.calls == []


@pytest.mark.parametrize("fail", ["setgroups", "setresgid", "setresuid"])
def test_a_refused_drop_reads_nothing(fail: str) -> None:
    with pytest.raises(server.DropError):
        server.drop_to(ids.PARSER, ids.PARSER, system=_FakeIds(fail=fail))


def test_ids_that_did_not_hold_read_nothing() -> None:
    with pytest.raises(server.DropError):
        server.drop_to(ids.PARSER, ids.PARSER, system=_FakeIds(hold=False))


def test_the_parser_container_drops_every_child_to_the_parser() -> None:
    assert external.CHILD_IDS == (ids.PARSER, ids.PARSER)
    assert ids.PARSE_GID not in external.CHILD_IDS  # no way into the socket's directory


def test_main_runs_the_server_on_the_shared_volume(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def run(*args: object, **options: object) -> int:
        calls.append((args, options))
        return 0

    code = external.main(
        [],
        uid=lambda: 0,
        gid=lambda: ids.PARSE_GID,
        capabilities=lambda: external.CAPABILITIES,
        run=run,
        wait=_waits,
        available=lambda: False,
        network=lambda: ["eth0", "lo"],
        on_term=lambda: None,
        close=lambda: "",
    )

    assert code == 0
    [(args, options)] = calls
    assert args == (Path(parser.EXTERNAL_SOCKET), Path(parser.EXTERNAL_STATE))
    assert options["temporary"] == external.TEMPORARY
    assert options["child_ids"] == external.CHILD_IDS
    isolated = options["isolated"]
    assert callable(isolated)
    # A container with a network: not isolated, and it says why, without a name or a path.
    assert isolated() is False
    assert "network_mode: none" in capsys.readouterr().err


def test_main_with_only_the_loopback_device_is_isolated() -> None:
    seen: list[bool] = []

    def run(*args: object, **options: object) -> int:
        isolated = options["isolated"]
        assert callable(isolated)
        seen.append(bool(isolated()))
        return 0

    external.main(
        [],
        uid=lambda: 0,
        gid=lambda: ids.PARSE_GID,
        capabilities=lambda: external.CAPABILITIES,
        run=run,
        available=lambda: False,
        network=lambda: ["lo"],
        on_term=lambda: None,
        close=lambda: "",
    )
    assert seen == [True]


@pytest.mark.parametrize(
    ("uid", "caps"),
    [(ids.PARSER, 0), (0, (1 << 41) - 1), (0, None)],
)
def test_main_in_another_shape_writes_nothing_and_waits(
    capsys: pytest.CaptureFixture[str], uid: int, caps: int | None
) -> None:
    def run(*args: object, **options: object) -> int:
        raise AssertionError("never served in another shape")

    with pytest.raises(StopError):
        external.main(
            [],
            uid=lambda: uid,
            gid=lambda: ids.PARSE_GID,
            capabilities=lambda: caps,
            run=run,
            wait=_waits,
            on_term=lambda: None,
        )
    assert "not serving" in capsys.readouterr().err


def test_main_refuses_unknown_arguments() -> None:
    assert external.main(["--serve"], on_term=lambda: None) == 2


def test_the_entrypoint_is_undumpable_before_it_imports_the_server() -> None:
    script = Path(__file__).resolve().parents[2] / "deploy" / "brievie" / "parser-external"
    text = script.read_text()
    assert text.startswith("#!/opt/venv/bin/python -I\n")
    assert text.index("hardening.forbid_inspection()") < text.index("from apps.parser.external")
    assert "sys.exit(main(sys.argv[1:]))" in text
    assert script.stat().st_mode & 0o111


def test_the_built_in_parser_says_its_refusal_is_fine_beside_the_parser_container() -> None:
    """Synology test of 0.9.8: "not serving" read like a fault where the parser container
    reads the letters."""
    alone = server.refusal_line(parser_container=False)
    assert alone == "brievie parser: no socket filter on this kernel; not serving"
    beside = server.refusal_line(parser_container=True)
    assert beside.startswith(alone)
    assert "the parser container reads the letters instead" in beside
