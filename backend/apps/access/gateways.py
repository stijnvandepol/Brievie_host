"""Docker's gateway addresses, and whether they count as home (`BRIEVIE_TRUST_DOCKER_GATEWAY`).

Pure: no Django import, so `apps.installer.entry` (which runs before Django), settings.py
and the tests need nothing but values.

Where Docker hides the visitor (Docker Desktop, rootless Docker, the userland proxy for a
connection from the host itself, IPv6 to an IPv4-only network), every visitor looks like the
gateway of the container's network, an address inside `172.16.0.0/12` or another private
range. That address is on the home list, so by itself every visitor would count as home,
including one that reached the server through a port forwarded from the internet. Brievie
therefore does not count it as home unless the owner says the machine forwards no such
port. `entry` reads the gateways once from the container's own route tables and hands the
same list to Caddy (`@direct`, deploy/Caddyfile) and to the api (`apps.access.route`).
"""

import ipaddress
from collections.abc import Iterable

Address = ipaddress.IPv4Address | ipaddress.IPv6Address
Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# Caddy's `not remote_ip` needs a range; this one matches nothing that can be home (loopback
# is never home), so it stands where no gateway is excluded.
NO_RANGE = "127.0.0.1/32"
# Every address: when the route tables cannot be read, nothing is home (fail closed).
EVERY_ADDRESS = ("0.0.0.0/0", "::/0")


# What django-environ reads as true (Env.BOOLEAN_TRUE_STRINGS): entry reads the switch the
# way settings.py does.
_TRUE = ("true", "on", "ok", "y", "yes", "1")


def is_true(value: str) -> bool:
    """Whether the text of a switch says on, as settings.py reads it."""
    return value.strip().lower() in _TRUE


def is_trusted(value: str) -> bool:
    """Whether the text of `BRIEVIE_TRUST_DOCKER_GATEWAY` says the gateway counts as home."""
    return is_true(value)


def _ipv4(hexadecimal: str) -> ipaddress.IPv4Address:
    # /proc/net/route writes addresses as little-endian hexadecimal.
    return ipaddress.IPv4Address(int.from_bytes(bytes.fromhex(hexadecimal), "little"))


def ipv4_gateways(route_table: str) -> set[ipaddress.IPv4Address]:
    """The gateways of /proc/net/route (`route_table` is its text): the default gateway, and
    the first address of every network the container is on (Docker's gateway), whatever the
    range. A host route (/32) has no gateway of its own."""
    found: set[ipaddress.IPv4Address] = set()
    for line in route_table.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        try:
            destination = _ipv4(fields[1])
            gateway = _ipv4(fields[2])
            mask = _ipv4(fields[7])
        except ValueError:
            continue
        if int(gateway):
            found.add(gateway)
        elif int(destination):
            network = ipaddress.IPv4Network(f"{destination}/{mask}", strict=False)
            if network.prefixlen < 32:
                found.add(network.network_address + 1)
    return found


def ipv6_gateways(route_table: str) -> set[ipaddress.IPv6Address]:
    """The same for /proc/net/ipv6_route: the next hop of a route, and the first address of
    every network the container is on. Loopback and link-local routes are skipped."""
    found: set[ipaddress.IPv6Address] = set()
    for line in route_table.splitlines():
        fields = line.split()
        if len(fields) < 5 or len(fields[0]) != 32 or len(fields[4]) != 32:
            continue
        try:
            destination = ipaddress.IPv6Address(int(fields[0], 16))
            prefix = int(fields[1], 16)
            next_hop = ipaddress.IPv6Address(int(fields[4], 16))
        except ValueError:
            continue
        if int(next_hop):
            if not next_hop.is_link_local:
                found.add(next_hop)
        elif int(destination) and prefix < 128:
            network = ipaddress.IPv6Network((destination, prefix), strict=False)
            first = network.network_address + 1
            if not (first.is_link_local or first.is_loopback or first.is_multicast):
                found.add(first)
    return found


