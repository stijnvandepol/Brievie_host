"""Which way a request came, as Caddy says (S 5.6).

Caddy is the only judge of the route: it writes `X-Brievie-Route` and `X-Brievie-Peer-IP`
itself on every request it passes to the api, overwriting whatever a client sent. Django
believes them only when `BRIEVIE_BEHIND_CADDY` is true (compose sets it); without Caddy
(development) every request is private.

Private is only for a source in the home network or a VPN (`HOME_NETWORKS`, the same list as
`@direct` in deploy/Caddyfile; security audit, finding 1). Caddy marks every other source
public itself; Django checks the peer again, so a Caddy that says private for an internet
address still gets the closed way.
"""

import ipaddress

from django.conf import settings
from django.http import HttpRequest

from apps.common.net import from_caddy

PRIVATE = "private"

# The source addresses of the home network and a VPN: RFC 1918, IPv4 link-local, the CGNAT
# range Tailscale uses, IPv6 unique local (Tailscale's fd7a:115c:a1e0::/48 too) and IPv6
# link-local. Not loopback: a process on the server's own side is public (Caddy's @local).
# Written out, never Python's is_private (it counts documentation ranges such as
# 203.0.113.0/24 as private). tests/test_deploy_caddyfile.py keeps it equal to Caddy's.
HOME_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("169.254.0.0/16"),
    ipaddress.IPv4Network("100.64.0.0/10"),
    ipaddress.IPv6Network("fc00::/7"),
    ipaddress.IPv6Network("fe80::/10"),
)


def from_home_network(address: str) -> bool:
    """Whether `address` (one bare IP address, as Caddy writes the peer) is in the home
    network or a VPN. Anything else, also an empty or malformed value, is not."""
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return any(parsed in network for network in HOME_NETWORKS)


def is_public_route(request: HttpRequest) -> bool:
    """True for your own tunnel and a trusted reverse proxy, and for any source outside the
    home network and the VPN. Behind Caddy, anything but exactly `private` from a home peer
    counts as public: a request that reached the api without Caddy's mark gets the closed
    way, never the open one."""
    if not settings.BRIEVIE_BEHIND_CADDY:
        return False
    if not from_caddy(request):
        return True
    if request.META.get("HTTP_X_BRIEVIE_ROUTE") != PRIVATE:
        return True
    return not from_home_network(str(request.META.get("HTTP_X_BRIEVIE_PEER_IP", "")))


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
