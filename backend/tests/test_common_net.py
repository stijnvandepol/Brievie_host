import os
import socket

import pytest
from django.http import HttpRequest
from django.test import RequestFactory
from pytest_django import Settings

from apps.access.route import is_public_route, peer_ip, via
from apps.common import net as net_module
from apps.common.net import address_bucket, client_ip, valid_client_ip

REAL_CADDY_ADDRESSES = net_module.caddy_addresses

CADDY_PEERS = {"172.18.0.3", "172.18.0.5"}


@pytest.fixture(autouse=True)
def _caddy_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """Caddy is the peer of these requests (apps.common.net.from_caddy)."""
    from apps.common import net

    monkeypatch.setattr(net, "caddy_addresses", lambda **_kwargs: frozenset(CADDY_PEERS))


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: nothing here uses the database."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def request_from(remote_addr: str, forwarded: str | None = None) -> HttpRequest:
    if forwarded is None:
        return RequestFactory().get("/", REMOTE_ADDR=remote_addr)
    return RequestFactory().get("/", REMOTE_ADDR=remote_addr, HTTP_X_FORWARDED_FOR=forwarded)


def test_without_proxy_the_peer_address_counts(settings: Settings) -> None:
    settings.BRIEVIE_PROXY_COUNT = 0
    assert client_ip(request_from("203.0.113.5", "198.51.100.1")) == "203.0.113.5"


def test_behind_one_proxy_the_last_forwarded_entry_counts(settings: Settings) -> None:
    settings.BRIEVIE_PROXY_COUNT = 1
    # The client forged the first entry; Caddy appended the real one.
    assert client_ip(request_from("172.18.0.3", "1.2.3.4, 203.0.113.5")) == "203.0.113.5"


def test_behind_a_proxy_without_header_falls_back_to_the_peer(settings: Settings) -> None:
    settings.BRIEVIE_PROXY_COUNT = 1
    assert client_ip(request_from("172.18.0.3")) == "172.18.0.3"


@pytest.mark.parametrize(
    ("forwarded", "expected"),
    [
        ("192.0.2.7", "192.0.2.7"),
        ("2001:db8::1", "2001:db8::1"),
        ("unknown", None),
        ("1.2.3.4:80", None),
        ("fe80::1%eth0", None),
        ("", None),
    ],
)
def test_valid_client_ip_refuses_what_inet_cannot_hold(
    settings: Settings, forwarded: str, expected: str | None
) -> None:
    settings.BRIEVIE_PROXY_COUNT = 1
    # Without a usable header the peer counts; give it a value inet cannot hold either.
    request = RequestFactory().get("/", REMOTE_ADDR="", HTTP_X_FORWARDED_FOR=forwarded)
    assert valid_client_ip(request) == expected


def test_valid_client_ip_without_proxy_is_the_peer(settings: Settings) -> None:
    settings.BRIEVIE_PROXY_COUNT = 0
    assert valid_client_ip(request_from("203.0.113.5", "unknown")) == "203.0.113.5"


def test_behind_caddy_a_forged_header_is_never_the_address(settings: Settings) -> None:
    # Caddy replaces a client's X-Forwarded-For with the peer it sees (no trusted
    # proxies, tests/test_deploy_caddyfile.py); were it to append instead, the forged
    # entries would come first and still not count.
    settings.BRIEVIE_PROXY_COUNT = 1
    assert client_ip(request_from("172.18.0.3", "203.0.113.5")) == "203.0.113.5"
    forged = request_from("172.18.0.3", "10.0.0.1, 127.0.0.1, 203.0.113.5")
    assert client_ip(forged) == "203.0.113.5"


def test_behind_two_proxies_the_second_entry_from_the_right_counts(settings: Settings) -> None:
    # A NAS proxy or your own tunnel in front of Caddy: Caddy must trust exactly that
    # proxy (it then appends the proxy's address) and BRIEVIE_PROXY_COUNT must be 2.
    settings.BRIEVIE_PROXY_COUNT = 2
    request = request_from("172.18.0.3", "1.2.3.4, 203.0.113.5, 192.168.1.10")
    assert client_ip(request) == "203.0.113.5"


@pytest.mark.parametrize(
    ("address", "bucket"),
    [
        ("203.0.113.7", "203.0.113.7"),
        ("2001:db8:1:2:aaaa::1", "2001:db8:1:2::/64"),
        ("2001:db8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.7", "203.0.113.7"),
        ("unknown", "unknown"),
        (None, "unknown"),
    ],
)
def test_limits_count_an_ipv6_client_per_64(address: str | None, bucket: str) -> None:
    # Security review 2026-11-20: one host holds a whole /64 and could rotate per attempt.
    assert address_bucket(address) == bucket


