#!/bin/sh
#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

# Drive the CPLD console mux around a console-monitor proxy instance.
#
# This board has no dedicated BMC->host UART. The switch CPU console is reached
# over the BMC's own console UART (ttyS12) only while the CPLD mux `uart_sel`
# is 3; ttyS1 is not wired to the host at any value. `uart_sel` is a 2-bit field
# (bits 7:6 of CPLD GP1 reg 0x2530) exposed by mlxreg-io.
#
#   0  BMC owns the console                     <- detach target, reset default
#   1  BMC receives host console, receive only
#   2  chassis console connector <- host CPU; BMC not in the path
#   3  host console also reaches BMC ttyS12, full duplex   <- attach target
#
# Detach always returns the console to the BMC rather than restoring a
# remembered value. hw-management writes uart_sel from the power paths (host
# power-off routes it to the BMC), so a value sampled at attach time is stale by
# detach time; restoring it can point the console at a powered-off CPU. 0 is
# both the reset default and the state the platform returns to whenever the
# host is taken down, so it is the only correct detach target.
#
# Power-off writes uart_sel=0 and power-on does not restore it, so the console
# is lost across a host power cycle. `reconcile', run on every pwr_down write by
# nvidia-bmc-console-mux-reconcile@.path, routes it back while the host is on.
#
# Attach sets a mark; detach clears it and writes 0 under a lock that reconcile
# also takes, so a late reconcile cannot undo detach.
#
# Usage: nvidia-bmc-console-mux.sh {attach|detach|reconcile} <line_id>

set -eu

UART_SEL=/run/hw-management/system/uart_sel
PWR_DOWN=/run/hw-management/system/pwr_down
# Exists while the line is attached.
ATTACHED=/run/nvidia-bmc-console-mux.attached
# Serializes detach and reconcile.
LOCK=/run/nvidia-bmc-console-mux.lock
# Reconcile's lock timeout, in seconds. Detach waits indefinitely.
LOCK_WAIT=10
MUXED_LINE=0
GETTY=serial-getty@ttyS12.service
ATTACH_VALUE=3
DETACH_VALUE=0

action=${1:-}
line=${2:-}

log() { logger -t nvidia-bmc-console-mux -p daemon.info "$*"; echo "$*"; }

# Only line 0 rides the muxed UART. Any other instance is left alone rather than
# yanking the mux, or the BMC getty, out from under it.
[ "$line" = "$MUXED_LINE" ] || exit 0

# Not a mux-equipped board (or hw-management not up yet): leave the proxy to run
# against whatever the udev rule named, rather than failing its start.
mux_present() {
    [ -w "$UART_SEL" ] && return 0
    log "uart_sel not writable at $UART_SEL; leaving console mux untouched"
    return 1
}

# flock $LOCK on fd 9; extra arguments go to flock.
lock() {
    exec 9>"$LOCK"
    flock "$@" 9
}

case "$action" in
attach)
    # The getty holds the tty open and eats the bytes; an immediate open also
    # races its teardown and reads EOF. Stop it, then settle.
    systemctl stop "$GETTY" || log "WARNING: failed to stop $GETTY"
    sleep 1
    # Mark before reading pwr_down: from here on, reconcile catches a power-on.
    touch "$ATTACHED" || log "WARNING: cannot create $ATTACHED; reconcile will not route the console"
    mux_present || exit 0
    # Route only to a powered-on host. Otherwise still exit 0: a failed proxy
    # start is not retried, and reconcile routes the mux at power-on.
    down=$(cat "$PWR_DOWN" 2>/dev/null) || down=
    case "$down" in
    0) ;;
    1)
        log "console mux: switch host is powered off (pwr_down=1); will route the console when it powers on"
        exit 0
        ;;
    *)
        log "console mux: cannot read the host power state from $PWR_DOWN; leaving the mux untouched"
        exit 0
        ;;
    esac
    cur=$(cat "$UART_SEL" 2>/dev/null) || cur="?"
    if ! printf '%s\n' "$ATTACH_VALUE" > "$UART_SEL"; then
        log "ERROR: failed to set uart_sel=$ATTACH_VALUE"
        exit 1
    fi
    log "console mux: uart_sel $cur -> $ATTACH_VALUE (host console on ttyS12)"
    ;;
detach)
    # Wait, without a timeout, for an in-flight reconcile before writing 0.
    lock || log "WARNING: flock failed on $LOCK; detaching without the lock"
    rm -f "$ATTACHED"
    if mux_present; then
        cur=$(cat "$UART_SEL" 2>/dev/null) || cur="?"
        if printf '%s\n' "$DETACH_VALUE" > "$UART_SEL"; then
            log "console mux: uart_sel $cur -> $DETACH_VALUE (console returned to the BMC)"
        else
            log "ERROR: failed to set uart_sel=$DETACH_VALUE"
        fi
    fi
    exec 9>&-
    systemctl start "$GETTY" || log "WARNING: failed to start $GETTY"
    ;;
reconcile)
    mux_present || exit 0
    if ! lock -w "$LOCK_WAIT"; then
        log "ERROR: timed out waiting for $LOCK"
        exit 1
    fi
    # Not attached: not ours to route.
    [ -e "$ATTACHED" ] || exit 0
    # Route only when pwr_down reads 0. Errors exit 1 so that systemd retries.
    if ! down=$(cat "$PWR_DOWN"); then
        log "ERROR: failed to read pwr_down"
        exit 1
    fi
    case "$down" in
    0) ;;
    1) exit 0 ;; # host off
    *)
        log "ERROR: unexpected pwr_down value '$down'"
        exit 1
        ;;
    esac
    if ! cur=$(cat "$UART_SEL"); then
        log "ERROR: failed to read uart_sel"
        exit 1
    fi
    if [ "$cur" != "$ATTACH_VALUE" ]; then
        if printf '%s\n' "$ATTACH_VALUE" > "$UART_SEL"; then
            log "console mux: corrected uart_sel $cur -> $ATTACH_VALUE (moved by another writer)"
        else
            log "ERROR: failed to correct uart_sel to $ATTACH_VALUE"
            exit 1
        fi
    fi
    ;;
*)
    echo "usage: $0 {attach|detach|reconcile} <line_id>" >&2
    exit 2
    ;;
esac
