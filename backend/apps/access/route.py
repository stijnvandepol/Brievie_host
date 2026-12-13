"""Which way a request came, as Caddy says (S 5.6).

Caddy is the only judge of the route: it writes `X-Brievie-Route` and `X-Brievie-Peer-IP`
itself on every request it passes to the api, overwriting whatever a client sent. Django
believes them only when `BRIEVIE_BEHIND_CADDY` is true (compose sets it); without Caddy
(development) every request is private.

Private is only for a source in the home network or a VPN on private addresses
(`HOME_NETWORKS`, the same list as `@direct` in deploy/Caddyfile; security audit, finding 1),
and for Tailscale's CGNAT range (`VPN_NETWORKS`) only on the install's VPN name (`@vpn`;
security review of PR #142). Caddy marks every other source public itself; Django checks the
peer again, so a Caddy that says private for an internet address still gets the closed way.

Docker's own gateway is not home unless `BRIEVIE_TRUST_DOCKER_GATEWAY` (apps.access.gateways):
where Docker hides the visitor, every visitor, also one from a forwarded port, shows that
address. Caddy leaves it out of `@direct` and Django, with the same list from `entry`, too.
"""

import ipaddress
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest

from apps.access.gateways import contains, single_addresses
from apps.common.net import from_caddy

PRIVATE = "private"

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# The source addresses of the home network and a VPN on private addresses: RFC 1918, IPv4
# link-local, IPv6 unique local (Tailscale's fd7a:115c:a1e0::/48 too) and IPv6 link-local.
# Not loopback: a process on the server's own side is public (Caddy's @local). Written out,
# never Python's is_private (it counts documentation ranges such as 203.0.113.0/24 as
# private). tests/test_deploy_caddyfile.py keeps it equal to Caddy's.
HOME_NETWORKS: tuple[Network, ...] = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
)
# Tailscale's IPv4 addresses. ISPs use the same range for carrier-grade NAT, so it is home
# only for a request to BRIEVIE_VPN_HOSTNAME, and never while that is unset (Caddy's @vpn).
VPN_NETWORKS: tuple[Network, ...] = (ipaddress.IPv4Network("100.64.0.0/10"),)


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _in(address: str, networks: tuple[Network, ...]) -> bool:
    parsed = _address(address)
    return parsed is not None and any(parsed in network for network in networks)


def from_home_network(address: str) -> bool:
    """Whether `address` (one bare IP address, as Caddy writes the peer) is in the home
    network or a VPN on private addresses. Anything else, also an empty or malformed value,
    is not."""
    return _in(address, HOME_NETWORKS)


def from_docker_gateway(address: str) -> bool:
    """Whether `address` is the gateway of one of the container's networks and the owner has
    not said to trust it (`BRIEVIE_TRUST_DOCKER_GATEWAY`; then the list is empty)."""
    return contains(settings.BRIEVIE_DOCKER_GATEWAYS, address)


def is_docker_gateway(address: str) -> bool:
    """Whether `address` is one of the gateways that `entry` read (not the fail-closed list
    that stands for every address), and the owner has not said to trust it. The one that
    explains to the owner why home devices look like they are outside."""
    return contains(single_addresses(settings.BRIEVIE_DOCKER_GATEWAYS), address)


def _normal_host(value: str) -> str:
    try:
        host = urlsplit(f"//{value.strip()}").hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def _for_the_vpn_name(request: HttpRequest) -> bool:
    """Whether the request is for the install's own VPN name; never while it is unset."""
    name = _normal_host(str(settings.BRIEVIE_VPN_HOSTNAME))
    return bool(name) and _normal_host(str(request.META.get("HTTP_HOST", ""))) == name


def is_public_route(request: HttpRequest) -> bool:
    """True for your own tunnel and a trusted reverse proxy, and for any source outside the
    home network and the VPN. Behind Caddy, anything but exactly `private` from a home peer
    (or a Tailscale peer for the VPN name) counts as public: a request that reached the api
    without Caddy's mark gets the closed way, never the open one."""
    if not settings.BRIEVIE_BEHIND_CADDY:
        return False
    if not from_caddy(request):
        return True
    if request.META.get("HTTP_X_BRIEVIE_ROUTE") != PRIVATE:
        return True
    peer = str(request.META.get("HTTP_X_BRIEVIE_PEER_IP", ""))
    if from_docker_gateway(peer):
        return True
    if from_home_network(peer):
        return False
    return not (_in(peer, VPN_NETWORKS) and _for_the_vpn_name(request))


def peer_ip(request: HttpRequest) -> str:
    """The direct peer of the connection Caddy received (for the settings page only)."""
    if from_caddy(request):
        return str(request.META.get("HTTP_X_BRIEVIE_PEER_IP", "")).strip()
    return str(request.META.get("REMOTE_ADDR", "")).strip()


# The ways Caddy names in X-Brievie-Via (deploy/Caddyfile).
VIAS = ("home", "outside", "public_name", "proxy", "cloudflare", "unknown_proxy")


def via(request: HttpRequest) -> str:
    """Which way exactly, as Caddy says; empty without Caddy or for an unknown value."""
    if not from_caddy(request):
        return ""
    value = str(request.META.get("HTTP_X_BRIEVIE_VIA", "")).strip()
    return value if value in VIAS else ""