# --- Behind Caddy: the address Caddy wrote itself (S 7.3) ----------------------------------


def caddy_request(
    *, remote_addr: str = "172.18.0.5", forwarded: str | None = None, **headers: str
) -> HttpRequest:
    meta = {f"HTTP_{name.upper().replace('-', '_')}": value for name, value in headers.items()}
    if forwarded is not None:
        meta["HTTP_X_FORWARDED_FOR"] = forwarded
    request = RequestFactory().get("/", REMOTE_ADDR=remote_addr)
    request.META.update(meta)
    return request


@pytest.mark.parametrize("behind_caddy", [True, False])
@pytest.mark.parametrize("proxy_count", [0, 1])
@pytest.mark.parametrize("with_caddy_header", [True, False])
def test_cf_connecting_ip_never_counts(
    settings: Settings, behind_caddy: bool, proxy_count: int, with_caddy_header: bool
) -> None:
    # Nobody reads CF-Connecting-IP: your own tunnel is trusted through BRIEVIE_TRUSTED_PROXIES.
    settings.BRIEVIE_BEHIND_CADDY = behind_caddy
    settings.BRIEVIE_PROXY_COUNT = proxy_count
    headers = {"CF-Connecting-IP": "203.0.113.66"}
    if with_caddy_header:
        headers["X-Brievie-Client-IP"] = "198.51.100.9"
    request = caddy_request(forwarded="192.0.2.44", **headers)
    assert client_ip(request) != "203.0.113.66"


