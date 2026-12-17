#!/usr/bin/env python

#############################################################################
# Celestica
#
# Thermal contains an implementation of SONiC Platform Base API and
# provides the thermal device status which are available in the platform
#
#############################################################################

import os
import os.path

try:
    from sonic_platform_base.thermal_base import ThermalBase
except ImportError as e:
    raise ImportError(str(e) + "- required module not found")


class Thermal(ThermalBase):
    """Platform-specific Thermal class"""

    THERMAL_NAME_LIST = ["CPU", "ASIC", "NST175"]
    CPUBOARD_SS_PATH = "/sys/class/hwmon/hwmon0"
    ASIC_NST175_0_SS_PATH = "/sys/class/hwmon/hwmon1"
    ASIC_NST175_1_SS_PATH = "/sys/class/hwmon/hwmon2"

    # NST175 only exposes temp1_crit / temp1_crit_hyst in hardware. There is no
    # temp1_max, so the warning point has to be maintained in software.
    NST175_HIGH_THRESHOLD = 70.0

    # Fallbacks used only when the sysfs node is missing or unreadable.
    DEFAULT_HIGH_THRESHOLD = {
        0: 83.0,                      # coretemp temp1_max
        1: NST175_HIGH_THRESHOLD,     # ASIC (NST175 0x48)
        2: NST175_HIGH_THRESHOLD,     # NST175 (0x49)
    }
    DEFAULT_CRITICAL_THRESHOLD = {
        0: 105.0,                     # coretemp temp1_crit
        1: 80.0,                      # NST175 temp1_crit
        2: 80.0,                      # NST175 temp1_crit
    }

    def __init__(self, thermal_index):
        self.index = thermal_index
        self.low_threshold = float(0)
        self._minimum_recorded = None
        self._maximum_recorded = None

        # Set hwmon path based on index
        # index 0 -> CPU, index 1 -> ASIC (NST175 0x48), index 2 -> NST175 (0x49)
        if self.index == 0:
            self.hwmon_path = self.CPUBOARD_SS_PATH
            self.ss_index = 1
        elif self.index == 1:
            self.hwmon_path = self.ASIC_NST175_0_SS_PATH
            self.ss_index = 1
        elif self.index == 2:
            self.hwmon_path = self.ASIC_NST175_1_SS_PATH
            self.ss_index = 1
        else:
            self.hwmon_path = None
            self.ss_index = 1

        if self.index < len(self.THERMAL_NAME_LIST):
            self.ss_key = self.THERMAL_NAME_LIST[self.index]
        else:
            self.ss_key = "Unknown"

        # High threshold is the warning point. The CPU gets it from temp1_max;
        # NST175 sensors use the software warning point above.
        if self.index == 0:
            self.high_threshold = self.__read_threshold(
                "temp{}_max", self.DEFAULT_HIGH_THRESHOLD[self.index])
        else:
            self.high_threshold = float(self.DEFAULT_HIGH_THRESHOLD.get(
                self.index, 0.0))

        # Critical threshold must come from temp1_crit. temp1_crit_hyst is the
        # alarm-clear (hysteresis) point and must never be reported as critical.
        self.high_critical_threshold = self.__read_threshold(
            "temp{}_crit", self.DEFAULT_CRITICAL_THRESHOLD.get(self.index, 0.0))

    def __read_txt_file(self, file_path):
        try:
            with open(file_path, 'r') as fd:
                data = fd.read()
                return data.strip()
        except IOError:
            raise IOError("Unable to open %s file !" % file_path)

    def __get_temp(self, temp_file):
        temp_file_path = os.path.join(self.hwmon_path, temp_file)
        raw_temp = self.__read_txt_file(temp_file_path)
        temp = float(raw_temp)/1000
        return float("{:.3f}".format(temp))

    def __read_threshold(self, file_name, default):
        """Read a sysfs threshold (millidegrees) and return it in Celsius."""
        if not self.hwmon_path:
            return float(default)
        threshold_path = os.path.join(self.hwmon_path,
                                      file_name.format(self.ss_index))
        try:
            with open(threshold_path, 'r') as fd:
                return float(fd.read().strip()) / 1000
        except (IOError, ValueError):
            return float(default)

    def get_temperature(self):
        """
        Retrieves current temperature reading from thermal
        Returns:
            A float number of current temperature in Celsius up to nearest thousandth
            of one degree Celsius, e.g. 30.125
        """
        temp_file = "temp{}_input".format(self.ss_index)
        temp = self.__get_temp(temp_file)
        if self._minimum_recorded is None or temp < self._minimum_recorded:
            self._minimum_recorded = temp
        if self._maximum_recorded is None or temp > self._maximum_recorded:
            self._maximum_recorded = temp
        return temp

    def get_high_threshold(self):
        """
        Retrieves the high (warning) threshold temperature of thermal
        Returns:
            A float number, the high threshold temperature of thermal in Celsius
            up to nearest thousandth of one degree Celsius, e.g. 30.125
        """
        return self.high_threshold

    def set_high_threshold(self, temperature):
        """
        Sets the high (warning) threshold temperature
        Args :
            temperature: A float number up to nearest thousandth of one degree Celsius,
            e.g. 30.125
        Returns:
            A boolean, True if threshold is set successfully, False if not
        """
        self.high_threshold = float(temperature)
        return True

    def get_low_threshold(self):
        """
        Retrieves the low threshold temperature of thermal
        Returns:
            A float number, the low threshold temperature of thermal in Celsius
            up to nearest thousandth of one degree Celsius, e.g. 30.125
        """
        return self.low_threshold

    def set_low_threshold(self, temperature):
        """
        Sets the low threshold temperature
        Args :
            temperature: A float number up to nearest thousandth of one degree Celsius,
            e.g. 30.125
        Returns:
            A boolean, True if threshold is set successfully, False if not
        """
        self.low_threshold = float(temperature)
        return True

    def get_name(self):
        """
        Retrieves the name of the thermal device
            Returns:
            string: The name of the thermal device
        """
        if self.index < len(self.THERMAL_NAME_LIST):
            return self.THERMAL_NAME_LIST[self.index]
        return "Unknown"

    def get_presence(self):
        """
        Retrieves the presence of the thermal sensor
        Returns:
            bool: True if thermal sensor is present, False if not
        """
        temp_file = "temp{}_input".format(self.ss_index)
        temp_file_path = os.path.join(self.hwmon_path, temp_file)
        return os.path.isfile(temp_file_path)

    def get_status(self):
        """
        Retrieves the operational status of the device
        Returns:
            A boolean, True if device is operating properly, False if not
        """
        if not self.get_presence():
            return False

        return True

    def get_high_critical_threshold(self):
        """
        Retrieves the critical high threshold temperature of thermal
        Returns:
            A float number, the critical high threshold temperature of thermal
            in Celsius up to nearest thousandth of one degree Celsius, e.g. 30.125
        """
        return self.high_critical_threshold

    def get_low_critical_threshold(self):
        """
        Retrieves the low critical threshold temperature of thermal
        Returns:
            None or "N/A" - Low critical threshold is not available for this platform
        """
        return None

    def get_minimum_recorded(self):
        """
        Retrieves the minimum recorded temperature of thermal
        Returns:
            A float number of current temperature in Celsius up to nearest thousandth
            of one degree Celsius, e.g. 30.125
        """
        return self._minimum_recorded

    def get_maximum_recorded(self):
        """
        Retrieves the maximum recorded temperature of thermal
        Returns:
            A float number of current temperature in Celsius up to nearest thousandth
            of one degree Celsius, e.g. 30.125
        """
        return self._maximum_recorded
