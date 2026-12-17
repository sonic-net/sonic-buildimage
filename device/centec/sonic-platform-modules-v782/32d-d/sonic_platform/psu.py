#!/usr/bin/env python

from __future__ import print_function

from subprocess import Popen, PIPE, STDOUT

try:
    from sonic_platform_base.psu_base import PsuBase
except ImportError as e:
    raise ImportError("%s - required module not found" % e)

import os

class Psu(PsuBase):
    """Centec Platform-specific PSU class"""

    def __init__(self, index):
        PsuBase.__init__(self)
        self._index = index
        self.psu_path = "/sys/bus/i2c/devices/"
        self.product_name = "/product_name"
        self.serial_number = "/serial_number"
        self.vendor_name = "/vendor_name"
        self.hw_revision = "/hw_revision"
        self.psu_mapping = {
            1: "1-0050",
            2: "1-0051",
        }
        self.psu_pmbus_mapping = {
            1: "1-0058",
            2: "1-0059",
        }
        self.psu_v_out = "/psu_v_out"
        self.psu_i_out = "/psu_i_out"
        self.psu_p_out = "/psu_p_out"

    def __read_txt_file(self, file_path):
        try:
            with open(file_path, 'r') as fd:
                data = fd.read()
                return data.strip()
        except IOError:
            raise IOError("Unable to open %s file !" % file_path)
            
    def get_presence(self):
        # Prefer sysfs attribute exported by PMBus driver
        pmbus_dev = os.path.join(self.psu_path, self.psu_pmbus_mapping[self._index])
        power_on_path = os.path.join(pmbus_dev, "psu_power_on")
        try:
            val = self.__read_txt_file(power_on_path)
            return val.strip() == "1"
        except Exception:
            # Fallback: if PMBus device directory exists, treat as present
            return os.path.isdir(pmbus_dev)

    def get_powergood_status(self):
        # Prefer sysfs attribute exported by PMBus driver
        pmbus_dev = os.path.join(self.psu_path, self.psu_pmbus_mapping[self._index])
        power_good_path = os.path.join(pmbus_dev, "psu_power_good")
        try:
            val = self.__read_txt_file(power_good_path)
            return val.strip() == "1"
        except Exception:
            return False
    
    def get_model(self):
        """
        Retrieves the model number (or part number) of the device
        Returns:
            string: Model/part number of device
        """
        # Priority 1: Read from PMBus (1-005x) psu_mfr_model (clean data)
        pmbus_node = self.psu_path + self.psu_pmbus_mapping[self._index] + "/psu_mfr_model"
        try:
            node_val = self.__read_txt_file(pmbus_node)
            if node_val and node_val.strip():
                return node_val.strip()
        except Exception:
            pass

        # Priority 2: Read from EEPROM (1-005x) product_name (may have garbage data)
        node = self.psu_path + self.psu_mapping[self._index] + self.product_name
        try:
            node_val = self.__read_txt_file(node)
            if node_val and node_val.strip():
                return node_val.strip()
        except Exception:
            pass

        return "N/A"

    def get_serial(self):
        """
        Retrieves the serial number of the device
        Returns:
            string: Serial number of device
        """
        # Priority 1: Read from PMBus (1-005x) psu_mfr_serial (clean data)
        pmbus_node = self.psu_path + self.psu_pmbus_mapping[self._index] + "/psu_mfr_serial"
        try:
            node_val = self.__read_txt_file(pmbus_node)
            if node_val and node_val.strip():
                return node_val.strip()
        except Exception:
            pass

        # Priority 2: Read from EEPROM (1-005x) serial_number (may have garbage data)
        node = self.psu_path + self.psu_mapping[self._index] + self.serial_number
        try:
            node_val = self.__read_txt_file(node)
            if node_val and node_val.strip():
                return node_val.strip()
        except Exception:
            pass

        return "N/A"

    def get_revision(self):
        """
        Retrieves the hardware revision of the device

        Returns:
            string: Revision value of device
        """
        # Priority 1: Read from PMBus (1-005x) psu_mfr_revision (clean data)
        pmbus_node = self.psu_path + self.psu_pmbus_mapping[self._index] + "/psu_mfr_revision"
        try:
            node_val = self.__read_txt_file(pmbus_node)
            if node_val and node_val.strip():
                return node_val.strip()
        except Exception:
            pass

        # Priority 2: Read from EEPROM (1-005x) hw_revision (may have garbage data)
        node = self.psu_path + self.psu_mapping[self._index] + self.hw_revision
        try:
            node_val = self.__read_txt_file(node)
            if node_val and node_val.strip():
                return node_val.strip()
        except Exception:
            pass

        return "N/A"

    def get_vendor(self):
        """
        Retrieves the vendor name of the psu

        Returns:
            string: Vendor name of psu
        """
        node = self.psu_path + self.psu_mapping[self._index] + self.vendor_name
        try:
            node_val=self.__read_txt_file(node)
        except Exception:
            return "N/A"
        if node_val is None:
            return "N/A"

        return node_val   

    def get_name(self):
        return "PSU{}".format(self._index)

    def get_voltage(self):
        """
        Retrieves current PSU voltage output
        Returns:
            A float number, the output voltage in volts,
            e.g. 12.1
        """
        node = self.psu_path + self.psu_pmbus_mapping[self._index] + self.psu_v_out
        try:
            node_val=self.__read_txt_file(node)    
        except Exception:
            return 0
        if node_val is not None:
            return float(node_val)/ 1000
        else:
            return 0

    def get_current(self):
        """
        Retrieves present electric current supplied by PSU
        Returns:
            A float number, the electric current in amperes, e.g 15.4
        """
        node = self.psu_path + self.psu_pmbus_mapping[self._index] + self.psu_i_out
        try:
            node_val=self.__read_txt_file(node)    
        except Exception:
            return 0
        if node_val is not None:
            return float(node_val)/ 1000
        else:
            return 0

    def get_power(self):
        """
        Retrieves current energy supplied by PSU
        Returns:
            A float number, the power in watts, e.g. 302.6
        """
        node = self.psu_path + self.psu_pmbus_mapping[self._index] + self.psu_p_out
        try:
            node_val=self.__read_txt_file(node)    
        except Exception:
            return 0
        if node_val is not None:
            return float(node_val)/1000
        else:
            return 0

    def get_input_voltage(self):
        return None

    def get_input_current(self):
        return None

    def get_maximum_supplied_power(self):
        node = self.psu_path + self.psu_pmbus_mapping[self._index] + "/psu_mfr_pout_max"
        try:
            node_val = self.__read_txt_file(node)
        except Exception:
            return 0
        if node_val is not None:
            return float(node_val) / 1000
        else:
            return 0

    def get_temperature(self):
        node = self.psu_path + self.psu_pmbus_mapping[self._index] + "/psu_temp1_input"
        try:
            node_val = self.__read_txt_file(node)
        except Exception:
            return None
        if node_val is not None:
            return float(node_val) / 1000
        else:
            return None

    def get_temperature_high_threshold(self):
        return None

    def get_all_fans(self):
        return []

    def set_status_led(self, color):
        return True

    def get_status_led(self):
        if self.get_powergood_status():
            return "green"
        # Prefer sysfs attribute exported by PMBus driver
        pmbus_dev = os.path.join(self.psu_path, self.psu_pmbus_mapping[self._index])
        power_good_path = os.path.join(pmbus_dev, "psu_mfr_model")
        try:
            val = self.__read_txt_file(power_good_path)
            if val.strip() == "AH-CRPS1300":
                return "off"
            elif val.strip() == "G1136-1300W":
                return "amber"
        except Exception:
            return None

    def get_position_in_parent(self):
        return self._index

    def get_voltage_high_threshold(self):
        """
        Retrieves the high threshold PSU voltage output
        Returns:
            A float number, the high threshold output voltage in volts,
            e.g. 12.6
        """
        # Standard 12V PSU with ±5% tolerance
        return 12.6

    def get_voltage_low_threshold(self):
        """
        Retrieves the low threshold PSU voltage output
        Returns:
            A float number, the low threshold output voltage in volts,
            e.g. 11.4
        """
        # Standard 12V PSU with ±5% tolerance
        return 11.4

    def get_status(self):
        """
        Retrieves the operational status of the PSU
        Returns:
            A boolean value, True if PSU is operating properly, False if not
        """
        return self.get_powergood_status()

    # Sensor-related methods for voltage and current
    def get_voltage_sensor_name(self):
        """
        Retrieves the voltage sensor name for this PSU
        Returns:
            string: Sensor name, e.g. "PSU1_Voltage"
        """
        return "PSU{}_Voltage".format(self._index)

    def get_current_sensor_name(self):
        """
        Retrieves the current sensor name for this PSU
        Returns:
            string: Sensor name, e.g. "PSU1_Current"
        """
        return "PSU{}_Current".format(self._index)

    def get_voltage_sensor_value(self):
        """
        Retrieves the voltage sensor value
        Returns:
            A float number, the voltage value in volts
        """
        return self.get_voltage()

    def get_current_sensor_value(self):
        """
        Retrieves the current sensor value
        Returns:
            A float number, the current value in amperes
        """
        return self.get_current()

    def get_voltage_sensor_status(self):
        """
        Retrieves the voltage sensor status (operational or not)
        Returns:
            A string, "OK" if operational, "FAULT" if not
        """
        if not self.get_presence():
            return "NOT_PRESENT"
        if not self.get_powergood_status():
            return "FAULT"
        return "OK"

    def get_current_sensor_status(self):
        """
        Retrieves the current sensor status (operational or not)
        Returns:
            A string, "OK" if operational, "FAULT" if not
        """
        if not self.get_presence():
            return "NOT_PRESENT"
        if not self.get_powergood_status():
            return "FAULT"
        return "OK"
