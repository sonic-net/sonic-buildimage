#!/usr/bin/env python_nos
# -*- coding: UTF-8 -*-
from platform_common import *

STARTMODULE = {
    'hal_fanctrl': 1,
    'hal_ledctrl': 1,
    'avscontrol': 0,
    'dev_monitor': 1,
    'set_eth_mac': 0,
    'sff_temp_polling': 1,
    'generate_airflow': 1,
    'sfp_highest_temperature': 0,
    'sff_polling': 0,
}

DRIVERLISTS = [
    {"name": "i2c_i801", "delay": 0},
    {"name": "wb_logic_dev_common", "delay": 0},
    {"name": "wb_i2c_dev", "delay": 0},
    {"name": "regmap_i2c", "delay": 0},
    {"name": "i2c_algo_bit", "delay": 0},
    {"name": "i2c_gpio", "delay": 0},
    {"name": "i2c_dev", "delay": 0},
    {"name": "i2c_mux", "delay": 0},
    {"name": "wb_i2c_gpio_device gpio_sda=181 gpio_scl=180 gpio_chip_name=INTC3001:00 bus_num=1", "delay": 0},
    {"name": "wb_i2c_mux_pca9641", "delay": 0},
    {"name": "wb_i2c_mux_pca954x", "delay": 0},
    {"name": "wb_fpga_pcie", "delay": 0},
    {"name": "wb_pcie_dev", "delay": 0},
    {"name": "wb_lpc_drv", "delay": 0},
    {"name": "wb_io_dev", "delay": 0},
    {"name": "wb_indirect_dev", "delay": 0},
    {"name": "wb_indirect_dev_device", "delay": 0},
    {"name": "wb_fpga_i2c_bus_drv", "delay": 0},
    {"name": "wb_fpga_pca954x_drv", "delay": 0},
    {"name": "mdio_bitbang", "delay": 0},
    {"name": "mdio_gpio", "delay": 0},
    {"name": "wb_eeprom_93xx46", "delay": 0},
    {"name": "optoe", "delay": 0},
    {"name": "at24", "delay": 0},
    {"name": "wb_mac_bsc", "delay": 0},
    {"name": "wb_rc32312", "delay": 0},
    {"name": "lm75", "delay": 0},
    {"name": "pmbus_core", "delay": 0},
    {"name": "wb_csu550", "delay": 0},
    {"name": "ucd9000", "delay": 0},
    {"name": "xdpe12284", "delay": 0},
    {"name": "wb_xdpe132g5c_pmbus", "delay": 0},
    {"name": "wb_xdpe132g5c", "delay": 0},
    {"name": "wb_vr_common", "delay": 0},

    {"name": "wb_pcie_dev_device", "delay": 0},
    {"name": "wb_io_dev_device", "delay": 0},
    {"name": "wb_fpga_i2c_bus_device", "delay": 0},

    {"name": "wb_i2c_mux_pca954x_device", "delay": 0},
    {"name": "wb_fpga_pca954x_device", "delay": 0},
    {"name": "wb_i2c_dev_device", "delay": 0},
    {"name": "wb_mdio_gpio_device gpio_mdc=69 gpio_mdio=70 gpio_chip_name=INTC3001:00", "delay": 0},
    {"name": "wb_vr_common_device", "delay": 0},
    {"name": "platform_common dfd_my_type=0x4158", "delay": 1},

    {"name": "hw_test", "delay": 0},
    {"name": "wb_spd", "delay": 0},
    {"name": "wb_mdio_dev", "delay": 0},
    {"name": "wb_switch_dev", "delay": 0},

    {"name": "s3ip_sysfs", "delay": 0},
    {"name": "wb_switch_driver", "delay": 0},
    {"name": "syseeprom_device_driver", "delay": 0},
    {"name": "eeprom_device_driver", "delay": 0},
    {"name": "fan_device_driver", "delay": 0},
    {"name": "cpld_device_driver", "delay": 0},
    {"name": "sysled_device_driver", "delay": 0},
    {"name": "psu_device_driver", "delay": 0},
    {"name": "transceiver_device_driver", "delay": 0},
    {"name": "temp_sensor_device_driver", "delay": 0},
    {"name": "vol_sensor_device_driver", "delay": 0},
    {"name": "curr_sensor_device_driver", "delay": 0},
    {"name": "fpga_device_driver", "delay": 0},
    {"name": "wb_wdt", "delay": 0},
    {"name": "wb_wdt_device", "delay": 0},
    {"name": "watchdog_device_driver", "delay": 0},
]

