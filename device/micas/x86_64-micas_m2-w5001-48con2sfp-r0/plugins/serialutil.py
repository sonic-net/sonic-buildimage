#!/usr/bin/env python3

import os
import subprocess


class SerialUtil:
    MIN_CONSOLE = 1
    MAX_CONSOLE = 48
    FPGA_PCI_PATH = "/sys/bus/pci/devices/0000:08:00.0"
    serial_platform_path = "/sys/bus/platform/devices/mc-uart.%d/tty/ttyMC%d/"
    console_stty_cmd = "stty -F /dev/ttyMC%d "
    CONSOLE_TO_DEVICE_MAP = {
        str(index): "/dev/ttyMC%d" % (index - 1)
        for index in range(MIN_CONSOLE, MAX_CONSOLE + 1)
    }

    def __init__(self):
        self.baudrate_sysfs_path = self.FPGA_PCI_PATH + "/mc_uart_baudrate%d"
        self.present_sysfs_path = self.FPGA_PCI_PATH + "/mc_uart_presence%d"

    def console_check(self, console):
        return 0 if self.MIN_CONSOLE <= console <= self.MAX_CONSOLE else -1

    @staticmethod
    def _read_sysfs(path):
        try:
            with open(path, "r") as input_file:
                return input_file.read().strip()
        except OSError:
            return None

    def set_console_baudrate(self, console, new_baudrate):
        if self.console_check(console):
            return -1
        device = self.CONSOLE_TO_DEVICE_MAP[str(console)]
        return subprocess.call(["stty", "-F", device, str(new_baudrate)])

    def get_console_baudrate(self, console):
        if self.console_check(console):
            return None
        value = self._read_sysfs(self.baudrate_sysfs_path % (console - 1))
        return value if value is not None and value.isdigit() else None

    def get_console_link_status(self, console):
        if self.console_check(console):
            return "Not present"
        index = console - 1
        value = self._read_sysfs(self.present_sysfs_path % (index // 8))
        if value is not None and value.isdigit():
            if int(value, 10) & (1 << (index % 8)):
                return "Present"
        return "Not present"

    def get_console_nums(self):
        return self.MAX_CONSOLE

    def get_console_device_map(self):
        return self.CONSOLE_TO_DEVICE_MAP
