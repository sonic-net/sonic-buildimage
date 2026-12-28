# Copyright 2026 Nexthop Systems Inc. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for transceiver_init.py."""

import importlib.machinery
import importlib.util
import os
import subprocess
import sys
from unittest.mock import MagicMock, call, mock_open, patch

import pytest

sys.dont_write_bytecode = True

SCRIPT = os.path.join(
    os.path.dirname(os.path.realpath(__file__)), "../../../common/utils/transceiver_init.py"
)

XCVRS = [
    {"name": "PORT1-CTRL", "bus": 23, "addr": "0008"},
    {"name": "PORT2-CTRL", "bus": 24, "addr": "0008"},
]

NO_RESTART = {}
WARM_SYSTEM = {"WARM_RESTART_ENABLE_TABLE|system": "true"}
WARM_SYNCD = {"WARM_RESTART_ENABLE_TABLE|syncd": "true"}
FAST_SYSTEM = {"FAST_RESTART_ENABLE_TABLE|system": "true"}
WARM_BGP_ONLY = {"WARM_RESTART_ENABLE_TABLE|bgp": "true"}


@pytest.fixture
def script(patch_dependencies):
    with patch.dict(
        sys.modules,
        {"nexthop.pddf_config_parser": MagicMock()},
    ):
        loader = importlib.machinery.SourceFileLoader("transceiver_init", SCRIPT)
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
    module.extract_xcvr_list.return_value = XCVRS
    with patch.object(module, "sonic_logger"), patch.object(
        module, "is_xcvr_control_available", return_value=True
    ), patch.object(module, "wait_for", return_value=True):
        yield module


def state_db(flags):
    def check_output(command, text, timeout):
        assert command[:3] == ["sonic-db-cli", "STATE_DB", "hget"] and text and timeout
        return flags.get(command[3], "") + "\n"

    return check_output


def run(script, argv, flags=NO_RESTART, env=None, db_error=None):
    """Run main() and return (exit code, sysfs writes as (path, value) pairs)."""
    opener = mock_open()
    db = MagicMock(side_effect=db_error) if db_error else state_db(flags)
    with patch.object(sys, "argv", ["transceiver_init.py", *argv]), \
            patch.dict(os.environ, env or {}, clear=True), \
            patch.object(script.subprocess, "check_output", side_effect=db), \
            patch("builtins.open", opener), \
            pytest.raises(SystemExit) as exit_info:
        script.main()
    paths = [args[0] for args, _ in opener.call_args_list]
    values = [args[0] for args, _ in opener.return_value.write.call_args_list]
    return exit_info.value.code, list(zip(paths, values, strict=True))


def reset_writes(value):
    return [(f"/sys/bus/i2c/devices/{x['bus']}-{x['addr']}/xcvr_reset", value) for x in XCVRS]


def test_init_releases_reset_and_enables_low_power_mode(script):
    code, writes = run(script, [])

    assert code == 0
    assert writes == [
        ("/sys/bus/i2c/devices/23-0008/xcvr_reset", "0"),
        ("/sys/bus/i2c/devices/23-0008/xcvr_lpmode", "1"),
        ("/sys/bus/i2c/devices/24-0008/xcvr_reset", "0"),
        ("/sys/bus/i2c/devices/24-0008/xcvr_lpmode", "1"),
    ]


def test_hold_reset_asserts_reset_on_every_transceiver(script):
    code, writes = run(script, ["--hold-reset"], env={"SERVICE_RESULT": "success"})

    assert code == 0
    assert writes == reset_writes("1")


def test_hold_reset_runs_when_invoked_outside_systemd(script):
    code, writes = run(script, ["--hold-reset"])

    assert code == 0
    assert writes == reset_writes("1")


def test_hold_reset_runs_when_the_stop_interrupted_the_start(script):
    env = {"SERVICE_RESULT": "signal", "EXIT_CODE": "killed", "EXIT_STATUS": "TERM"}
    code, writes = run(script, ["--hold-reset"], env=env)

    assert code == 0
    assert writes == reset_writes("1")


@pytest.mark.parametrize(
    "env",
    [
        {"SERVICE_RESULT": "exit-code", "EXIT_CODE": "exited", "EXIT_STATUS": "1"},
        {"SERVICE_RESULT": "timeout", "EXIT_CODE": "killed", "EXIT_STATUS": "TERM"},
        {"SERVICE_RESULT": "signal", "EXIT_CODE": "killed", "EXIT_STATUS": "KILL"},
    ],
)
def test_hold_reset_leaves_transceivers_alone_after_a_failed_start(script, env):
    code, writes = run(script, ["--hold-reset"], env=env)

    assert code == 0
    assert writes == []


@pytest.mark.parametrize("flags", [WARM_SYSTEM, WARM_SYNCD, FAST_SYSTEM])
def test_hold_reset_leaves_transceivers_up_for_a_warm_or_fast_restart(script, flags):
    code, writes = run(script, ["--hold-reset"], flags=flags)

    assert code == 0
    assert writes == []


def test_hold_reset_ignores_warm_restart_of_another_docker(script):
    code, writes = run(script, ["--hold-reset"], flags=WARM_BGP_ONLY)

    assert code == 0
    assert writes == reset_writes("1")


@pytest.mark.parametrize(
    "error",
    [
        subprocess.CalledProcessError(1, "sonic-db-cli"),
        subprocess.TimeoutExpired("sonic-db-cli", 5),
        FileNotFoundError("sonic-db-cli"),
    ],
)
def test_hold_reset_leaves_transceivers_up_when_the_restart_flags_are_unreadable(script, error):
    code, writes = run(script, ["--hold-reset"], db_error=error)

    assert code == 0
    assert writes == []


def test_hold_reset_fails_without_transceiver_control(script):
    script.is_xcvr_control_available.return_value = False

    code, writes = run(script, ["--hold-reset"])

    assert code == 1
    assert writes == []


def test_hold_reset_reports_a_failed_write_and_still_resets_the_rest(script):
    opener = mock_open()
    opener.side_effect = [OSError("EIO"), opener.return_value]
    with patch.object(sys, "argv", ["transceiver_init.py", "--hold-reset"]), \
            patch.dict(os.environ, {}, clear=True), \
            patch.object(script.subprocess, "check_output", side_effect=state_db(NO_RESTART)), \
            patch("builtins.open", opener), \
            pytest.raises(SystemExit) as exit_info:
        script.main()

    assert exit_info.value.code == 1
    assert opener.call_args_list == [
        call("/sys/bus/i2c/devices/23-0008/xcvr_reset", "w"),
        call("/sys/bus/i2c/devices/24-0008/xcvr_reset", "w"),
    ]
    opener.return_value.write.assert_called_once_with("1")
