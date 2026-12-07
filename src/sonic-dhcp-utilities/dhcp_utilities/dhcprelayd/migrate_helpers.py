"""Move legacy VLAN IPv4 helpers into the native relay's ConfigDB table."""

from redis import Redis
from swsscommon.swsscommon import SonicDBConfig

from dhcp_utilities.common.utils import validate_str_type


FLAG = "has_sonic_dhcpv4_relay"
LEGACY_HELPERS = "dhcp_servers@"
NATIVE_HELPERS = "dhcpv4_servers@"


def migrate_helpers(client, separator):
    metadata_key = separator.join(("DEVICE_METADATA", "localhost"))
    if client.hget(metadata_key, FLAG) not in (None, "True"):
        return

    vlan_prefix = "VLAN" + separator
    relay_prefix = "DHCPV4_RELAY" + separator

    def migrate_vlan(pipe, vlan_key, relay_key):
        if pipe.hget(metadata_key, FLAG) not in (None, "True"):
            return
        helpers = pipe.hget(vlan_key, LEGACY_HELPERS)
        if not helpers:
            return

        ipv4_helpers, other_helpers = [], []
        for address in helpers.split(","):
            if validate_str_type("ipv4-address", address):
                ipv4_helpers.append(address)
            else:
                other_helpers.append(address)
        if not ipv4_helpers:
            return

        needs_native_helpers = pipe.hget(relay_key, NATIVE_HELPERS) is None
        # Preserve the VLAN row even if helpers are its only field.
        keep_empty_vlan = not other_helpers and pipe.hlen(vlan_key) == 1
        pipe.multi()
        if needs_native_helpers:
            pipe.hset(relay_key, NATIVE_HELPERS, ",".join(ipv4_helpers))
        if other_helpers:
            pipe.hset(vlan_key, LEGACY_HELPERS, ",".join(other_helpers))
        else:
            if keep_empty_vlan:
                pipe.hset(vlan_key, "NULL", "NULL")
            pipe.hdel(vlan_key, LEGACY_HELPERS)

    for vlan_key in client.scan_iter(match=vlan_prefix + "*"):
        vlan_name = vlan_key[len(vlan_prefix):]
        relay_key = relay_prefix + vlan_name
        client.transaction(lambda pipe: migrate_vlan(pipe, vlan_key, relay_key),
                           metadata_key, vlan_key, relay_key)

    # The host CLI also checks the stored flag before deleting interfaces or
    # VRFs referenced by the native relay.
    client.hsetnx(metadata_key, FLAG, "True")


def main():
    SonicDBConfig.initialize()
    client = Redis(unix_socket_path=SonicDBConfig.getDbSock("CONFIG_DB"),
                   db=SonicDBConfig.getDbId("CONFIG_DB"), decode_responses=True)
    migrate_helpers(client, SonicDBConfig.getSeparator("CONFIG_DB"))


if __name__ == "__main__":
    main()
