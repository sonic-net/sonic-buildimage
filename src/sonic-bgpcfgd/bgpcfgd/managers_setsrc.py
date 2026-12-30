import jinja2
from swsscommon import swsscommon

from .log import log_err, log_warn, log_info
from .manager import Manager
from .template import TemplateFabric


class ZebraSetSrc(Manager):
    """ This class initialize "set src" settings for zebra """
    def __init__(self, common_objs, db, table):
        """
        Initialize the object
        :param common_objs: common object dictionary
        :param db: name of the db
        :param table: name of the table in the db
        """
        super(ZebraSetSrc, self).__init__(
            common_objs,
            [],
            db,
            table,
        )
        tf = common_objs['tf']
        self.zebra_set_src_template = tf.from_file("zebra/zebra.set_src.conf.j2")
        self.zebra_unset_src_template = tf.from_file("zebra/zebra.unset_src.conf.j2")
        self.state_interface_table = swsscommon.Table(common_objs['state_db_conn'], self.table_name)
        self.lo_ipv4 = None
        self.lo_ipv6 = None

    def set_handler(self, key, data):
        """ Implementation of 'SET' command for this class """
        self.directory.put(self.db_name, self.table_name, key, data)
        #
        if key.startswith("Loopback0|") and "state" in data and data["state"] == "ok":
            ip_addr_w_mask = key.replace("Loopback0|", "")
            slash_pos = ip_addr_w_mask.rfind("/")
            if slash_pos == -1:
                log_err("Wrong Loopback0 ip prefix: '%s'" % ip_addr_w_mask)
                return True
            ip_addr = ip_addr_w_mask[:slash_pos]
            try:
                if TemplateFabric.is_ipv4(ip_addr):
                    if self.lo_ipv4 is None:
                        self.lo_ipv4 = ip_addr
                        txt = self.zebra_set_src_template.render(rm_name="RM_SET_SRC", lo_ip=ip_addr, ip_proto="")
                    else:
                        log_warn("Update command is not supported for set src templates. current ip='%s'. new ip='%s'" % (self.lo_ipv4, ip_addr))
                        return True
                elif TemplateFabric.is_ipv6(ip_addr):
                    if self.lo_ipv6 is None:
                        self.lo_ipv6 = ip_addr
                        txt = self.zebra_set_src_template.render(rm_name="RM_SET_SRC6", lo_ip=ip_addr, ip_proto="v6")
                    else:
                        log_warn("Update command is not supported for set src templates. current ip='%s'. new ip='%s'" % (self.lo_ipv6, ip_addr))
                        return True
                else:
                    log_err("Got ambiguous ip address '%s'" % ip_addr)
                    return True
            except jinja2.TemplateError as e:
                log_err("Error while rendering 'set src' template: %s" % str(e))
                return True
            self.cfg_mgr.push(txt)
            log_info("The 'set src' configuration with Loopback0 ip '%s' has been scheduled to be added" % ip_addr)
        return True

    @staticmethod
    def _loopback_ip(key):
        if not key.startswith("Loopback0|"):
            return None

        ip_addr, separator, _ = key[len("Loopback0|"):].rpartition("/")
        return ip_addr if separator else None

    def _replacement_candidates(self, keys, deleted_key, is_ipv4):
        is_same_family = TemplateFabric.is_ipv4 if is_ipv4 else TemplateFabric.is_ipv6
        for key in sorted(keys):
            if key == deleted_key:
                continue
            ip_addr = self._loopback_ip(key)
            if ip_addr and is_same_family(ip_addr):
                yield key, ip_addr

    def _find_replacement_ip(self, deleted_key, is_ipv4):
        """Find an operational Loopback0 address even after a bgpcfgd restart."""
        try:
            keys = self.state_interface_table.getKeys()
            for key, ip_addr in self._replacement_candidates(keys, deleted_key, is_ipv4):
                found, fields = self.state_interface_table.get(key)
                if found and dict(fields).get("state") == "ok":
                    return ip_addr
        except (RuntimeError, OSError) as error:
            # DEL events are consumed once. Fall back to received SETs if
            # the authoritative table is temporarily unavailable.
            log_warn("Failed to read Loopback0 addresses from STATE_DB, using Directory cache: %s" % error)
            entries = self.directory.get_slot(self.db_name, self.table_name)
            for key, ip_addr in self._replacement_candidates(entries, deleted_key, is_ipv4):
                if entries[key].get("state") == "ok":
                    return ip_addr

        return None

    def del_handler(self, key):
        self.directory.remove(self.db_name, self.table_name, key)

        ip_addr = self._loopback_ip(key)
        if not ip_addr:
            return True

        is_ipv4 = TemplateFabric.is_ipv4(ip_addr)
        if is_ipv4:
            selected_ip = self.lo_ipv4
            rm_name, ip_proto = "RM_SET_SRC", ""
        elif TemplateFabric.is_ipv6(ip_addr):
            selected_ip = self.lo_ipv6
            rm_name, ip_proto = "RM_SET_SRC6", "v6"
        else:
            return True

        if selected_ip is not None and selected_ip != ip_addr:
            return True

        replacement_ip = self._find_replacement_ip(key, is_ipv4)
        if selected_ip is not None and replacement_ip == selected_ip:
            return True

        try:
            if replacement_ip is None:
                txt = self.zebra_unset_src_template.render(
                    rm_name=rm_name,
                    ip_proto=ip_proto,
                )
            else:
                txt = self.zebra_set_src_template.render(
                    rm_name=rm_name,
                    lo_ip=replacement_ip,
                    ip_proto=ip_proto,
                )
        except jinja2.TemplateError as e:
            log_err("Error while rendering 'set src' template: %s" % str(e))
            return True

        self.cfg_mgr.push(txt)
        if is_ipv4:
            self.lo_ipv4 = replacement_ip
        else:
            self.lo_ipv6 = replacement_ip
        if replacement_ip is None:
            log_info("The 'set src' configuration with Loopback0 ip '%s' has been scheduled to be removed" % ip_addr)
        else:
            log_info("The 'set src' configuration has been scheduled to be updated from Loopback0 ip '%s' to '%s'" % (ip_addr, replacement_ip))
        return True
