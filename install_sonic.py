#!/usr/bin/env python3

import argparse
import pexpect
import sys
import time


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

    install_from_onie(p)


def install_from_onie(p, install_in_rescue=None):
    """Embed ONIE, install through discovery or the supplied rescue command, and wait for GRUB."""
    KEY_DOWN = '\x1b[B'
    grub_selection = "The highlighted entry will be executed"

    # select ONIE embed
    p.expect(grub_selection)
    p.send(KEY_DOWN)
    p.sendline()

    # select ONIE install
    p.expect(['ONIE: Install OS'])
    p.expect([grub_selection])
    if install_in_rescue is not None:
        # Rescue is the next entry in embedded ONIE. It provides a console
        # before discovery can copy the installer into its RAM filesystem.
        p.send(KEY_DOWN)
    p.sendline()
    if install_in_rescue is not None:
        p.expect('Please press Enter to activate this console')
        p.sendline()
        p.expect(r'ONIE:[^\r\n]*# ')
        install_in_rescue(p)

    # wait for grub, and exit
    p.expect([grub_selection])


if __name__ == '__main__':
    main()