DEVICE = [
        # eeprom
        {"name": "24c02", "bus":1, "loc":0x56},
        {"name": "24c02", "bus":1, "loc":0x57},
        {"name": "24c02", "bus":108, "loc":0x50},
        {"name": "24c02", "bus":109, "loc":0x50},
        {"name": "24c02", "bus":123, "loc":0x57},
        {"name": "24c02", "bus":127, "loc":0x57},
        {"name": "24c02", "bus":132, "loc":0x57},
        {"name": "24c02", "bus":164, "loc":0x57},
        {"name": "24c128", "bus":165, "loc":0x50},
        {"name": "24c64", "bus":118, "loc":0x50},
        {"name": "24c64", "bus":119, "loc":0x50},
        {"name": "24c64", "bus":120, "loc":0x50},
        {"name": "24c64", "bus":121, "loc":0x50},

        # PSU
        {"name": "wb_psu", "bus":108, "loc":0x58},
        {"name": "wb_psu", "bus":109, "loc":0x58},

        # temp
        {"name": "lm75", "bus":117, "loc":0x4b},
        {"name": "lm75", "bus":122, "loc":0x4e},
        {"name": "lm75", "bus":124, "loc":0x4b},
        {"name": "lm75", "bus":140, "loc":0x4b},
        {"name": "lm75", "bus":141, "loc":0x4f},
        {"name": "ct7318", "bus":142, "loc":0x4c},
        {"name": "ct7318", "bus":143, "loc":0x4c},

        # ucd90160
        {"name": "ucd90160", "bus":134, "loc":0x5b},
        {"name": "ucd90160", "bus":135, "loc":0x5f},
        {"name": "ucd90160", "bus":148, "loc":0x5b},
        {"name": "ucd90160", "bus":149, "loc":0x5b},
        {"name": "wb_ucd9081", "bus":138, "loc":0x68},

        # rc32312
        {"name": "wb_rc32312", "bus":165, "loc":0x09},

        # mac
        {"name": "wb_mac_bsc_th5", "bus":144, "loc":0x44},

        # xdpe
        {"name": "wb_xdpe132g5c", "bus":150, "loc":0x10},
        {"name": "wb_xdpe132g5c", "bus":151, "loc":0x1d},
        {"name": "wb_xdpe132g5c", "bus":152, "loc":0x1d},
]

INIT_COMMAND = [
    {"path": "/dev/cpld3", "offset": 0x24, "value": 0, "gettype": "devfile"},
    {"path": "/dev/cpld4", "offset": 0xc6, "value": 0x01, "gettype": "devfile"},
    {"path": "/dev/cpld3", "offset": 0xef, "value": 0x01, "gettype": "devfile"},
    # 132G5 i2c address configuration
    {"loc": "/sys/bus/i2c/devices/151-004d/i2c_addr", "value": 0x1d, "gettype": "sysfs"},
    {"loc": "/sys/bus/i2c/devices/152-004d/i2c_addr", "value": 0x1d, "gettype": "sysfs"},
    {"path": "/dev/cpld5", "offset": 0x36, "value": 0x0f, "gettype": "devfile"},
    {
        "gettype": "bit_wr", "mask": 0xfc, "value": 0x03,
        "val_config": {"gettype": "devfile", "path": "/dev/cpld2", "offset": 0x80, "read_len": 1},
    },
]


# Run from the Credo service after the platform driver creates /dev/cpld2.
KR_INIT_COMMAND = [
    {
        "gettype": "bit_wr", "mask": 0xfc, "value": 0x03,
        "val_config": {"gettype": "devfile", "path": "/dev/cpld2", "offset": 0x80, "read_len": 1},
    },
    {
        "gettype": "bit_wr", "mask": 0xfc, "value": 0x00,
        "val_config": {"gettype": "devfile", "path": "/dev/cpld2", "offset": 0x58, "read_len": 1},
    },
]


