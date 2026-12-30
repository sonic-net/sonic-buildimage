#!/usr/bin/env python3

# Copyright 2026 Nexthop Systems Inc. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Undo what stpd programmed, for when the stp feature is disabled.

Run inside the stp container after stpd and stpmgrd have stopped:
- delete stpd's APPL_DB rows through the producer path, so orchagent
  removes the STP ports and instances and the VLANs fall back to the
  default instance, where every port forwards;
- clear the tables that only the show commands read, and the STATE_DB
  rows stpmgrd writes for VLANs and instances held at the instance limit;
- remove stpmgrd's ebtables rule that drops PVST BPDUs on the bridge;
- re-add the kernel bridge VLAN memberships stpd removed to block ports.
"""

import json
import os
import subprocess
import sys

from swsscommon import swsscommon

# Consumed by orchagent. Each table has its own consumer, so orchagent may
# process these in any order; removing an instance also removes its ports.
ORCH_TABLES = [
    "STP_PORT_STATE_TABLE",
    "STP_VLAN_INSTANCE_TABLE",
    "STP_PORT_TABLE",
    "STP_FASTAGEING_FLUSH_TABLE",
    "STP_INST_PORT_FLUSH_TABLE",
]

# Read only by the show commands.
SHOW_TABLES = [
    "STP_VLAN_TABLE",
    "STP_VLAN_PORT_TABLE",
    "STP_MST_INST_TABLE",
    "STP_MST_PORT_TABLE",
]

# STATE_DB tables where stpmgrd records held VLANs and MST instances.
STATE_HOLD_TABLES = [
    "STP_VLAN_TABLE",
    "STP_MST_INST_TABLE",
]

BRIDGE = "/sbin/bridge"
EBTABLES = "/usr/sbin/ebtables"

# Added by stpmgrd when PVST is enabled; the same rule can be present more
# than once.
PVST_DROP_RULE = ["FORWARD", "-d", "01:00:0c:cc:cc:cd", "-j", "DROP"]
PVST_DROP_MAX = 16


def log(msg):
    print("stp_cleanup: " + msg, flush=True)


def clear_appl_db():
    db = swsscommon.DBConnector("APPL_DB", 0)
    for name in ORCH_TABLES:
        # Rows orchagent has not picked up yet are still under the _ prefix.
        keys = set(swsscommon.Table(db, name).getKeys())
        keys.update(swsscommon.Table(db, "_" + name).getKeys())
        producer = swsscommon.ProducerStateTable(db, name)
        for key in sorted(keys):
            producer.delete(key)
        log("deleted {} rows from {}".format(len(keys), name))
    for name in SHOW_TABLES:
        swsscommon.ProducerStateTable(db, name).clear()
        log("cleared {}".format(name))


def clear_state_db_holds():
    db = swsscommon.DBConnector("STATE_DB", 0)
    for name in STATE_HOLD_TABLES:
        table = swsscommon.Table(db, name)
        held = 0
        for key in table.getKeys():
            found, _ = table.hget(key, "instance_state")
            if found:
                table._del(key)
                held += 1
        log("deleted {} held rows from STATE_DB {}".format(held, name))


def remove_pvst_drop_rule():
    """Delete every copy of the PVST BPDU drop rule. Best effort."""
    removed = 0
    try:
        while removed < PVST_DROP_MAX:
            result = subprocess.run([EBTABLES, "-D"] + PVST_DROP_RULE,
                                    check=False, capture_output=True, text=True)
            if result.returncode != 0:
                break
            removed += 1
    except OSError as e:
        log("could not run {}: {}".format(EBTABLES, e))
    log("removed {} PVST BPDU drop rules".format(removed))


def kernel_vlans():
    """Return {ifname: set(vid)} for every port of the kernel bridges."""
    out = subprocess.run([BRIDGE, "-j", "vlan", "show"], capture_output=True,
                         text=True, check=True).stdout
    vlans = {}
    for entry in json.loads(out or "[]"):
        vids = vlans.setdefault(entry["ifname"], set())
        for v in entry.get("vlans", []):
            start = v["vlan"]
            vids.update(range(start, v.get("vlanEnd", start) + 1))
    return vlans


def restore_kernel_vlans():
    config_db = swsscommon.ConfigDBConnector()
    config_db.connect(wait_for_init=False)
    present = kernel_vlans()
    restored = 0
    failed = 0
    for (vlan, port), fields in config_db.get_table("VLAN_MEMBER").items():
        if not os.path.exists("/sys/class/net/{}/brport".format(port)):
            continue
        vid = int(vlan[len("Vlan"):])
        if vid in present.get(port, set()):
            continue
        cmd = [BRIDGE, "vlan", "add", "vid", str(vid), "dev", port]
        # Same as vlanmgrd: a missing mode is untagged.
        if fields.get("tagging_mode", "untagged") in ("untagged", "priority_tagged"):
            cmd += ["pvid", "untagged"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            log("failed: {}: {}".format(" ".join(cmd), result.stderr.strip()))
            failed += 1
            continue
        restored += 1
    log("re-added {} kernel VLAN memberships".format(restored))
    if failed:
        raise RuntimeError("{} kernel VLAN memberships could not be re-added".format(failed))


def main():
    status = 0
    for step in (clear_appl_db, clear_state_db_holds, remove_pvst_drop_rule,
                 restore_kernel_vlans):
        try:
            step()
        except Exception as e:
            log("{} failed: {}".format(step.__name__, e))
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
