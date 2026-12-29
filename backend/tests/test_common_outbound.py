"""Where an integration may call (export-integration spec S 5.2): `judge_address` by table,
and the pinned client's refusals that need no network. The pinned transport itself (SNI,
the name checked, no redirect, the read cap, the deadline) is proven by the CI job
`outbound-pin` (.github/scripts/outbound-pin.py)."""

import logging
import time

import httpcore
import pytest

from apps.common import outbound
from apps.common.outbound import INVALID, REFUSED, UNREACHABLE, judge_address

OWN = ["172.18.0.5", "fd00:18::5"]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests are pure."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def _storage_and_master_key() -> None:
    """Overrides the suite's fixture: no storage or key is used here."""


ALLOWED = [
    ("https://paperless.example.com/api/", ["93.184.215.14"]),
    ("https://paperless.example.com:8443/", ["2606:2800:21f:cb07:6820:80da:af6b:8b2c"]),
    # Private ranges: Paperless on the NAS or LAN.
    ("https://nas.thuis.lan/", ["192.168.1.20"]),
    ("https://nas.thuis.lan/", ["10.0.0.7"]),
    ("https://nas.thuis.lan/", ["172.20.1.2"]),
    ("https://nas.thuis.lan/", ["fd12:3456::7"]),
    # CGNAT, Tailscale.
    ("https://nas.tail1234.ts.net/", ["100.101.102.103"]),
    ("https://192.168.1.20/", ["192.168.1.20"]),
    ("https://[fd12:3456::7]:8000/", ["fd12:3456::7"]),
]


@pytest.mark.parametrize(("url", "resolved"), ALLOWED)
def test_allowed(url: str, resolved: list[str]) -> None:
    verdict = judge_address(url, resolved, OWN)
    assert verdict.allowed, verdict
    assert verdict.address == resolved[0]


REFUSED_ADDRESSES = [
    # Loopback, also Brievie's own Caddy on 8443.
    ("https://127.0.0.1:8443/", ["127.0.0.1"], "loopback"),
    ("https://127.9.9.9/", ["127.9.9.9"], "loopback"),
    ("https://[::1]/", ["::1"], "loopback"),
    # Unspecified and "this network".
    ("https://0.0.0.0/", ["0.0.0.0"], "tunnel_or_this_network"),  # noqa: S104 - refused here
    ("https://[::]/", ["::"], "unspecified"),
    ("https://zero.example/", ["0.1.2.3"], "tunnel_or_this_network"),
    # Link-local: cloud metadata.
    ("http://169.254.169.254/latest/meta-data/", ["169.254.169.254"], "link_local"),
    ("https://[fe80::1]/", ["fe80::1"], "link_local"),
    # Multicast, broadcast, reserved, documentation.
    ("https://224.0.0.1/", ["224.0.0.1"], "multicast"),
    ("https://[ff02::1]/", ["ff02::1"], "multicast"),
    ("https://255.255.255.255/", ["255.255.255.255"], "reserved"),
    ("https://240.0.0.1/", ["240.0.0.1"], "reserved"),
    ("https://doc.example/", ["192.0.2.10"], "reserved"),
    ("https://doc.example/", ["2001:db8::1"], "reserved"),
    ("https://site.example/", ["fec0::1"], "reserved"),
    # The container's own addresses (Caddy listens there).
    ("https://brievie.example/", ["172.18.0.5"], "own_address"),
    ("https://brievie.example/", ["fd00:18::5"], "own_address"),
    # IPv4-mapped, NAT64, 6to4 and Teredo forms.
    ("https://mapped.example/", ["::ffff:127.0.0.1"], "loopback"),
    ("https://mapped.example/", ["::ffff:169.254.169.254"], "link_local"),
    ("https://mapped.example/", ["::ffff:172.18.0.5"], "own_address"),
    ("https://nat64.example/", ["64:ff9b::7f00:1"], "loopback"),
    ("https://nat64.example/", ["64:ff9b::a9fe:a9fe"], "link_local"),
    ("https://sixtofour.example/", ["2002:7f00:1::1"], "tunnel_or_this_network"),
    ("https://sixtofour.example/", ["2002:5db8:d70e::1"], "tunnel_or_this_network"),
    ("https://teredo.example/", ["2001:0:4136:e378:8000:63bf:3fff:fdd2"], "tunnel_or_this_network"),
    ("https://compat.example/", ["::127.0.0.1"], "reserved"),
    # Every answer must pass: one bad answer among good ones refuses the name.
    ("https://rebind.example/", ["93.184.215.14", "127.0.0.1"], "loopback"),
    ("https://rebind.example/", ["10.0.0.7", "169.254.169.254"], "link_local"),
    # Numeric short forms a resolver reads as an address.
    ("https://2130706433/", ["127.0.0.1"], "numeric_host"),
    ("https://0x7f000001/", ["127.0.0.1"], "numeric_host"),
    ("https://0177.0.0.1/", ["127.0.0.1"], "numeric_host"),
    ("https://127.1/", ["127.0.0.1"], "numeric_host"),
    ("https://134744072/", ["8.8.8.8"], "numeric_host"),
    # A literal must answer itself.
    ("https://93.184.215.14/", ["127.0.0.1"], "odd_answer"),
    ("https://odd.example/", ["fe80::1%eth0"], "odd_answer"),
    # http: only with the tick, and only to private addresses.
    ("http://nas.thuis.lan/", ["192.168.1.20"], "plain_http"),
]


