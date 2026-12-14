"""The route a request came by, as Caddy marks it (S 5.6, 7.3)."""

import pytest
from django.http import HttpRequest
from django.test import RequestFactory
from pytest_django import Settings

from apps.access.gateways import parse_ranges
from apps.access.route import (
    HOME_NETWORKS,
    VPN_NETWORKS,
    from_home_network,
    is_public_route,
    peer_ip,
)

CADDY_PEERS = {"172.18.0.5"}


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


def request_with(**meta: str) -> HttpRequest:
    request = RequestFactory().get("/", REMOTE_ADDR="172.18.0.5")
    request.META.update(meta)
    return request


@pytest.mark.parametrize(("header", "public"), [("private", False), ("public", True)])
def test_behind_caddy_the_route_header_decides(
    settings: Settings, header: str, public: bool
) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    request = request_with(HTTP_X_BRIEVIE_ROUTE=header, HTTP_X_BRIEVIE_PEER_IP="192.168.1.30")
    assert is_public_route(request) is public


# The home network and a VPN on private addresses: the ranges deploy/Caddyfile calls home
# (@direct). Loopback is not among them: a process on the server's own side is public
# (@local). Tailscale's IPv4 range is CGNAT, which ISPs use too: home only for the VPN name
# (VPN_PEERS below).
HOME_PEERS = [
    "10.0.0.7",
    "10.255.255.254",
    "172.16.0.1",
    "172.18.0.1",  # Docker's bridge gateway: how a published port shows a client it proxies
    "172.31.255.254",
    "192.168.1.30",
    "169.254.10.20",
    "fd7a:115c:a1e0::1",  # Tailscale's IPv6
    "fd00::30",
    "fc00::1",
    "fe80::1",
    "::ffff:192.168.1.30",
]

# The internet and anything that is not home: also the documentation ranges, which Python's
# is_private calls private, and the neighbours of each home range.
OUTSIDE_PEERS = [
    "203.0.113.9",
    "198.51.100.1",
    "192.0.2.7",
    "8.8.8.8",
    "100.63.255.255",
    "100.64.0.1",  # CGNAT: not home by itself (VPN_PEERS)
    "100.128.0.0",
    "172.15.255.255",
    "172.32.0.0",
    "192.169.0.1",
    "11.0.0.1",
    "127.0.0.1",
    "127.0.0.2",
    "::1",
    "0.0.0.0",  # noqa: S104 (an address to judge, not one to bind)
    "255.255.255.255",
    "224.0.0.1",
    "2001:db8::1",
    "2a02:a440::1",
    "fec0::1",
    "::ffff:203.0.113.9",
    "",
    "not-an-address",
    "192.168.1.30, 203.0.113.9",
    " 192.168.1.30",
    "[fd00::30]",
]


@pytest.mark.parametrize("peer", HOME_PEERS)
def test_a_home_or_vpn_peer_is_a_home_network(peer: str) -> None:
    assert from_home_network(peer) is True


@pytest.mark.parametrize("peer", OUTSIDE_PEERS)
def test_any_other_peer_is_not(peer: str) -> None:
    assert from_home_network(peer) is False


def test_the_home_networks_are_exactly_these() -> None:
    # Equal to the @direct list in deploy/Caddyfile (tests/test_deploy_caddyfile.py).
    assert [str(network) for network in HOME_NETWORKS] == [
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    ]
    assert [str(network) for network in VPN_NETWORKS] == ["100.64.0.0/10"]


@pytest.mark.parametrize("peer", HOME_PEERS)
def test_private_from_a_home_or_vpn_peer_is_private(settings: Settings, peer: str) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP=peer)
    assert is_public_route(request) is False


@pytest.mark.parametrize("peer", OUTSIDE_PEERS)
def test_private_from_any_other_peer_is_public(settings: Settings, peer: str) -> None:
    # Security audit, finding 1: the route fails closed. Caddy marks a source outside the
    # home ranges public itself; should it ever say private for one (an older Caddyfile, a
    # mistake), Django still gives the closed way.
    settings.BRIEVIE_BEHIND_CADDY = True
    request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP=peer)
    assert is_public_route(request) is True


def test_private_without_a_peer_is_public(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    assert is_public_route(request_with(HTTP_X_BRIEVIE_ROUTE="private")) is True


def test_the_client_address_does_not_make_a_route_private(settings: Settings) -> None:
    # The peer is the source Caddy saw; X-Brievie-Client-IP may come from a trusted proxy.
    settings.BRIEVIE_BEHIND_CADDY = True
    request = request_with(
        HTTP_X_BRIEVIE_ROUTE="private",
        HTTP_X_BRIEVIE_PEER_IP="203.0.113.9",
        HTTP_X_BRIEVIE_CLIENT_IP="192.168.1.30",
    )
    assert is_public_route(request) is True


# Tailscale's IPv4 addresses (CGNAT, 100.64.0.0/10), which ISPs also hand out.
VPN_PEERS = ["100.64.0.1", "100.101.102.103", "100.127.255.254", "::ffff:100.101.102.103"]
VPN_NAME = "nas.tail1234.ts.net"


def vpn_request(peer: str, host: str) -> HttpRequest:
    return request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP=peer, HTTP_HOST=host)


@pytest.mark.parametrize("peer", VPN_PEERS)
@pytest.mark.parametrize("host", [VPN_NAME, f"{VPN_NAME}:8443", "NAS.tail1234.ts.net."])
def test_a_cgnat_peer_is_private_only_for_the_vpn_name(
    settings: Settings, peer: str, host: str
) -> None:
    # Security review of PR #142: 100.64.0.0/10 is also the CGNAT range of ISPs, so it is
    # home only where the install names its VPN (BRIEVIE_VPN_HOSTNAME) and for that name.
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_VPN_HOSTNAME = VPN_NAME
    assert is_public_route(vpn_request(peer, host)) is False


