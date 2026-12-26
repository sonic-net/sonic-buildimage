from unittest.mock import MagicMock, patch

import os
from bgpcfgd.directory import Directory
from bgpcfgd.template import TemplateFabric
from copy import deepcopy
from . import swsscommon_test
from swsscommon import swsscommon

import sys
sys.modules["swsscommon"] = swsscommon_test

from bgpcfgd.managers_setsrc import ZebraSetSrc

TEMPLATE_PATH = os.path.abspath('../../dockers/docker-fpm-frr/frr')

def constructor():
    cfg_mgr = MagicMock()
    common_objs = {
        'directory': Directory(),
        'cfg_mgr':   cfg_mgr,
        'tf':        TemplateFabric(TEMPLATE_PATH),
        'constants': {},
        'state_db_conn': MagicMock(),
    }

    state_table = MagicMock()
    state_table.getKeys.return_value = []
    with patch('bgpcfgd.managers_setsrc.swsscommon.Table', return_value=state_table):
        m = ZebraSetSrc(common_objs, "STATE_DB", swsscommon.STATE_INTERFACE_TABLE_NAME)
    assert m.lo_ipv4 == None
    assert m.lo_ipv6 == None

    return m

@patch('bgpcfgd.managers_setsrc.log_info')
def test_set_handler(mocked_log_info):
    m = constructor()
    res = m.set_handler("Loopback0|10.1.0.32/32", {"state": "ok"})
    assert res, "Returns always True"
    mocked_log_info.assert_called_with("The 'set src' configuration with Loopback0 ip '10.1.0.32' has been scheduled to be added")

@patch('bgpcfgd.managers_setsrc.log_err')
def test_set_handler_no_slash(mocked_log_err):
    m = constructor()
    res = m.set_handler("Loopback0|10.1.0.32", {"state": "ok"})
    assert res, "Returns always True"
    mocked_log_err.assert_called_with("Wrong Loopback0 ip prefix: '10.1.0.32'")

@patch('bgpcfgd.managers_setsrc.log_info')
def test_set_handler_ipv6(mocked_log_info):
    m = constructor()
    res = m.set_handler("Loopback0|FC00:1::32/128", {"state": "ok"})
    assert res, "Returns always True"
    mocked_log_info.assert_called_with("The 'set src' configuration with Loopback0 ip 'FC00:1::32' has been scheduled to be added")

@patch('bgpcfgd.managers_setsrc.log_err')
def test_set_handler_invalid_ip(mocked_log_err):
    m = constructor()
    res = m.set_handler("Loopback0|invalid/ip", {"state": "ok"})
    assert res, "Returns always True"
    mocked_log_err.assert_called_with("Got ambiguous ip address 'invalid'")

