#!/usr/bin/env python3

"""
Transceiver initialization script
This script deasserts reset and enables low power mode for all transceivers specified in pddf-device.json.
With --hold-reset it asserts reset on them instead, unless a warm or fast restart is pending.
"""

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from sonic_py_common import logger
from nexthop.pddf_config_parser import load_pddf_device_config, extract_xcvr_list

SYSLOG_IDENTIFIER = "transceiver-init"
MAX_WAIT_TIME = 30  # Maximum time to wait for transceiver control in seconds
RESTART_FLAG_TIMEOUT = 5
RESTART_FLAGS = (
    ("WARM_RESTART_ENABLE_TABLE", "system"),
    ("WARM_RESTART_ENABLE_TABLE", "syncd"),
    ("FAST_RESTART_ENABLE_TABLE", "system"),
)

# Initialize logger
sonic_logger = logger.Logger(SYSLOG_IDENTIFIER)
sonic_logger.set_min_log_priority_info()


def log_info(message):
    sonic_logger.log_info(message)


def log_error(message):
    sonic_logger.log_error(message)


def wait_for(function, max_wait_time, description):
    log_info(f"Waiting for {description}.")
    for elapsed_time in range(max_wait_time):
        if function():
            return True
        time.sleep(1)

    log_error(f"Timed out waiting for {description}.")
    return False


def is_xcvr_control_available(xcvr_list):
    """Check if transceiver control files are available"""
    for xcvr in xcvr_list:
        bus = xcvr["bus"]
        addr = xcvr["addr"]
        lpmode_path = Path(f"/sys/bus/i2c/devices/{bus}-{addr}/xcvr_lpmode")
        reset_path = Path(f"/sys/bus/i2c/devices/{bus}-{addr}/xcvr_reset")

        if not lpmode_path.exists() or not reset_path.exists():
            return False
    return True


def init_xcvrs(xcvr_list):
    """Initialize transceivers by deasserting reset and enabling low power mode"""
    status = True

    log_info(
        f"Deasserting reset and enabling low power mode for {len(xcvr_list)} transceivers."
    )

    for xcvr in xcvr_list:
        bus = xcvr["bus"]
        addr = xcvr["addr"]
        name = xcvr["name"]

        # Deassert reset (write 0)
        try:
            with open(f"/sys/bus/i2c/devices/{bus}-{addr}/xcvr_reset", "w") as f:
                f.write("0")
        except Exception:
            log_error(f"Failed to disable {name} xcvr reset for bus {bus}.")
            status = False
            continue

        # Enable low power mode (write 1)
        try:
            with open(f"/sys/bus/i2c/devices/{bus}-{addr}/xcvr_lpmode", "w") as f:
                f.write("1")
        except Exception:
            log_error(f"Failed to enable {name} xcvr low power mode for bus {bus}.")
            status = False
            continue

    return status


def hold_xcvrs_in_reset(xcvr_list):
    """Assert reset on every transceiver"""
    status = True

    log_info(f"Asserting reset for {len(xcvr_list)} transceivers.")

    for xcvr in xcvr_list:
        bus = xcvr["bus"]
        addr = xcvr["addr"]
        name = xcvr["name"]

        try:
            with open(f"/sys/bus/i2c/devices/{bus}-{addr}/xcvr_reset", "w") as f:
                f.write("1")
        except Exception:  # noqa: BLE001
            log_error(f"Failed to assert {name} xcvr reset for bus {bus}.")
            status = False

    return status


def restart_flag(table, key):
    """Read a restart enable flag from STATE_DB"""
    return (
        subprocess.check_output(
            ["sonic-db-cli", "STATE_DB", "hget", f"{table}|{key}", "enable"],
            text=True,
            timeout=RESTART_FLAG_TIMEOUT,
        ).strip()
        == "true"
    )


def restart_keeps_xcvrs_up():
    """Check if a warm or fast restart is pending, or if that cannot be determined"""
    try:
        return any(restart_flag(table, key) for table, key in RESTART_FLAGS)
    except (OSError, subprocess.SubprocessError) as e:
        log_error(f"Failed to read the restart flags: {e!s}")
        return True


def stopped_after_start():
    """Check if the service is stopping, as opposed to cleaning up after a failed start"""
    result = os.environ.get("SERVICE_RESULT", "success")
    if result == "signal":
        return os.environ.get("EXIT_STATUS") == "TERM"
    return result == "success"


def load_xcvr_list():
    try:
        config = load_pddf_device_config()
    except Exception as e:
        log_error(f"Failed to load PDDF configuration: {str(e)}")
        sys.exit(1)

    # Extract transceiver information
    xcvr_list = extract_xcvr_list(config)
    if not xcvr_list:
        log_error("No transceiver information found in PDDF configuration")
        sys.exit(1)
    log_info(f"Found {len(xcvr_list)} transceivers in configuration")
    return xcvr_list


def hold_reset():
    if not stopped_after_start():
        log_info("Transceiver initialization failed, leaving transceiver reset unchanged")
        sys.exit(0)

    if restart_keeps_xcvrs_up():
        log_info("Warm or fast restart pending, leaving transceivers out of reset")
        sys.exit(0)

    xcvr_list = load_xcvr_list()

    if not is_xcvr_control_available(xcvr_list):
        log_error("Transceiver control is not available, cannot assert reset")
        sys.exit(1)

    if not hold_xcvrs_in_reset(xcvr_list):
        sys.exit(1)

    log_info("Transceivers held in reset")
    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--hold-reset",
        action="store_true",
        help="assert reset on all transceivers instead of initializing them",
    )
    args = parser.parse_args()

    if args.hold_reset:
        hold_reset()

    log_info("Starting transceiver initialization")

    xcvr_list = load_xcvr_list()

    # Wait for transceiver control to be available
    if not wait_for(
        lambda: is_xcvr_control_available(xcvr_list),
        MAX_WAIT_TIME,
        "transceiver control",
    ):
        sys.exit(1)

    # Initialize transceivers
    if not init_xcvrs(xcvr_list):
        sys.exit(1)

    log_info("Transceiver initialization completed successfully")
    sys.exit(0)


if __name__ == "__main__":
    main()
