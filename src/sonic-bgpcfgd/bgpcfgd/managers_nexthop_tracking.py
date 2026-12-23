from swsscommon import swsscommon

from .log import log_err, log_debug
from .manager import Manager


class NexthopTrackingMgr(Manager):
    """ This class applies the NEXTHOP_TRACKING table to zebra """

    DEFAULT_VRF = "default"
    FIELDS = (
        ("ipv4_resolve_via_default", "ip nht resolve-via-default"),
        ("ipv6_resolve_via_default", "ipv6 nht resolve-via-default"),
    )

    def __init__(self, common_objs, db, table):
        """
        Initialize the object
        :param common_objs: common object dictionary
        :param db: name of the db
        :param table: name of the table in the db
        """
        super(NexthopTrackingMgr, self).__init__(
            common_objs,
            [("CONFIG_DB", swsscommon.CFG_DEVICE_METADATA_TABLE_NAME, "localhost")],
            db,
            table,
        )

    def set_handler(self, key, data):
        """ Implementation of 'SET' command. A field that is not set gets its default """
        self.__apply(key, data)
        return True

    def del_handler(self, key):
        """ Implementation of 'DEL' command. All fields get their defaults """
        self.__apply(key, {})

    def __apply(self, vrf, data):
        # Unset fields are pushed with their default so that a field removed from the row is reset
        cmd_list = []
        for field, cmd in self.FIELDS:
            value = data.get(field)
            if value is None:
                enable = self.__default(vrf, field)
            elif value in ("true", "false"):
                enable = value == "true"
            else:
                log_err("NexthopTrackingMgr: invalid %s value '%s' for VRF %s" % (field, value, vrf))
                continue
            cmd_list.append(cmd if enable else "no " + cmd)
        if not cmd_list:
            return
        if vrf != self.DEFAULT_VRF:
            cmd_list = ["vrf %s" % vrf] + [" " + cmd for cmd in cmd_list] + ["exit-vrf"]
        self.cfg_mgr.push_list(cmd_list)
        log_debug("NexthopTrackingMgr: VRF %s scheduled for updates: %s" % (vrf, cmd_list))

    def __default(self, vrf, field):
        """ Same defaults as zebra.interfaces.conf.j2 renders at boot; other VRFs keep zebra's default """
        if vrf != self.DEFAULT_VRF:
            return True
        if field == "ipv6_resolve_via_default":
            return False
        return not self.__is_public_cloudtype()

    def __is_public_cloudtype(self):
        table = swsscommon.CFG_DEVICE_METADATA_TABLE_NAME
        if not self.directory.path_exist("CONFIG_DB", table, "localhost/cloudtype"):
            return False
        cloudtype = self.directory.get_slot("CONFIG_DB", table)["localhost"]["cloudtype"]
        return (cloudtype or "").lower() == "public"
