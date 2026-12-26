from unittest.mock import Mock, call

import pytest

from dhcp_utilities.dhcprelayd.migrate_helpers import migrate_helpers


METADATA = "DEVICE_METADATA|localhost"
FLAG = "has_sonic_dhcpv4_relay"
VLAN = "VLAN|Vlan1000"
RELAY = "DHCPV4_RELAY|Vlan1000"
LEGACY_HELPERS = "dhcp_servers@"
NATIVE_HELPERS = "dhcpv4_servers@"


@pytest.mark.parametrize("flag", [None, "True"])
@pytest.mark.parametrize("helpers,field_count,updates", [
    ("192.0.2.10,192.0.2.11", 2, [call.hdel(VLAN, LEGACY_HELPERS)]),
    ("192.0.2.10,192.0.2.11", 1, [call.hset(VLAN, "NULL", "NULL"), call.hdel(VLAN, LEGACY_HELPERS)]),
    ("192.0.2.10,192.0.2.11,2001:db8::10", 2, [call.hset(VLAN, LEGACY_HELPERS, "2001:db8::10")]),
])
def test_migrate_saved_ipv4_helpers(flag, helpers, field_count, updates):
    client = Mock()
    pipe = Mock()
    client.hget.return_value = flag
    client.scan_iter.return_value = [VLAN]
    client.transaction.side_effect = lambda migrate, *keys: migrate(pipe)
    pipe.hget.side_effect = [flag, helpers, None]
    pipe.hlen.return_value = field_count

    migrate_helpers(client, "|")

    client.transaction.assert_called_once()
    assert client.transaction.call_args.args[1:] == (METADATA, VLAN, RELAY)
    writes = pipe.mock_calls[pipe.mock_calls.index(call.multi()) + 1:]
    assert writes == [call.hset(RELAY, NATIVE_HELPERS, "192.0.2.10,192.0.2.11"), *updates]
    client.hsetnx.assert_called_once_with(METADATA, FLAG, "True")


def test_keep_legacy_helpers_when_explicitly_disabled():
    client = Mock()
    client.hget.return_value = "False"

    migrate_helpers(client, "|")

    assert client.mock_calls == [call.hget(METADATA, FLAG)]


def test_keep_an_existing_native_helper_list():
    client = Mock()
    pipe = Mock()
    client.hget.return_value = "True"
    client.scan_iter.return_value = [VLAN]
    client.transaction.side_effect = lambda migrate, *keys: migrate(pipe)
    pipe.hget.side_effect = ["True", "192.0.2.10", "198.51.100.10"]
    pipe.hlen.return_value = 2

    migrate_helpers(client, "|")

    pipe.hset.assert_not_called()
    pipe.hdel.assert_called_once_with(VLAN, LEGACY_HELPERS)


def test_do_not_copy_again_after_legacy_helpers_are_removed():
    client = Mock()
    pipe = Mock()
    client.hget.return_value = "True"
    client.scan_iter.return_value = [VLAN]
    client.transaction.side_effect = lambda migrate, *keys: migrate(pipe)
    pipe.hget.side_effect = ["True", None]

    migrate_helpers(client, "|")

    pipe.multi.assert_not_called()
    pipe.hset.assert_not_called()
