import importlib.machinery
import importlib.util
import os
import sys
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


class TestHexBytesForLldpcli(TestCase):
    def test_contiguous(self):
        self.assertEqual(lldpmgrd.hex_bytes_for_lldpcli("009069"), "00,90,69")

    def test_separators(self):
        self.assertEqual(lldpmgrd.hex_bytes_for_lldpcli("00:90:69"), "00,90,69")
        self.assertEqual(lldpmgrd.hex_bytes_for_lldpcli("00-90 69"), "00,90,69")

    def test_invalid(self):
        self.assertIsNone(lldpmgrd.hex_bytes_for_lldpcli(""))
        self.assertIsNone(lldpmgrd.hex_bytes_for_lldpcli(None))
        self.assertIsNone(lldpmgrd.hex_bytes_for_lldpcli("abc"))
        self.assertIsNone(lldpmgrd.hex_bytes_for_lldpcli("zz"))


class TestBuildCustomTlvCliCommands(TestCase):
    CLEAR = ["lldpcli", "unconfigure", "lldp", "custom-tlv"]

    def test_clears_then_adds(self):
        cmds = lldpmgrd.build_custom_tlv_cli_commands([
            {"oui": "00:90:69", "oui_subtype": "1", "value": "aabb"},
            {"oui": "00:11:22", "oui_subtype": "2"},
        ])
        self.assertEqual(cmds[0], self.CLEAR)
        self.assertEqual(cmds[1], [
            "lldpcli", "configure", "lldp", "custom-tlv", "add",
            "oui", "00,90,69", "subtype", "1", "oui-info", "aa,bb"])
        self.assertEqual(cmds[2], [
            "lldpcli", "configure", "lldp", "custom-tlv", "add",
            "oui", "00,11,22", "subtype", "2"])

    def test_no_entries_only_clears(self):
        self.assertEqual(lldpmgrd.build_custom_tlv_cli_commands([]), [self.CLEAR])

    def test_skips_incomplete_entries(self):
        cmds = lldpmgrd.build_custom_tlv_cli_commands([
            {"oui": "00:90:69"},
            {"oui_subtype": "1"},
            {"oui": "bad", "oui_subtype": "1"},
        ])
        self.assertEqual(cmds, [self.CLEAR])

    def test_subtype_zero_is_kept(self):
        cmds = lldpmgrd.build_custom_tlv_cli_commands([{"oui": "00:90:69", "oui_subtype": "0"}])
        self.assertEqual(cmds[1][-2:], ["subtype", "0"])


def _table(entries):
    """Mock swsscommon.Table backed by {key: {field: value}}."""
    table = mock.MagicMock()
    table.getKeys.side_effect = lambda: list(entries)
    table.get.side_effect = lambda key: (key in entries, list(entries.get(key, {}).items()))
    return table


SITE = {"oui": "00:11:22", "oui_subtype": "1", "value": "aabb"}
RACK = {"oui": "00:11:22", "oui_subtype": "2"}
SLOT = {"oui": "00:11:22", "oui_subtype": "3"}


def _clear(port=None):
    ports = ["ports", port] if port else []
    return ["lldpcli", "unconfigure"] + ports + ["lldp", "custom-tlv"]


def _add(fields, port=None):
    return lldpmgrd.build_custom_tlv_cli_commands([fields], port)[1]


class TestCustomTlvNames(TestCase):
    def test_list_field(self):
        self.assertEqual(lldpmgrd.custom_tlv_names_from_cfg({"custom_tlv_names": "a,b"}), ["a", "b"])

    def test_list_field_with_config_db_suffix(self):
        self.assertEqual(lldpmgrd.custom_tlv_names_from_cfg({"custom_tlv_names@": "a,b"}), ["a", "b"])

    def test_absent_or_empty(self):
        self.assertEqual(lldpmgrd.custom_tlv_names_from_cfg({}), [])
        self.assertEqual(lldpmgrd.custom_tlv_names_from_cfg({"custom_tlv_names@": ""}), [])


class TestBuildPortCustomTlvCliCommands(TestCase):
    def test_commands_are_restricted_to_the_port(self):
        self.assertEqual(lldpmgrd.build_custom_tlv_cli_commands([RACK], "Ethernet0"), [
            ["lldpcli", "unconfigure", "ports", "Ethernet0", "lldp", "custom-tlv"],
            ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "custom-tlv", "add",
             "oui", "00,11,22", "subtype", "2"]])


