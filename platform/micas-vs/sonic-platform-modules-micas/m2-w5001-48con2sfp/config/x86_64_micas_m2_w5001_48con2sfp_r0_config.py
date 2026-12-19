#!/usr/bin/python
# -*- coding: UTF-8 -*-
#
# M2-W5001-48CON2SFP is the MICAS SONiC platform adaptation of the
# AC51-48C2G-F-RJ wiring.  Hardware-specific values below come from the
# AC51 interface/LLD documents, while the configuration keys follow the
# common MICAS platform framework.

from platform_common import *


STARTMODULE = {
    "hal_fanctrl": 0,
    "hal_ledctrl": 0,
    "avscontrol": 0,
    "dev_monitor": 0,
    "reboot_cause": 0,
    "pmon_syslog": 0,
    "sff_temp_polling": 0,
    "generate_airflow": 0,
    "set_eth_mac": 0,
    "drv_update": 0,
    "tty_console": 0,
    "device_init_stage2": 1,
}

MANUINFO_CONF = {
    "bios": {
        "key": "BIOS",
        "head": True,
        "next": "onie"
    },
    "bios_vendor": {
        "parent": "bios",
        "key": "Vendor",
        "cmd": "dmidecode -t 0 |grep Vendor",
        "pattern": r".*Vendor",
        "separator": ":",
        "arrt_index": 1,
    },
    "bios_version": {
        "parent": "bios",
        "key": "Version",
        "cmd": "dmidecode -t 0 |grep Version",
        "pattern": r".*Version",
        "separator": ":",
        "arrt_index": 2,
    },
    "bios_date": {
        "parent": "bios",
        "key": "Release Date",
        "cmd": "dmidecode -t 0 |grep Release",
        "pattern": r".*Release Date",
        "separator": ":",
        "arrt_index": 3,
    },
    "onie": {
        "key": "ONIE",
        "next": "cpu"
    },
    "onie_date": {
        "parent": "onie",
        "key": "Build Date",
        "file": "/host/machine.conf",
        "pattern": r"^onie_build_date",
        "separator": "=",
        "arrt_index": 1,
    },
    "onie_version": {
        "parent": "onie",
        "key": "Version",
        "file": "/host/machine.conf",
        "pattern": r"^onie_version",
        "separator": "=",
        "arrt_index": 2,
    },

    "cpu": {
        "key": "CPU",
        "next": "ssd"
    },
    "cpu_vendor": {
        "parent": "cpu",
        "key": "Vendor",
        "cmd": "dmidecode --type processor |grep Manufacturer",
        "pattern": r".*Manufacturer",
        "separator": ":",
        "arrt_index": 1,
    },
    "cpu_model": {
        "parent": "cpu",
        "key": "Device Model",
        "cmd": "dmidecode --type processor | grep Version",
        "pattern": r".*Version",
        "separator": ":",
        "arrt_index": 2,
    },
    "cpu_core": {
        "parent": "cpu",
        "key": "Core Count",
        "cmd": "dmidecode --type processor | grep \"Core Count\"",
        "pattern": r".*Core Count",
        "separator": ":",
        "arrt_index": 3,
    },
    "cpu_thread": {
        "parent": "cpu",
        "key": "Thread Count",
        "cmd": "dmidecode --type processor | grep \"Thread Count\"",
        "pattern": r".*Thread Count",
        "separator": ":",
        "arrt_index": 4,
    },
    "ssd": {
        "key": "SSD",
    },
    "ssd_model": {
        "parent": "ssd",
        "key": "Device Model",
        "cmd": "smartctl -i /dev/sda |grep \"Device Model\"",
        "pattern": r".*Device Model",
        "separator": ":",
        "arrt_index": 1,
    },
    "ssd_fw": {
        "parent": "ssd",
        "key": "Firmware Version",
        "cmd": "smartctl -i /dev/sda |grep \"Firmware Version\"",
        "pattern": r".*Firmware Version",
        "separator": ":",
        "arrt_index": 2,
    },
    "ssd_user_cap": {
        "parent": "ssd",
        "key": "User Capacity",
        "cmd": "smartctl -i /dev/sda |grep \"User Capacity\"",
        "pattern": r".*User Capacity",
        "separator": ":",
        "arrt_index": 3,
    },
}