def init_kr_sfp():
    from platform_util import get_value_once, set_value

    for command in KR_INIT_COMMAND:
        success, message = set_value(command)
        if not success:
            raise SystemExit(message)

        register = command["val_config"]
        success, value = get_value_once(register)
        if not success:
            raise SystemExit(value)
        if (value & ~command["mask"]) != command["value"]:
            raise SystemExit(f"KR SFP register {register['offset']:#04x} readback mismatch: {value:#04x}")
        print(f"KR SFP register {register['offset']:#04x} = {value:#04x}")


OPTOE = [
    {"name": "optoe2", "startbus": 125, "endbus": 126},
    {"name": "optoe3", "startbus": 501, "endbus": 564},
]

# ===== DEV_MONITOR_PARAM =====
DEV_MONITOR_PARAM = {
    'polling_time': 10,
    'fans': [
        {'name': 'fan1',
         'present': {'gettype': 'i2c', 'bus': 116, 'loc': 0x0d, 'offset': 0x5b, 'presentbit': 0, 'okval': 0},
         'device': [{'id': 'fan1frue2', 'name': '24c64', 'bus': 118, 'loc': 0x50, 'attr': 'eeprom'}]},
        {'name': 'fan2',
         'present': {'gettype': 'i2c', 'bus': 116, 'loc': 0x0d, 'offset': 0x5b, 'presentbit': 1, 'okval': 0},
         'device': [{'id': 'fan2frue2', 'name': '24c64', 'bus': 119, 'loc': 0x50, 'attr': 'eeprom'}]},
        {'name': 'fan3',
         'present': {'gettype': 'i2c', 'bus': 116, 'loc': 0x0d, 'offset': 0x5b, 'presentbit': 2, 'okval': 0},
         'device': [{'id': 'fan3frue2', 'name': '24c64', 'bus': 120, 'loc': 0x50, 'attr': 'eeprom'}]},
        {'name': 'fan4',
         'present': {'gettype': 'i2c', 'bus': 116, 'loc': 0x0d, 'offset': 0x5b, 'presentbit': 3, 'okval': 0},
         'device': [{'id': 'fan4frue2', 'name': '24c64', 'bus': 121, 'loc': 0x50, 'attr': 'eeprom'}]},
    ],
    'others': [
        {'name': 'eeprom',
         'device': [{'id': 'eeprom_1', 'name': '24c02', 'bus': 1, 'loc': 0x56, 'attr': 'eeprom'},
                    {'id': 'eeprom_2', 'name': '24c02', 'bus': 1, 'loc': 0x57, 'attr': 'eeprom'}]},
        {'name': 'lm75',
         'device': [{'id': 'lm75_1', 'name': 'wb_lm75', 'bus': 117, 'loc': 0x4b, 'attr': 'hwmon'},
                    {'id': 'lm75_2', 'name': 'wb_lm75', 'bus': 122, 'loc': 0x4e, 'attr': 'hwmon'},
                    {'id': 'lm75_3', 'name': 'wb_lm75', 'bus': 124, 'loc': 0x4b, 'attr': 'hwmon'},
                    {'id': 'lm75_4', 'name': 'wb_lm75', 'bus': 140, 'loc': 0x4b, 'attr': 'hwmon'},
                    {'id': 'lm75_5', 'name': 'wb_lm75', 'bus': 141, 'loc': 0x4f, 'attr': 'hwmon'}]},
        {'name': 'ct7318',
         'device': [{'id': 'ct7318_1', 'name': 'ct7318', 'bus': 142, 'loc': 0x4c, 'attr': 'hwmon'},
                    {'id': 'ct7318_2', 'name': 'ct7318', 'bus': 143, 'loc': 0x4c, 'attr': 'hwmon'}]},
    ],
}