class CustomTlvMgrTestCase(TestCase):
    def setUp(self):
        self.definitions = {"site": dict(SITE), "rack": dict(RACK), "slot": dict(SLOT)}
        self.glob = {}
        self.ports = {}
        self.mgr = lldpmgrd.LldpManager("test")
        self.mgr.lldp_custom_tlv_table = _table(self.definitions)
        self.mgr.lldp_global_table = _table(self.glob)
        self.mgr.lldp_port_table = _table(self.ports)
        self.app_ports = {"Ethernet0": {"alias": "etp0"}, "Ethernet4": {"alias": "etp4"}}
        self.mgr.app_port_table = _table(self.app_ports)
        for name in ("inband_prefix", "recirc_prefix", "backplane_prefix"):
            mock.patch.object(lldpmgrd, name, return_value="Ethernet-" + name).start()
        self.mgr.is_port_up = mock.MagicMock(return_value=True)
        self.run_cmd = mock.patch.object(lldpmgrd, "run_cmd", return_value=(0, "")).start()
        self.addCleanup(mock.patch.stopall)

    def select_global(self, names):
        self.glob["GLOBAL"] = {"custom_tlv_names": names}

    def select_port(self, port, names):
        self.ports[port] = {"custom_tlv_names": names}

    def apply(self):
        """Apply the configuration and return the custom TLV commands run."""
        self.run_cmd.reset_mock()
        self.mgr.apply_custom_tlv_config()
        self.mgr.process_pending_cmds()
        return [call.args[1] for call in self.run_cmd.call_args_list if "custom-tlv" in call.args[1]]

    def queued_tlv_cmds(self, port):
        return [cmd for cmd in self.mgr.pending_cmds[port]["cmds"] if "custom-tlv" in cmd]


class TestApplyCustomTlvConfig(CustomTlvMgrTestCase):
    def test_definitions_alone_are_not_advertised(self):
        self.assertEqual(self.apply(), [_clear()])

    def test_nothing_configured_leaves_lldpd_alone(self):
        self.definitions.clear()
        self.assertEqual(self.apply(), [])

    def test_global_selection_covers_every_port(self):
        self.select_global("site,rack")
        self.assertEqual(self.apply(), [_clear(), _add(RACK), _add(SITE)])

    def test_port_advertises_global_and_own_tlvs(self):
        self.select_global("site")
        self.select_port("Ethernet0", "rack")
        self.assertEqual(self.apply(), [
            _clear(), _add(SITE),
            _clear("Ethernet0"), _add(SITE, "Ethernet0"), _add(RACK, "Ethernet0")])

    def test_tlv_selected_globally_and_on_a_port_is_sent_once(self):
        self.select_global("site")
        self.select_port("Ethernet0", "site")
        self.assertEqual(self.apply(), [_clear(), _add(SITE)])

    def test_port_change_only_touches_that_port(self):
        self.select_global("site")
        self.select_port("Ethernet0", "rack")
        self.select_port("Ethernet4", "rack")
        self.apply()
        self.select_port("Ethernet0", "slot")
        self.assertEqual(self.apply(), [
            _clear("Ethernet0"), _add(SITE, "Ethernet0"), _add(SLOT, "Ethernet0")])

    def test_removed_port_selection_reverts_to_global(self):
        self.select_global("site")
        self.select_port("Ethernet0", "rack")
        self.apply()
        del self.ports["Ethernet0"]
        self.assertEqual(self.apply(), [_clear("Ethernet0"), _add(SITE, "Ethernet0")])

    def test_unchanged_config_runs_nothing(self):
        self.select_global("site")
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.assertEqual(self.apply(), [])

    def test_definition_change_is_reapplied(self):
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.definitions["rack"]["value"] = "cc"
        self.assertEqual(self.apply(), [
            _clear("Ethernet0"), _add(self.definitions["rack"], "Ethernet0")])

    def test_global_change_reapplies_port_tlvs(self):
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.select_global("site")
        self.assertEqual(self.apply(), [
            _clear(), _add(SITE),
            _clear("Ethernet0"), _add(SITE, "Ethernet0"), _add(RACK, "Ethernet0")])

    def test_all_entries_removed_clears_tlvs(self):
        self.select_global("site")
        self.apply()
        self.definitions.clear()
        self.glob.clear()
        self.assertEqual(self.apply(), [_clear()])

    def test_undefined_name_is_skipped(self):
        self.select_global("missing,site")
        with mock.patch.object(self.mgr, "log_warning") as log_warning:
            self.assertEqual(self.apply(), [_clear(), _add(SITE)])
        log_warning.assert_called_once()

    def test_command_failure_is_logged_and_does_not_stop(self):
        self.select_global("site")
        self.run_cmd.return_value = (1, "error")
        with mock.patch.object(self.mgr, "log_warning") as log_warning:
            self.assertEqual(len(self.apply()), 2)
        self.assertEqual(log_warning.call_count, 2)


