#!/usr/bin/env python3

import os
import time

try:
    from sonic_sfp.sfputilbase import SfpUtilBase
except ImportError as error:
    raise ImportError(str(error) + " - required module not found") from error


class SfpUtil(SfpUtilBase):
    # W5001 has four logical ports (Ethernet0..3) in port_config.ini, with
    # the two SFP ports at index 3 and 4, sharing sfp_presence0 bits 0 and 1.
    PORT_START = 3
    PORT_END = 4
    PORTS_IN_BLOCK = 5
    SFP_DEVICE_TYPE = "optoe2"
    PORT_BUS_MAP = {
        3: 7,
        4: 6,
    }
    CPLD_ROOT = "/sys/bus/i2c/devices/i2c-5/5-0030"

    @property
    def port_start(self):
        return self.PORT_START

    @property
    def port_end(self):
        return self.PORT_END

    @property
    def sfp_ports(self):
        return [self.PORT_START, self.PORT_END]

    @property
    def qsfp_ports(self):
        return []

    @property
    def port_to_eeprom_mapping(self):
        return {
            port: "/sys/bus/i2c/devices/i2c-%d/%d-0050/eeprom" % (bus, bus)
            for port, bus in self.PORT_BUS_MAP.items()
        }

    def _get_port_bit(self, port_num):
        if port_num not in self.sfp_ports:
            return None
        return port_num - self.PORT_START

    @staticmethod
    def _read_hex(path):
        with open(path, "r") as input_file:
            return int(input_file.read().strip(), 16)

    @staticmethod
    def _write_hex(path, value):
        with open(path, "w") as output:
            output.write("0x%02x" % value)

    def _get_port_eeprom_path(self, port_num, devid):
        eeprom_path = self.port_to_eeprom_mapping.get(port_num)
        if eeprom_path and os.path.exists(eeprom_path):
            return eeprom_path
        bus = self.PORT_BUS_MAP.get(port_num)
        if bus is None:
            return None
        adapter_path = "/sys/class/i2c-adapter/i2c-%d" % bus
        client_path = "%s/%d-0050" % (adapter_path, bus)
        if not os.path.exists(client_path):
            try:
                with open(adapter_path + "/new_device", "w") as new_device:
                    new_device.write("%s 0x50" % self.SFP_DEVICE_TYPE)
            except OSError:
                return None
        return client_path + "/eeprom"

    def get_presence(self, port_num):
        bit = self._get_port_bit(port_num)
        if bit is None:
            return False
        try:
            value = self._read_hex(self.CPLD_ROOT + "/sfp_presence0")
        except (OSError, ValueError):
            return False
        return not bool(value & (1 << bit))

    def get_low_power_mode(self, port_num):
        return False

    def set_low_power_mode(self, port_num, lpmode):
        return port_num in self.sfp_ports

    def reset(self, port_num):
        return port_num in self.sfp_ports

    def reset_all(self):
        return True

    def get_transceiver_change_event(self):
        return False, {}

    def tx_disable(self, port_num, disable):
        bit = self._get_port_bit(port_num)
        if bit is None or not self.get_presence(port_num):
            return False
        protect_path = self.CPLD_ROOT + "/sfp_protect0"
        txdisable_path = self.CPLD_ROOT + "/sfp_txdis0"
        try:
            self._write_hex(protect_path, 0x59)
            value = self._read_hex(txdisable_path)
            if disable:
                value |= 1 << bit
            else:
                value &= ~(1 << bit)
            self._write_hex(txdisable_path, value)
        except OSError:
            return False
        finally:
            try:
                self._write_hex(protect_path, 0x4e)
            except OSError:
                pass
        return True