@pytest.mark.parametrize(("url", "resolved", "reason"), REFUSED_ADDRESSES)
def test_refused(url: str, resolved: list[str], reason: str) -> None:
    verdict = judge_address(url, resolved, OWN, allow_plain_http=False)
    assert (verdict.code, verdict.reason) == (REFUSED, reason)
    assert verdict.address == ""


@pytest.mark.parametrize(
    ("url", "resolved", "reason"),
    [
        ("https://127.0.0.1/", ["127.0.0.1"], "loopback"),
        ("http://169.254.169.254/", ["169.254.169.254"], "link_local"),
        ("http://paperless.example.com/", ["93.184.215.14"], "plain_http_public"),
        ("http://mixed.example/", ["192.168.1.20", "93.184.215.14"], "plain_http_public"),
    ],
)
def test_the_tick_never_opens_more_than_private_http(
    url: str, resolved: list[str], reason: str
) -> None:
    verdict = judge_address(url, resolved, OWN, allow_plain_http=True)
    assert (verdict.code, verdict.reason) == (REFUSED, reason)


@pytest.mark.parametrize(
    ("url", "resolved"),
    [
        ("http://nas.thuis.lan:8000/", ["192.168.1.20"]),
        ("http://paperless/", ["10.0.0.7"]),
        ("http://nas.tail1234.ts.net/", ["100.64.0.9"]),
        ("http://[fd12:3456::7]/", ["fd12:3456::7"]),
    ],
)
def test_plain_http_with_the_tick_on_the_own_network(url: str, resolved: list[str]) -> None:
    assert judge_address(url, resolved, OWN, allow_plain_http=True).allowed


