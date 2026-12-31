import pytest
import sys
import click
import os
sys.path.append('../cli/show/plugins/')
import show_dhcp_relay as show
import show.vlan as vlan
from swsscommon import swsscommon
from mock_config import COMMON_TEST_DATA, NEW_ADDED_TEST_DATA, MULTI_TEST_DATA
from parameterized import parameterized
from pyfakefs.fake_filesystem_unittest import patchfs
from unittest import mock
from click.testing import CliRunner

try:
    sys.path.insert(0, '../../../src/sonic-host-services/tests/common')
    from mock_configdb import MockConfigDb
    swsscommon.ConfigDBConnector = MockConfigDb
except KeyError:
    pass

expected_ipv6_table_with_header = """\
+-------------+----------------------+
|   Interface |   DHCP Relay Address |
+=============+======================+
|    Vlan1000 |         fc02:2000::1 |
|             |         fc02:2000::2 |
+-------------+----------------------+
"""

expected_ipv4_table_with_header = """\
+-------------+----------------------+
|   Interface |   DHCP Relay Address |
+=============+======================+
|    Vlan1000 |            192.0.0.1 |
|             |            192.0.0.2 |
+-------------+----------------------+
"""

expected_ipv4_table_with_enabled_dhcp_server_with_header = """\
+-------------+----------------------+
|   Interface |   DHCP Relay Address |
+=============+======================+
|    Vlan1000 |                  N/A |
+-------------+----------------------+
"""

expected_ipv6_table_without_header = """\
--------  ------------
Vlan1000  fc02:2000::1
          fc02:2000::2
--------  ------------
"""

expected_ipv6_table_multi_with_header = """\
+-------------+----------------------+
|   Interface |   DHCP Relay Address |
+=============+======================+
|    Vlan1000 |         fc02:2000::1 |
|             |         fc02:2000::2 |
+-------------+----------------------+
|    Vlan1001 |         fc02:2000::3 |
|             |         fc02:2000::4 |
+-------------+----------------------+
"""

expected_ipv4_table_multi_with_header = """\
+-------------+----------------------+
|   Interface |   DHCP Relay Address |
+=============+======================+
|    Vlan1000 |            192.0.0.1 |
|             |            192.0.0.2 |
+-------------+----------------------+
|    Vlan1001 |            192.0.0.3 |
|             |            192.0.0.4 |
+-------------+----------------------+
"""

expected_dhcpv4_table_multi_with_header = """\
+-------------+----------------------+--------------+--------------------+------------------+-----------------+----------------------+--------------------+-----------------+
|   Interface |   DHCP Relay Address |   Server Vrf |   Source Interface |   Link Selection |   VRF Selection |   Server ID Override |   Agent Relay Mode |   Max Hop Count |
+=============+======================+==============+====================+==================+=================+======================+====================+=================+
|    Vlan1000 |            192.0.0.1 |      default |        Ethernet112 |           enable |          enable |                  N/A |                N/A |             N/A |
|             |            192.0.0.2 |              |                    |                  |                 |                      |                    |                 |
+-------------+----------------------+--------------+--------------------+------------------+-----------------+----------------------+--------------------+-----------------+
|    Vlan1001 |            192.0.0.3 |          N/A |                N/A |              N/A |             N/A |                  N/A |            discard |               5 |
|             |            192.0.0.4 |              |                    |                  |                 |                      |                    |                 |
+-------------+----------------------+--------------+--------------------+------------------+-----------------+----------------------+--------------------+-----------------+
"""

DBCONFIG_PATH = '/var/run/redis/sonic-db/database_config.json'

IP_VER_TEST_PARAM_MAP = {
    "ipv4": {
        "entry": "dhcp_servers",
        "table": "VLAN"
    },
    "ipv4_dhcp": {
        "entry":  ["dhcpv4_servers", "server_vrf", "source_interface", "link_selection",
                   "vrf_selection", "server_id_override", "agent_relay_mode", "max_hop_count"],
        "table": "DHCPV4_RELAY"
    },
    "ipv6": {
        "entry": "dhcpv6_servers",
        "table": "DHCP_RELAY"
    }
}


def test_plugin_registration():
    cli = mock.MagicMock()
    show.register(cli)
    assert 'DHCP Helper Address' in dict(vlan.VlanBrief.COLUMNS)


@pytest.mark.parametrize("feature_table", [{}, {"dhcp_server": {"state": "disabled"}},
                                           {"dhcp_server": {"state": "enabled"}}, {"dhcp_server": {}}])
