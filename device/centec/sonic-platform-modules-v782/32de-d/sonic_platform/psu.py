#!/usr/bin/env python

from __future__ import print_function

from subprocess import Popen, PIPE, STDOUT

try:
    from sonic_platform_base.psu_base import PsuBase
except ImportError as e:
    raise ImportError("%s - required module not found" % e)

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
        cmd = 'i2cget -y 0 0x36 0x1e'
        status = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)
        if (self._index == 1):
            presence = ((status & (1 << 4)) == 0)
        elif (self._index == 2):
            presence = ((status & (1 << 1)) == 0)
        return presence

    def get_powergood_status(self):
        cmd = 'i2cget -y 0 0x36 0x1e'
        status = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)
        if (self._index == 1):
            powergood = ((status & (1 << 5)) != 0)
        elif (self._index == 2):
            powergood = ((status & (1 << 2)) != 0)
        return powergood
    
    def get_model(self):
        """
        Retrieves the model number (or part number) of the device
        Returns:
            string: Model/part number of device
        """
        node = self.psu_path + self.psu_mapping[self._index] + self.product_name
        try:
            node_val=self.__read_txt_file(node)
        except Exception:
            return "N/A"
        if node_val is None:
            return "N/A"

        return node_val    

    def get_serial(self):
        """
        Retrieves the serial number of the device
        Returns:
            string: Serial number of device
        """
        node = self.psu_path + self.psu_mapping[self._index] + self.serial_number
        try:
            node_val=self.__read_txt_file(node)
        except Exception:
            return "N/A"
        if node_val is None:
            return "N/A"

        return node_val   

    def get_revision(self):
        """
        Retrieves the hardware revision of the device

        Returns:
            string: Revision value of device
        """
        node = self.psu_path + self.psu_mapping[self._index] + self.hw_revision
        try:
            node_val=self.__read_txt_file(node)
        except Exception:
            return "N/A"
        if node_val is None:
            return "N/A"

        return node_val   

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
