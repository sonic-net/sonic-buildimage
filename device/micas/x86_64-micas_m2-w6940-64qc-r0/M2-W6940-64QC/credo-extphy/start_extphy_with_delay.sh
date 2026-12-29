#!/bin/bash

EXTPHY_PATH="/usr/share/sonic/hwsku/credo-extphy/extphy"
MONITOR_PATH="/usr/share/sonic/hwsku/credo-extphy/speed_monitor.py"
PID_FILE="/tmp/extphy_daemon.pid"
COMMAND_PIPE="/tmp/extphy_daemon.pipe"

echo "Starting Credo extphy daemon"
if ! timeout 30s "$EXTPHY_PATH" start; then
    echo "Credo extphy start command failed" >&2
    exit 1
fi

# Keep the PHY settling delay used by the 64OC-KR and 64QC reference SKUs.
sleep 90

# extphy start forks. The PID of the launcher is not the daemon PID.
if ! read -r daemon_pid < "$PID_FILE" || ! [[ "$daemon_pid" =~ ^[1-9][0-9]*$ ]] ||
   ! [[ "/proc/$daemon_pid/exe" -ef "$EXTPHY_PATH" && -p "$COMMAND_PIPE" ]]; then
    echo "Credo extphy daemon or command pipe is unavailable" >&2
    exit 1
fi

echo "Credo extphy daemon is running; starting speed_monitor.py"
exec /usr/bin/python3 "$MONITOR_PATH"