class TestPortCustomTlvsAndPortState(CustomTlvMgrTestCase):
    def test_down_port_is_configured_when_it_comes_up(self):
        self.mgr.is_port_up.return_value = False
        self.select_port("Ethernet0", "rack")
        self.assertEqual(self.apply(), [_clear()])

        self.mgr.is_port_up.return_value = True
        self.assertEqual(self.apply(), [_clear("Ethernet0"), _add(RACK, "Ethernet0")])
        self.assertEqual(self.mgr.pending_cmds, {})

    def test_port_not_in_appl_db_waits_for_its_port_event(self):
        del self.app_ports["Ethernet0"]
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.assertEqual(self.mgr.pending_cmds, {})
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {})
        self.assertEqual(self.queued_tlv_cmds("Ethernet0"),
                         [_clear("Ethernet0"), _add(RACK, "Ethernet0")])

    def test_port_id_command_goes_first(self):
        # Only that command fails for a port lldpd does not know yet.
        self.mgr.is_port_up.return_value = False
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.assertEqual(self.mgr.pending_cmds["Ethernet0"]["cmds"][0],
                         ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "portidsubtype",
                          "local", "etp0"])

    def test_unknown_port_is_retried_without_touching_its_tlvs(self):
        self.run_cmd.side_effect = lambda mgr, cmd: (1 if "portidsubtype" in cmd else 0, "")
        self.select_port("Ethernet0", "rack")
        self.assertEqual(self.apply(), [_clear()])
        self.assertEqual(self.mgr.pending_cmds["Ethernet0"]["failed_count"], 1)

    def test_port_coming_up_again_gets_its_tlvs_again(self):
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {})
        self.assertEqual(self.queued_tlv_cmds("Ethernet0"),
                         [_clear("Ethernet0"), _add(RACK, "Ethernet0")])

    def test_selection_removed_while_down_is_cleared_when_up(self):
        self.select_port("Ethernet0", "rack")
        self.apply()
        self.mgr.is_port_up.return_value = False
        del self.ports["Ethernet0"]
        self.apply()
        self.mgr.lldp_process_port_table_event("Ethernet0", "SET", [("oper_status", "down")])
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {})
        self.assertEqual(self.queued_tlv_cmds("Ethernet0"), [_clear("Ethernet0")])

    def test_global_change_replaces_stale_pending_tlvs(self):
        self.mgr.is_port_up.return_value = False
        self.select_port("Ethernet0", "rack")
        self.apply()
        del self.ports["Ethernet0"]
        self.select_global("site")
        self.apply()
        self.assertEqual(self.queued_tlv_cmds("Ethernet0"), [])

    def test_port_without_own_tlvs_gets_no_tlv_commands(self):
        self.select_global("site")
        self.apply()
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {})
        self.assertEqual(self.queued_tlv_cmds("Ethernet0"), [])


class TestPortEntryWithoutStatus(CustomTlvMgrTestCase):
    """An LLDP_PORT entry holding only custom_tlv_names keeps the global status."""

    def test_event_inherits_global_status(self):
        self.mgr.global_status = "disabled"
        self.mgr.lldp_process_lldp_port_event("Ethernet0", "SET", [("custom_tlv_names", "rack")])
        self.run_cmd.assert_called_once_with(
            self.mgr, ["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "disabled"])

    def test_port_up_inherits_global_status(self):
        self.mgr.global_status = "rx-only"
        self.select_port("Ethernet0", "rack")
        self.mgr.generate_pending_lldp_config_cmd_for_port("Ethernet0", {})
        self.assertIn(["lldpcli", "configure", "ports", "Ethernet0", "lldp", "status", "rx-only"],
                      self.mgr.pending_cmds["Ethernet0"]["cmds"])