def test_dhcp_relay_column_output(feature_table):
    ctx = (
        ({'Vlan1001': {'dhcp_servers': ['192.0.0.1', '192.168.0.2']}}, {}, {}),
        MockDb({"FEATURE": feature_table, "DEVICE_METADATA": {"localhost": {"has_sonic_dhcpv4_relay": "False"}}}),
    )
    if "dhcp_server" in feature_table and "state" in feature_table["dhcp_server"] and \
       feature_table["dhcp_server"]["state"] == "enabled":
        assert show.get_dhcp_helper_address(ctx, 'Vlan1001') == 'N/A'
    else:
        assert show.get_dhcp_helper_address(ctx, 'Vlan1001') == '192.0.0.1\n192.168.0.2'


@pytest.mark.parametrize("metadata,table,field,expected", [
    ({}, "DHCPV4_RELAY", show.DHCPV4_TABLE_PARAMS, "192.0.2.10"),
    ({"has_sonic_dhcpv4_relay": "False"}, "VLAN", show.DHCPV4_SERVERS, "192.0.2.20"),
])
def test_ipv4_helper_show_respects_relay_default(metadata, table, field, expected):
    vlan = {"Vlan1000": {"dhcp_servers": ["192.0.2.20"]}}
    db = MockDb({
        "DEVICE_METADATA": {"localhost": metadata},
        "DHCPV4_RELAY": {"Vlan1000": {"dhcpv4_servers": ["192.0.2.10"]}},
    })
    with mock.patch.object(show, "config_db", db.cfgdb), \
         mock.patch.object(show, "get_dhcp_relay") as show_helpers:
        result = CliRunner().invoke(show.dhcp_relay_ipv4_destination, [])
        assert result.exit_code == 0, result.output
        show_helpers.assert_called_once_with(table, field, with_header=True)
    assert show.get_dhcp_helper_address(((vlan, {}, {}), db), "Vlan1000") == expected


@parameterized.expand(COMMON_TEST_DATA)
@patchfs
def test_show_dhcp_relay(test_name, test_data, fs):
    if not os.path.exists(DBCONFIG_PATH):
        fs.create_file(DBCONFIG_PATH)
    MockConfigDb.set_config_db(test_data["config_db"])
    config_db = MockConfigDb()
    ip_version = "ipv4" if "ipv4" in test_name else "ipv6"
    table = config_db.get_table(IP_VER_TEST_PARAM_MAP[ip_version]["table"])
    if test_name in ["ipv4_with_header", "ipv4_with_disabled_dhcp_server_with_header"]:
        result = show.get_dhcp_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"])
        expected_output = expected_ipv4_table_with_header
    elif test_name == "ipv6_with_header":
        result = show.get_dhcp_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"])
        expected_output = expected_ipv6_table_with_header
    elif test_name == "ipv6_without_header":
        result = show.get_data(table, "Vlan1000")
        expected_output = expected_ipv6_table_without_header
    elif test_name == "ipv4_with_enabled_dhcp_server_with_header":
        result = show.get_dhcp_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"], True)
        expected_output = expected_ipv4_table_with_enabled_dhcp_server_with_header
    assert result == expected_output


@parameterized.expand(NEW_ADDED_TEST_DATA)
@patchfs
def test_show_new_added_dhcp_relay(test_name, test_data, fs):
    if not os.path.exists(DBCONFIG_PATH):
        fs.create_file(DBCONFIG_PATH)
    MockConfigDb.set_config_db(test_data["config_db"])
    config_db = MockConfigDb()
    ip_version = test_name
    table = config_db.get_table(IP_VER_TEST_PARAM_MAP[ip_version]["table"])
    if ip_version == "ipv4":
        result = show.get_dhcp_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"])
        expected_output = expected_ipv4_table_with_header
        assert result == expected_output
    else:
        result = show.get_dhcp_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"])
        expected_output = expected_ipv6_table_with_header
        assert result == expected_output

        result = show.get_data(table, "Vlan1001")
        expected_output = ""
        assert result == expected_output


@parameterized.expand(MULTI_TEST_DATA)
@patchfs
def test_show_multi_dhcp_relay(test_name, test_data, fs):
    if not os.path.exists(DBCONFIG_PATH):
        fs.create_file(DBCONFIG_PATH)
    MockConfigDb.set_config_db(test_data["config_db"])
    config_db = MockConfigDb()
    ip_version = test_name
    table = config_db.get_table(IP_VER_TEST_PARAM_MAP[ip_version]["table"])

    if ip_version == "ipv4_dhcp":
        config_db.set_entry("DEVICE_METADATA", "localhost", {"has_sonic_dhcpv4_relay" : "True"})
        result = show.get_dhcpv4_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"])
    else:
        result = show.get_dhcp_relay_data_with_header(table, IP_VER_TEST_PARAM_MAP[ip_version]["entry"])
    if ip_version == "ipv4":
        expected_output = expected_ipv4_table_multi_with_header
    elif ip_version == "ipv4_dhcp":
        expected_output = expected_dhcpv4_table_multi_with_header
    else:
        expected_output = expected_ipv6_table_multi_with_header
    assert result == expected_output

