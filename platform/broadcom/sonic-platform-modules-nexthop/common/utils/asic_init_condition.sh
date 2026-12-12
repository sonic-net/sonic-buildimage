#!/bin/bash
# Copyright 2026 Nexthop Systems Inc. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

run() {
  logger -t asic_init_condition "running ASIC init: $1"
  exit 0
}

skip() {
  logger -t asic_init_condition "skipping ASIC init: $1"
  exit 1
}

is_stopped() {
  case "$(systemctl show -p SubState --value "$1")" in
    dead|failed|auto-restart*) return 0 ;;
    *) return 1 ;;
  esac
}

warm_boot_database_not_loaded() {
  [[ -e /host/warmboot/dump.rdb ]] && grep -qw "SONIC_BOOT_TYPE=warm" /proc/cmdline
}

restart_flag() {
  timeout 5 sonic-db-cli STATE_DB hget "$1|$2" enable 2>/dev/null
}

fast_boot_pending() {
  grep -qw "SONIC_BOOT_TYPE=fast-reboot" /proc/cmdline &&
    [[ "$(restart_flag FAST_RESTART_ENABLE_TABLE system)" == true ]]
}

warm_start_pending() {
  [[ "$(restart_flag WARM_RESTART_ENABLE_TABLE system)" == true ]] ||
    [[ "$(restart_flag WARM_RESTART_ENABLE_TABLE syncd)" == true ]]
}

if ! is_stopped syncd.service; then
  skip "syncd is not stopped"
elif warm_boot_database_not_loaded; then
  skip "warm boot, database not loaded yet"
elif fast_boot_pending; then
  run "fast boot"
elif warm_start_pending; then
  skip "warm start pending"
else
  run "syncd cold start"
fi
