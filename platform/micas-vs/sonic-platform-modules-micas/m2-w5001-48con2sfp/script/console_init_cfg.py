#!/usr/bin/env python3

import json
import os
import shutil
import sys
import tempfile

INIT_CFG_FILE = "/etc/sonic/init_cfg.json"
CONFIG_DB_FILE = "/etc/sonic/config_db.json"
CONSOLE_PORTS = {
    str(index): {"baud_rate": "9600", "flow_control": "0"}
    for index in range(48)
}


def write_json_atomic(path, data):
    fd, temp_path = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w") as output:
            json.dump(data, output, indent=4)
            output.write("\n")
        shutil.move(temp_path, path)
    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise


def main():
    if os.path.exists(CONFIG_DB_FILE):
        print("System already initialized.")
        return
    if not os.path.exists(INIT_CFG_FILE):
        print("ERROR: %s does not exist" % INIT_CFG_FILE)
        return 1

    with open(INIT_CFG_FILE) as input_file:
        config = json.load(input_file)

    config.setdefault(
        "CONSOLE_SWITCH",
        {"console_mgmt": {"enabled": "yes"}},
    )
    console_ports = config.setdefault("CONSOLE_PORT", {})
    for index, port_config in CONSOLE_PORTS.items():
        console_ports.setdefault(index, port_config)

    write_json_atomic(INIT_CFG_FILE, config)
    print("M2-W5001 console configuration updated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