def test_show_dhcp_relay_ipv4_counter_with_enabled_dhcp_server():
    with mock.patch.object(show, "is_dhcp_server_enabled", return_value=True), \
         mock.patch.object(swsscommon.ConfigDBConnector, "connect", return_value=None), \
         mock.patch.object(swsscommon.ConfigDBConnector, "get_table", return_value=None), \
         mock.patch.object(click, "echo", return_value=None) as mock_echo:
        show.ipv4_counters("TX", "Discover", "Vlan1000")
        expected_param = "Unsupport to check dhcp_relay ipv4 counter when dhcp_server feature is enabled"
        mock_echo.assert_called_once_with(expected_param)


@pytest.mark.parametrize("enable_dhcp_server", [True, False])
def test_is_dhcp_server_enabled(enable_dhcp_server):
    result = show.is_dhcp_server_enabled({"dhcp_server": {"state": "enabled" if enable_dhcp_server else "disabled"}})
    assert result == enable_dhcp_server


@pytest.mark.parametrize("command, sonic_dhcpv4_relay, args, expected_call", [
    (["ipv4", "helper"], False, [], ("VLAN", "dhcp_servers", True)),
    (["ipv4", "helper"], True, [], ("DHCPV4_RELAY", show.DHCPV4_TABLE_PARAMS, True)),
    (["ipv4", "helper"], False, ["--relay-type", "sonic"], ("DHCPV4_RELAY", show.DHCPV4_TABLE_PARAMS, True)),
    (["ipv4", "helper"], True, ["--relay-type", "legacy"], ("VLAN", "dhcp_servers", True)),
    (["ipv6", "destination"], False, [], ("DHCP_RELAY", "dhcpv6_servers", True)),
    (["ipv6", "destination"], False, ["--relay-type", "legacy"], ("VLAN", "dhcpv6_servers", True)),
])
def test_show_dhcp_relay_relay_type(command, sonic_dhcpv4_relay, args, expected_call):
    cli = show.dhcp_relay.commands[command[0]].commands[command[1]]
    with mock.patch.object(show, "check_sonic_dhcpv4_relay_flag", return_value=sonic_dhcpv4_relay), \
         mock.patch.object(show, "get_dhcp_relay") as mock_get_dhcp_relay:
        result = CliRunner().invoke(cli, args)
        assert result.exit_code == 0
        table_name, entry_name, with_header = expected_call
        mock_get_dhcp_relay.assert_called_once_with(table_name, entry_name, with_header=with_header)


def test_show_dhcprelay_helper_ipv6_relay_type():
    with mock.patch.object(show, "get_dhcp_relay") as mock_get_dhcp_relay:
        result = CliRunner().invoke(show.dhcp_relay_helper.commands["ipv6"], ["--relay-type", "legacy"])
        assert result.exit_code == 0
        mock_get_dhcp_relay.assert_called_once_with("VLAN", "dhcpv6_servers", with_header=False)

@pytest.mark.parametrize("table_name, entry_name, shown, hidden", [
    ("DHCP_RELAY", "dhcpv6_servers", "fc02:2000::1", "N/A"),
    ("VLAN", "dhcpv6_servers", "fc02:2000::1", "N/A"),
    ("VLAN", "dhcp_servers", "N/A", "192.0.0.1"),
    ("DHCPV4_RELAY", show.DHCPV4_TABLE_PARAMS, None, "192.0.0.1"),
])
def test_get_dhcp_relay_with_dhcp_server_enabled(table_name, entry_name, shown, hidden, capsys):
    # dhcp_server only takes over IPv4 relaying, so IPv6 servers stay visible for both relay types
    tables = {
        "FEATURE": {"dhcp_server": {"state": "enabled"}},
        "VLAN": {"Vlan1000": {"dhcp_servers": ["192.0.0.1"], "dhcpv6_servers": ["fc02:2000::1"]}},
        "DHCPV4_RELAY": {"Vlan1000": {"dhcpv4_servers": ["192.0.0.1"]}},
        "DHCP_RELAY": {"Vlan1000": {"dhcpv6_servers": ["fc02:2000::1"]}},
    }
    mock_config_db = mock.Mock()
    mock_config_db.get_table.side_effect = lambda table: tables.get(table, {})
    with mock.patch.object(show, "config_db", mock_config_db):
        show.get_dhcp_relay(table_name, entry_name, with_header=True)
    output = capsys.readouterr().out
    if shown:
        assert shown in output
    assert hidden not in output


class MockDb(object):
    class MockCfgDb(object):
        def __init__(self, mock_cfgdb):
            self.mock_cfgdb = mock_cfgdb

        def get_table(self, table_name):
            return self.mock_cfgdb.get(table_name, {})

        def get_entry(self, table_name, key):
            return self.get_table(table_name).get(key, {})

        def connect(self):
            pass

    def __init__(self, mock_cfgdb):
        self.cfgdb = self.MockCfgDb(mock_cfgdb)
