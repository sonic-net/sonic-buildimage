import ipaddress

from swsscommon import swsscommon

from .log import log_info, log_err
from .manager import Manager


BGP_GLOBALS_TABLE = "BGP_GLOBALS"
BGP_NEIGHBOR_AF_TABLE = "BGP_NEIGHBOR_AF"
VPN_AFI_SAFI = {
    "ipv4_vpn": "ipv4 vpn",
    "ipv6_vpn": "ipv6 vpn",
}
# These leaves are the L3VPN subset frrcfgd already programs. Unicast
# RD/RT and the other BGP_GLOBALS knobs stay on that daemon.


def _device_bgp_asn(directory):
    """Return DEVICE_METADATA|localhost bgp_asn, or None if it is not set."""
    slot = directory.get_slot("CONFIG_DB", swsscommon.CFG_DEVICE_METADATA_TABLE_NAME)
    return slot.get("localhost", {}).get("bgp_asn")


def _router(asn, vrf):
    if vrf == "default":
        return "router bgp %s" % asn
    return "router bgp %s vrf %s" % (asn, vrf)


def _is_ip(addr):
    try:
        ipaddress.ip_address(addr)
    except ValueError:
        return False
    return True


def _remote_as(nbr, asn):
    if _is_ip(nbr):
        return " neighbor %s remote-as %s" % (nbr, asn)
    return " neighbor %s interface remote-as %s" % (nbr, asn)