# ===== UPGRADE_SUMMARY =====
UPGRADE_GPIO_CHIP_NAME = 'INTC3001:00'
GPIO_W49 = 49
GPIO_W48 = 48
GPIO_W56 = 56
UPGRADE_SUMMARY = {
    'slot0': {
        'subtype': 0,
        'VME': {
            'chain1': {'name': 'CPU_CPLD', 'is_support_warm_upg': 1},
            'chain2': {'name': 'BASE_CPLD', 'is_support_warm_upg': 1},
            'chain3': {'name': 'MGMT_CPLD', 'is_support_warm_upg': 1},
            'chain4': {'name': 'MAC_CPLD_A_CPLD_B', 'is_support_warm_upg': 1},
            'chain5': {'name': 'MAC_CPLD_C', 'is_support_warm_upg': 1},
            'chain6': {'name': 'FAN_CPLD', 'is_support_warm_upg': 1}
        },
        'SPI-LOGIC-DEV': {
            'chain1': {'name': 'MAC_FPGA', 'is_support_warm_upg': 1, 'init_cmd': [], 'finish_cmd': []},
            'chain2': {'name': 'MAC_FPGA_FLASH', 'is_support_warm_upg': 1, 'init_cmd': [], 'finish_cmd': []}
        },
        'SYSFS': {},
        'MTD': {},
        'TEST': {
            'fpga': [
                {'chain': 1, 'file': '/etc/.upgrade_test/0x4158/mac_fpga_test_header.bin', 'display_name': 'mac_fpga_test_header'}
            ],
            'cpld': [
                {'chain': 1, 'file': '/etc/.upgrade_test/0x4158/cpu_cpld_test_header.vme', 'display_name': 'cpu_cpld_test_header'},
                {'chain': 2, 'file': '/etc/.upgrade_test/0x4158/base_cpld_test_header.vme', 'display_name': 'base_cpld_test_header'},
                {'chain': 3, 'file': '/etc/.upgrade_test/0x4158/mgmt_cpld_test_header.vme', 'display_name': 'mgmt_cpld_test_header'},
                {'chain': 4, 'file': '/etc/.upgrade_test/0x4158/mac_cplda_cpldb_header.vme', 'display_name': 'mac_cplda_cpldb_header'},
                {'chain': 5, 'file': '/etc/.upgrade_test/0x4158/mac_cpldc_test_header.vme', 'display_name': 'mac_cpldc_test_header'},
                {'chain': 6, 'file': '/etc/.upgrade_test/0x4158/fan_cpld_test_header.vme', 'display_name': 'fan_cpld_test_header'}
            ]
        }
    },
    'BMC': {'name': 'BMC', 'init_cmd': [], 'finish_cmd': []}
}

WARM_UPGRADE_PARAM = {
    'slot0': {'VME': {}, 'SPI-LOGIC-DEV': {}, 'SYSFS': {}, 'MTD': {}}
}

# ===== DFX_PSU_BLACKBOX_RECORD =====
DFX_PSU_BLACKBOX_RECORD = [
]

# ===== DFX_UCD_MONITOR_INFO =====
DFX_UCD_MONITOR_INFO = {
    "interval": 60,
    "device_list": [
        {
            "name": "UCD90160_134_5b",
            "loc": "134-005b",
        },
        {
            "name": "UCD90160_135_5f",
            "loc": "135-005f",
        },
        {
            "name": "UCD90160_148_5b",
            "loc": "148-005b",
        },
        {
            "name": "UCD90160_149_5b",
            "loc": "149-005b",
        },
    ]
}

# ===== CLOCK_MONITOR_PARAM =====
CLOCK_MONITOR_PARAM = {
    "interval": 3,
    "cold_reboot_init_only": True,
    "clock_list": [
        {
            "name": "RC32312",
            "bus_addr": "165-0009",
            "chip_name": "rc32312",
            "clock_reg_init": [],
            "lock_status_check": [
            ],
            "clock_status_save": [
                {
                    "name": "RC32312_E2_WP",
                    "rd_config": {"gettype": "devfile", "path": "/dev/cpld3", "offset": 0x24, "read_len": 1},
                    "rd_bit": 0,
                    "gettype": "bit_rd"
                },
                {
                    "name": "RC32312_I2C_EN",
                    "rd_config": {"gettype": "devfile", "path": "/dev/cpld3", "offset": 0x24, "read_len": 1},
                    "rd_bit": 0,
                    "gettype": "bit_rd"
                },
            ],
        },
    ],
}

