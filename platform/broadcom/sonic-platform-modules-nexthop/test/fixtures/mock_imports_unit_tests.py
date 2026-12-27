#!/usr/bin/env python

# Copyright 2025 Nexthop Systems Inc. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""
Dependency mocking utilities for platform unit tests.

This module provides functions to set up mocks for dependencies
that are not available in test environments.
"""

import os
import types

from unittest.mock import MagicMock, Mock
from fixtures.fake_swsscommon import fake_swsscommon_modules


MOCK_MODULES = [
    # PDDF
    "sonic_platform_pddf_base",
    "sonic_platform_pddf_base.pddf_chassis",
    "sonic_platform_pddf_base.pddf_platform",
    "sonic_platform_pddf_base.pddf_component",
    "sonic_platform_pddf_base.pddf_sfp",
    "sonic_platform_pddf_base.pddf_psu",
    "sonic_platform_pddf_base.pddf_fan",
    "sonic_platform_pddf_base.pddf_fan_drawer",

    # Platform base
    "sonic_platform_base",
    "sonic_platform_base.chassis_base",
    "sonic_platform_base.component_base",
    "sonic_platform_base.sfp_base",
    "sonic_platform_base.psu_base",
    "sonic_platform_base.fan_base",
    "sonic_platform_base.fan_drawer_base",

    # Thermal control
    "sonic_platform_base.sonic_thermal_control",
    "sonic_platform_base.sonic_thermal_control.thermal_condition_base",
    "sonic_platform_base.sonic_thermal_control.thermal_manager_base",

    # SONiC common
    "sonic_py_common",
    "sonic_py_common.logger",

    # EEPROM
    "sonic_eeprom",
    "sonic_eeprom.eeprom_tlvinfo",
    "sonic_platform_base.sonic_eeprom",
    "sonic_platform_base.sonic_eeprom.eeprom_tlvinfo",

    # Other
    "portconfig",
]


def mock_smbus2():
    """Set up mock for smbus2 module.

    smbus2 is a hardware (I2C) dependency not available in test environments.
    """
    return {
        "smbus2": MagicMock(),
    }


def mock_syslog_modules():
    """Set up mocks for syslogger."""

    class MockSysLogger:
        # Methods as mocks so tests can assert calls
        log_notice = Mock()
        log_info = Mock()
        log_error = Mock()
        log_warning = Mock()
        log_debug = Mock()
        log = Mock()
        logger = Mock()

        def __init__(self, *args, **kwargs):
            pass

    syslogger = MagicMock()
    syslogger.SysLogger = MockSysLogger
    
    logger = MagicMock()
    logger.Logger = MockSysLogger

    syslog = MagicMock()
    syslog.SYSLOG_IDENTIFIER_THERMAL = "nh_thermal"
    syslog.NhLoggerMixin = MockSysLogger

    pddf_logger = MagicMock()
    pddf_logger.PddfLogger = MockSysLogger

    return {
        "sonic_py_common.syslogger": syslogger,
        "sonic_py_common.logger": logger,
        "sonic_platform.syslog": syslog,
        "sonic_platform_pddf_base.pddf_logger": pddf_logger,
    }


def mock_sonic_platform_package():
    """Set up a minimal sonic_platform package mock.

    This prevents the real sonic_platform/__init__.py from running,
    which does 'from sonic_platform import *' and triggers circular imports.
    Instead, we create a minimal package that just sets up __path__ so
    Python can find submodules.
    """
    # Find the actual sonic_platform directory path
    fixtures_dir = os.path.dirname(os.path.abspath(__file__))
    sonic_platform_path = os.path.join(fixtures_dir, "../../common/sonic_platform")
    sonic_platform_path = os.path.abspath(sonic_platform_path)

    # Create a minimal package module that doesn't do the wildcard import
    sonic_platform = types.ModuleType("sonic_platform")
    # Set __path__ to the real sonic_platform directory so Python can find submodules
    sonic_platform.__path__ = [sonic_platform_path]
    sonic_platform.__file__ = os.path.join(sonic_platform_path, "__init__.py")
    sonic_platform.__all__ = []  # Empty __all__ to prevent wildcard imports

    return {
        "sonic_platform": sonic_platform,
    }


def mock_nexthop_package():
    """Set up a fresh nexthop package for every test.

    Sets up __path__ so Python finds the real submodules, but each test imports them anew.
    """
    fixtures_dir = os.path.dirname(os.path.abspath(__file__))
    nexthop_path = os.path.abspath(os.path.join(fixtures_dir, "../../common/nexthop"))

    nexthop = types.ModuleType("nexthop")
    nexthop.__path__ = [nexthop_path]
    nexthop.__file__ = os.path.join(nexthop_path, "__init__.py")
    nexthop.__all__ = []

    return {
        "nexthop": nexthop,
    }


def fake_some_base_modules():
    """Returns fake bases for some modules that their derived classes are required to be real.

    Otherwise, classes will be `Mock` when they extend from the mocked base class.
    And it may cause "metaclass conflict" error.
    """
    # Mock the thermal_json_object decorator
    def mock_thermal_json_object(name):
        def decorator(cls):
            return cls
        return decorator

    thermal_json_object = Mock()
    thermal_json_object.thermal_json_object = mock_thermal_json_object

    thermal_info_base = Mock()
    thermal_info_base.ThermalPolicyInfoBase = type("ThermalPolicyInfoBase", (object,), {})

    thermal_action_base = Mock()
    thermal_action_base.ThermalPolicyActionBase = type("ThermalPolicyActionBase", (object,), {})

    thermal_base = Mock()
    thermal_base.ThermalBase = type("ThermalBase", (object,), {})

    watchdog_base = Mock()
    watchdog_base.WatchdogBase = type("WatchdogBase", (object,), {})

    pddf_thermal = Mock()
    pddf_thermal.PddfThermal = type("PddfThermal", (object,), {})

    led_control_base = Mock()
    led_control_base.LedControlBase = type("LedControlBase", (object,), {})

    interface_mock = Mock()
    interface_mock.backplane_prefix.return_value = "Ethernet-BP"
    interface_mock.inband_prefix.return_value = "Ethernet-IB"
    interface_mock.recirc_prefix.return_value = "Ethernet-Rec"

    return {
        "sonic_platform_base.sonic_thermal_control.thermal_json_object": thermal_json_object,
        "sonic_platform_base.sonic_thermal_control.thermal_info_base": thermal_info_base,
        "sonic_platform_base.sonic_thermal_control.thermal_action_base": thermal_action_base,
        "sonic_platform_base.thermal_base": thermal_base,
        "sonic_platform_base.watchdog_base": watchdog_base,
        "sonic_platform_pddf_base.pddf_thermal": pddf_thermal,
        "sonic_led.led_control_base": led_control_base,
        "sonic_py_common.interface": interface_mock,
    }


def dependencies_dict() -> dict[str, types.ModuleType]:
    """Returns a dictionary of mocked/faked dependencies for unit tests.

    When loading any module from sonic_platform, the __init__.py tries to import
    all its submodules. This means that all dependencies must be available when
    running unit tests. This function provides a complete list of all required
    dependencies.
    """
    results = {}
    for module in MOCK_MODULES:
        results[module] = Mock()
    results.update(mock_sonic_platform_package())
    results.update(mock_nexthop_package())
    results.update(mock_smbus2())
    results.update(mock_syslog_modules())
    results.update(fake_some_base_modules())
    results.update(fake_swsscommon_modules())
    return results

