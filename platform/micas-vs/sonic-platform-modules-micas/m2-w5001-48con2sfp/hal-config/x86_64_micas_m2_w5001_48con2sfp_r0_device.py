#!/usr/bin/python3

# W5001 PSU/FAN data comes from BMC REST. The board-level airflow and PSU
# display name are fixed, so no E2 PN-based airflow/display-name mapping is
# needed here.

psutypedecode = {
    0x00: 'N/A',
    0x01: 'AC',
    0x02: 'DC',
}

class Description:
    CPLD = "Used for managing IO modules, SFP+ modules and system LEDs"
    BIOS = "Performs initialization of hardware components during booting"
    FPGA = "Platform management controller for on-board temperature monitoring, in-chassis power"


devices = {
    "onie_e2": [
        {
            "name": "ONIE_E2",
            "e2loc": {"loc": "/sys/bus/i2c/devices/0-0056/eeprom", "way": "sysfs"},
            "airflow": "intake"
        },
    ],
    
    "thermal_config": {
        "number": 3,
    },
    
    "fan_config": {
        "num_fantrays": 2,
        "num_fans_pertray": 1,
    },

    "psu_config": {
        "number": 2
    },

    "cpld_config": {
        "number": 3
    },

    "bmc_config": {
        "number": 1
    },

    "fpga_config": {
        "number": 1,
        "fpgas": [
            {
                "name": "fpga0",
                "alias": "FPGA",
                "type": "XC7A50T-2FGG484I",
                "firmware_version": {
                    "dev_path": "/dev/fpga0",
                    "offset": 0x00,
                    "len": 4
                },
                "board_version": {
                    "dev_path": "/dev/fpga0",
                    "offset": 0x04,
                    "len": 4
                }
            }
        ]
    },

    "bios_config": {
        "number": 1,
        "bios": [
            {
                "name": "bios0",
                "alias": "BIOS",
                "type": {
                    "cmd": "dmidecode -t 0 |grep Vendor |awk -F\": \"  \'{ print $2 }\'",
                    "gettype": "cmd"
                },
                "firmware_version": {
                    "cmd": "dmidecode -t 0 |grep Version |awk -F\": \"  \'{ print $2 }\'",
                    "gettype": "cmd"
                },
                "board_version": {
                    "cmd": "dmidecode -t 0 |grep Version |awk -F\": \"  \'{ print $2 }\'",
                    "gettype": "cmd"
                }
            }
        ]
    },

    "cpu": [
        {
            "name": "cpu",
            "reboot_cause_path": "/etc/sonic/.reboot/.previous-reboot-cause.txt"
        }
    ],
    "sfps": {
        "ver": "4.0",
        # SFP objects use logical IDs 3/4 so get_name() returns Ethernet2/3.
        # IDs 1/2 are placeholders for the two RJ45 ports.
        "port_index_start": 0,
        "port_num": 4,
        "log_level": 2,
        "eeprom_retry_times": 5,
        "eeprom_retry_break_sec": 0.2,
        "presence_path": "/sys/bus/i2c/devices/i2c-5/5-0030/sfp_presence0",
        "presence_val_is_present": 0,
        "presence_bit_map": {
            "3": 0,
            "4": 1,
        },
        "eeprom_path": "/sys/bus/i2c/devices/i2c-%d/%d-0050/eeprom",
        "eeprom_path_key": [7, 7, 7, 6],
        "optoe_driver_path": "/sys/bus/i2c/devices/i2c-%d/%d-0050/dev_class",
        "optoe_driver_key": [7, 7, 7, 6],
        "tx_dis_path": "/sys/bus/i2c/devices/i2c-5/5-0030/sfp_txdis0",
        "tx_dis_protect_path": "/sys/bus/i2c/devices/i2c-5/5-0030/sfp_protect0",
        "tx_dis_protect_open": 0x59,
        "tx_dis_protect_close": 0x4e,
        # Both SFPs share sfp_txdis0; bit 0 is Ethernet2 and bit 1 is Ethernet3.
        "tx_dis_bit_map": {
            "3": 0,
            "4": 1,
        },
        "txdisable_val_is_on": 1,
        "txdisable_val_is_off": 0,
        "rx_los_path": "/sys/bus/i2c/devices/i2c-5/5-0030/sfp_rxlos0",
        "tx_fault_path": "/sys/bus/i2c/devices/i2c-5/5-0030/sfp_fault0",
    },
}