def as_ranges(addresses: Iterable[Address]) -> list[str]:
    """Each address as a one-address range (`/32` or `/128`), in a stable order."""
    ordered = sorted(set(addresses), key=lambda address: (address.version, int(address)))
    return [f"{address}/{address.max_prefixlen}" for address in ordered]


def excluded_ranges(gateways: Iterable[str], *, trust: bool) -> list[str]:
    """The ranges that do not count as home: the gateways, or none when the owner trusts
    Docker's gateway."""
    return [] if trust else list(gateways)


def parse_ranges(value: str) -> tuple[Network, ...]:
    """The ranges of `value` (separated by spaces). A token that is no range raises
    ValueError: a list that cannot be read must stop the api, never pass as empty."""
    return tuple(ipaddress.ip_network(token, strict=False) for token in value.split())


def excluded_from_environment(trust: str, listed: str) -> tuple[Network, ...]:
    """The ranges settings.py holds: none while `trust` (the text of
    `BRIEVIE_TRUST_DOCKER_GATEWAY`) says the owner trusts the gateway, else the ranges of
    `listed` (`BRIEVIE_DOCKER_GATEWAYS`, which `entry` derives). A `listed` that is no list
    of ranges raises ValueError."""
    ranges = parse_ranges(listed)
    return () if is_trusted(trust) else ranges


def caddy_value(ranges: Iterable[str]) -> str:
    """The value of Caddy's `BRIEVIE_DOCKER_GATEWAYS`: the ranges, or one that matches no
    home address."""
    return " ".join(ranges) or NO_RANGE


# Where the visitor is hidden behind an address that is not a gateway of the container's own
# networks, the default ranges of the tools that do it (not read from the machine; the owner
# who really uses one of them as a home network sets BRIEVIE_TRUST_DOCKER_GATEWAY):
# - Docker Desktop's VM network, 192.168.65.0/24 (the VM's gateway is 192.168.65.1);
# - rootless Docker's slirp4netns, 10.0.2.0/24 (its gateway is 10.0.2.2).
HIDDEN_VISITOR_RANGES = ("192.168.65.0/24", "10.0.2.0/24")


def with_hidden_ranges(gateways: Iterable[str]) -> list[str]:
    """`gateways` and the default hidden-visitor ranges, once each."""
    return list(dict.fromkeys([*gateways, *HIDDEN_VISITOR_RANGES]))


def known_ranges(networks: Iterable[Network]) -> tuple[Network, ...]:
    """The ranges of `networks` that name a gateway or a hidden-visitor range. The
    fail-closed list (`EVERY_ADDRESS`, when the route tables could not be read) holds none
    (prefix 0), so it never passes for "the visitor is Docker's gateway"."""
    return tuple(network for network in networks if network.prefixlen > 0)


def contains(networks: Iterable[Network], address: str) -> bool:
    """Whether `address` (one bare IP address) is in one of `networks`; an IPv4-mapped IPv6
    address counts as its IPv4 address. Empty or malformed is not."""
    try:
        parsed = ipaddress.ip_address(address.strip())
    except ValueError:
        return False
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        parsed = parsed.ipv4_mapped
    return any(parsed.version == network.version and parsed in network for network in networks)


# What the kernel of a Docker Desktop VM calls itself (`uname -r` inside a container): the
# LinuxKit VM on a Mac or Windows, WSL 2 on Windows, OrbStack on a Mac. A Linux server or
# NAS runs its own kernel and is none of them.
DESKTOP_KERNELS = ("linuxkit", "microsoft-standard-wsl2", "orbstack")


def desktop_kernel(release: str) -> bool:
    """Whether the kernel release (`os.uname().release`) is that of a Docker Desktop VM."""
    lowered = release.lower()
    return any(name in lowered for name in DESKTOP_KERNELS)


def unreadable(networks: Iterable[Network]) -> bool:
    """Whether `networks` is the fail-closed list: the route tables could not be read."""
    return any(network.prefixlen == 0 for network in networks)