def test_private_ranges_can_be_closed_by_the_server() -> None:
    verdict = judge_address("https://nas.thuis.lan/", ["192.168.1.20"], OWN, allow_private=False)
    assert (verdict.code, verdict.reason) == (REFUSED, "private")
    assert judge_address("https://x.example/", ["93.184.215.14"], OWN, allow_private=False).allowed


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("", "not_a_url"),
        ("paperless.thuis.lan", "scheme"),
        ("ftp://paperless.example.com/", "scheme"),
        ("file:///etc/passwd", "scheme"),
        ("gopher://127.0.0.1:6379/", "scheme"),
        ("https://user:pass@paperless.example.com/", "userinfo"),
        ("https://user@paperless.example.com/", "userinfo"),
        ("https://paperless.example.com@127.0.0.1/", "userinfo"),
        ("https://paperless.example.com:0/", "port"),
        ("https://paperless.example.com:99999/", "not_a_url"),
        ("https://paperless.example.com:abc/", "not_a_url"),
        ("https:///path", "host"),
        ("https://[fe80::1%25eth0]/", "host"),
        ("https://pa per.example.com/", "not_a_url"),
        ("https://paperless.example.com/\r\nX: y", "not_a_url"),
        ("https://päperless.example.com/", "not_a_url"),
        ("https://under_score-.example.com/", "host"),
        ("https://" + "a" * 64 + ".example.com/", "host"),
        ("https://x.example/" + "a" * 2100, "not_a_url"),
    ],
)
def test_invalid(url: str, reason: str) -> None:
    verdict = judge_address(url, ["93.184.215.14"], OWN)
    assert (verdict.code, verdict.reason) == (INVALID, reason)


def test_a_name_that_resolves_to_nothing_is_unreachable() -> None:
    verdict = judge_address("https://gone.example/", [], OWN)
    assert (verdict.code, verdict.reason) == (UNREACHABLE, "no_address")


# --- the own network (the AI of mode `local`) ---

PUBLIC = "93.184.215.14"
PUBLIC_SIX = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"


@pytest.mark.parametrize(
    ("url", "resolved", "dialled"),
    [
        ("http://ollama:11434/v1", ["172.18.0.9"], ["172.18.0.9"]),
        ("http://192.168.1.20:11434/v1", ["192.168.1.20"], ["192.168.1.20"]),
        ("https://nas.local/v1", ["fd12:3456::7", "10.0.0.7"], ["fd12:3456::7", "10.0.0.7"]),
        ("http://localhost:11434/v1", ["::1", "127.0.0.1"], ["::1", "127.0.0.1"]),
        ("http://nas/v1", ["::ffff:192.168.1.20"], ["::ffff:192.168.1.20"]),
        # A device at home with a public IPv6 address too: only the private one is dialled.
        ("http://nas/v1", [PUBLIC_SIX, "192.168.1.20"], ["192.168.1.20"]),
        ("http://nas/v1", ["fe80::1%eth0", "192.168.1.20"], ["192.168.1.20"]),
    ],
)
def test_own_network_pins_to_the_addresses_at_home(
    url: str, resolved: list[str], dialled: list[str]
) -> None:
    verdict = outbound.judge_own_network(url, resolved)
    assert verdict.allowed, verdict
    assert [verdict.address, *verdict.others] == dialled


@pytest.mark.parametrize(
    "resolved",
    [
        [PUBLIC],
        [PUBLIC_SIX],
        ["169.254.169.254"],
        ["fe80::1"],
        ["0.0.0.0"],  # noqa: S104 - refused here
        ["::"],
        ["224.0.0.1"],
        ["192.0.2.10"],
        # CGNAT: Tailscale's range, and that of internet providers (DECISIONS 2026-12-29).
        ["100.101.102.103"],
        ["::ffff:93.184.215.14"],
        # Forms that lead to an IPv4 address elsewhere, also when that one looks private.
        ["64:ff9b::a00:7"],
        ["2002:a00:7::1"],
        ["2001:0:4136:e378:8000:63bf:3fff:fdd2"],
        ["nonsense"],
    ],
)
def test_own_network_refuses_a_name_that_leads_elsewhere(resolved: list[str]) -> None:
    verdict = outbound.judge_own_network("http://ollama:11434/v1", resolved)
    assert (verdict.code, verdict.reason) == (REFUSED, "not_own_network")
    assert (verdict.address, verdict.others) == ("", ())


