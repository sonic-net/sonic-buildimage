#!/usr/bin/python3
#############################################################################
#
# Module contains an implementation of SONiC Platform Base API and
# provides the platform information
#
#############################################################################
import os
import time
import syslog
import traceback
import re
import collections
#import subprocess
#import sonic_device_util
from ctypes import create_string_buffer
from subprocess import Popen, PIPE, STDOUT
from sonic_py_common import device_info

try:
    from sonic_platform.platform_intf import platform_get_optoe_type, platform_set_optoe_type
    from sonic_platform_base.sonic_xcvr.sfp_optoe_base import SfpOptoeBase

except ImportError as e:
    raise ImportError (str(e) + "- required module not found")

USR_SHARE_SONIC_PATH = "/usr/share/sonic"
HOST_DEVICE_PATH = USR_SHARE_SONIC_PATH + "/device"
CONTAINER_PLATFORM_PATH = USR_SHARE_SONIC_PATH + "/platform"


LOG_DEBUG_LEVEL  = 1
LOG_WARNING_LEVEL  = 2
LOG_ERROR_LEVEL  = 3

EEPROM_RETRY = 5
EEPROM_RETRY_BREAK_SEC = 0.2


SYSFS_VAL_IS_PRESENT = 1
SYSFS_VAL_IS_RESET = 1
SYSFS_VAL_IS_LPMODE = 1