@patch('bgpcfgd.managers_setsrc.log_info')
def test_del_handler_ipv4(mocked_log_info):
    m = constructor()
    del_key = "Loopback0|10.1.0.32/32"
    m.set_handler(del_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    assert m.del_handler(del_key)
    assert m.lo_ipv4 is None
    unset_config = m.cfg_mgr.push.call_args[0][0]
    assert "no ip protocol bgp route-map RM_SET_SRC" in unset_config
    assert "no route-map RM_SET_SRC permit 10" in unset_config
    mocked_log_info.assert_called_with("The 'set src' configuration with Loopback0 ip '10.1.0.32' has been scheduled to be removed")

@patch('bgpcfgd.managers_setsrc.log_info')
def test_del_handler_ipv6(mocked_log_info):
    m = constructor()
    del_key = "Loopback0|FC00:1::32/128"
    m.set_handler(del_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    assert m.del_handler(del_key)
    assert m.lo_ipv6 is None
    unset_config = m.cfg_mgr.push.call_args[0][0]
    assert "no ipv6 protocol bgp route-map RM_SET_SRC6" in unset_config
    assert "no route-map RM_SET_SRC6 permit 10" in unset_config
    mocked_log_info.assert_called_with("The 'set src' configuration with Loopback0 ip 'FC00:1::32' has been scheduled to be removed")

def test_del_handler_ignores_non_selected_address():
    m = constructor()
    selected_key = "Loopback0|10.1.0.32/32"
    other_key = "Loopback0|10.1.0.33/32"
    m.set_handler(selected_key, {"state": "ok"})
    m.directory.put(m.db_name, m.table_name, other_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    assert m.del_handler(other_key)
    assert m.lo_ipv4 == "10.1.0.32"
    m.cfg_mgr.push.assert_not_called()
    m.state_interface_table.getKeys.assert_not_called()


def test_del_handler_keeps_source_when_same_address_has_another_prefix():
    m = constructor()
    selected_key = "Loopback0|10.1.0.32/32"
    other_key = "Loopback0|10.1.0.32/24"
    m.set_handler(selected_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    m.state_interface_table.getKeys.return_value = [other_key]
    m.state_interface_table.get.return_value = (True, [("state", "ok")])

    assert m.del_handler(selected_key)
    assert m.lo_ipv4 == "10.1.0.32"
    m.cfg_mgr.push.assert_not_called()

@patch('bgpcfgd.managers_setsrc.log_info')
def test_del_handler_reconciles_unknown_selection_without_replacement(mocked_log_info):
    m = constructor()
    del_key = "Loopback0|10.1.0.32/32"
    assert m.del_handler(del_key)

    assert m.lo_ipv4 is None
    unset_config = m.cfg_mgr.push.call_args[0][0]
    assert "no ip protocol bgp route-map RM_SET_SRC" in unset_config
    assert "no route-map RM_SET_SRC permit 10" in unset_config
    mocked_log_info.assert_called_with("The 'set src' configuration with Loopback0 ip '10.1.0.32' has been scheduled to be removed")

@patch('bgpcfgd.managers_setsrc.log_info')
def test_del_handler_reconciles_unknown_selection_with_replacement(mocked_log_info):
    m = constructor()
    del_key = "Loopback0|10.1.0.32/32"
    replacement_key = "Loopback0|10.1.0.33/32"
    m.state_interface_table.getKeys.return_value = [replacement_key]
    m.state_interface_table.get.return_value = (True, [("state", "ok")])

    assert m.del_handler(del_key)

    assert m.lo_ipv4 == "10.1.0.33"
    replacement_config = m.cfg_mgr.push.call_args[0][0]
    assert "route-map RM_SET_SRC permit 10" in replacement_config
    assert "set src 10.1.0.33" in replacement_config
    mocked_log_info.assert_called_with("The 'set src' configuration has been scheduled to be updated from Loopback0 ip '10.1.0.32' to '10.1.0.33'")

@patch('bgpcfgd.managers_setsrc.log_warn')
def test_del_handler_falls_back_to_directory_on_state_db_failure(mocked_log_warn):
    m = constructor()
    selected_key = "Loopback0|10.1.0.32/32"
    replacement_key = "Loopback0|10.1.0.33/32"
    m.set_handler(selected_key, {"state": "ok"})
    m.directory.put(m.db_name, m.table_name, replacement_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    m.state_interface_table.getKeys.side_effect = RuntimeError("STATE_DB unavailable")
    assert m.del_handler(selected_key)

    assert m.lo_ipv4 == "10.1.0.33"
    replacement_config = m.cfg_mgr.push.call_args[0][0]
    assert "route-map RM_SET_SRC permit 10" in replacement_config
    assert "set src 10.1.0.33" in replacement_config
    mocked_log_warn.assert_called_with(
        "Failed to read Loopback0 addresses from STATE_DB, using Directory cache: STATE_DB unavailable"
    )

@patch('bgpcfgd.managers_setsrc.log_warn')
def test_del_handler_clears_selection_on_state_db_failure_without_replacement(mocked_log_warn):
    m = constructor()
    selected_key = "Loopback0|10.1.0.32/32"
    replacement_key = "Loopback0|10.1.0.33/32"
    m.set_handler(selected_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    m.state_interface_table.getKeys.side_effect = RuntimeError("STATE_DB unavailable")
    assert m.del_handler(selected_key)

    assert m.lo_ipv4 is None
    unset_config = m.cfg_mgr.push.call_args[0][0]
    assert "no ip protocol bgp route-map RM_SET_SRC" in unset_config
    assert "no route-map RM_SET_SRC permit 10" in unset_config
    mocked_log_warn.assert_called_with(
        "Failed to read Loopback0 addresses from STATE_DB, using Directory cache: STATE_DB unavailable"
    )

    m.cfg_mgr.reset_mock()
    assert m.set_handler(replacement_key, {"state": "ok"})
    assert m.lo_ipv4 == "10.1.0.33"
    assert "set src 10.1.0.33" in m.cfg_mgr.push.call_args[0][0]

@patch('bgpcfgd.managers_setsrc.log_info')
def test_del_handler_selects_replacement_ipv4(mocked_log_info):
    m = constructor()
    selected_key = "Loopback0|10.1.0.32/32"
    inactive_key = "Loopback0|10.1.0.33/32"
    replacement_key = "Loopback0|10.1.0.34/32"
    m.set_handler(selected_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()

    m.state_interface_table.getKeys.return_value = [
        selected_key, inactive_key, replacement_key, "Loopback0|FC00:1::32/128", "Loopback1|10.1.0.10/32",
    ]
    m.state_interface_table.get.side_effect = [(True, [("state", "pending")]), (True, [("state", "ok")])]

    assert m.del_handler(selected_key)
    assert m.lo_ipv4 == "10.1.0.34"
    replacement_config = m.cfg_mgr.push.call_args[0][0]
    assert "route-map RM_SET_SRC permit 10" in replacement_config
    assert "set src 10.1.0.34" in replacement_config
    assert "no route-map RM_SET_SRC permit 10" not in replacement_config
    mocked_log_info.assert_called_with("The 'set src' configuration has been scheduled to be updated from Loopback0 ip '10.1.0.32' to '10.1.0.34'")

@patch('bgpcfgd.managers_setsrc.log_info')
def test_del_handler_selects_replacement_ipv6(mocked_log_info):
    m = constructor()
    selected_key = "Loopback0|FC00:1::32/128"
    replacement_key = "Loopback0|FC00:1::33/128"
    m.set_handler(selected_key, {"state": "ok"})
    m.cfg_mgr.reset_mock()
    m.state_interface_table.getKeys.return_value = [replacement_key]
    m.state_interface_table.get.return_value = (True, [("state", "ok")])

    assert m.del_handler(selected_key)
    assert m.lo_ipv6 == "FC00:1::33"
    replacement_config = m.cfg_mgr.push.call_args[0][0]
    assert "route-map RM_SET_SRC6 permit 10" in replacement_config
    assert "set src FC00:1::33" in replacement_config
    assert "no route-map RM_SET_SRC6 permit 10" not in replacement_config
    mocked_log_info.assert_called_with("The 'set src' configuration has been scheduled to be updated from Loopback0 ip 'FC00:1::32' to 'FC00:1::33'")
