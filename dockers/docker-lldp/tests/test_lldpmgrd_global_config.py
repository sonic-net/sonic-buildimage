import importlib.machinery
import importlib.util
import os
import sys
import tempfile
from unittest import TestCase, mock


# Mock the SONiC dependencies before loading lldpmgrd.
class _DaemonBase:
    def __init__(self, log_identifier):
        self.log_identifier = log_identifier

    def log_debug(self, msg):
        pass

    def log_info(self, msg):
        pass

    def log_warning(self, msg):
        pass

    def log_error(self, msg):
        pass


_daemon_base_mod = mock.MagicMock()
_daemon_base_mod.DaemonBase = _DaemonBase

_sonic_py_common = mock.MagicMock()
_sonic_py_common.daemon_base = _daemon_base_mod

_swsscommon = mock.MagicMock()

sys.modules["sonic_py_common"] = _sonic_py_common
sys.modules["sonic_py_common.daemon_base"] = _daemon_base_mod
sys.modules["sonic_py_common.interface"] = _sonic_py_common.interface
sys.modules["sonic_py_common.device_info"] = _sonic_py_common.device_info
sys.modules["swsscommon"] = _swsscommon
sys.modules["swsscommon.swsscommon"] = _swsscommon

_LLDPMGRD_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lldpmgrd")
_LOADER = importlib.machinery.SourceFileLoader("lldpmgrd", _LLDPMGRD_PATH)
_SPEC = importlib.util.spec_from_loader("lldpmgrd", _LOADER)
lldpmgrd = importlib.util.module_from_spec(_SPEC)
_LOADER.exec_module(lldpmgrd)


SYS_DESCR = "SONiC Software Version: SONiC.test - HwSku: test-sku"


def _table(entries):
    """Mock swsscommon.Table backed by {key: {field: value}}."""
    table = mock.MagicMock()
    table.getKeys.return_value = list(entries)
    table.get.side_effect = lambda key: (key in entries, list(entries.get(key, {}).items()))
    return table


