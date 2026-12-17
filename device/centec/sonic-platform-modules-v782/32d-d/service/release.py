#!/usr/bin/env python

import os
import time

def release_board():
    if open('/proc/cmdline', 'r').readlines()[0].find('SONIC_BOOT_TYPE=warm') != -1:
        return
    # EPLD_PPU_INT_MASK
    os.system('i2cset -y 0 0x36 0xb 0x00')

if __name__ == '__main__':
    release_board()