def test_behind_caddy_the_caddy_header_counts(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_PROXY_COUNT = 1
    request = caddy_request(
        forwarded="10.9.9.9, 192.0.2.44", **{"X-Brievie-Client-IP": "198.51.100.9"}
    )
    assert client_ip(request) == "198.51.100.9"
    assert valid_client_ip(request) == "198.51.100.9"


def test_not_behind_caddy_the_caddy_header_is_ignored(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = False
    settings.BRIEVIE_PROXY_COUNT = 0
    request = caddy_request(remote_addr="203.0.113.5", **{"X-Brievie-Client-IP": "198.51.100.9"})
    assert client_ip(request) == "203.0.113.5"


def test_behind_caddy_without_header_falls_back_to_forwarded_for(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_PROXY_COUNT = 1
    assert client_ip(caddy_request(forwarded="1.2.3.4, 192.0.2.44")) == "192.0.2.44"
    # An empty header is no address either.
    request = caddy_request(forwarded="192.0.2.44", **{"X-Brievie-Client-IP": " "})
    assert client_ip(request) == "192.0.2.44"


def test_axes_and_throttles_use_the_new_address(settings: Settings) -> None:
    from django.utils.module_loading import import_string

    from apps.common.throttling import ClientAddressThrottle

    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_PROXY_COUNT = 1
    request = caddy_request(forwarded="192.0.2.44", **{"X-Brievie-Client-IP": "198.51.100.9"})
    axes_ip = import_string(settings.AXES_CLIENT_IP_CALLABLE)
    assert axes_ip(request) == "198.51.100.9"
    key = ClientAddressThrottle("pairing", "10/10m").get_cache_key(request)
    assert "198.51.100.9" in key
    assert "192.0.2.44" not in key


# --- Only Caddy's own requests count (security review of PR #53, point 2) ----------------


def test_a_request_that_bypasses_caddy_gets_the_closed_route_and_its_own_peer(
    settings: Settings,
) -> None:
    # A tunnel pointed at http://api:8000, or any container that reaches the api directly:
    # the headers it sends are its own, so none of them counts.
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_PROXY_COUNT = 1
    forged = caddy_request(
        remote_addr="172.18.0.9",
        forwarded="198.51.100.1",
        **{
            "X-Brievie-Client-IP": "198.51.100.2",
            "X-Brievie-Route": "private",
            "X-Brievie-Peer-IP": "198.51.100.3",
            "X-Brievie-Via": "home",
        },
    )
    assert client_ip(forged) == "172.18.0.9"
    assert is_public_route(forged) is True
    assert peer_ip(forged) == "172.18.0.9"
    assert via(forged) == ""


def test_caddy_that_does_not_resolve_is_nobody(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> object:
        raise OSError("no such host")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    monkeypatch.setattr(net_module, "_caddy", (-1000.0, frozenset()))
    settings.BRIEVIE_CADDY_HOST = "caddy"
    assert REAL_CADDY_ADDRESSES() == frozenset()
    # An empty answer is not kept: the next lookup tries again.
    assert net_module._caddy[1] == frozenset()


def test_caddy_addresses_resolve_its_name(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def resolve(host: str, *args: object, **kwargs: object) -> list[tuple[object, ...]]:
        assert host == "caddy"
        return [(2, 1, 6, "", ("172.18.0.5", 0)), (10, 1, 6, "", ("fd00::5", 0, 0, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(net_module, "_caddy", (-1000.0, frozenset()))
    settings.BRIEVIE_CADDY_HOST = "caddy"
    assert REAL_CADDY_ADDRESSES() == frozenset({"172.18.0.5", "fd00::5"})


def test_a_caddy_found_late_is_believed_without_waiting_for_the_cache(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The api starts before Caddy: a lookup then finds nothing; once Caddy exists, its first
    # request is believed (the lookup is repeated for an unknown peer).
    answers = [OSError("not yet"), [(2, 1, 6, "", ("172.18.0.6", 0))]]

    def resolve(*args: object, **kwargs: object) -> object:
        answer = answers.pop(0)
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(net_module, "_caddy", (-1000.0, frozenset()))
    monkeypatch.setattr(net_module, "caddy_addresses", REAL_CADDY_ADDRESSES)
    settings.BRIEVIE_CADDY_HOST = "caddy"
    settings.BRIEVIE_BEHIND_CADDY = True
    assert REAL_CADDY_ADDRESSES() == frozenset()
    request = caddy_request(remote_addr="172.18.0.6", **{"X-Brievie-Client-IP": "192.0.2.7"})
    assert client_ip(request) == "192.0.2.7"


# --- the two-container form (plan T6) -------------------------------------------------------
# The api listens only on a unix socket there; gunicorn gives REMOTE_ADDR "" for it. Caddy is
# the peer when the kernel says the socket's other end is Caddy's uid (SO_PEERCRED): no
# address to compare, and a stricter answer than one.

needs_peercred = pytest.mark.skipif(
    not hasattr(socket, "SO_PEERCRED"), reason="SO_PEERCRED is Linux's (CI)"
)


def over_unix_socket(route: str = "private") -> tuple[HttpRequest, socket.socket]:
    server, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    request = RequestFactory().get(
        "/",
        REMOTE_ADDR="",
        HTTP_X_BRIEVIE_ROUTE=route,
        HTTP_X_BRIEVIE_CLIENT_IP="203.0.113.9",
        HTTP_X_BRIEVIE_PEER_IP="192.168.1.30",
        HTTP_X_BRIEVIE_VIA="home",
    )
    request.META["gunicorn.socket"] = server
    return request, client


@needs_peercred
def test_over_the_apis_socket_caddys_uid_is_caddy(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_LAYOUT = "two"
    # This process plays Caddy: the kernel names its own uid as the peer of the pair.
    monkeypatch.setattr(net_module, "CADDY_UID", os.getuid())
    request, client = over_unix_socket()
    try:
        assert net_module.from_caddy(request)
        assert not is_public_route(request)
        assert client_ip(request) == "203.0.113.9"
        assert via(request) == "home"
    finally:
        client.close()
        request.META["gunicorn.socket"].close()


@needs_peercred
def test_over_the_apis_socket_another_uid_is_not_caddy(settings: Settings) -> None:
    # The test runs as no uid of the image's: the kernel names this process, not Caddy.
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_LAYOUT = "two"
    request, client = over_unix_socket()
    try:
        assert not net_module.from_caddy(request)
        assert is_public_route(request)
        assert client_ip(request) is None
    finally:
        client.close()
        request.META["gunicorn.socket"].close()


def test_a_unix_socket_counts_only_in_the_two_container_form(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_LAYOUT = "services"
    monkeypatch.setattr(net_module, "_peer_uid", lambda sock: net_module.CADDY_UID)
    request, client = over_unix_socket()
    try:
        assert not net_module.from_caddy(request)
        assert is_public_route(request)
    finally:
        client.close()
        request.META["gunicorn.socket"].close()


def test_without_a_socket_or_over_tcp_an_empty_peer_is_nobody(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_LAYOUT = "two"
    monkeypatch.setattr(net_module, "_peer_uid", lambda sock: net_module.CADDY_UID)
    request = RequestFactory().get("/", REMOTE_ADDR="", HTTP_X_BRIEVIE_ROUTE="private")
    assert not net_module.from_caddy(request)
    tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        request.META["gunicorn.socket"] = tcp
        assert not net_module.from_caddy(request)
        assert is_public_route(request)
    finally:
        tcp.close()


def test_a_peer_the_kernel_cannot_name_is_nobody(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_LAYOUT = "two"

    def unknown(sock: socket.socket) -> int | None:
        return None

    monkeypatch.setattr(net_module, "_peer_uid", unknown)
    request, client = over_unix_socket()
    try:
        assert not net_module.from_caddy(request)
    finally:
        client.close()
        request.META["gunicorn.socket"].close()


def test_caddys_uid_is_the_images() -> None:
    from apps.common import ids

    assert net_module.CADDY_UID == ids.CADDY
