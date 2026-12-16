from __future__ import annotations

import os
import time
from nexthop_utils import eeprom_utils
from sonic_platform_base.sonic_eeprom import eeprom_tlvinfo

BMC_EEPROM_PATH = "/sys/bus/i2c/devices/4-0050/eeprom"


class _SystemEepromInfoVisitor(eeprom_tlvinfo.EepromDefaultVisitor):
    """Collects each TLV under its type code; vendor extensions accumulate in a list."""

    def __init__(self):
        self.info = {}

    def visit_tlv(self, name, code, length, value):
        key = "0x%02X" % code
        if code == eeprom_tlvinfo.TlvInfoDecoder._TLV_CODE_VENDOR_EXT:
            self.info.setdefault(key, []).append(value)
        else:
            self.info[key] = value


class Eeprom(eeprom_utils.Eeprom):
    """
    BMC SONiC EEPROM handler for the BMC IDPROM on Chipmunk.

    - Uses Nexthop Eeprom subclass so Vendor Extension TLVs
      (IANA 63074 + custom field codes) map to friendly names like
      "Switch-Host Serial Number".
    """

    def __init__(self):
        # Nexthop Eeprom ctor matches TlvInfoDecoder(path, start, status, ro)
        if not os.path.exists(BMC_EEPROM_PATH):
            raise RuntimeError(f"EEPROM device not found at {BMC_EEPROM_PATH}")
        super(Eeprom, self).__init__(BMC_EEPROM_PATH, start=0, status="", ro=True)

    def get_eeprom(self):
        """
        Read EEPROM, update Redis, and return raw bytes.
        syseepromd calls this.
        """
        e = self.read_eeprom()
        # Populate STATE_DB: EEPROM_INFO|* keys
        self.update_eeprom_db(e)
        return e

    def read_eeprom(self):
        # Just delegate to base class
        return super(Eeprom, self).read_eeprom()


    def system_eeprom_info(self):
        """
        Return the full system EEPROM contents as a dictionary keyed by the
        ONIE TlvInfo type code (e.g. "0x21") with decoded values.

        Backs Chassis.get_system_eeprom_info(). Returns an empty dict if the
        EEPROM cannot be read or has no valid TlvInfo header.
        """
        try:
            e = self.read_eeprom()
        except Exception:
            return {}

        # Walk with the stock decoder rather than this class: its decoder()
        # turns vendor extensions into decoded text, and this API returns them
        # as raw hex, as the other platforms do.
        visitor = _SystemEepromInfoVisitor()
        eeprom_tlvinfo.TlvInfoDecoder(BMC_EEPROM_PATH, 0, "", True).visit_eeprom(e, visitor)
        return visitor.info
