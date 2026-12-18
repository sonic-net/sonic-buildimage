from unittest.mock import Mock, call, patch

import pytest

from dhcp_utilities.dhcprelayd.dhcprelayd import DhcpRelayd, FEATURE_CHECKER


@pytest.mark.parametrize("server_enabled", [False, True])
@pytest.mark.parametrize("monitors", [[], ["dhcpmon-Vlan1000", "dhcpmon-Vlan2000"]])
def test_monitor_ownership_on_start_and_feature_changes(tmp_path, server_enabled, monitors):
    config = tmp_path / "supervisor.conf"
    config.write_text("[program:dhcp4relay]\n[program:dhcp6relay]\n" +
                      "".join(f"[program:{name}]\n" for name in monitors))
    db = Mock()
    db.get_config_db_table.return_value = {"dhcp_server": {"state": "enabled" if server_enabled else "disabled"}}
    events = Mock()
    events.check_db_update.side_effect = [{}, {FEATURE_CHECKER: True}, {FEATURE_CHECKER: True}]
    daemon = DhcpRelayd(db, events, config)

    with patch("dhcp_utilities.dhcprelayd.dhcprelayd.time.sleep"), \
         patch("dhcp_utilities.dhcprelayd.dhcprelayd.subprocess.run") as supervisor:
        daemon.start()
        events.enable_checkers.assert_called_once_with([FEATURE_CHECKER])
        expected = [call(["supervisorctl", "stop", f"dhcpmon:{name}"], check=True) for name in monitors]
        assert supervisor.call_args_list == (expected if server_enabled else [])
        supervisor.reset_mock()

        daemon.process_updates()
        supervisor.assert_not_called()
        daemon.process_updates()
        daemon.process_updates()

        actions = ("start", "stop") if server_enabled else ("stop", "start")
        assert supervisor.call_args_list == [
            call(["supervisorctl", action, f"dhcpmon:{name}"], check=True)
            for action in actions for name in monitors
        ]
    assert events.check_db_update.call_args_list == [
        call({"dhcp_server_feature_enabled": value})
        for value in (server_enabled, server_enabled, not server_enabled)
    ]