class BgpGlobalsL3vpnMgr(Manager):
    """Program an explicit per-VRF SRv6 service SID from BGP_GLOBALS.

    bgpd aborts in vpn_leak_postchange_all if a VRF locator is installed
    before the default BGP instance exists, so that command waits.
    """

    def __init__(self, common_objs, db, table):
        super(BgpGlobalsL3vpnMgr, self).__init__(common_objs, [], db, table)
        self.asn = {}
        self.locator = {}
        self.sid = {}
        self.deferred = {}
        self.default_ready = False

    def _ensure_default_instance(self):
        """Create the default instance in this update, before a VRF locator.

        bgpd aborts if the locator is installed while bgp_get_default() is
        NULL. Metadata bgp_asn does not mean the instance exists: the legacy
        template only renders it at container start.
        """
        if self.default_ready:
            return []
        meta = _device_bgp_asn(self.directory)
        if not meta:
            return None
        self.asn.setdefault("default", meta)
        self.default_ready = True
        return ["router bgp %s" % meta, " no bgp default ipv4-unicast", "exit"]

    def set_handler(self, key, data):
        vrf = key
        data = data or {}
        asn = data.get("local_asn") or self.asn.get(vrf)
        if vrf == "default" and not asn:
            asn = _device_bgp_asn(self.directory)
        self.directory.put(self.db_name, self.table_name, vrf, data)
        if not asn:
            log_err("BGP_GLOBALS %s has no local_asn; SRv6 L3VPN leaves were not applied" % vrf)
            return True

        cmds = []
        if self.asn.get(vrf) not in (None, asn):
            log_err("BGP ASN on VRF %s cannot be changed from %s to %s" % (vrf, self.asn[vrf], asn))
            asn = self.asn[vrf]
        elif self.asn.get(vrf) is None:
            self.asn[vrf] = asn
            cmds += [_router(asn, vrf), " no bgp default ipv4-unicast", "exit"]
        if vrf == "default":
            self.default_ready = True

        new_loc = data.get("srv6_locator") or None
        old_loc = self.locator.get(vrf)
        if new_loc and old_loc is None and vrf not in self.deferred:
            # This process has not programmed the locator. A bgpcfgd restart
            # must not send it again when bgpd already has it.
            if self._running_locator(vrf) == new_loc:
                self.locator[vrf] = new_loc
                old_loc = new_loc
        if vrf != "default" and not self.default_ready and old_loc != new_loc:
            ensured = self._ensure_default_instance()
            if ensured is None:
                self.deferred[vrf] = new_loc
                log_info("defer BGP SRv6 locator on VRF %s until the default BGP instance exists" % vrf)
            else:
                cmds += ensured
                self.deferred.pop(vrf, None)
                cmds += self._locator_cmds(asn, vrf, old_loc, new_loc)
                if new_loc is None:
                    self.locator.pop(vrf, None)
                else:
                    self.locator[vrf] = new_loc
        elif old_loc != new_loc:
            self.deferred.pop(vrf, None)
            cmds += self._locator_cmds(asn, vrf, old_loc, new_loc)
            if new_loc is None:
                self.locator.pop(vrf, None)
            else:
                self.locator[vrf] = new_loc

        new_sid = data.get("sid_vpn_per_vrf_export_explicit") or None
        old_sid = self.sid.get(vrf)
        if old_sid != new_sid:
            cmds += [_router(asn, vrf)]
            if old_sid:
                # A second explicit SID is ignored while one is already set.
                cmds.append(" no sid vpn per-vrf export")
            if new_sid:
                cmds.append(" sid vpn per-vrf export explicit %s" % new_sid)
                self.sid[vrf] = new_sid
            else:
                self.sid.pop(vrf, None)
            cmds.append("exit")

        if vrf == "default":
            cmds += self._replay_deferred()
        if cmds:
            self.cfg_mgr.push_list(cmds)
            log_info("BGP_GLOBALS %s SRv6 L3VPN update: locator %s sid %s" % (vrf, new_loc, new_sid))
        return True

    def del_handler(self, key):
        vrf = key
        asn = self.asn.get(vrf)
        self.deferred.pop(vrf, None)
        cmds = []
        if asn and self.locator.get(vrf):
            cmds += self._locator_cmds(asn, vrf, self.locator[vrf], None)
        if asn and self.sid.get(vrf):
            cmds += [_router(asn, vrf), " no sid vpn per-vrf export", "exit"]
        if asn and vrf != "default":
            cmds.append("no router bgp %s vrf %s" % (asn, vrf))
        self.asn.pop(vrf, None)
        self.locator.pop(vrf, None)
        self.sid.pop(vrf, None)
        self.directory.remove(self.db_name, self.table_name, vrf)
        if cmds:
            self.cfg_mgr.push_list(cmds)
            log_info("BGP_GLOBALS %s SRv6 L3VPN removed" % vrf)

    def _replay_deferred(self):
        cmds = []
        for vrf, new_loc in list(self.deferred.items()):
            asn = self.asn.get(vrf)
            if not asn:
                continue
            old_loc = self.locator.get(vrf)
            del self.deferred[vrf]
            if old_loc == new_loc:
                continue
            cmds += self._locator_cmds(asn, vrf, old_loc, new_loc)
            if new_loc is None:
                self.locator.pop(vrf, None)
            else:
                self.locator[vrf] = new_loc
        return cmds

    @staticmethod
    def _locator_cmds(asn, vrf, old, new):
        cmds = [_router(asn, vrf), " segment-routing srv6"]
        if old and old != new:
            cmds.append("  no locator %s" % old)
        if new:
            cmds.append("  locator %s" % new)
        cmds += [" exit", "exit"]
        return cmds

    def _running_locator(self, vrf):
        frr = getattr(self.cfg_mgr, "frr", None)
        get_config = getattr(frr, "get_config", None)
        if not callable(get_config):
            return None
        text = get_config()
        if not isinstance(text, str):
            return None
        current = None
        in_srv6 = False
        for raw in text.splitlines():
            line = raw.strip()
            if line.startswith("router bgp "):
                in_srv6 = False
                parts = line.split()
                current = parts[4] if len(parts) >= 5 and parts[3] == "vrf" else "default"
            elif line == "segment-routing srv6":
                in_srv6 = True
            elif line == "exit":
                in_srv6 = False
            elif in_srv6 and current == vrf and line.startswith("locator "):
                return line.split()[1]
        return None