DRIVERLISTS = [
    {"name": "i2c_i801", "delay": 0},
    {"name": "r8168", "delay": 0, "reload": 0},
    {"name": "igb", "delay": 0, "reload": 0},
    {"name": "i2c_dev", "delay": 0},
    {"name": "i2c_algo_bit", "delay": 0},
    {"name": "i2c_mux", "delay":0},
    {"name": "i2c_mux_pca954x force_create_bus=1", "delay":0}, # force_deselect_on_exit=1
    {"name": "platform_common dfd_my_type=0x4075", "delay": 0},
    {"name": "fpga_i2c_ocores", "delay": 0},
    {"name": "fpga_uart_ocores", "delay":0, "removable":0},
    {"name": "fpga_pcie_uart", "delay": 0},
    {"name": "wb_pcie_dev", "delay": 0},
    {"name": "wb_pcie_dev_device", "delay": 0},
    {"name": "i2c_gpio", "delay": 0},
    {"name": "wb_gpio_d1500", "delay": 0},
    {"name": "wb_gpio_device", "delay": 0},
    {"name": "wb_i2c_gpio_device gpio_sda=17 gpio_scl=1 gpio_udelay=2", "delay": 0},
    {"name": "wb_lpc_drv", "delay": 0},
    {"name": "wb_lpc_drv_device", "delay": 0},
    {"name": "at24", "delay": 0},
    {"name": "mc_cpld", "delay": 0},
    {"name": "optoe", "delay": 0},
    {"name": "firmware_driver_cpld", "delay": 0},
    {"name": "firmware_driver_ispvme", "delay": 0},
    {"name": "firmware_driver_sysfs", "delay": 0},
    {"name": "wb_firmware_upgrade_device", "delay": 0},
]


# Only devices actually registered by the AC51 SONiC adaptation are listed.
DEVICE = [
    {"name": "24c02", "bus": 0, "loc": 0x56},
    {"name": "mc_cpld", "bus": 5, "loc": 0x30},
]


# Only physical ports 51 and 52 are SFP/SFP+.  The first entry in the
# framework arrays is the placeholder for the two RJ45 business ports.
OPTOE = [
    {"name": "optoe2", "startbus": 6, "endbus": 7},
]


# The PORT CPLD requires write-protection to be opened before changing
# the SFP TX_DISABLE register.  Clearing 0x90 enables both optical ports.
INIT_PARAM = [
    {"loc": "5-0030/sfp_protect0", "value": "0x59"},
    {"loc": "5-0030/sfp_txdis0", "value": "0x00"},
    {"loc": "5-0030/sfp_protect0", "value": "0x4e"},
]


INIT_COMMAND = [
    "balance_affinity.sh",
    "dialout_group.sh",
    "python3 /usr/local/bin/console_init_cfg.py",
]


INIT_COMMAND_STAGE2 = [
    "ethtool -G etp3 tx 4096 rx 4096",
    "ethtool -G etp4 tx 4096 rx 4096",
]


IRQ_AFFINITY_CONFIG = [
    {
        "irqs": "/sys/bus/pci/devices/0000:08:00.0/msi_irqs/",
        "cpu_affinity": ["020"],
        "way": "pcie",
    },
    {
        "irqs": "/sys/bus/pci/devices/0000:09:00.0/msi_irqs/",
        "cpu_affinity": ["010"],
        "way": "pcie",
    },
    {
        "irqs": "/sys/bus/pci/devices/0000:0a:00.0/msi_irqs/",
        "cpu_affinity": ["008", "008", "008", "008", "008"],
        "way": "pcie",
    },
    {
        "irqs": "/sys/bus/pci/devices/0000:0b:00.0/msi_irqs/",
        "cpu_affinity": ["004", "004", "004", "004", "004"],
        "way": "pcie",
    },
]


UPGRADE_SUMMARY = {
    "devtype": 0x4075,
    "slot0": {
        "subtype": 0,
        "VME": {
            "chain1": {
                "name": "CPU_MODULE_CPLD",
                "is_support_warm_upg": 0,
            },
            "chain2": {
                "name": "CPU_BOARD_CPLD",
                "is_support_warm_upg": 0,
                "init_cmd": [
                    {"cmd": "dfd_debug io_wr 0x90e 0x00", "gettype": "cmd"},
                ],
                "finish_cmd": [
                    {"cmd": "dfd_debug io_wr 0x90e 0x01", "gettype": "cmd"},
                ]
            },
            "chain3": {
                "name": "PORT_CPLD",
                "is_support_warm_upg": 0,
                "init_cmd": [
                    {"cmd": "dfd_debug io_wr 0x90e 0x01", "gettype": "cmd"},
                ],
                "finish_cmd": [
                    {"cmd": "dfd_debug io_wr 0x90e 0x00", "gettype": "cmd"},
                ]
            },
        },
        "SPI-LOGIC-DEV": {
            "chain1": {
                "name": "FPGA",
                "is_support_warm_upg": 0,
            },
        },
    },
}


PLATFORM_E2_CONF = {
    "syseeprom": [
        {
            "name": "syseeprom",
            "e2_type": "onie_tlv",
            "e2_path": "/sys/bus/i2c/devices/0-0056/eeprom",
        },
    ],
}