# ===== REBOOT_CAUSE_PARA =====
OTP_SWITCH_REBOOT_JUDGE_FILE = "/etc/.otp_switch_reboot_flag"
OTP_OTHER_REBOOT_JUDGE_FILE = "/etc/.otp_other_reboot_flag"
REBOOT_CAUSE_NON_HARDWARE = "Non-Hardware"
REBOOT_CAUSE_THERMAL_OVERLOAD_ASIC = "Thermal Overload: ASIC"
REBOOT_CAUSE_THERMAL_OVERLOAD_OTHER = "Thermal Overload: Other"
REBOOT_CAUSE_CPU_COLD_RESET = "CPU Cold Reset"
REBOOT_CAUSE_CPU_WARM_RESET = "CPU Warm Reset"
REBOOT_CAUSE_BMC_SHUTDOWN = "BMC Shutdown"
REBOOT_CAUSE_POWER_LOSS = "Power Loss"
REBOOT_CAUSE_WATCHDOG = "Watchdog"
REBOOT_CAUSE_HARDWARE_OTHER = "Hardware - Other"

REBOOT_CAUSE_PARA = {
    "reboot_cause_list": [
        {
            "name": "otp_switch_reboot",
            "monitor_point": {"gettype": "file_exist", "judge_file": OTP_SWITCH_REBOOT_JUDGE_FILE, "okval": True},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_THERMAL_OVERLOAD_ASIC},
            ],
            "finish_operation": [
                {"gettype": "cmd", "cmd": "rm -rf %s" % OTP_SWITCH_REBOOT_JUDGE_FILE},
            ],
        },
        {
            "name": "otp_other_reboot",
            "monitor_point": {"gettype": "file_exist", "judge_file": OTP_OTHER_REBOOT_JUDGE_FILE, "okval": True},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_THERMAL_OVERLOAD_OTHER},
            ],
            "finish_operation": [
                {"gettype": "cmd", "cmd": "rm -rf %s" % OTP_OTHER_REBOOT_JUDGE_FILE},
            ],
        },
        {
            "name": "Cold reboot",
            "monitor_point": {"gettype": "devfile", "path": "/dev/cpld1", "offset": 0x1d, "read_len": 1, "mask": 0xf, "okval": 0x01},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_POWER_LOSS},
            ],
        },
        {
            "name": "Panic or other",
            "monitor_point": {"gettype": "devfile", "path": "/dev/cpld1", "offset": 0x1d, "read_len": 1, "mask": 0xf, "okval": 0x03},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_NON_HARDWARE},
            ],
        },
        {
            "name": "CPU Warm Reset",
            "monitor_point": {"gettype": "devfile", "path": "/dev/cpld1", "offset": 0x1d, "read_len": 1, "mask": 0xf, "okval": 0x06},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_CPU_WARM_RESET},
            ],
        },
        {
            "name": "BMC Shutdown",
            "monitor_point": {"gettype": "devfile", "path": "/dev/cpld1", "offset": 0x1d, "read_len": 1, "mask": 0xf, "okval": [0x07]},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_BMC_SHUTDOWN},
            ],
        },
        {
            "name": "CPU Cold Reset",
            "monitor_point": {"gettype": "devfile", "path": "/dev/cpld1", "offset": 0x1d, "read_len": 1, "mask": 0xf, "okval": [0x0a]},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_CPU_COLD_RESET},
            ],
        },
        {
            "name": "Watchdog reboot",
            "monitor_point": {"gettype": "devfile", "path": "/dev/cpld1", "offset": 0x1d, "read_len": 1, "mask": 0xf, "okval": 0x5},
            "record": [
                {"record_type": "file", "log": REBOOT_CAUSE_WATCHDOG},
            ],
        },
    ],
    "other_reboot_cause_record": [
        {"record_type": "file", "log": REBOOT_CAUSE_HARDWARE_OTHER},
    ],
}