class Sfp(SfpOptoeBase):
    """Platform-specific Sfp class"""

    QSFP_DEVICE_TYPE = 1
    SFP_DEVICE_TYPE  = 2
    CMIS_DEVICE_TYPE = 3

    # Path to FIBER sysfs
    PLATFORM_ROOT_PATH = "/usr/share/sonic/device"
    PMON_HWSKU_PATH = "/usr/share/sonic/hwsku"
    HOST_CHK_CMD = "docker > /dev/null 2>&1"

    PLATFORM = "x86_64-centec_v782_40cd_d-r0"
    HWSKU  = "V782-40cd-d"

    def __init__(self, sfp_index):
        SfpOptoeBase.__init__(self)
        self._device_type = None
        self.log_level = LOG_DEBUG_LEVEL
        self.sfp_type = None

        if os.path.isdir(CONTAINER_PLATFORM_PATH):
            platform_path = CONTAINER_PLATFORM_PATH
        else:
            platform = device_info.get_platform()
            if platform is None:
                raise
            platform_path = os.path.join(HOST_DEVICE_PATH, platform)

        port_config_file = "/".join([platform_path, self.HWSKU, "port_config.ini"])
        try:
            f = open(port_config_file)
        except:
            raise
        for line in f:
            line.strip()
            if re.search('^#', line) is not None:
                Port_cfg = collections.namedtuple('Port_cfg', line.split()[1:])
                break
        f.close()
        f = open(port_config_file)
        self._port_cfgs = [Port_cfg(*tuple((line.strip().split())))
                           for line in f if re.search('^#', line) is None]
        f.close()

        # Port number
        self.PORT_START = 256
        self.PORT_END = 0

        for port_cfg in self._port_cfgs:
            if int(port_cfg.index) <= self.PORT_START:
                self.PORT_START = int(port_cfg.index)
            elif int(port_cfg.index) >= self.PORT_END:
                self.PORT_END = int(port_cfg.index)

        # Init index
        self.index = sfp_index
        self.port_num = self.index

        # Init eeprom path
        eeprom_path = '/sys/bus/i2c/devices/i2c-{0}/{0}-0050/eeprom'
        self.port_to_eeprom_mapping = {}
        self.port_to_i2c_mapping = {
            ####V782-40CD-D does not obtain the present info of the optical through EPLD
            # mac-id: (i2c-id, epld_i2c_addr, rst_reg, rst_bit, pres_reg, pres_bit, lp_reg, lp_bit
            # Ethernet0~7
            152 : (10, 0x36, 0xc, 0, 0x11, 0, 0x17, 0),
            153 : (10, 0x36, 0xc, 0, 0x11, 0, 0x17, 0),
            154 : (10, 0x36, 0xc, 0, 0x11, 0, 0x17, 0),
            155 : (10, 0x36, 0xc, 0, 0x11, 0, 0x17, 0),

            156 : (11, 0x36, 0xc, 1, 0x11, 1, 0x17, 1),
            157 : (11, 0x36, 0xc, 1, 0x11, 1, 0x17, 1),
            158 : (11, 0x36, 0xc, 1, 0x11, 1, 0x17, 1),
            159 : (11, 0x36, 0xc, 1, 0x11, 1, 0x17, 1),
            
            144 : (12, 0x36, 0xc, 2, 0x11, 2, 0x17, 2),
            145 : (12, 0x36, 0xc, 2, 0x11, 2, 0x17, 2),
            146 : (12, 0x36, 0xc, 2, 0x11, 2, 0x17, 2),
            147 : (12, 0x36, 0xc, 2, 0x11, 2, 0x17, 2),
            
            148 : (13, 0x36, 0xc, 3, 0x11, 3, 0x17, 3),
            149 : (13, 0x36, 0xc, 3, 0x11, 3, 0x17, 3),
            150 : (13, 0x36, 0xc, 3, 0x11, 3, 0x17, 3),
            151 : (13, 0x36, 0xc, 3, 0x11, 3, 0x17, 3),
            
            136 : (14, 0x36, 0xc, 4, 0x11, 4, 0x17, 4),
            137 : (14, 0x36, 0xc, 4, 0x11, 4, 0x17, 4),
            138 : (14, 0x36, 0xc, 4, 0x11, 4, 0x17, 4),
            139 : (14, 0x36, 0xc, 4, 0x11, 4, 0x17, 4),
            
            140 : (15, 0x36, 0xc, 5, 0x11, 5, 0x17, 5),
            141 : (15, 0x36, 0xc, 5, 0x11, 5, 0x17, 5),
            142 : (15, 0x36, 0xc, 5, 0x11, 5, 0x17, 5),
            143 : (15, 0x36, 0xc, 5, 0x11, 5, 0x17, 5),
            
            128 : (16, 0x36, 0xc, 6, 0x11, 6, 0x17, 6),
            129 : (16, 0x36, 0xc, 6, 0x11, 6, 0x17, 6),
            130 : (16, 0x36, 0xc, 6, 0x11, 6, 0x17, 6),
            131 : (16, 0x36, 0xc, 6, 0x11, 6, 0x17, 6),
            
            132 : (17, 0x36, 0xc, 7, 0x11, 7, 0x17, 7),
            133 : (17, 0x36, 0xc, 7, 0x11, 7, 0x17, 7),
            134 : (17, 0x36, 0xc, 7, 0x11, 7, 0x17, 7),
            135 : (17, 0x36, 0xc, 7, 0x11, 7, 0x17, 7),

            # Ethernet8~15
            120 : (18, 0x36, 0xd, 0, 0x12, 0, 0x18, 0),
            121 : (18, 0x36, 0xd, 0, 0x12, 0, 0x18, 0),
            122 : (18, 0x36, 0xd, 0, 0x12, 0, 0x18, 0),
            123 : (18, 0x36, 0xd, 0, 0x12, 0, 0x18, 0),
            
            124 : (19, 0x36, 0xd, 1, 0x12, 1, 0x18, 1),
            125 : (19, 0x36, 0xd, 1, 0x12, 1, 0x18, 1),
            126 : (19, 0x36, 0xd, 1, 0x12, 1, 0x18, 1),
            127 : (19, 0x36, 0xd, 1, 0x12, 1, 0x18, 1),
            
            112 : (20, 0x36, 0xd, 2, 0x12, 2, 0x18, 2),
            113 : (20, 0x36, 0xd, 2, 0x12, 2, 0x18, 2),
            114 : (20, 0x36, 0xd, 2, 0x12, 2, 0x18, 2),
            115 : (20, 0x36, 0xd, 2, 0x12, 2, 0x18, 2),
            
            116 : (21, 0x36, 0xd, 3, 0x12, 3, 0x18, 3),
            117 : (21, 0x36, 0xd, 3, 0x12, 3, 0x18, 3),
            118 : (21, 0x36, 0xd, 3, 0x12, 3, 0x18, 3),
            119 : (21, 0x36, 0xd, 3, 0x12, 3, 0x18, 3),
            
            104 : (22, 0x36, 0xd, 4, 0x12, 4, 0x18, 4),
            105 : (22, 0x36, 0xd, 4, 0x12, 4, 0x18, 4),
            106 : (22, 0x36, 0xd, 4, 0x12, 4, 0x18, 4),
            107 : (22, 0x36, 0xd, 4, 0x12, 4, 0x18, 4),
            
            108 : (23, 0x36, 0xd, 5, 0x12, 5, 0x18, 5),
            109 : (23, 0x36, 0xd, 5, 0x12, 5, 0x18, 5),
            110 : (23, 0x36, 0xd, 5, 0x12, 5, 0x18, 5),
            111 : (23, 0x36, 0xd, 5, 0x12, 5, 0x18, 5),
            
            96 : (24, 0x36, 0xd, 6, 0x12, 6, 0x18, 6),
            97 : (24, 0x36, 0xd, 6, 0x12, 6, 0x18, 6),
            98 : (24, 0x36, 0xd, 6, 0x12, 6, 0x18, 6),
            99 : (24, 0x36, 0xd, 6, 0x12, 6, 0x18, 6),
            
            100 : (25, 0x36, 0xd, 7, 0x12, 7, 0x18, 7),
            101 : (25, 0x36, 0xd, 7, 0x12, 7, 0x18, 7),
            102 : (25, 0x36, 0xd, 7, 0x12, 7, 0x18, 7),
            103 : (25, 0x36, 0xd, 7, 0x12, 7, 0x18, 7),

            # Ethernet16~23
            88 : (26, 0x36, 0xe, 0, 0x13, 0, 0x19, 0),
            89 : (26, 0x36, 0xe, 0, 0x13, 0, 0x19, 0),
            90 : (26, 0x36, 0xe, 0, 0x13, 0, 0x19, 0),
            91 : (26, 0x36, 0xe, 0, 0x13, 0, 0x19, 0),
            
            92 : (27, 0x36, 0xe, 1, 0x13, 1, 0x19, 1),
            93 : (27, 0x36, 0xe, 1, 0x13, 1, 0x19, 1),
            94 : (27, 0x36, 0xe, 1, 0x13, 1, 0x19, 1),
            95 : (27, 0x36, 0xe, 1, 0x13, 1, 0x19, 1),
            
            80 : (28, 0x36, 0xe, 2, 0x13, 2, 0x19, 2),
            81 : (28, 0x36, 0xe, 2, 0x13, 2, 0x19, 2),
            82 : (28, 0x36, 0xe, 2, 0x13, 2, 0x19, 2),
            83 : (28, 0x36, 0xe, 2, 0x13, 2, 0x19, 2),
            
            84 : (29, 0x36, 0xe, 3, 0x13, 3, 0x19, 3),
            85 : (29, 0x36, 0xe, 3, 0x13, 3, 0x19, 3),
            86 : (29, 0x36, 0xe, 3, 0x13, 3, 0x19, 3),
            87 : (29, 0x36, 0xe, 3, 0x13, 3, 0x19, 3),
            
            72 : (30, 0x36, 0xe, 4, 0x13, 4, 0x19, 4),
            73 : (30, 0x36, 0xe, 4, 0x13, 4, 0x19, 4),
            74 : (30, 0x36, 0xe, 4, 0x13, 4, 0x19, 4),
            75 : (30, 0x36, 0xe, 4, 0x13, 4, 0x19, 4),
            
            76 : (31, 0x36, 0xe, 5, 0x13, 5, 0x19, 5),
            77 : (31, 0x36, 0xe, 5, 0x13, 5, 0x19, 5),
            78 : (31, 0x36, 0xe, 5, 0x13, 5, 0x19, 5),
            79 : (31, 0x36, 0xe, 5, 0x13, 5, 0x19, 5),
            
            64 : (32, 0x36, 0xe, 6, 0x13, 6, 0x19, 6),
            65 : (32, 0x36, 0xe, 6, 0x13, 6, 0x19, 6),
            66 : (32, 0x36, 0xe, 6, 0x13, 6, 0x19, 6),
            67 : (32, 0x36, 0xe, 6, 0x13, 6, 0x19, 6),
            
            68 : (33, 0x36, 0xe, 7, 0x13, 7, 0x19, 7),
            69 : (33, 0x36, 0xe, 7, 0x13, 7, 0x19, 7),
            70 : (33, 0x36, 0xe, 7, 0x13, 7, 0x19, 7),
            71 : (33, 0x36, 0xe, 7, 0x13, 7, 0x19, 7),

            # Ethernet24~31
            56 : (34, 0x36, 0xf, 0, 0x14, 0, 0x1a, 0),
            57 : (34, 0x36, 0xf, 0, 0x14, 0, 0x1a, 0),
            58 : (34, 0x36, 0xf, 0, 0x14, 0, 0x1a, 0),
            59 : (34, 0x36, 0xf, 0, 0x14, 0, 0x1a, 0),
            
            60 : (35, 0x36, 0xf, 1, 0x14, 1, 0x1a, 1),
            61 : (35, 0x36, 0xf, 1, 0x14, 1, 0x1a, 1),
            62 : (35, 0x36, 0xf, 1, 0x14, 1, 0x1a, 1),
            63 : (35, 0x36, 0xf, 1, 0x14, 1, 0x1a, 1),
            
            48 : (36, 0x36, 0xf, 2, 0x14, 2, 0x1a, 2),
            49 : (36, 0x36, 0xf, 2, 0x14, 2, 0x1a, 2),
            50 : (36, 0x36, 0xf, 2, 0x14, 2, 0x1a, 2),
            51 : (36, 0x36, 0xf, 2, 0x14, 2, 0x1a, 2),
            
            52 : (37, 0x36, 0xf, 3, 0x14, 3, 0x1a, 3),
            53 : (37, 0x36, 0xf, 3, 0x14, 3, 0x1a, 3),
            54 : (37, 0x36, 0xf, 3, 0x14, 3, 0x1a, 3),
            55 : (37, 0x36, 0xf, 3, 0x14, 3, 0x1a, 3),
            
            40 : (38, 0x36, 0xf, 4, 0x14, 4, 0x1a, 4),
            41 : (38, 0x36, 0xf, 4, 0x14, 4, 0x1a, 4),
            42 : (38, 0x36, 0xf, 4, 0x14, 4, 0x1a, 4),
            43 : (38, 0x36, 0xf, 4, 0x14, 4, 0x1a, 4),
            
            44 : (39, 0x36, 0xf, 5, 0x14, 5, 0x1a, 5),
            45 : (39, 0x36, 0xf, 5, 0x14, 5, 0x1a, 5),
            46 : (39, 0x36, 0xf, 5, 0x14, 5, 0x1a, 5),
            47 : (39, 0x36, 0xf, 5, 0x14, 5, 0x1a, 5),
            
            32 : (40, 0x36, 0xf, 6, 0x14, 6, 0x1a, 6),
            33 : (40, 0x36, 0xf, 6, 0x14, 6, 0x1a, 6),
            34 : (40, 0x36, 0xf, 6, 0x14, 6, 0x1a, 6),
            35 : (40, 0x36, 0xf, 6, 0x14, 6, 0x1a, 6),
            
            36 : (41, 0x36, 0xf, 7, 0x14, 7, 0x1a, 7),
            37 : (41, 0x36, 0xf, 7, 0x14, 7, 0x1a, 7),
            38 : (41, 0x36, 0xf, 7, 0x14, 7, 0x1a, 7),
            39 : (41, 0x36, 0xf, 7, 0x14, 7, 0x1a, 7),

            # Ethernet32~39
            24 : (42, 0x36, 0x10, 0, 0x16, 0, 0x1b, 0),
            25 : (42, 0x36, 0x10, 0, 0x16, 0, 0x1b, 0),
            26 : (42, 0x36, 0x10, 0, 0x16, 0, 0x1b, 0),
            27 : (42, 0x36, 0x10, 0, 0x16, 0, 0x1b, 0),
            
            28 : (43, 0x36, 0x10, 1, 0x16, 1, 0x1b, 1),
            29 : (43, 0x36, 0x10, 1, 0x16, 1, 0x1b, 1),
            30 : (43, 0x36, 0x10, 1, 0x16, 1, 0x1b, 1),
            31 : (43, 0x36, 0x10, 1, 0x16, 1, 0x1b, 1),
            
            16 : (44, 0x36, 0x10, 2, 0x16, 2, 0x1b, 2),
            17 : (44, 0x36, 0x10, 2, 0x16, 2, 0x1b, 2),
            18 : (44, 0x36, 0x10, 2, 0x16, 2, 0x1b, 2),
            19 : (44, 0x36, 0x10, 2, 0x16, 2, 0x1b, 2),
            
            20 : (45, 0x36, 0x10, 3, 0x16, 3, 0x1b, 3),
            21 : (45, 0x36, 0x10, 3, 0x16, 3, 0x1b, 3),
            22 : (45, 0x36, 0x10, 3, 0x16, 3, 0x1b, 3),
            23 : (45, 0x36, 0x10, 3, 0x16, 3, 0x1b, 3),
            
             8 : (46, 0x36, 0x10, 4, 0x16, 4, 0x1b, 4),
             9 : (46, 0x36, 0x10, 4, 0x16, 4, 0x1b, 4),
            10 : (46, 0x36, 0x10, 4, 0x16, 4, 0x1b, 4),
            11 : (46, 0x36, 0x10, 4, 0x16, 4, 0x1b, 4),
            
            12 : (47, 0x36, 0x10, 5, 0x16, 5, 0x1b, 5),
            13 : (47, 0x36, 0x10, 5, 0x16, 5, 0x1b, 5),
            14 : (47, 0x36, 0x10, 5, 0x16, 5, 0x1b, 5),
            15 : (47, 0x36, 0x10, 5, 0x16, 5, 0x1b, 5),
            
            0 : (48, 0x36, 0x10, 6, 0x16, 6, 0x1b, 6),
            1 : (48, 0x36, 0x10, 6, 0x16, 6, 0x1b, 6),
            2 : (48, 0x36, 0x10, 6, 0x16, 6, 0x1b, 6),
            3 : (48, 0x36, 0x10, 6, 0x16, 6, 0x1b, 6),
            
            4 : (49, 0x36, 0x10, 7, 0x16, 7, 0x1b, 7),
            5 : (49, 0x36, 0x10, 7, 0x16, 7, 0x1b, 7),
            6 : (49, 0x36, 0x10, 7, 0x16, 7, 0x1b, 7),
            7 : (49, 0x36, 0x10, 7, 0x16, 7, 0x1b, 7)
        }

        for port_cfg in self._port_cfgs:
            i2c_idx = self.port_to_i2c_mapping[int(port_cfg.lanes.split(',')[0])][0]
            port_eeprom_path = eeprom_path.format(i2c_idx)
            self.port_to_eeprom_mapping[int(port_cfg.index)] = port_eeprom_path

    def get_eeprom_path(self):
        return self.port_to_eeprom_mapping[self.port_num]

    def read_eeprom(self, offset, num_bytes):
        eeprom_raw = None
        try:
            for i in range(EEPROM_RETRY):
                eeprom_raw = SfpOptoeBase.read_eeprom(self, offset, num_bytes)
                if eeprom_raw is None:
                    time.sleep(EEPROM_RETRY_BREAK_SEC)
                    continue
                break
        except Exception as e:
            self._log_error(traceback.format_exc(e))
        return eeprom_raw

    def write_eeprom(self, offset, num_bytes, write_buffer):
        try:
            for i in range(EEPROM_RETRY):
                ret = SfpOptoeBase.write_eeprom(self, offset, num_bytes, write_buffer)
                if ret is False:
                    time.sleep(EEPROM_RETRY_BREAK_SEC)
                    continue
                break
        except Exception as e:
            self._log_error(traceback.format_exc(e))
            ret = False

        return ret

    def get_presence(self):
        """
        Retrieves the presence of the SFP module
        Returns:
            bool: True if SFP module is present, False if not
        """
        try:
            sfp_info = self.port_to_i2c_mapping[int(self._port_cfgs[self.port_num].lanes.split(',')[0])]
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[4])
            presence = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)
            val = (presence >> sfp_info[5]) & 0x1
            if val == 0:
                return True
        except Exception as err:
            self._log_error(traceback.format_exc())
            return False
        return False

    def reset(self):
        if self.get_presence() is False:
            return False

        if self.sfp_type is None:
            self.refresh_xcvr_api()

        if self.sfp_type == 'SFP':
            self._log_warning('SFP does not support reset')
            return False

        self._log_debug('port_num:%d resetting...' % self.port_num)
        ret = self._set_reset(True)
        if ret:
            time.sleep(0.5)
            ret = self._set_reset(False)

        return ret

    def get_lpmode(self):
        if not self.get_presence():
            return False

        if self.sfp_type is None:
            self.refresh_xcvr_api()

        if self.sfp_type == 'SFP':
            self._log_warning('SFP does not support lpmode')
            return False

        try:
            sfp_info = self.port_to_i2c_mapping[int(self._port_cfgs[self.port_num].lanes.split(',')[0])]
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[6])
            lpmode = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)
            lpmode = (lpmode >> sfp_info[7]) & 0x1
            return lpmode == SYSFS_VAL_IS_LPMODE
        except Exception as err:
            self._log_error(traceback.format_exc(err))

        return False
    """
    def set_lpmode(self, lpmode):
        if not self.get_presence():
            return False

        if self.sfp_type is None or self._xcvr_api is None:
            self.refresh_xcvr_api()

        if self.sfp_type == 'QSFP-DD':
            return SfpOptoeBase.set_lpmode(self, lpmode)
        elif self.sfp_type == 'QSFP':
            if lpmode:
                return self._xcvr_api.set_power_override(True, lpmode)
            else:
                return self._xcvr_api.set_power_override(False, lpmode)
        else:
            self._log_warning('SFP does not support reset')
            return False
    """

    def set_lpmode(self, lpmode):
        if not self.get_presence():
            return False

        if self.sfp_type is None or self._xcvr_api is None:
            self.refresh_xcvr_api()

        if self.sfp_type == 'SFP':
            self._log_warning('SFP does not support lpmode')
            return False
        try:
            sfp_info = self.port_to_i2c_mapping[int(self._port_cfgs[self.port_num].lanes.split(',')[0])]
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[6])
            epld_val = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)

            if lpmode:
                epld_val |= (1 << sfp_info[7])
                result = SYSFS_VAL_IS_LPMODE
            else:
                epld_val &= ~(1 << sfp_info[7])
                result = 0

            cmd = 'i2cset -y 0 {0} {1} {2}'.format(sfp_info[1], sfp_info[6], epld_val)
            Popen(cmd, shell=True)

        except Exception as err:
            self._log_error(traceback.format_exc())
            return False
        return True

    def set_optoe_write_max(self, write_max):
        """
        This func is declared and implemented by SONiC but we're not supported
        so override it as NotImplemented
        """
        self._log_debug("set_optoe_write_max NotImplemented")
        return

    def refresh_xcvr_api(self):
        """
        Updates the XcvrApi associated with this SFP
        """
        self._xcvr_api = self._xcvr_api_factory.create_xcvr_api()

        class_name = self._xcvr_api.__class__.__name__
        self._set_optoe_driver(class_name)