@pytest.mark.parametrize("peer", VPN_PEERS)
@pytest.mark.parametrize("host", ["192.168.1.20", "192.168.1.20:8443", "brievie.example.nl", ""])
def test_a_cgnat_peer_for_another_name_is_public(settings: Settings, peer: str, host: str) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_VPN_HOSTNAME = VPN_NAME
    assert is_public_route(vpn_request(peer, host)) is True


@pytest.mark.parametrize("peer", VPN_PEERS)
def test_a_cgnat_peer_without_a_vpn_name_is_public(settings: Settings, peer: str) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_VPN_HOSTNAME = ""
    assert is_public_route(vpn_request(peer, "192.168.1.20:8443")) is True
    assert is_public_route(vpn_request(peer, "")) is True


def test_the_vpn_name_does_not_make_an_internet_peer_private(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_VPN_HOSTNAME = VPN_NAME
    assert is_public_route(vpn_request("203.0.113.9", VPN_NAME)) is True


def test_without_caddy_the_peer_does_not_matter(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = False
    request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP="203.0.113.9")
    assert is_public_route(request) is False


@pytest.mark.parametrize("header", ["", "Private", "privat", "private, private", "anything"])
def test_missing_route_header_counts_as_public(settings: Settings, header: str) -> None:
    # Caddy always sets it; anything that is not exactly "private" is the closed way.
    settings.BRIEVIE_BEHIND_CADDY = True
    assert is_public_route(request_with()) is True
    assert is_public_route(request_with(HTTP_X_BRIEVIE_ROUTE=header)) is True


def test_route_header_ignored_when_not_behind_caddy(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = False
    assert is_public_route(request_with(HTTP_X_BRIEVIE_ROUTE="public")) is False
    assert is_public_route(request_with()) is False


def test_peer_ip_behind_caddy_is_caddys_peer(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    assert peer_ip(request_with(HTTP_X_BRIEVIE_PEER_IP="192.168.1.5")) == "192.168.1.5"
    assert peer_ip(request_with()) == ""


def test_peer_ip_without_caddy_is_the_remote_address(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = False
    assert peer_ip(request_with(HTTP_X_BRIEVIE_PEER_IP="192.168.1.5")) == "172.18.0.5"


# Docker's gateway (BRIEVIE_DOCKER_GATEWAYS, which entry derives and Caddy gets as well): home
# by its address, but not home where Docker hides the visitor, unless the owner says so.
GATEWAYS = parse_ranges("172.18.0.1/32 fd00::1/128")


@pytest.mark.parametrize("peer", ["172.18.0.1", "::ffff:172.18.0.1", "fd00::1"])
def test_private_from_docker_s_gateway_is_public(settings: Settings, peer: str) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_DOCKER_GATEWAYS = GATEWAYS
    request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP=peer)
    assert is_public_route(request) is True


@pytest.mark.parametrize("peer", ["172.18.0.2", "192.168.1.30", "10.0.0.7", "fd00::2"])
def test_another_home_peer_stays_home_when_the_gateway_is_listed(
    settings: Settings, peer: str
) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_DOCKER_GATEWAYS = GATEWAYS
    request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP=peer)
    assert is_public_route(request) is False


def test_the_gateway_counts_as_home_when_the_list_is_empty(settings: Settings) -> None:
    """`BRIEVIE_TRUST_DOCKER_GATEWAY=true`: the list is empty, the gateway is a home peer."""
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_DOCKER_GATEWAYS = ()
    request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP="172.18.0.1")
    assert is_public_route(request) is False


def test_a_gateway_on_the_vpn_range_is_public_too(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_VPN_HOSTNAME = VPN_NAME
    settings.BRIEVIE_DOCKER_GATEWAYS = parse_ranges("100.64.0.1/32")
    request = request_with(
        HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP="100.64.0.1", HTTP_HOST=VPN_NAME
    )
    assert is_public_route(request) is True


def test_when_the_gateways_could_not_be_read_nothing_is_home(settings: Settings) -> None:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_DOCKER_GATEWAYS = parse_ranges("0.0.0.0/0 ::/0")
    for peer in ("192.168.1.30", "10.0.0.7", "fd00::2"):
        request = request_with(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP=peer)
        assert is_public_route(request) is True, peer


@pytest.mark.parametrize("claim", ["private", "Private", "private, public", ""])
def test_django_rechecks_a_gateway_source_whatever_the_request_claims(
    settings: Settings, claim: str
) -> None:
    """Caddy marks the route itself, so this is the second wall: a gateway source is public
    even when the route header says private (a forged or older Caddy), and without Caddy's
    mark at all."""
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_DOCKER_GATEWAYS = parse_ranges("172.18.0.1/32 192.168.65.0/24 10.0.2.0/24")
    for peer in ("172.18.0.1", "192.168.65.1", "10.0.2.2"):
        request = request_with(HTTP_X_BRIEVIE_ROUTE=claim, HTTP_X_BRIEVIE_PEER_IP=peer)
        assert is_public_route(request) is True, peer
    # Not even Caddy's own marker: a request that did not come from Caddy is public.
    request = RequestFactory().get("/", REMOTE_ADDR="203.0.113.9")
    request.META.update(HTTP_X_BRIEVIE_ROUTE="private", HTTP_X_BRIEVIE_PEER_IP="192.168.1.30")
    assert is_public_route(request) is True
