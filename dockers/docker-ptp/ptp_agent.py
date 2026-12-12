#!/usr/bin/env python3

import subprocess
import sys
import threading
import time

from swsscommon.swsscommon import ConfigDBConnector

PTP4L_CONFIGURATION = 'configuration'
PTP4L_PTP = 'ptp4l'
PTP4L_DEPENDENTS = ('telemetry', 'ptp_counters')
PTP4L_PROGRAMS = (PTP4L_CONFIGURATION, PTP4L_PTP) + PTP4L_DEPENDENTS
PTP4L_CONFIG_DEBOUNCE_SEC = 2
PTP4L_STATUS_POLL_INTERVAL_SEC = 0.25
PTP4L_STATUS_TIMEOUT_SEC = 120


class RestartSuperseded(Exception):
    pass


db = ConfigDBConnector()
db.connect()

_restart_lock = threading.Lock()
_restart_debounce_timer = None
_restart_in_progress = False
_restart_pending = False
_restart_epoch = 0


def _supervisorctl(*args):
    return subprocess.run(
        ['supervisorctl', *args],
        capture_output=True,
        text=True,
    )


def _program_state(program):
    result = _supervisorctl('status', program)
    if result.returncode != 0:
        combined = (result.stderr or result.stdout or '').strip()
        if 'no such process' in combined.lower():
            return 'UNKNOWN'
        print(
            'ptp_agent: supervisorctl status {} failed ({}): {}'.format(
                program,
                result.returncode,
                combined,
            ),
            file=sys.stderr,
        )
        return None

    line = (result.stdout or '').strip().splitlines()
    if not line:
        return None
    parts = line[0].split()
    if len(parts) < 2:
        return None
    return parts[1]


def _check_epoch(epoch):
    with _restart_lock:
        if _restart_epoch != epoch:
            raise RestartSuperseded()


def _supervisorctl_stop(programs):
    program_list = list(programs)
    result = _supervisorctl('stop', *program_list)
    if result.returncode != 0:
        print(
            'ptp_agent: supervisorctl stop {} failed ({}): {}'.format(
                ' '.join(program_list),
                result.returncode,
                (result.stderr or result.stdout).strip(),
            ),
            file=sys.stderr,
        )
        return False
    output = (result.stdout or '').strip()
    if output:
        print('ptp_agent: supervisorctl stop: {}'.format(output))
    return True


def _supervisorctl_start(programs):
    program_list = list(programs)
    result = _supervisorctl('start', *program_list)
    if result.returncode != 0:
        print(
            'ptp_agent: supervisorctl start {} failed ({}): {}'.format(
                ' '.join(program_list),
                result.returncode,
                (result.stderr or result.stdout).strip(),
            ),
            file=sys.stderr,
        )
        return False
    output = (result.stdout or '').strip()
    if output:
        print('ptp_agent: supervisorctl start: {}'.format(output))
    return True


def _wait_for_program_state(program, want_state, epoch):
    deadline = time.monotonic() + PTP4L_STATUS_TIMEOUT_SEC
    while time.monotonic() < deadline:
        _check_epoch(epoch)
        state = _program_state(program)
        if state == want_state:
            return True
        if state in ('FATAL', 'BACKOFF', 'EXITED', 'UNKNOWN'):
            print(
                'ptp_agent: {} entered unexpected state {} '
                '(waiting for {})'.format(program, state, want_state),
                file=sys.stderr,
            )
            return False
        time.sleep(PTP4L_STATUS_POLL_INTERVAL_SEC)

    print(
        'ptp_agent: timed out waiting for {} to reach {}'.format(
            program,
            want_state,
        ),
        file=sys.stderr,
    )
    return False


def _wait_for_programs_stopped(programs, epoch):
    deadline = time.monotonic() + PTP4L_STATUS_TIMEOUT_SEC
    stop_states = frozenset(('STOPPED', 'EXITED'))
    while time.monotonic() < deadline:
        _check_epoch(epoch)
        all_stopped = True
        for program in programs:
            state = _program_state(program)
            if state not in stop_states:
                all_stopped = False
                break
        if all_stopped:
            return True
        time.sleep(PTP4L_STATUS_POLL_INTERVAL_SEC)

    print(
        'ptp_agent: timed out waiting for programs to stop: {}'.format(
            ', '.join(programs),
        ),
        file=sys.stderr,
    )
    return False


def restart_ptp4l_group(epoch):
    try:
        _check_epoch(epoch)

        if not _supervisorctl_stop(PTP4L_PROGRAMS):
            return False
        if not _wait_for_programs_stopped(PTP4L_PROGRAMS, epoch):
            return False

        _check_epoch(epoch)

        if not _supervisorctl_start((PTP4L_CONFIGURATION,)):
            return False
        if not _wait_for_program_state(PTP4L_CONFIGURATION, 'RUNNING', epoch):
            return False

        _check_epoch(epoch)

        if not _supervisorctl_start((PTP4L_PTP,)):
            return False
        if not _wait_for_program_state(PTP4L_PTP, 'RUNNING', epoch):
            return False

        _check_epoch(epoch)

        if not _supervisorctl_start(PTP4L_DEPENDENTS):
            return False
        for program in PTP4L_DEPENDENTS:
            if not _wait_for_program_state(program, 'RUNNING', epoch):
                return False

        print(
            'ptp_agent: successfully restarted ptp4l services '
            '({} -> {} -> {})'.format(
                PTP4L_CONFIGURATION,
                PTP4L_PTP,
                ', '.join(PTP4L_DEPENDENTS),
            ),
        )
        return True
    except RestartSuperseded:
        print(
            'ptp_agent: configuration changed during restart; '
            'stopping ptp4l services',
            file=sys.stderr,
        )
        _supervisorctl_stop(PTP4L_PROGRAMS)
        raise


def _run_restart_after_debounce():
    global _restart_debounce_timer, _restart_in_progress, _restart_pending

    with _restart_lock:
        _restart_debounce_timer = None
        if _restart_in_progress:
            _restart_pending = True
            return
        _restart_in_progress = True
        _restart_pending = False
        epoch = _restart_epoch

    superseded = False
    try:
        restart_ptp4l_group(epoch)
    except RestartSuperseded:
        superseded = True
    finally:
        with _restart_lock:
            _restart_in_progress = False
            if superseded or _restart_epoch != epoch:
                return
            rerun = _restart_pending
            _restart_pending = False
        if rerun:
            apply_config()


def apply_config():
    # ConfigDB delivers one subscribe callback per key. Orchagent and bulk CLI
    # updates often touch many PTP rows at once, which would otherwise trigger
    # back-to-back full stop/bring-up cycles. Debounce waits for a short quiet
    # period so a burst collapses into a single restart (epoch still handles
    # changes that arrive during an in-flight restart).
    global _restart_debounce_timer, _restart_epoch

    def debounced_restart():
        _run_restart_after_debounce()

    with _restart_lock:
        if _restart_in_progress:
            _restart_epoch += 1
        if _restart_debounce_timer is not None:
            _restart_debounce_timer.cancel()
        _restart_debounce_timer = threading.Timer(
            PTP4L_CONFIG_DEBOUNCE_SEC,
            debounced_restart,
        )
        _restart_debounce_timer.daemon = True
        _restart_debounce_timer.start()


db.subscribe('PTP', lambda table, key, data: apply_config())
db.subscribe('PTP_PORT', lambda table, key, data: apply_config())
db.subscribe('PTP_UNICAST_MASTER_TABLE_IP', lambda table, key, data: apply_config())
db.listen()
