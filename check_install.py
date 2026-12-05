#!/usr/bin/env python3

import argparse
import os
import pexpect
import sys
import time


def build_arg_parser():
    parser = argparse.ArgumentParser(description='test_login cmdline parser')
    parser.add_argument('-u', default="admin", help='login user name')
    parser.add_argument('-P', default=os.environ.get("SONIC_PASSWORD"), help='login password')
    parser.add_argument('-N', help='new password')
    parser.add_argument('-p', type=int, default=9000, help='local port')
    return parser


def main():

    parser = build_arg_parser()
    args = parser.parse_args()

    if not args.P:
        parser.error("login password required: use -P or SONIC_PASSWORD")

    i = 0
    while True:
        try:
            p = pexpect.spawn("telnet 127.0.0.1 {}".format(args.p), timeout=600, encoding='utf-8')
            p.logfile_read = sys.stdout
            break
        except Exception as e:
            print(str(e))
            i += 1
            if i == 10:
                raise
            time.sleep(1)

    try:
        check_boot(p, args.u, args.P, args.N)
    except ValueError as error:
        parser.error(str(error))


def check_boot(p, username, password, new_password=None, run_command=None,
               commands=("uptime", "show version", "show ip bgp sum", "sync")):
    """Log in to the installed VM and run the existing SONiC CLI smoke checks."""
    login_prompt = 'sonic login:'
    passwd_prompt = 'Password:'
    cmd_prompt = r"{}@sonic:~\$ $".format(username)
    grub_selection = "The highlighted entry will be executed"
    firsttime_prompt = 'firsttime_exit'
    passwd_change_prompt = ['Current password:', 'New password:', 'Retype new password:']

    boot_log = p.logfile_read

    # select default SONiC Image
    p.expect(grub_selection)
    p.sendline()
    # bootup sonic image
    while True:
        i = p.expect([login_prompt, passwd_prompt, firsttime_prompt, cmd_prompt])
        if run_command is not None and i in (0, 1):
            # Keep kernel and initramfs boot messages available for diagnostics.
            # A slow serial console can echo input during authentication.
            p.logfile_read = None
        if i == 0:
            # send user name
            p.sendline(username)
        elif i == 1:
            # send password
            p.sendline(password)
            # Check for password change prompt
            try:
                p.expect('Current password:', timeout=2)
            except pexpect.TIMEOUT:
                break
            else:
                if not new_password:
                    raise ValueError("new password required: use -N")
                # send old password for password prompt
                p.sendline(password)
                p.expect(passwd_change_prompt[1])
                # send new password
                p.sendline(new_password)
                p.expect(passwd_change_prompt[2])
                # retype new password
                p.sendline(new_password)
                time.sleep(1)
                # Restore default password
                p.sendline('passwd {}'.format(username))
                p.expect(passwd_change_prompt[0])
                p.sendline(new_password)
                p.expect(passwd_change_prompt[1])
                p.sendline(password)
                p.expect(passwd_change_prompt[2])
                p.sendline(password)
                break
        elif i == 2:
            # fix a login timeout issue, caused by the login_prompt message mixed with the output message of the rc.local
            time.sleep(1)
            p.sendline()
        else:
            break

    if run_command is None:
        time.sleep(5)
    else:
        # Wait for an authenticated shell before a caller starts logging probes.
        p.sendline()
        p.expect(cmd_prompt)
        p.logfile_read = boot_log
    for command in commands:
        if run_command is None:
            p.sendline(command)
            p.expect([cmd_prompt])
        else:
            run_command(p, command)


if __name__ == '__main__':
    main()