class LldpmgrdTestCase(TestCase):
    def setUp(self):
        self.mgr = lldpmgrd.LldpManager("test")
        self.mgr.lldp_port_table = _table({})
        self.mgr.mgmt_table = _table({})
        self.mgr.intf_tables = {}
        self.run_cmd = mock.patch.object(lldpmgrd, "run_cmd", return_value=(0, "")).start()
        self.addCleanup(mock.patch.stopall)

    def cmds(self):
        return [call.args[1] for call in self.run_cmd.call_args_list]

    def write_lldpd_conf(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
        handle.write(text)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        mock.patch.object(lldpmgrd, "LLDPD_CONF_PATH", handle.name).start()


class TestLldpStatusFromCfg(LldpmgrdTestCase):
    def test_status_mapping(self):
        cases = [
            ({}, "rx-and-tx"),
            ({"enabled": "true"}, "rx-and-tx"),
            ({"enabled": "false"}, "disabled"),
            ({"enabled": "False", "mode": "RECEIVE"}, "disabled"),
            ({"mode": "RECEIVE"}, "rx-only"),
            ({"mode": "TRANSMIT"}, "tx-only"),
            ({"enabled": "true", "mode": "receive"}, "rx-only"),
            ({"mode": ""}, "rx-and-tx"),
        ]
        for cfg, expected in cases:
            self.assertEqual(self.mgr._lldp_status_from_cfg(cfg), expected, cfg)


class TestDefaultSysDescrCmd(LldpmgrdTestCase):
    def test_uses_description_from_lldpd_conf(self):
        self.write_lldpd_conf('configure lldp status rx-and-tx\n'
                              'configure system description "{}"\n'.format(SYS_DESCR))
        self.assertEqual(self.mgr.default_sys_descr_cmd(),
                         ["lldpcli", "configure", "system", "description", SYS_DESCR])

    def test_falls_back_to_unconfigure_without_description(self):
        self.write_lldpd_conf("configure lldp status rx-and-tx\n")
        self.assertEqual(self.mgr.default_sys_descr_cmd(),
                         ["lldpcli", "unconfigure", "system", "description"])

    def test_falls_back_to_unconfigure_when_file_missing(self):
        with mock.patch.object(lldpmgrd, "LLDPD_CONF_PATH", "/nonexistent/lldpd.conf"):
            self.assertEqual(self.mgr.default_sys_descr_cmd(),
                             ["lldpcli", "unconfigure", "system", "description"])


class TestGlobalSet(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        self.write_lldpd_conf('configure system description "{}"\n'.format(SYS_DESCR))
        self.mgr.reconcile_lldp_port_status = mock.MagicMock()
        self.mgr.update_mgmt_addr = mock.MagicMock()
        self.mgr.apply_mgmt_addr_interface = mock.MagicMock()
        self.mgr.lldp_get_mgmt_ip = mock.MagicMock(return_value="10.0.0.1")

    def set_global(self, fields):
        self.mgr.lldp_process_lldp_global_event("GLOBAL", "SET", list(fields.items()))

    def test_ignores_other_keys_and_empty_events(self):
        self.mgr.lldp_process_lldp_global_event("OTHER", "SET", [("hello_time", "20")])
        self.mgr.lldp_process_lldp_global_event("GLOBAL", "SET", [])
        self.mgr.lldp_process_lldp_global_event("GLOBAL", "BOGUS", [("hello_time", "20")])
        self.run_cmd.assert_not_called()

    def test_timers_and_defaults(self):
        self.set_global({"hello_time": "20", "multiplier": "3"})
        cmds = self.cmds()
        self.assertIn(["lldpcli", "configure", "lldp", "tx-interval", "20"], cmds)
        self.assertIn(["lldpcli", "configure", "lldp", "tx-hold", "3"], cmds)
        self.assertIn(["lldpcli", "configure", "lldp", "status", "rx-and-tx"], cmds)
        self.assertIn(["lldpcli", "configure", "lldp", "capabilities-advertisements"], cmds)
        self.assertIn(["lldpcli", "configure", "lldp", "management-addresses-advertisements"], cmds)

    def test_missing_timers_revert_to_defaults(self):
        self.set_global({"system_name": "x"})
        cmds = self.cmds()
        self.assertIn(["lldpcli", "configure", "lldp", "tx-interval", "30"], cmds)
        self.assertIn(["lldpcli", "configure", "lldp", "tx-hold", "4"], cmds)

    def test_system_name_overrides_hostname(self):
        self.mgr.hostname = "sonic-host"
        self.set_global({"system_name": "custom-name"})
        self.assertEqual(self.mgr.lldp_sys_name, "custom-name")
        self.assertIn(["lldpcli", "configure", "system", "hostname", "custom-name"], self.cmds())

    def test_removed_system_name_reverts_to_hostname(self):
        self.mgr.hostname = "sonic-host"
        self.mgr.lldp_sys_name = "custom-name"
        self.set_global({"hello_time": "30"})
        self.assertIsNone(self.mgr.lldp_sys_name)
        self.assertIn(["lldpcli", "configure", "system", "hostname", "sonic-host"], self.cmds())

    def test_removed_system_name_without_hostname_unconfigures(self):
        self.mgr.hostname = None
        self.mgr.lldp_sys_name = "custom-name"
        self.set_global({"hello_time": "30"})
        self.assertIn(["lldpcli", "unconfigure", "system", "hostname"], self.cmds())

    def test_system_description_set(self):
        self.set_global({"system_description": "my description"})
        self.assertIn(["lldpcli", "configure", "system", "description", "my description"], self.cmds())

    def test_removed_system_description_reverts_to_sonic_default(self):
        self.set_global({"hello_time": "30"})
        self.assertIn(["lldpcli", "configure", "system", "description", SYS_DESCR], self.cmds())

    def test_status_from_enabled_and_mode(self):
        self.set_global({"enabled": "false"})
        self.assertEqual(self.mgr.global_status, "disabled")
        self.assertIn(["lldpcli", "configure", "lldp", "status", "disabled"], self.cmds())

        self.run_cmd.reset_mock()
        self.set_global({"mode": "TRANSMIT"})
        self.assertEqual(self.mgr.global_status, "tx-only")
        self.assertIn(["lldpcli", "configure", "lldp", "status", "tx-only"], self.cmds())

    def test_suppress_tlvs(self):
        self.set_global({"supp_system_capabilities_tlv": "true", "supp_mgmt_address_tlv": "true"})
        cmds = self.cmds()
        self.assertTrue(self.mgr.supp_system_capabilities_tlv)
        self.assertTrue(self.mgr.supp_mgmt_address_tlv)
        self.assertIn(["lldpcli", "unconfigure", "lldp", "capabilities-advertisements"], cmds)
        self.assertIn(["lldpcli", "unconfigure", "lldp", "management-addresses-advertisements"], cmds)

    def test_unsuppressed_tlvs_are_advertised_again(self):
        self.mgr.supp_system_capabilities_tlv = True
        self.mgr.supp_mgmt_address_tlv = True
        self.set_global({"supp_system_capabilities_tlv": "false"})
        cmds = self.cmds()
        self.assertFalse(self.mgr.supp_system_capabilities_tlv)
        self.assertFalse(self.mgr.supp_mgmt_address_tlv)
        self.assertIn(["lldpcli", "configure", "lldp", "capabilities-advertisements"], cmds)
        self.assertIn(["lldpcli", "configure", "lldp", "management-addresses-advertisements"], cmds)

    def test_port_overrides_are_reapplied_after_global_status(self):
        self.set_global({"enabled": "false"})
        self.mgr.reconcile_lldp_port_status.assert_called_once_with()

    def test_failed_command_does_not_stop_the_others(self):
        self.run_cmd.side_effect = [(1, "boom")] + [(0, "")] * 20
        self.set_global({"hello_time": "20"})
        self.assertGreater(len(self.cmds()), 1)
        self.assertIn(["lldpcli", "configure", "lldp", "status", "rx-and-tx"], self.cmds())

    def test_mgmt_addr_interface_set(self):
        self.set_global({"mgmt_addr_interface": "Loopback0"})
        self.assertEqual(self.mgr.mgmt_addr_interface, "Loopback0")
        self.mgr.apply_mgmt_addr_interface.assert_called_once_with()
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_mgmt_addr_interface_unchanged_is_not_reapplied(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.set_global({"mgmt_addr_interface": "Loopback0"})
        self.mgr.apply_mgmt_addr_interface.assert_not_called()
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_removed_mgmt_addr_interface_reverts_to_management_ip(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.set_global({"hello_time": "30"})
        self.assertIsNone(self.mgr.mgmt_addr_interface)
        self.mgr.update_mgmt_addr.assert_called_once_with("10.0.0.1")
        self.mgr.apply_mgmt_addr_interface.assert_not_called()

    def test_mgmt_addr_interface_ignored_while_mgmt_tlv_is_suppressed(self):
        self.set_global({"supp_mgmt_address_tlv": "true", "mgmt_addr_interface": "Loopback0"})
        self.assertIsNone(self.mgr.mgmt_addr_interface)
        self.mgr.apply_mgmt_addr_interface.assert_not_called()
        self.mgr.update_mgmt_addr.assert_not_called()


class TestGlobalDelete(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        self.write_lldpd_conf('configure system description "{}"\n'.format(SYS_DESCR))
        self.mgr.reconcile_lldp_port_status = mock.MagicMock()
        self.mgr.update_mgmt_addr = mock.MagicMock()
        self.mgr.lldp_get_mgmt_ip = mock.MagicMock(return_value="10.0.0.1")
        self.mgr.hostname = "sonic-host"
        self.mgr.global_status = "disabled"
        self.mgr.lldp_sys_name = "custom-name"
        self.mgr.supp_system_capabilities_tlv = True
        self.mgr.supp_mgmt_address_tlv = True
        self.mgr.mgmt_addr_interface = "Loopback0"

    def test_delete_reverts_everything_to_defaults(self):
        self.mgr.lldp_process_lldp_global_event("GLOBAL", "DEL", [])
        cmds = self.cmds()
        for expected in (
            ["lldpcli", "configure", "lldp", "tx-interval", "30"],
            ["lldpcli", "configure", "lldp", "tx-hold", "4"],
            ["lldpcli", "configure", "lldp", "status", "rx-and-tx"],
            ["lldpcli", "configure", "lldp", "capabilities-advertisements"],
            ["lldpcli", "configure", "lldp", "management-addresses-advertisements"],
            ["lldpcli", "configure", "system", "description", SYS_DESCR],
            ["lldpcli", "configure", "system", "hostname", "sonic-host"],
        ):
            self.assertIn(expected, cmds)
        self.assertEqual(self.mgr.global_status, "rx-and-tx")
        self.assertIsNone(self.mgr.lldp_sys_name)
        self.assertFalse(self.mgr.supp_system_capabilities_tlv)
        self.assertFalse(self.mgr.supp_mgmt_address_tlv)
        self.assertIsNone(self.mgr.mgmt_addr_interface)

    def test_delete_restores_management_ip_and_port_overrides(self):
        self.mgr.lldp_process_lldp_global_event("GLOBAL", "DEL", [])
        self.mgr.update_mgmt_addr.assert_called_once_with("10.0.0.1")
        self.mgr.reconcile_lldp_port_status.assert_called_once_with()

    def test_delete_without_hostname_unconfigures_it(self):
        self.mgr.hostname = None
        self.mgr.lldp_process_lldp_global_event("GLOBAL", "DEL", [])
        self.assertIn(["lldpcli", "unconfigure", "system", "hostname"], self.cmds())


class TestLldpPortEvents(LldpmgrdTestCase):
    def test_set_pushes_status(self):
        self.mgr.lldp_process_lldp_port_event("Ethernet0", "SET", [("enabled", "false")])
        self.assertEqual(self.cmds(), [["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "disabled"]])

    def test_set_mode_implies_enabled(self):
        self.mgr.lldp_process_lldp_port_event("Ethernet0", "SET", [("mode", "RECEIVE")])
        self.assertEqual(self.cmds(), [["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "rx-only"]])

    def test_delete_inherits_global_status(self):
        self.mgr.global_status = "tx-only"
        self.mgr.lldp_process_lldp_port_event("Ethernet0", "DEL", None)
        self.assertEqual(self.cmds(), [["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "tx-only"]])

    def test_unknown_operation_and_empty_key_are_ignored(self):
        self.mgr.lldp_process_lldp_port_event("Ethernet0", "BOGUS", [])
        self.mgr.lldp_process_lldp_port_event("", "SET", [])
        self.run_cmd.assert_not_called()

    def test_failed_command_is_logged_not_raised(self):
        self.run_cmd.return_value = (1, "boom")
        self.mgr.lldp_process_lldp_port_event("Ethernet0", "SET", [("enabled", "false")])

    def test_reconcile_reapplies_every_port_override(self):
        self.mgr.lldp_port_table = _table({
            "Ethernet0": {"enabled": "false"},
            "Ethernet4": {"mode": "TRANSMIT"},
        })
        self.mgr.reconcile_lldp_port_status()
        self.assertCountEqual(self.cmds(), [
            ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "disabled"],
            ["lldpcli", "configure", "ports", "Ethernet4", "lldp", "status", "tx-only"],
        ])


class TestPendingPortConfig(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        mock.patch.object(lldpmgrd, "inband_prefix", return_value="Ethernet-IB").start()
        mock.patch.object(lldpmgrd, "recirc_prefix", return_value="Ethernet-Rec").start()
        mock.patch.object(lldpmgrd, "backplane_prefix", return_value="Ethernet-BP").start()

    def test_port_without_override_only_gets_portid_config(self):
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {"alias": "etp0", "description": "uplink"})
        self.assertEqual(self.mgr.pending_cmds["Ethernet0"]["cmds"], [
            ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "portidsubtype", "local", "etp0",
             "description", "uplink"]])

    def test_alias_falls_back_to_port_name(self):
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {})
        self.assertEqual(self.mgr.pending_cmds["Ethernet0"]["cmds"], [
            ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "portidsubtype", "local", "Ethernet0"]])

    def test_port_override_is_requeued_with_portid_config(self):
        self.mgr.lldp_port_table = _table({"Ethernet0": {"enabled": "false"}})
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {"alias": "etp0"})
        self.assertEqual(self.mgr.pending_cmds["Ethernet0"]["cmds"], [
            ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "portidsubtype", "local", "etp0"],
            ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "disabled"]])

    def test_special_ports_are_skipped(self):
        for name in ("Ethernet-IB0", "Ethernet-Rec0", "Ethernet-BP0"):
            self.mgr.generate_pending_lldp_config_cmd_for_port(name, {"alias": "x"})
        self.assertEqual(self.mgr.pending_cmds, {})


class TestProcessPendingCmds(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        self.mgr.is_port_up = mock.MagicMock(return_value=True)
        self.cmd_a = ["lldpcli", "a"]
        self.cmd_b = ["lldpcli", "b"]
        self.mgr.pending_cmds = {"Ethernet0": {"cmds": [self.cmd_a, self.cmd_b], "failed_count": 0}}

    def test_all_commands_run_and_entry_is_cleared(self):
        self.mgr.process_pending_cmds()
        self.assertEqual(self.cmds(), [self.cmd_a, self.cmd_b])
        self.assertEqual(self.mgr.pending_cmds, {})

    def test_port_down_keeps_entry(self):
        self.mgr.is_port_up.return_value = False
        self.mgr.process_pending_cmds()
        self.run_cmd.assert_not_called()
        self.assertIn("Ethernet0", self.mgr.pending_cmds)

    def test_failure_stops_the_port_and_is_retried(self):
        self.run_cmd.side_effect = [(1, "boom")]
        self.mgr.process_pending_cmds()
        self.assertEqual(self.cmds(), [self.cmd_a])
        self.assertEqual(self.mgr.pending_cmds["Ethernet0"]["failed_count"], 1)
        self.assertIn("failed_timestamp", self.mgr.pending_cmds["Ethernet0"])

    def test_failed_port_waits_for_retry_timeout(self):
        self.mgr.pending_cmds["Ethernet0"]["failed_timestamp"] = lldpmgrd.time.time()
        self.mgr.process_pending_cmds()
        self.run_cmd.assert_not_called()

    def test_retry_limit_drops_the_entry(self):
        self.mgr.pending_cmds["Ethernet0"]["failed_count"] = lldpmgrd.RETRY_LIMIT
        self.run_cmd.return_value = (1, "boom")
        self.mgr.process_pending_cmds()
        self.assertEqual(self.mgr.pending_cmds, {})


class TestManagementIp(LldpmgrdTestCase):
    def test_ipv4_is_preferred(self):
        self.mgr.mgmt_table = _table({"eth0|fc00::1/64": {}, "eth0|10.0.0.1/24": {}})
        self.assertEqual(self.mgr.lldp_get_mgmt_ip(), "10.0.0.1")

    def test_ipv6_when_no_ipv4(self):
        self.mgr.mgmt_table = _table({"eth0|fc00::1/64": {}})
        self.assertEqual(self.mgr.lldp_get_mgmt_ip(), "fc00::1")

    def test_none_when_nothing_usable(self):
        self.mgr.mgmt_table = _table({"eth0": {}, "eth0|not-an-ip": {}})
        self.assertEqual(self.mgr.lldp_get_mgmt_ip(), "None")

    def test_malformed_address_is_skipped(self):
        self.mgr.mgmt_table = _table({"eth0|1.2.3": {}, "eth0|10.0.0.1/24": {}})
        self.assertEqual(self.mgr.lldp_get_mgmt_ip(), "10.0.0.1")


class TestUpdateMgmtAddr(LldpmgrdTestCase):
    def _popen(self, returncode):
        proc = mock.MagicMock()
        proc.communicate.return_value = ("", "err")
        proc.returncode = returncode
        return mock.patch.object(lldpmgrd.subprocess, "Popen", return_value=proc)

    def test_set_address(self):
        with self._popen(0) as popen:
            self.mgr.update_mgmt_addr("10.0.0.1")
        self.assertEqual(popen.call_args.args[0],
                         ["lldpcli", "configure", "system", "ip", "management", "pattern", "10.0.0.1"])
        self.assertEqual(self.mgr.mgmt_ip, "10.0.0.1")

    def test_none_removes_the_pattern(self):
        self.mgr.mgmt_ip = "10.0.0.1"
        with self._popen(0) as popen:
            self.mgr.update_mgmt_addr("None")
        self.assertEqual(popen.call_args.args[0],
                         ["lldpcli", "unconfigure", "system", "ip", "management", "pattern"])
        self.assertEqual(self.mgr.mgmt_ip, "None")

    def test_failure_keeps_previous_address(self):
        self.mgr.mgmt_ip = "10.0.0.1"
        with self._popen(1):
            self.mgr.update_mgmt_addr("10.0.0.2")
        self.assertEqual(self.mgr.mgmt_ip, "10.0.0.1")


class TestMgmtAddrInterface(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        self.mgr.update_mgmt_addr = mock.MagicMock()

    def set_intf_tables(self, **tables):
        self.mgr.intf_tables = {name: _table(entries) for name, entries in tables.items()}

    def test_resolves_one_ipv4_and_one_global_ipv6(self):
        self.set_intf_tables(
            LOOPBACK_INTERFACE={
                "Loopback0": {}, "Loopback0|10.1.0.32/32": {}, "Loopback0|10.1.0.33/32": {},
                "Loopback0|fe80::1/64": {}, "Loopback0|fc00::1/128": {}, "Loopback1|10.9.9.9/32": {}})
        self.assertEqual(self.mgr.resolve_intf_ip("Loopback0"), ["10.1.0.32", "fc00::1"])

    def test_link_local_ipv6_is_the_fallback(self):
        self.set_intf_tables(INTERFACE={"Ethernet0|fe80::1/64": {}})
        self.assertEqual(self.mgr.resolve_intf_ip("Ethernet0"), ["fe80::1"])

    def test_scans_all_interface_tables(self):
        self.set_intf_tables(
            INTERFACE={"Ethernet0|10.0.0.1/31": {}},
            VLAN_INTERFACE={"Vlan100|192.168.0.1/24": {}},
            PORTCHANNEL_INTERFACE={"PortChannel1|10.2.0.1/31": {}})
        self.assertEqual(self.mgr.resolve_intf_ip("Vlan100"), ["192.168.0.1"])
        self.assertEqual(self.mgr.resolve_intf_ip("PortChannel1"), ["10.2.0.1"])

    def test_malformed_and_foreign_entries_are_skipped(self):
        self.set_intf_tables(INTERFACE={"Ethernet0|bogus": {}, "Ethernet0": {}, "Ethernet4|10.0.0.5/31": {}})
        self.assertEqual(self.mgr.resolve_intf_ip("Ethernet0"), [])

    def test_apply_advertises_resolved_ips(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.set_intf_tables(LOOPBACK_INTERFACE={"Loopback0|10.1.0.32/32": {}, "Loopback0|fc00::1/128": {}})
        self.mgr.apply_mgmt_addr_interface()
        self.mgr.update_mgmt_addr.assert_called_once_with("10.1.0.32,fc00::1")

    def test_apply_suppresses_the_tlv_when_interface_has_no_ip(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.set_intf_tables(LOOPBACK_INTERFACE={})
        self.mgr.apply_mgmt_addr_interface()
        self.mgr.update_mgmt_addr.assert_called_once_with("!*")

    def test_ip_change_on_override_interface_is_reapplied(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.mgr.apply_mgmt_addr_interface = mock.MagicMock()
        self.mgr.lldp_process_intf_ip_event("Loopback0|10.1.0.32/32", "SET")
        self.mgr.apply_mgmt_addr_interface.assert_called_once_with()

    def test_ip_change_on_other_interface_is_ignored(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.mgr.apply_mgmt_addr_interface = mock.MagicMock()
        self.mgr.lldp_process_intf_ip_event("Ethernet0|10.0.0.1/31", "SET")
        self.mgr.apply_mgmt_addr_interface.assert_not_called()

    def test_ip_change_without_override_is_ignored(self):
        self.mgr.mgmt_addr_interface = None
        self.mgr.apply_mgmt_addr_interface = mock.MagicMock()
        self.mgr.lldp_process_intf_ip_event("Loopback0|10.1.0.32/32", "SET")
        self.mgr.apply_mgmt_addr_interface.assert_not_called()


class TestMgmtInfoChange(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        self.mgr.update_mgmt_addr = mock.MagicMock()
        self.mgr.mgmt_ip = "10.0.0.1"

    def change(self, op, key):
        self.mgr.lldp_process_mgmt_info_change(op, {}, key)

    def test_unknown_operation_is_ignored(self):
        self.change("BOGUS", "eth0|10.0.0.2/24")
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_key_without_address_is_ignored(self):
        self.change("SET", "eth0")
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_malformed_address_is_ignored(self):
        self.change("SET", "eth0|not-an-ip")
        self.change("DEL", "eth0|not-an-ip")
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_new_ipv4_replaces_the_current_address(self):
        self.change("SET", "eth0|10.0.0.2/24")
        self.mgr.update_mgmt_addr.assert_called_once_with("10.0.0.2")

    def test_same_address_is_not_reapplied(self):
        self.change("SET", "eth0|10.0.0.1/24")
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_ipv6_does_not_replace_an_ipv4_address(self):
        self.change("SET", "eth0|fc00::1/64")
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_ipv6_is_used_when_there_is_no_ipv4(self):
        self.mgr.mgmt_ip = "None"
        self.change("SET", "eth0|fc00::1/64")
        self.mgr.update_mgmt_addr.assert_called_once_with("fc00::1")

    def test_ipv4_replaces_an_ipv6_address(self):
        self.mgr.mgmt_ip = "fc00::1"
        self.change("SET", "eth0|10.0.0.2/24")
        self.mgr.update_mgmt_addr.assert_called_once_with("10.0.0.2")

    def test_deleting_the_current_address_falls_back_to_the_remaining_one(self):
        self.mgr.lldp_get_mgmt_ip = mock.MagicMock(return_value="fc00::1")
        self.change("DEL", "eth0|10.0.0.1/24")
        self.mgr.update_mgmt_addr.assert_called_once_with("fc00::1")

    def test_deleting_another_address_keeps_the_current_one(self):
        self.change("DEL", "eth0|10.0.0.9/24")
        self.mgr.update_mgmt_addr.assert_not_called()

    def test_override_interface_takes_precedence(self):
        self.mgr.mgmt_addr_interface = "Loopback0"
        self.mgr.lldp_process_intf_ip_event = mock.MagicMock()
        self.change("SET", "eth0|10.0.0.2/24")
        self.mgr.update_mgmt_addr.assert_not_called()
        self.mgr.lldp_process_intf_ip_event.assert_called_once_with("eth0|10.0.0.2/24", "SET")


class TestDeviceTableEvent(LldpmgrdTestCase):
    def setUp(self):
        super().setUp()
        self.mgr.update_hostname = mock.MagicMock()

    def test_hostname_change_is_applied(self):
        self.mgr.hostname = "old"
        self.mgr.lldp_process_device_table_event("SET", {"hostname": "new"}, "localhost")
        self.mgr.update_hostname.assert_called_once_with("new")

    def test_chassis_hostname_is_preferred(self):
        self.mgr.lldp_process_device_table_event(
            "SET", {"hostname": "new", "chassis_hostname": "chassis"}, "localhost")
        self.mgr.update_hostname.assert_called_once_with("chassis")

    def test_hostname_change_keeps_the_system_name_override(self):
        self.mgr.hostname = "old"
        self.mgr.lldp_sys_name = "custom-name"
        self.mgr.lldp_process_device_table_event("SET", {"hostname": "new"}, "localhost")
        self.mgr.update_hostname.assert_not_called()
        self.assertEqual(self.mgr.hostname, "new")

    def test_unchanged_hostname_is_not_reapplied(self):
        self.mgr.hostname = "same"
        self.mgr.lldp_process_device_table_event("SET", {"hostname": "same"}, "localhost")
        self.mgr.update_hostname.assert_not_called()

    def test_other_keys_and_operations_are_ignored(self):
        self.mgr.lldp_process_device_table_event("SET", {"hostname": "new"}, "other")
        self.mgr.lldp_process_device_table_event("BOGUS", {"hostname": "new"}, "localhost")
        self.mgr.update_hostname.assert_not_called()