# ===== REBOOT_CTRL_PARAM =====
REBOOT_CTRL_PARAM = {
    "cpu": {"path": "/dev/cpld1", "offset": 0x17, "rst_val": 0xe8, "rst_delay": 0, "gettype": "devfile"},
    "phy": {"path": "/dev/cpld1", "offset": 0x18, "rst_val": 0xe6, "rst_delay": 0, "gettype": "devfile"},
    "power": [
        {"path": "/dev/cpld1", "offset": 0xe4, "rst_val": 0x1a, "rst_delay": 0, "gettype": "devfile"},
        {"path": "/dev/cpld1", "offset": 0xe5, "rst_val": 0x1b, "rst_delay": 0, "gettype": "devfile"},
        {"path": "/dev/cpld5", "offset": 0x32, "rst_val": 0xcd, "rst_delay": 0, "gettype": "devfile"},
    ],
}
PLATFORM_SENSORS_CFG = {
    "board_temp" : {
        "class": 1,
        "source" : "s3ip",
        "type" : "temp",
    },

    "fan": {
        "class": 1,
        "source" : "s3ip",
        "type" : "fan",
    },

    "psu": {
        "class": 1,
        "source" : "s3ip",
        "type" : "psu",
    },

    "dcdc": [
        {
            "class": 1,
            "source" : "s3ip",
            "type" : "vol",
        },
        {
            "class": 1,
            "source" : "s3ip",
            "type" : "curr",
        },
    ],

    "mac_power": {
        "class": 1,
        "source" : "s3ip",
        "type" : "power",
        "include_name" : [
            "XDPE_VDD_CORE_W",
        ],
    },

    "power": {
        "class": 1,
        "source" : "s3ip",
        "type" : "power",
        "exclude_name" : [
            "XDPE_VDD_CORE_W",
        ],
    },
}
# ===== PMON_SYSLOG_STATUS =====
PMON_SYSLOG_STATUS = {
    "polling_time": 3,
    "sffs": {
        "present": {"path": ["/sys/s3ip/transceiver/*/present"], "ABSENT": 0},
        "nochangedmsgflag": 0,
        "nochangedmsgtime": 60,
        "noprintfirsttimeflag": 1,
        "alias": {
            "sff1": "Ethernet0",
            "sff2": "Ethernet4",
            "sff3": "Ethernet8",
            "sff4": "Ethernet12",
            "sff5": "Ethernet16",
            "sff6": "Ethernet20",
            "sff7": "Ethernet24",
            "sff8": "Ethernet28",
            "sff9": "Ethernet32",
            "sff10": "Ethernet36",
            "sff11": "Ethernet40",
            "sff12": "Ethernet44",
            "sff13": "Ethernet48",
            "sff14": "Ethernet52",
            "sff15": "Ethernet56",
            "sff16": "Ethernet60",
            "sff17": "Ethernet64",
            "sff18": "Ethernet68",
            "sff19": "Ethernet72",
            "sff20": "Ethernet76",
            "sff21": "Ethernet80",
            "sff22": "Ethernet84",
            "sff23": "Ethernet88",
            "sff24": "Ethernet92",
            "sff25": "Ethernet96",
            "sff26": "Ethernet100",
            "sff27": "Ethernet104",
            "sff28": "Ethernet108",
            "sff29": "Ethernet112",
            "sff30": "Ethernet116",
            "sff31": "Ethernet120",
            "sff32": "Ethernet124",
            "sff33": "Ethernet128",
            "sff34": "Ethernet132",
            "sff35": "Ethernet136",
            "sff36": "Ethernet140",
            "sff37": "Ethernet144",
            "sff38": "Ethernet148",
            "sff39": "Ethernet152",
            "sff40": "Ethernet156",
            "sff41": "Ethernet160",
            "sff42": "Ethernet164",
            "sff43": "Ethernet168",
            "sff44": "Ethernet172",
            "sff45": "Ethernet176",
            "sff46": "Ethernet180",
            "sff47": "Ethernet184",
            "sff48": "Ethernet188",
            "sff49": "Ethernet192",
            "sff50": "Ethernet196",
            "sff51": "Ethernet200",
            "sff52": "Ethernet204",
            "sff53": "Ethernet208",
            "sff54": "Ethernet212",
            "sff55": "Ethernet216",
            "sff56": "Ethernet220",
            "sff57": "Ethernet224",
            "sff58": "Ethernet228",
            "sff59": "Ethernet232",
            "sff60": "Ethernet236",
            "sff61": "Ethernet240",
            "sff62": "Ethernet244",
            "sff63": "Ethernet248",
            "sff64": "Ethernet252",
            "sff65": "Ethernet256",
            "sff66": "Ethernet257",
        }
    },
    "fans": {
        "present": {"path": ["/sys/s3ip/fan/*/present"], "ABSENT": 0},
        "status": [
            {"path": "/sys/s3ip/fan/%s/status", "okval": 1},
        ],
        "nochangedmsgflag": 1,
        "nochangedmsgtime": 60,
        "noprintfirsttimeflag": 0,
        "alias": {
            "fan1": "FAN1",
            "fan2": "FAN2",
            "fan3": "FAN3",
            "fan4": "FAN4",
        }
    },
    "psus": {
        "present": {"path": ["/sys/s3ip/psu/*/present"], "ABSENT": 0},
        "status": [
            {"path": "/sys/s3ip/psu/%s/hw_status", "okval": 1},
        ],
        "nochangedmsgflag": 1,
        "nochangedmsgtime": 60,
        "noprintfirsttimeflag": 0,
        "alias": {
            "psu1": "PSU1",
            "psu2": "PSU2",
        }
    },
}

