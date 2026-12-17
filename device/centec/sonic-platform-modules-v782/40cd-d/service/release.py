#!/usr/bin/env python

import os
import time

def release_board():
    if open('/proc/cmdline', 'r').readlines()[0].find('SONIC_BOOT_TYPE=warm') != -1:
        return

    # os.system('echo 1 > /sys/bus/pci/devices/0000\:00\:1c.0/remove')
    # time.sleep(1)
    # os.system('echo 1 > /sys/bus/pci/rescan')
    # time.sleep(1)

    # EPLD_PPU_INT_MASK
    os.system('i2cset -y 0 0x36 0xb 0x00')
    # EPLD_QSFP56 1~8_RST
    os.system('i2cset -y 0 0x36 0xc 0xff')
    # EPLD_QSFP56 9~16_RST
    os.system('i2cset -y 0 0x36 0xd 0xff')
    # EPLD_QSFP56 17~24_RST
    os.system('i2cset -y 0 0x36 0xe 0xff')
    # EPLD_QSFP56 25~32_RST
    os.system('i2cset -y 0 0x36 0xf 0xff')
    # EPLD_QSFP56 33~40_RST
    os.system('i2cset -y 0 0x36 0x10 0xff')

    # EPLD_DISABLE QSFP56 1~8 LOW POWER
    os.system('i2cset -y 0 0x36 0x17 0x0')
    # EPLD_DISABLE QSFP56 9~16 LOW POWER
    os.system('i2cset -y 0 0x36 0x18 0x0')
    # EPLD_DISABLE QSFP56 17~24 LOW POWER
    os.system('i2cset -y 0 0x36 0x19 0x0')
    # EPLD_DISABLE QSFP56 25~32 LOW POWER
    os.system('i2cset -y 0 0x36 0x1a 0x0')
    # EPLD_DISABLE QSFP56 33~40 LOW POWER
    os.system('i2cset -y 0 0x36 0x1b 0x0')
if __name__ == '__main__':
    release_board()
