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

    PLATFORM = "x86_64-centec_v782_32de_d-r0"
    HWSKU  = "V782-32de-d"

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
            ####V782-32DE-D does not obtain the present info of the optical through EPLD
            # mac-id: (i2c-id, epld_i2c_addr, pres_reg, pres_bit, lp_reg, lp_bit, i2c-gpio_addr, rst_reg, rst_bit
            # Ethernet0
            288 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            289 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            290 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            291 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            292 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            293 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            294 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            295 : (40, 0x36, 0x14, 7, 0x10, 7, 0x23, 0x3, 6),
            # Ethernet1
            296 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            297 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            298 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            299 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            300 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            301 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            302 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            303 : (41, 0x36, 0x14, 6, 0x10, 6, 0x23, 0x3, 4),
            # Ethernet2
            272 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            273 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            274 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            275 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            276 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            277 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            278 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            279 : (38, 0x36, 0x14, 5, 0x10, 5, 0x23, 0x3, 2),
            # Ethernet3
            280 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            281 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            282 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            283 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            284 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            285 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            286 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            287 : (39, 0x36, 0x14, 4, 0x10, 4, 0x23, 0x3, 0),
            # Ethernet4
            256 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            257 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            258 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            259 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            260 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            261 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            262 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            263 : (36, 0x36, 0x14, 3, 0x10, 3, 0x23, 0x2, 6),
            # Ethernet5
            264 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            265 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            266 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            267 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            268 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            269 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            270 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            271 : (37, 0x36, 0x14, 2, 0x10, 2, 0x23, 0x2, 4),
            # Ethernet6
            240 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            241 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            242 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            243 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            244 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            245 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            246 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            247 : (34, 0x36, 0x14, 1, 0x10, 1, 0x23, 0x2, 2),
            # Ethernet7
            248 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            249 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            250 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            251 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            252 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            253 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            254 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),
            255 : (35, 0x36, 0x14, 0, 0x10, 0, 0x23, 0x2, 0),

            # Ethernet8
            224 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            225 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            226 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            227 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            228 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            229 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            230 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),
            231 : (32, 0x36, 0x13, 7, 0xf, 7, 0x22, 0x3, 6),

            # Ethernet9
            232 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            233 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            234 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            235 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            236 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            237 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            238 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),
            239 : (33, 0x36, 0x13, 6, 0xf, 6, 0x22, 0x3, 4),

            # Ethernet10
            208 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            209 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            210 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            211 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            212 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            213 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            214 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),
            215 : (30, 0x36, 0x13, 5, 0xf, 5, 0x22, 0x3, 2),

            # Ethernet11
            216 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            217 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            218 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            219 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            220 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            221 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            222 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),
            223 : (31, 0x36, 0x13, 4, 0xf, 4, 0x22, 0x3, 0),

            # Ethernet12
            192 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            193 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            194 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            195 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            196 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            197 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            198 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),
            199 : (28, 0x36, 0x13, 3, 0xf, 3, 0x22, 0x2, 6),

            # Ethernet13
            200 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            201 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            202 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            203 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            204 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            205 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            206 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),
            207 : (29, 0x36, 0x13, 2, 0xf, 2, 0x22, 0x2, 4),

            # Ethernet14
            176 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            177 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            178 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            179 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            180 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            181 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            182 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),
            183 : (26, 0x36, 0x13, 1, 0xf, 1, 0x22, 0x2, 2),

            # Ethernet15
            184 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            185 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            186 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            187 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            188 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            189 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            190 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),
            191 : (27, 0x36, 0x13, 0, 0xf, 0, 0x22, 0x2, 0),

            # Ethernet16
            128 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            129 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            130 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            131 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            132 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            133 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            134 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),
            135 : (24, 0x36, 0x12, 7, 0xe, 7, 0x21, 0x3, 6),

            # Ethernet17            
            136 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            137 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            138 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            139 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            140 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            141 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            142 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),
            143 : (25, 0x36, 0x12, 6, 0xe, 6, 0x21, 0x3, 4),

            # Ethernet18 
            112 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            113 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            114 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            115 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            116 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            117 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            118 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),
            119 : (22, 0x36, 0x12, 5, 0xe, 5, 0x21, 0x3, 2),

            # Ethernet19 
            120 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            121 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            122 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            123 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            124 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            125 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            126 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),
            127 : (23, 0x36, 0x12, 4, 0xe, 4, 0x21, 0x3, 0),

            # Ethernet20 
             96 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
             97 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
             98 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
             99 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
            100 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
            101 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
            102 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),
            103 : (20, 0x36, 0x12, 3, 0xe, 3, 0x21, 0x2, 6),

            # Ethernet21 
            104 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            105 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            106 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            107 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            108 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            109 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            110 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),
            111 : (21, 0x36, 0x12, 2, 0xe, 2, 0x21, 0x2, 4),

            # Ethernet22 
            80 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            81 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            82 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            83 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            84 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            85 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            86 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),
            87 : (18, 0x36, 0x12, 1, 0xe, 1, 0x21, 0x2, 2),

            # Ethernet23 
            88 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            89 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            90 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            91 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            92 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            93 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            94 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),
            95 : (19, 0x36, 0x12, 0, 0xe, 0, 0x21, 0x2, 0),

            # Ethernet24
            64 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            65 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            66 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            67 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            68 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            69 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            70 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),
            71 : (16, 0x36, 0x11, 7, 0xd, 7, 0x20, 0x3, 6),

            # Ethernet25
            72 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            73 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            74 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            75 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            76 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            77 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            78 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),
            79 : (17, 0x36, 0x11, 6, 0xd, 6, 0x20, 0x3, 4),

            # Ethernet26
            48 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            49 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            50 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            51 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            52 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            53 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            54 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),
            55 : (14, 0x36, 0x11, 5, 0xd, 5, 0x20, 0x3, 2),

            # Ethernet27
            56 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            57 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            58 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            59 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            60 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            61 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            62 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),
            63 : (15, 0x36, 0x11, 4, 0xd, 4, 0x20, 0x3, 0),

            # Ethernet28
            32 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            33 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            34 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            35 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            36 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            37 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            38 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),
            39 : (12, 0x36, 0x11, 3, 0xd, 3, 0x20, 0x2, 6),

            # Ethernet29
            40 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            41 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            42 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            43 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            44 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            45 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            46 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),
            47 : (13, 0x36, 0x11, 2, 0xd, 2, 0x20, 0x2, 4),

            # Ethernet30
            16 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            17 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            18 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            19 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            20 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            21 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            22 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),
            23 : (10, 0x36, 0x11, 1, 0xd, 1, 0x20, 0x2, 2),

            # Ethernet31
            24 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            25 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            26 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            27 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            28 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            29 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            30 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0),
            31 : (11, 0x36, 0x11, 0, 0xd, 0, 0x20, 0x2, 0)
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
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[2])
            presence = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)
            val = (presence >> sfp_info[3]) & 0x1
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
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[4])
            lpmode = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)
            lpmode = (lpmode >> sfp_info[5]) & 0x1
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
            cmd = 'i2cget -y 0 {0} {1}'.format(sfp_info[1], sfp_info[4])
            epld_val = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)

            if lpmode:
                epld_val |= (1 << sfp_info[5])
                result = SYSFS_VAL_IS_LPMODE
            else:
                epld_val &= ~(1 << sfp_info[5])
                result = 0

            cmd = 'i2cset -y 0 {0} {1} {2}'.format(sfp_info[1], sfp_info[4], epld_val)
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
            cmd = 'i2cget -y 4 {0} {1}'.format(sfp_info[6], sfp_info[7])
            epld_val = int(Popen(cmd, stdout=PIPE, stderr=STDOUT, shell=True).stdout.readline(), 16)

            if reset:
                epld_val &= ~(1 << sfp_info[8])
                result = SYSFS_VAL_IS_RESET
            else:
                epld_val |= (1 << sfp_info[8])
                result = 0

            cmd = 'i2cset -y 4 {0} {1} {2}'.format(sfp_info[6], sfp_info[7], epld_val)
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