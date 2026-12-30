#!/usr/bin/env python3

import os
import subprocess
import sys
import time

from platform_config import (
    GLOBALINITCOMMAND_STAGE2,
    IRQ_AFFINITY_CONFIG,
)


def log_os_system(command):
    return subprocess.getstatusoutput(command)


def wait_for_pmon(timeout=100):
    for _ in range(timeout):
        status, _ = log_os_system("systemctl is-active --quiet pmon.service")
        if status == 0:
            return True
        sys.stdout.write(".")
        sys.stdout.flush()
        time.sleep(1)
    return False


def run_stage2_commands():
    for command in GLOBALINITCOMMAND_STAGE2:
        if not isinstance(command, str):
            continue
        for _ in range(3):
            status, output = log_os_system(command)
            if status == 0:
                break
            print(output)
        else:
            print("stage2 command failed: %s" % command)


def set_irq_affinity():
    for config in IRQ_AFFINITY_CONFIG:
        if config.get("way") != "pcie":
            continue
        irq_path = config.get("irqs")
        affinity = config.get("cpu_affinity", [])
        if not irq_path or not affinity:
            continue
        try:
            irqs = sorted(os.listdir(irq_path), key=int)
        except (OSError, ValueError):
            print("IRQ path not available: %s" % irq_path)
            return False
        for index, irq in enumerate(irqs):
            mask = affinity[min(index, len(affinity) - 1)]
            path = "/proc/irq/%s/smp_affinity" % irq
            try:
                with open(path, "w") as affinity_file:
                    affinity_file.write(mask)
            except OSError as error:
                print("set %s to %s failed: %s" % (path, mask, error))
                return False
    return True


def init_stage2_run():
    if not wait_for_pmon():
        print("pmon did not become active before stage2 initialized")
    run_stage2_commands()
    set_irq_affinity()


if __name__ == "__main__":
    init_stage2_run()
