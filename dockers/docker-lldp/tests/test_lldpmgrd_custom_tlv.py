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


class TestApplyCustomTlvConfig(TestCase):
    def _make_mgr(self, entries):
        mgr = lldpmgrd.LldpManager("test")
        table = mock.MagicMock()
        table.getKeys.return_value = list(entries)
        table.get.side_effect = lambda name: (name in entries, list(entries.get(name, {}).items()))
        mgr.lldp_custom_tlv_table = table
        return mgr

    def test_applies_every_entry(self):
        mgr = self._make_mgr({
            "b": {"oui": "00:11:22", "oui_subtype": "2"},
            "a": {"oui": "00:90:69", "oui_subtype": "1", "value": "aabb"},
        })
        with mock.patch.object(lldpmgrd, "run_cmd", return_value=(0, "")) as run_cmd:
            mgr.apply_custom_tlv_config()
        cmds = [call.args[1] for call in run_cmd.call_args_list]
        self.assertEqual(cmds, lldpmgrd.build_custom_tlv_cli_commands([
            {"oui": "00:90:69", "oui_subtype": "1", "value": "aabb"},
            {"oui": "00:11:22", "oui_subtype": "2"},
        ]))

    def test_all_entries_removed_clears_tlvs(self):
        mgr = self._make_mgr({})
        with mock.patch.object(lldpmgrd, "run_cmd", return_value=(0, "")) as run_cmd:
            mgr.apply_custom_tlv_config()
        run_cmd.assert_called_once_with(mgr, ["lldpcli", "unconfigure", "lldp", "custom-tlv"])

    def test_command_failure_is_logged_and_does_not_stop(self):
        mgr = self._make_mgr({"a": {"oui": "00:90:69", "oui_subtype": "1"}})
        with mock.patch.object(lldpmgrd, "run_cmd", return_value=(1, "error")) as run_cmd:
            with mock.patch.object(mgr, "log_warning") as log_warning:
                mgr.apply_custom_tlv_config()
        self.assertEqual(run_cmd.call_count, 2)
        self.assertEqual(log_warning.call_count, 2)
