#!/usr/bin/env bash

set -e

boot_id=$(cat /proc/sys/kernel/random/boot_id)
# The migrator sets pending before publishing the new boot ID. Read in the
# opposite order so a restored ready record cannot pass during that update.
migrated_boot=$(sonic-db-cli STATE_DB HGET "DHCP_RELAY_MIGRATION|STATE" boot_id)
state=$(sonic-db-cli STATE_DB HGET "DHCP_RELAY_MIGRATION|STATE" state)
if [[ "$state" != "ready" || "$migrated_boot" != "$boot_id" ]]; then
    error=$(sonic-db-cli STATE_DB HGET "DHCP_RELAY_MIGRATION|STATE" error)
    echo "DHCPv4 relay conversion is not ready for this boot: ${error:-migration pending}. Repair the relay configuration and run db_migrator.py -o migrate_dhcp_relay before restarting dhcp_relay." >&2
    exit 1
fi

exec /usr/sbin/dhcp4relay "$@"
