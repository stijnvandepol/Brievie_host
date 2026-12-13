"""Docker's gateway addresses and whether they count as home (`apps.access.gateways`)."""

import ipaddress

import pytest

from apps.access import gateways


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: nothing here uses the database."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


HEADER = "Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n"


def route_line(destination: str, gateway: str, mask: str) -> str:
    return f"eth0\t{destination}\t{gateway}\t0001\t0\t0\t0\t{mask}\t0\t0\t0\n"


def test_the_default_gateway_and_the_first_address_of_a_network_are_gateways() -> None:
    table = (
        HEADER
        + route_line("00000000", "0100A8C0", "00000000")  # default via 192.168.0.1
        + route_line("000011AC", "00000000", "0000FFFF")  # 172.17.0.0/16
        + route_line("0000140A", "00000000", "0000FFFF")  # 10.20.0.0/16
    )
    found = {str(address) for address in gateways.ipv4_gateways(table)}
    assert found == {"192.168.0.1", "172.17.0.1", "10.20.0.1"}


def test_a_host_route_and_a_broken_line_are_no_gateway() -> None:
    table = (
        HEADER
        + route_line("0A00A8C0", "00000000", "FFFFFFFF")  # 192.168.0.10/32
        + "eth0\tZZZZ\t00000000\n"
        + "short\n"
    )
    assert gateways.ipv4_gateways(table) == set()
    assert gateways.ipv4_gateways("") == set()


def ipv6_line(destination: str, prefix: int, next_hop: str) -> str:
    source = "0" * 32
    return f"{destination} {prefix:02x} {source} 00 {next_hop} 00000100 1 0 00000003 eth0\n"


def test_ipv6_gateways_come_from_next_hops_and_connected_networks() -> None:
    zero = "0" * 32
    table = (
        ipv6_line(zero, 0, "fd000000000000000000000000000001")  # default via fd00::1
        + ipv6_line("fd010000000000000000000000000000", 64, zero)  # fd01::/64 connected
        + ipv6_line("fe800000000000000000000000000000", 64, zero)  # link-local: skipped
        + ipv6_line("00000000000000000000000000000001", 128, zero)  # loopback: skipped
    )
    found = {str(address) for address in gateways.ipv6_gateways(table)}
    assert found == {"fd00::1", "fd01::1"}
    assert gateways.ipv6_gateways("garbage\n") == set()


def test_gateways_are_written_as_one_address_ranges_in_a_stable_order() -> None:
    addresses = [
        ipaddress.ip_address("fd00::1"),
        ipaddress.ip_address("172.18.0.1"),
        ipaddress.ip_address("10.0.0.1"),
        ipaddress.ip_address("10.0.0.1"),
    ]
    assert gateways.as_ranges(addresses) == ["10.0.0.1/32", "172.18.0.1/32", "fd00::1/128"]


def test_the_owner_who_trusts_the_gateway_excludes_nothing() -> None:
    listed = ["172.18.0.1/32"]
    assert gateways.excluded_ranges(listed, trust=False) == listed
    assert gateways.excluded_ranges(listed, trust=True) == []


@pytest.mark.parametrize("value", ["true", "TRUE", " yes ", "1", "on", "ok", "y"])
def test_the_switch_is_read_as_the_settings_read_it(value: str) -> None:
    assert gateways.is_trusted(value) is True


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off", "maybe", "  "])
def test_anything_else_is_not_trust(value: str) -> None:
    assert gateways.is_trusted(value) is False


def test_caddy_always_gets_a_range() -> None:
    assert gateways.caddy_value([]) == gateways.NO_RANGE
    assert gateways.caddy_value(["172.18.0.1/32", "fd00::1/128"]) == "172.18.0.1/32 fd00::1/128"
    # The placeholder range is loopback, which is never home: it excludes nothing.
    assert ipaddress.ip_network(gateways.NO_RANGE).network_address.is_loopback


def test_the_list_is_parsed_strictly() -> None:
    assert gateways.parse_ranges("") == ()
    assert gateways.parse_ranges("172.18.0.1/32  fd00::1/128") == (
        ipaddress.ip_network("172.18.0.1/32"),
        ipaddress.ip_network("fd00::1/128"),
    )
    with pytest.raises(ValueError, match="IPv4 or IPv6 network"):
        gateways.parse_ranges("172.18.0.1/32 not-a-range")


@pytest.mark.parametrize(
    ("address", "expected"),
    [
        ("172.18.0.1", True),
        ("::ffff:172.18.0.1", True),
        ("fd00::1", True),
        ("172.18.0.2", False),
        ("192.168.1.30", False),
        ("", False),
        ("not an address", False),
    ],
)
def test_an_address_is_a_gateway_only_when_it_is_listed(address: str, expected: bool) -> None:
    listed = gateways.parse_ranges("172.18.0.1/32 fd00::1/128")
    assert gateways.contains(listed, address) is expected


def test_every_address_covers_both_families() -> None:
    every = gateways.parse_ranges(" ".join(gateways.EVERY_ADDRESS))
    for address in ("10.0.0.7", "203.0.113.9", "fd00::7", "2001:db8::1"):
        assert gateways.contains(every, address)


def test_settings_hold_the_list_unless_the_owner_trusts_the_gateway() -> None:
    listed = "172.18.0.1/32"
    assert [str(n) for n in gateways.excluded_from_environment("", listed)] == [listed]
    assert [str(n) for n in gateways.excluded_from_environment("false", listed)] == [listed]
    assert gateways.excluded_from_environment("true", listed) == ()
    assert gateways.excluded_from_environment("", "") == ()
    # A list that cannot be read stops the api (settings.py), also while trusted.
    with pytest.raises(ValueError, match="IPv4 or IPv6 network"):
        gateways.excluded_from_environment("", "172.18.0.1/32 nonsense")
    with pytest.raises(ValueError, match="IPv4 or IPv6 network"):
        gateways.excluded_from_environment("true", "nonsense")


def test_the_hidden_visitor_ranges_are_added_once_after_the_gateways() -> None:
    assert gateways.HIDDEN_VISITOR_RANGES == ("192.168.65.0/24", "10.0.2.0/24")
    assert gateways.with_hidden_ranges(["172.18.0.1/32"]) == [
        "172.18.0.1/32",
        "192.168.65.0/24",
        "10.0.2.0/24",
    ]
    assert gateways.with_hidden_ranges(["10.0.2.0/24"]) == ["10.0.2.0/24", "192.168.65.0/24"]
    ranges = gateways.parse_ranges(" ".join(gateways.with_hidden_ranges([])))
    for address in ("192.168.65.1", "192.168.65.254", "10.0.2.2", "10.0.2.100"):
        assert gateways.contains(ranges, address), address
    for address in ("192.168.1.30", "192.168.64.1", "10.0.3.2"):
        assert not gateways.contains(ranges, address), address


def test_only_a_range_that_names_something_counts_as_a_gateway_for_the_warning() -> None:
    every = gateways.parse_ranges("0.0.0.0/0 ::/0")
    assert gateways.known_ranges(every) == ()
    listed = gateways.parse_ranges("172.18.0.1/32 10.0.2.0/24")
    assert gateways.known_ranges(listed) == listed
