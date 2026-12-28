"""Check the syncd probe when ConfigDB metadata arrives after startup."""

import os
from pathlib import Path
import subprocess

import pytest


SYNCD_COMMON = Path(__file__).resolve().parents[1] / "syncd_common.sh"

START = r"""
source <(sed '\|^\. /usr/local/bin/asic_status.sh$|d' "$1")
SERVICE=syncd
NET_NS=
SONIC_DB_CLI="sonic-db-cli -s"
role_field=$2
waits=0

sonic-db-cli() {
    printf '%s\n' "$*" >> "$TRACE"
    case "$*" in
        '-s CONFIG_DB GET CONFIG_DB_INITIALIZED')
            if [[ "$waits" -eq 0 ]]; then
                printf '%s\n' 'Redis unavailable'
                return 1
            fi
            if [[ "$waits" -eq 2 ]]; then
                printf '1\n'
            fi
            ;;
        '-s CONFIG_DB HGET DEVICE_METADATA|localhost switch_type')
            if [[ "$waits" -eq 2 && "$role_field" == "switch_type" ]]; then
                printf 'dpu\n'
            fi
            ;;
        '-s CONFIG_DB HGET DEVICE_METADATA|localhost type')
            if [[ "$waits" -eq 2 && "$role_field" == "type" ]]; then
                printf 'SmartSwitchDPU\n'
            fi
            ;;
        PING) printf 'PONG\n' ;;
        '-s PING') return 1 ;;
        *) return 2 ;;
    esac
}

sleep() {
    printf 'WAIT\n' >> "$TRACE"
    waits=$((waits + 1))
    if [[ "$waits" -gt 2 ]]; then
        exit 97
    fi
}

wait_for_database_service
"""


@pytest.mark.parametrize("role_field", ["switch_type", "type"])
def test_syncd_waits_for_dpu_metadata_before_ping(tmp_path, role_field):
    trace = tmp_path / "redis-commands"
    result = subprocess.run(
        ["bash", "-c", START, "_", str(SYNCD_COMMON), role_field],
        env=dict(os.environ, TRACE=str(trace)),
        capture_output=True,
        text=True,
        timeout=10,
    )

    calls = trace.read_text().splitlines()
    assert result.returncode == 0, (result.stderr, calls)
    marker = "-s CONFIG_DB GET CONFIG_DB_INITIALIZED"
    metadata = ["-s CONFIG_DB HGET DEVICE_METADATA|localhost switch_type"]
    if role_field == "type":
        metadata.append("-s CONFIG_DB HGET DEVICE_METADATA|localhost type")
    assert calls == [marker, "WAIT", marker, "WAIT", marker, *metadata, "PING", marker]