# Per literal address: may the AI of mode `local` be there?
OWN_NETWORK_LITERALS = {
    "127.0.0.1": True, "127.8.9.10": True, "::1": True, "10.0.0.7": True, "172.16.0.1": True,
    "172.31.255.254": True, "192.168.1.20": True, "fd12:3456::7": True, "fc00::1": True,
    "::ffff:192.168.1.20": True, "::ffff:127.0.0.1": True,
    "0.0.0.0": False, "0.1.2.3": False, "::": False, "198.18.0.1": False,  # noqa: S104
    "240.0.0.1": False, "255.255.255.255": False, "192.0.2.10": False, "192.0.0.8": False,
    "203.0.113.9": False, "2001:db8::1": False, "169.254.169.254": False, "fe80::1": False,
    "fec0::1": False, "224.0.0.1": False, "ff02::1": False, "100.64.0.1": False,
    "100.127.255.254": False, "8.8.8.8": False, "172.32.0.1": False, PUBLIC_SIX: False,
    "::ffff:8.8.8.8": False, "::ffff:0.0.0.0": False, "64:ff9b::a00:7": False,
    "2002:a00:7::1": False, "2001:0:4136:e378:8000:63bf:3fff:fdd2": False,
    "fd12::7%eth0": False,
}  # fmt: skip


@pytest.mark.parametrize(("literal", "allowed"), OWN_NETWORK_LITERALS.items())
def test_an_address_is_judged_the_same_when_saved_and_when_dialled(
    literal: str, allowed: bool
) -> None:
    """Else an address is saved and every letter fails, or a good one cannot be saved."""
    from apps.pipeline.settings_service import is_on_own_network

    host = f"[{literal}]" if ":" in literal else literal
    url = f"http://{host}:11434/v1"
    assert is_on_own_network(url) is allowed
    assert outbound.judge_own_network(url, [literal]).allowed is allowed


@pytest.mark.parametrize(
    ("host", "possible"),
    [("ollama", True), ("nas.lan", True), ("nas.local", True), ("host.docker.internal", True),
     ("box.tail1234.ts.net", True), ("ai.example.com", True), ("ollama2", True),
     ("134744072", False), ("0x7f000001", False), ("127.1", False), ("10.0.0.7.", False),
     ("", False)],
)  # fmt: skip
def test_a_name_may_be_saved_as_where_it_leads_is_judged_at_every_request(
    host: str, possible: bool
) -> None:
    assert outbound.may_be_on_own_network(host) is possible


@pytest.mark.parametrize(
    ("url", "valid"),
    [("http://nas:11434/v1", True), ("http://jan:geheim@nas:11434/v1", True),
     ("https://[fd12::7]:8443/v1", True), ("http://nas", True), ("http://127.1/v1", True),
     ("http://nas:0/v1", False), ("http://nas:99999/v1", False), ("http://nas:abc/v1", False),
     ("http://[v1.x]/v1", False), ("ftp://nas/v1", False), ("nas:11434", False), ("", False),
     ("http://[fd12::7%25eth0]/v1", False)],
)  # fmt: skip
def test_an_address_the_connection_cannot_use_is_known_when_it_is_saved(
    url: str, valid: bool
) -> None:
    """Judged as the transport takes the address apart. (`127.1` is a valid address that is
    refused as not on the own network: another message.)"""
    from apps.pipeline.own_network import is_usable

    assert is_usable(url) is valid


def test_an_integration_may_still_be_on_a_cgnat_address() -> None:
    assert judge_address("https://nas.ts.net/", ["100.101.102.103"], OWN).allowed


def test_own_network_without_an_answer_is_unreachable_not_refused() -> None:
    assert outbound.judge_own_network("http://ollama:11434/v1", []).code == UNREACHABLE


def test_an_integration_never_gets_a_second_address() -> None:
    verdict = judge_address("https://p.example/", ["10.0.0.7", "10.0.0.8"], OWN)
    assert (verdict.address, verdict.others) == ("10.0.0.7", ())


def test_the_default_ports_and_the_lower_case_host() -> None:
    https = judge_address("HTTPS://Paperless.Example.COM/api", ["93.184.215.14"], OWN)
    assert (https.scheme, https.host, https.port) == ("https", "paperless.example.com", 443)
    http = judge_address("http://nas.lan/", ["10.0.0.7"], OWN, allow_plain_http=True)
    assert http.port == 80


