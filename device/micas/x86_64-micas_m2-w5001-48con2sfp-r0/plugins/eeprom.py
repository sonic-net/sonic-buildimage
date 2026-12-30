#!/usr/bin/env python3

try:
    from sonic_eeprom import eeprom_tlvinfo
except ImportError as error:
    raise ImportError(str(error) + " - required module not found") from error


class board(eeprom_tlvinfo.TlvInfoDecoder):
    def __init__(self, name, path, cpld_root, ro):
        self.eeprom_path = "/sys/bus/i2c/devices/0-0056/eeprom"
        super(board, self).__init__(self.eeprom_path, 0, "", True)