class BgpNeighborDirMgr(Manager):
    """Cache BGP_NEIGHBOR rows for the VPN address-family manager.

    The minigraph peer manager does not publish a neighbor until metadata
    such as localhost/type is present. The L3VPN leaves still have to be
    programmed from the row that is already in CONFIG_DB.
    """

    def __init__(self, common_objs, db, table):
        super(BgpNeighborDirMgr, self).__init__(common_objs, [], db, table)

    def set_handler(self, key, data):
        self.directory.put(self.db_name, self.table_name, key, data or {})
        return True

    def del_handler(self, key):
        self.directory.remove(self.db_name, self.table_name, key)


class BgpNeighborAfL3vpnMgr(Manager):
    """Activate ipv4/ipv6 vpn and encapsulation-srv6. Other families are ignored.

    send-default-route and capability orf are not valid in the VPN family
    and are never sent. The neighbor row supplies remote-as; the VRF ASN
    must already exist.
    """

    def __init__(self, common_objs, db, table):
        deps = [
            ("CONFIG_DB", swsscommon.CFG_BGP_NEIGHBOR_TABLE_NAME, ""),
            ("CONFIG_DB", BGP_GLOBALS_TABLE, ""),
        ]
        super(BgpNeighborAfL3vpnMgr, self).__init__(common_objs, deps, db, table)
        self.applied = {}

    def _asn_for(self, vrf):
        row = self.directory.get_path(self.db_name, BGP_GLOBALS_TABLE, vrf) or {}
        asn = row.get("local_asn")
        if asn:
            return asn
        if vrf == "default":
            return _device_bgp_asn(self.directory)
        return None

    def set_handler(self, key, data):
        parsed = self._parse(key)
        if parsed is None:
            return True
        vrf, nbr, family = parsed
        nbr_key = "%s|%s" % (vrf, nbr)
        if not self.directory.path_exist(self.db_name, swsscommon.CFG_BGP_NEIGHBOR_TABLE_NAME, nbr_key):
            return False
        asn = self._asn_for(vrf)
        if not asn:
            return False

        nbr_row = self.directory.get_path(
            self.db_name, swsscommon.CFG_BGP_NEIGHBOR_TABLE_NAME, nbr_key) or {}
        remote_as = nbr_row.get("asn")
        if not remote_as:
            return False

        data = data or {}
        admin = "up" if data.get("admin_status", "up") in ("up", "true") else "down"
        enc = data.get("encapsulation_srv6") == "true"
        prev = self.applied.get(key, {"admin": None, "enc": False, "asn": None})
        cmds = [_router(asn, vrf)]
        if prev["asn"] != remote_as:
            cmds.append(_remote_as(nbr, remote_as))
        af_cmds = []
        if admin != prev["admin"]:
            prefix = "" if admin == "up" else "no "
            af_cmds.append("  %sneighbor %s activate" % (prefix, nbr))
        if enc != prev["enc"]:
            prefix = "" if enc else "no "
            af_cmds.append("  %sneighbor %s encapsulation-srv6" % (prefix, nbr))
        if af_cmds:
            cmds += [" address-family %s" % family] + af_cmds + [" exit-address-family"]
        if len(cmds) == 1:
            return True
        cmds.append("exit")
        self.cfg_mgr.push_list(cmds)
        self.applied[key] = {"admin": admin, "enc": enc, "asn": remote_as}
        log_info("BGP_NEIGHBOR_AF %s admin %s encapsulation-srv6 %s" % (key, admin, enc))
        return True

    def del_handler(self, key):
        parsed = self._parse(key)
        prev = self.applied.pop(key, None)
        if parsed is None or not prev:
            return
        vrf, nbr, family = parsed
        asn = self._asn_for(vrf)
        if not asn:
            return
        cmds = [_router(asn, vrf), " address-family %s" % family]
        if prev["admin"] == "up":
            cmds.append("  no neighbor %s activate" % nbr)
        if prev["enc"]:
            cmds.append("  no neighbor %s encapsulation-srv6" % nbr)
        if len(cmds) == 2:
            return
        cmds += [" exit-address-family", "exit"]
        self.cfg_mgr.push_list(cmds)

    @staticmethod
    def _parse(key):
        parts = key.split("|")
        if len(parts) != 3 or parts[2] not in VPN_AFI_SAFI:
            return None
        return parts[0], parts[1], VPN_AFI_SAFI[parts[2]]