def test_judge_resolves_once_and_fails_closed_without_own_addresses() -> None:
    asked: list[tuple[str, int]] = []

    def resolver(host: str, port: int) -> list[str]:
        asked.append((host, port))
        return ["93.184.215.14"]

    verdict = outbound.judge("https://p.example:8443/", resolver=resolver, own=lambda: OWN)
    assert verdict.allowed
    assert asked == [("p.example", 8443)]
    unknown = outbound.judge("https://p.example/", resolver=resolver, own=lambda: None)
    assert (unknown.code, unknown.reason) == (REFUSED, "own_addresses_unknown")
    # A literal is never looked up.
    asked.clear()
    assert not outbound.judge("https://127.0.0.1/", resolver=resolver, own=lambda: OWN).allowed
    assert asked == []


def test_a_refused_verdict_makes_no_connection() -> None:
    refused = judge_address("https://127.0.0.1/", ["127.0.0.1"], OWN)
    answer = outbound.pinned_request(refused, "GET", "https://127.0.0.1/")
    assert answer.code == outbound.REFUSED_ADDRESS
    assert answer.status == 0


@pytest.mark.parametrize(
    "url",
    [
        "https://other.example/",
        "http://p.example/",
        "https://p.example:444/",
        "https://p.example:notaport/",
    ],
)
def test_the_request_must_be_for_the_judged_origin(url: str) -> None:
    verdict = judge_address("https://p.example/", ["93.184.215.14"], OWN)
    answer = outbound.pinned_request(verdict, "GET", url, backend=_NoNetwork())
    assert answer.code == outbound.REFUSED_ADDRESS


class _NoNetwork(httpcore.NetworkBackend):
    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore.NetworkStream:
        raise AssertionError("no connection may be made")


def test_the_backend_dials_only_the_judged_address() -> None:
    dialled: list[tuple[str, int]] = []

    class Recording(httpcore.NetworkBackend):
        def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: object = None,
        ) -> httpcore.NetworkStream:
            dialled.append((host, port))
            raise httpcore.ConnectError("stop here")

    backend = outbound.PinnedBackend(
        "p.example", 443, "93.184.215.14", deadline=time.monotonic() + 5, inner=Recording()
    )
    with pytest.raises(httpcore.ConnectError):
        backend.connect_tcp("p.example", 443)
    with pytest.raises(httpcore.ConnectError, match="not the judged origin"):
        backend.connect_tcp("127.0.0.1", 443)
    with pytest.raises(httpcore.ConnectError, match="not the judged origin"):
        backend.connect_tcp("p.example", 8443)
    with pytest.raises(httpcore.ConnectError):
        backend.connect_unix_socket("/run/brievie/api/api.sock")
    assert dialled == [("93.184.215.14", 443)]


def test_the_backend_tries_the_next_judged_address_only_without_a_connection() -> None:
    dialled: list[str] = []

    class FirstIsDown(httpcore.NetworkBackend):
        def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: object = None,
        ) -> httpcore.NetworkStream:
            dialled.append(host)
            if host == "::1":
                raise httpcore.ConnectError("refused")
            return httpcore.MockStream([])

    backend = outbound.PinnedBackend(
        "localhost",
        11434,
        "::1",
        deadline=time.monotonic() + 5,
        inner=FirstIsDown(),
        others=("127.0.0.1", "10.0.0.7"),
    )
    backend.connect_tcp("localhost", 11434)
    assert dialled == ["::1", "127.0.0.1"]
    assert backend.dialled == [("::1", 11434), ("127.0.0.1", 11434)]