# ===== HAL_MONITOR =====
HAL_MONITOR = {
    "openloop": {
        "linear": {
            "name": "linear",
            "flag": 0,
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "K": 11,
            "tin_min": 38,
        },
        "curve": {
            "name": "curve",
            "flag": 1,
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "a": -0.38,
            "b": 33.68,
            "c": -476,
            "tin_min": 27,
        },
    },

    "pid": {
        "CPU_TEMP": {
            "name": "CPU_TEMP",
            "flag": 1,
            "type": "duty",
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "Kp": 1.5,
            "Ki": 0.3,
            "Kd": 0.3,
            "target": 80,
            "value": [None, None, None],
        },
        "SWITCH_TEMP": {
            "name": "SWITCH_TEMP",
            "flag": 1,
            "type": "duty",
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "Kp": 1.5,
            "Ki": 0.3,
            "Kd": 0.3,
            "target": 90,
            "value": [None, None, None],
        },
        "OUTLET_TEMP": {
            "name": "OUTLET_TEMP",
            "flag": 1,
            "type": "duty",
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "Kp": 2,
            "Ki": 0.4,
            "Kd": 0.3,
            "target": 65,
            "value": [None, None, None],
        },
        "SFF_TEMP": {
            "name": "SFF_TEMP",
            "flag": 1,
            "type": "duty",
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "Kp": 2,
            "Ki": 0.3,
            "Kd": 0,
            "target": 65,
            "value": [None, None, None],
        },
        "MOS_TEMP": {
            "name": "MOS_TEMP",
            "flag": 1,
            "type": "duty",
            "pwm_min": 0x80,
            "pwm_max": 0xff,
            "Kp": 1,
            "Ki": 0.1,
            "Kd": 0.3,
            "target": 97,
            "value": [None, None, None],
        },
    },

    "temps_threshold": {
        "CPU_TEMP": {"name": "cpu_temp", "warning": 95, "critical": 99},
        "INLET_TEMP": {"name": "air_inlet", "warning": 50, "critical": 55, "fix": -1},
        "OUTLET_TEMP": {"name": "OUTLET_TEMP", "warning": 70, "critical": 75, "multiple_name": ["air_outlet-1", "air_outlet-2"]},
        "SFF_TEMP": {"name": "SFF_TEMP", "warning": 999, "critical": 1000, "invalid": -10000, "error": -9999, "ignore_threshold": 1},
        "BOARD_TEMP": {"name": "BOARD_TEMP", "warning": 95, "critical": 100, "multiple_name": ["board-1", "board-2", "board-3", "board-4"]},
        "MOS_TEMP": {"name": "MOS_TEMP", "warning": 115, "critical": 125, "multiple_name": ["board-mos-1", "board-mos-2", "board-mos-3"]},
        "SWITCH_TEMP": {"name": "SWITCH_TEMP", "warning": 100, "critical": 105, "invalid": -100000, "error": -99999, "multiple_name": ["switch-1"]},
    },

    "fancontrol_para": {
        "interval": 5,
        "max_pwm": 0xff,
        "min_pwm": 0x80,
        "abnormal_pwm": 0xff,
        "warning_pwm": 0xff,
        "temp_invalid_pid_pwm": 0x80,
        "temp_error_pid_pwm": 0x80,
        "temp_fail_num": 3,
        "check_temp_fail": [
            {"temp_name": "INLET_TEMP"},
            {"temp_name": "OUTLET_TEMP"},
            {"temp_name": "BOARD_TEMP"},
            {"temp_name": "MOS_TEMP"},
            {"temp_name": "SWITCH_TEMP"},
        ],
        "temp_warning_num": 3,
        "temp_critical_num": 3,
        "temp_warning_countdown": 60,
        "temp_critical_countdown": 60,
        "rotor_error_count": 6,
        "inlet_mac_diff": 999,
        "check_crit_reboot_flag": 1,
        "check_crit_reboot_num": 3,
        "check_crit_sleep_time": 20,
        "psu_fan_control": 1,
        "psu_absent_fullspeed_num": 0xff,
        "fan_absent_fullspeed_num": 1,
        "deal_all_fan_error_method_flag": 1,
        "all_fan_error_switch_temp_critical_temp": 80,
        "all_fan_error_recover_log": "Power off base and mac board.",
        # TODO(0x4158): /sys/s3ip/system/mac_board_reset has no counterpart in plat_sysfs
        # (no board-level reset node); value kept identical to legacy, pending separate handling.
        "all_fan_error_recover_cmd": "echo 1  > /sys/s3ip/system/mac_board_reset  ",
        "all_fan_error_check_crit_reboot_num": 3,
        "all_fan_error_check_crit_sleep_time": 2,
    },

    "ledcontrol_para": {
        "checkpsu": 1,
        "psu_amber_num": 1,
        "fan_amber_num": 1,
    },

    "otp_reboot_judge_file": {
        "otp_switch_reboot_judge_file": "/etc/.otp_switch_reboot_flag",
        "otp_other_reboot_judge_file": "/etc/.otp_other_reboot_flag",
    },
}


