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
        asked.append(options.get("path"))
        return {"ok": True, "text": "x"}

    monkeypatch.setattr(client, "ask", ask)
    assert sandbox.read_text(b"\xff\xd8", timeout=5) == "x"
    assert asked == [parser.EXTERNAL_SOCKET]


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
    )

    assert seen["path"] == tmp_path / "p.sock"
    assert seen["deny"] is not nosocket.deny_sockets
    # `ready`, not `unfiltered`: the network the filter keeps out is not there.
    assert client.state(str(tmp_path / "state"), owner=os.getuid()) == parser.READY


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


def test_the_interfaces_are_listed_or_unknown(tmp_path: Path) -> None:
    (tmp_path / "lo").mkdir()
    (tmp_path / "eth0").mkdir()
    assert external.interfaces(tmp_path) == ["eth0", "lo"]
    assert external.interfaces(tmp_path / "missing") is None
    assert Path("/sys/class/net") == external.NETWORK


def test_only_the_parser_uid_may_serve() -> None:
    assert external.refusal(ids.PARSER) == ""
    for uid in (0, ids.API, ids.KEEPER, 1000):
        assert str(ids.PARSER) in external.refusal(uid)


def test_the_health_check_is_the_external_state() -> None:
    asked: list[str] = []

    def read(path: str) -> str:
        asked.append(path)
        return parser.READY

    assert external.health(read) == 0
    assert asked == [parser.EXTERNAL_STATE]
    assert external.health(lambda path: parser.UNAVAILABLE) == 1
    assert external.health(lambda path: "") == 1


def test_main_runs_the_server_on_the_shared_volume(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def run(*args: object, **options: object) -> int:
        calls.append((args, options))
        return 0

    code = external.main(
        [],
        uid=lambda: ids.PARSER,
        run=run,
        wait=_waits,
        available=lambda: False,
        network=lambda: ["eth0", "lo"],
        on_term=lambda: None,
    )

    assert code == 0
    [(args, options)] = calls
    assert args == (Path(parser.EXTERNAL_SOCKET), Path(parser.EXTERNAL_STATE))
    assert options["temporary"] == external.TEMPORARY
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
        uid=lambda: ids.PARSER,
        run=run,
        available=lambda: False,
        network=lambda: ["lo"],
        on_term=lambda: None,
    )
    assert seen == [True]


def test_main_as_another_uid_writes_nothing_and_waits(
    capsys: pytest.CaptureFixture[str],
) -> None:
    def run(*args: object, **options: object) -> int:
        raise AssertionError("never served as another uid")

    with pytest.raises(StopError):
        external.main([], uid=lambda: 0, run=run, wait=_waits, on_term=lambda: None)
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
