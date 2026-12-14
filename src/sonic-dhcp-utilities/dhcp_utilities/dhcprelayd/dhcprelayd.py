"""Manage external-relay monitors when the built-in DHCP server takes over."""

import re
import subprocess
import time
from pathlib import Path

from swsscommon import swsscommon

from dhcp_utilities.common.dhcp_db_monitor import DhcpRelaydDbMonitor, DhcpServerFeatureStateChecker
from dhcp_utilities.common.utils import DhcpDbConnector

REDIS_SOCK_PATH = "/var/run/redis/redis.sock"
SUPERVISORD_CONF_PATH = "/etc/supervisor/conf.d/docker-dhcp-relay.supervisord.conf"
FEATURE_CHECKER = "DhcpServerFeatureStateChecker"


class DhcpRelayd:
    def __init__(self, db_connector, db_monitor, supervisord_conf_path=SUPERVISORD_CONF_PATH):
        self.db_connector = db_connector
        self.db_monitor = db_monitor
        self.supervisord_conf_path = Path(supervisord_conf_path)
        self.dhcp_server_feature_enabled = False
        self.monitor_programs = []

    def start(self):
        self.monitor_programs = re.findall(r"^\[program:(dhcpmon-[^\]\n]+)\]$",
                                           self.supervisord_conf_path.read_text(), flags=re.MULTILINE)
        self.db_monitor.enable_checkers([FEATURE_CHECKER])
        features = self.db_connector.get_config_db_table("FEATURE")
        self.dhcp_server_feature_enabled = features.get("dhcp_server", {}).get("state") == "enabled"
        if self.dhcp_server_feature_enabled and self.monitor_programs:
            # Let dependent-startup start the monitor programs before stopping them.
            time.sleep(5)
            self._set_monitor_state("stop")

    def wait(self):
        while True:
            self.process_updates()

    def process_updates(self):
        snapshot = {"dhcp_server_feature_enabled": self.dhcp_server_feature_enabled}
        if self.db_monitor.check_db_update(snapshot).get(FEATURE_CHECKER):
            self.dhcp_server_feature_enabled = not self.dhcp_server_feature_enabled
            self._set_monitor_state("stop" if self.dhcp_server_feature_enabled else "start")

    def _set_monitor_state(self, operation):
        for program in self.monitor_programs:
            subprocess.run(["supervisorctl", operation, f"dhcpmon:{program}"], check=True)


def main():
    db_connector = DhcpDbConnector(redis_sock=REDIS_SOCK_PATH)
    selector = swsscommon.Select()
    checkers = [DhcpServerFeatureStateChecker(selector, db_connector.config_db)]
    monitor = DhcpRelaydDbMonitor(db_connector, selector, checkers)
    daemon = DhcpRelayd(db_connector, monitor)
    daemon.start()
    daemon.wait()


if __name__ == "__main__":
    main()