AIR_FLOW_CONF = {
    "psu_fan_airflow": {
        "exhaust": ['CRPS3000CL', 'DLK3000AN12C31'],
        "intake": []
    },

    "fanairflow": {
        "exhaust": ['FAN80-02-F'],
        "intake": []
    },

    "fans": [
        {"name": "FAN1", "e2_type": "fru", "e2_path": "/sys/bus/i2c/devices/118-0050/eeprom",
         "area": "productInfoArea", "field": "productName", "decode": "fanairflow"},
        {"name": "FAN2", "e2_type": "fru", "e2_path": "/sys/bus/i2c/devices/119-0050/eeprom",
         "area": "productInfoArea", "field": "productName", "decode": "fanairflow"},
        {"name": "FAN3", "e2_type": "fru", "e2_path": "/sys/bus/i2c/devices/120-0050/eeprom",
         "area": "productInfoArea", "field": "productName", "decode": "fanairflow"},
        {"name": "FAN4", "e2_type": "fru", "e2_path": "/sys/bus/i2c/devices/121-0050/eeprom",
         "area": "productInfoArea", "field": "productName", "decode": "fanairflow"}
    ],

    "psus": [
        {"name": "PSU1", "e2_type": "fru", "e2_path": "/sys/bus/i2c/devices/108-0050/eeprom",
         "area": "productInfoArea", "field": "productPartModelName", "decode": "psu_fan_airflow"},
        {"name": "PSU2", "e2_type": "fru", "e2_path": "/sys/bus/i2c/devices/109-0050/eeprom",
         "area": "productInfoArea", "field": "productPartModelName", "decode": "psu_fan_airflow"}
    ]
}


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--init-kr-sfp"]:
        raise SystemExit("Usage: x86_64_micas_m2_w6940_64qc_r0_config.py --init-kr-sfp")
    init_kr_sfp()