def test_a_failed_connection_is_a_code_not_an_exception() -> None:
    class Down(httpcore.NetworkBackend):
        def connect_tcp(
            self,
            host: str,
            port: int,
            timeout: float | None = None,
            local_address: str | None = None,
            socket_options: object = None,
        ) -> httpcore.NetworkStream:
            raise httpcore.ConnectError("refused")

    verdict = judge_address("https://p.example/", ["93.184.215.14"], OWN)
    answer = outbound.pinned_request(verdict, "GET", "https://p.example/", backend=Down())
    assert answer.code == outbound.UNREACHABLE


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (200, ""),
        (202, ""),
        (204, ""),
        (301, "redirected"),
        (302, "redirected"),
        (307, "redirected"),
        (308, "redirected"),
        (400, "rejected"),
        (401, "unauthorized"),
        (403, "forbidden"),
        (404, "rejected"),
        (413, "too_large"),
        (429, "rate_limited"),
        (500, "server_error"),
        (503, "server_error"),
    ],
)
def test_failure_for_status(status: int, code: str) -> None:
    assert outbound.failure_for_status(status) == code


def test_the_tls_context_verifies_the_name() -> None:
    context = outbound.tls_context()
    assert context.check_hostname
    assert context.verify_mode.name == "CERT_REQUIRED"


def test_judge_address_table() -> None:
    """The review's case 1: the container itself, loopback, the metadata address and a name
    that would answer loopback on a second lookup never get a connection."""
    for url, resolved in (
        ("https://127.0.0.1:8443/", ["127.0.0.1"]),
        ("https://172.18.0.5/", ["172.18.0.5"]),
        ("https://brievie.thuis.lan/", ["fd00:18::5"]),
        ("http://169.254.169.254/latest/meta-data/", ["169.254.169.254"]),
    ):
        verdict = judge_address(url, resolved, OWN, allow_plain_http=True)
        assert verdict.code == REFUSED, url
        answer = outbound.pinned_request(verdict, "GET", url)
        assert (answer.code, answer.status) == (outbound.REFUSED_ADDRESS, 0), url
    # Rebinding: the name is looked up once; the call dials that answer, never a second one.
    answers = iter([["93.184.215.14"], ["127.0.0.1"]])
    verdict = outbound.judge(
        "https://rebind.example/", resolver=lambda host, port: next(answers), own=lambda: OWN
    )
    assert (verdict.allowed, verdict.address) == (True, "93.184.215.14")
    assert next(answers) == ["127.0.0.1"]  # the second answer was never asked for


def test_unknown_own_addresses_refuse_every_call_loudly(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Review of PR #127, M2: fail closed, with a code of its own and an error line, once
    per hour per process rather than once per attempt (re-review N5)."""
    monkeypatch.setattr(outbound, "_addresses_unknown_said", [])
    monkeypatch.setattr(
        outbound, "judge", lambda url, **kwargs: outbound._refused(outbound.ADDRESSES_UNKNOWN)
    )
    with caplog.at_level(logging.ERROR):
        answer = outbound.call("POST", "https://paperless.example.com/api/")
        again = outbound.call("POST", "https://paperless.example.com/api/")
    assert (answer.code, answer.status) == (outbound.ADDRESSES_UNKNOWN, 0)
    assert again.code == outbound.ADDRESSES_UNKNOWN
    assert caplog.text.count("/proc/net") == 1
    assert "paperless.example.com" not in caplog.text


def test_a_caller_never_sets_a_framing_header() -> None:
    """Re-review of PR #127, N4: Host, Content-Length, Connection, Transfer-Encoding, Expect,
    Upgrade and TE come only from the client, whatever a caller passes, in any case."""
    verdict = judge_address("https://p.example:8443/", ["93.184.215.14"], OWN)
    sent = outbound.request_headers(
        verdict,
        "POST",
        {
            "host": "evil.example",
            "Content-length": "0",
            "CONNECTION": "keep-alive",
            "Transfer-Encoding": "chunked",
            "expect": "100-continue",
            "Upgrade": "h2c",
            "te": "trailers",
            "X-Brievie-Signature": "t=1,v1=ab",
        },
        b"{}",
    )
    assert sent == {
        "X-Brievie-Signature": "t=1,v1=ab",
        "Host": "p.example:8443",
        "Content-Length": "2",
        "Connection": "close",
    }