#################### inner api ####################

    def _get_device_type(self, class_name):
        if (class_name == 'CmisApi'):
            self._device_type = self.CMIS_DEVICE_TYPE
            self.sfp_type = 'QSFP-DD'
        elif (class_name == 'Sff8472Api'):
            self._device_type = self.SFP_DEVICE_TYPE
            self.sfp_type = 'SFP'
        elif (class_name == 'Sff8636Api'):
            self._device_type = self.QSFP_DEVICE_TYPE
            self.sfp_type = 'QSFP'
        else:
            self._log_error("get_device_type error, class_name not supported:%s" % class_name)
            self._device_type = None
            self.sfp_type = None

    def _set_reset(self, reset):
        try:
            sfp_info = self.port_to_i2c_mapping[int(self._port_cfgs[self.port_num].lanes.split(',')[0])]
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[2])
            epld_val = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)

            if reset:
                epld_val &= ~(1 << sfp_info[3])
                result = SYSFS_VAL_IS_RESET
            else:
                epld_val |= (1 << sfp_info[3])
                result = 0

            cmd = 'i2cset -y 0 {0} {1} {2}'.format(sfp_info[1], sfp_info[2], epld_val)
            Popen(cmd, shell=True)

        except Exception as err:
            self._log_error(traceback.format_exc())
            return False
        return True

    def _set_optoe_driver(self, class_name):
        self._get_device_type(class_name)
        if self._device_type is None:
            return
        try:
            ret, output = platform_get_optoe_type(self.port_num)
            if ret is False:
                self._log_error("port %s get optoe type fail, output:%s" % (self.port_num, output))
            if int(output) != self._device_type:
                ret, output = platform_set_optoe_type(self.port_num, self._device_type)
                if ret is False:
                    self._log_error("port %s set optoe type fail, output:%s" % (self.port_num, output))
                self._log_debug("port_num:%d optoe_type:%s set success" % (self.port_num, self._device_type))
        except Exception as err:
            print("Set optoe err %s" % err)
        return

    ####### SfpLog class #####

    def _set_log_level(self, level):
        if (level == LOG_DEBUG_LEVEL
            or level == LOG_ERROR_LEVEL):
            self.log_level = level
        else:
            self.log_error("unavailable loglevel:%d" % level)

    def _log_debug(self, msg):
        if self.log_level <= LOG_DEBUG_LEVEL:
            try:
                syslog.openlog("Sfp")
                syslog.syslog(syslog.LOG_DEBUG, msg)
                syslog.closelog()

            except Exception as e:
                msg = traceback.format_exc(e)
                print("Exception_info:\n%s" % msg)

    def _log_warning(self, msg):
        if self.log_level <= LOG_WARNING_LEVEL:
            try:
                syslog.openlog("Sfp")
                syslog.syslog(syslog.LOG_WARNING, msg)
                syslog.closelog()

            except Exception as e:
                msg = traceback.format_exc(e)
                print("Exception_info:\n%s" % msg)

    def _log_error(self, msg):
        if self.log_level <= LOG_ERROR_LEVEL:
            try:
                syslog.openlog("Sfp")
                syslog.syslog(syslog.LOG_ERR, msg)
                syslog.closelog()

            except Exception as e:
                msg = traceback.format_exc(e)
                print("Exception_info:\n%s" % msg)