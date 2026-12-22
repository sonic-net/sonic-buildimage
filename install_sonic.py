#!/usr/bin/env python3

import argparse
import pexpect
import sys
import time

KEY_DOWN = '\x1b[B'

# GRUB reprints this line on every countdown tick, so it can be in the
# buffer more than once. Each step below waits for text that only the
# step's result prints.
GRUB_PROMPT = 'The highlighted entry will be executed'
EMBED_SELECTED = '*ONIE: Embed ONIE'
EMBED_STARTED = 'discover: ONIE embed mode detected'
INSTALL_OS = 'ONIE: Install OS'
INSTALLER_STARTED = 'discover: installer mode detected'
INSTALLED = 'Installed SONiC base image SONiC-OS successfully'
REBOOTING = 'reboot: Restarting system'


def press(p, key, result, timeout, tries=3):
    """Send key until result appears. UEFI firmware can drop a key that
    arrives right behind another, so a key may need sending again."""
    for _ in range(tries):
        p.send(key)
        try:
            p.expect_exact(result, timeout=timeout)
            return
        except pexpect.TIMEOUT:
            pass
    sys.exit('install_sonic: no "{}" after sending {!r} {} times'.format(result, key, tries))


def main():

    parser = argparse.ArgumentParser(description='test_login cmdline parser')
    parser.add_argument('-p', type=int, default=9000, help='local port')

    args = parser.parse_args()

    i = 0
    while True:
        try:
            p = pexpect.spawn("telnet 127.0.0.1 {}".format(args.p), timeout=1200, logfile=sys.stdout, encoding='utf-8')
            break
        except Exception as e:
            print(str(e))
            i += 1
            if i == 10:
                raise
            time.sleep(1)

    # Recovery ISO menu: move from ONIE: Rescue to ONIE: Embed ONIE and boot it.
    p.expect_exact(GRUB_PROMPT)
    press(p, KEY_DOWN, EMBED_SELECTED, timeout=10)
    press(p, '\n', EMBED_STARTED, timeout=180)

    # After the embed reboot, boot ONIE: Install OS, the default entry.
    p.expect_exact(INSTALL_OS)
    p.expect_exact(GRUB_PROMPT)
    p.send('\n')
    p.expect_exact(INSTALLER_STARTED)

    # Wait for the installer to finish and ONIE to reboot; the caller then
    # stops the VM and boots the installed disk.
    p.expect_exact(INSTALLED)
    p.expect_exact(REBOOTING)


if __name__ == '__main__':
    main()
