#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2023-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# Apache-2.0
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

from .device_data import DeviceDataManager
from .db_table_helper import get_db_table_helper
from . import utils
from sonic_py_common import logger

import atexit
import functools
import re
import sys
import os

sys.path.append('/run/hw-management/bin')

try:
    import hw_management_independent_mode_update
except ImportError:
    # Only mock if running under pytest (check if pytest is imported)
    if 'pytest' in sys.modules:
        from unittest import mock
        hw_management_independent_mode_update = mock.MagicMock()
        hw_management_independent_mode_update.module_data_set_module_counter = mock.MagicMock()
        hw_management_independent_mode_update.thermal_data_set_asic = mock.MagicMock()
        hw_management_independent_mode_update.thermal_data_set_module = mock.MagicMock()
        hw_management_independent_mode_update.thermal_data_clean_asic = mock.MagicMock()
        hw_management_independent_mode_update.thermal_data_clean_module = mock.MagicMock()
    else:
        raise


TEMPERATURE_SCALE = 1000
ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD = 105000
ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD = 120000

ERROR_READ_THERMAL_DATA = 254000

# Written to hw-management 'thermal/asic' when the ASIC temperature is not yet
# available in STATE_DB (startup / not-ready window). An empty value makes
# hw-management-tc take the recoverable SENSOR_READ_ERR path (int() ValueError)
# instead of the latched EMERGENCY caused by writing 0.
ASIC_TEMP_NOT_READY = ''

THERMAL_DIR = '/run/hw-management/thermal'
MODULE_TEMP_SUFFIXES = ('input', 'fault', 'crit', 'emergency')
TC_CONFIG_FILE = '/run/hw-management/config/tc_config.json'
logger = logger.Logger('thermal-updater')

# Register a clean-up routine that will run when the process exits
def clean_thermal_data(sfp_list):
    asic_count = DeviceDataManager.get_asic_count()
    for asic_index in range(asic_count):
        hw_management_independent_mode_update.thermal_data_clean_asic(asic_index)

    if not sfp_list:
        return
    hw_management_independent_mode_update.module_data_set_module_counter(len(sfp_list))
    for sfp in sfp_list:
        try:
            hw_management_independent_mode_update.thermal_data_clean_module(
                0,
                sfp.sdk_index + 1
            )
        except Exception as e:
            logger.log_warning(f'Cleanup skipped for module {sfp.sdk_index + 1}: {e}')

class ThermalUpdater:
    def __init__(self, sfp_list):
        self._sfp_list = sfp_list
        self._sfp_status = {}
        self._timer = utils.Timer()
        asic_count = DeviceDataManager.get_asic_count()
        if asic_count > 1:
            self._asic_names = [f'ASIC{i}' for i in range(asic_count)]
        else:
            self._asic_names = ['ASIC']
        atexit.register(functools.partial(clean_thermal_data, self._sfp_list))

    def _find_matching_key(self, dev_parameters, pattern):
        """
        Find the first key in dev_parameters that matches the given regex pattern.
        Returns the matching key and its value, or (None, None) if no match found.
        """
        for key in dev_parameters.keys():
            if re.match(pattern, key):
                return key, dev_parameters[key]
        return None, None

    def load_tc_config(self):
        asic_poll_interval = 1
        sfp_poll_interval = 10
        data = utils.load_json_file(TC_CONFIG_FILE, log_func=None)
        if not data:
            logger.log_error(f'{TC_CONFIG_FILE} does not exist, use default polling interval')

        if data:
            dev_parameters = data.get('dev_parameters')
            if not dev_parameters:
                logger.log_error('dev_parameters not configured or empty, using default intervals')
            else:
                # Find ASIC parameter using regex pattern
                asic_key, asic_parameter = self._find_matching_key(dev_parameters, r'asic\\d*')
                if asic_parameter is not None:
                    asic_poll_interval_config = asic_parameter.get('poll_time')
                    if asic_poll_interval_config:
                        asic_poll_interval = int(asic_poll_interval_config)
                        logger.log_notice(f'ASIC parameter found with key "{asic_key}", poll_time: {asic_poll_interval_config}, interval: {asic_poll_interval}')
                    else:
                        logger.log_error(f'ASIC poll_time not configured in "{asic_key}", using default interval: {asic_poll_interval}')
                else:
                    logger.log_error(f'ASIC parameter not found (pattern: asic\\d*), using default interval: {asic_poll_interval}')
                # Find Module parameter using regex pattern
                module_key, module_parameter = self._find_matching_key(dev_parameters, r'module\\d+')
                if module_parameter is not None:
                    sfp_poll_interval_config = module_parameter.get('poll_time')
                    if sfp_poll_interval_config:
                        sfp_poll_interval = int(sfp_poll_interval_config)
                        logger.log_notice(f'Module parameter found with key "{module_key}", poll_time: {sfp_poll_interval_config}, interval: {sfp_poll_interval}')
                    else:
                        logger.log_error(f'Module poll_time not configured in "{module_key}", using default interval: {sfp_poll_interval}')
                else:
                    logger.log_error(f'Module parameter not found (pattern: module\\d+), using default interval: {sfp_poll_interval}')

        logger.log_notice(f'ASIC polling interval: {asic_poll_interval}')
        self._timer.schedule(asic_poll_interval, self.update_asic)
        logger.log_notice(f'Module polling interval: {sfp_poll_interval}')
        self._timer.schedule(sfp_poll_interval, self.update_module)

    def start(self):
        self.control_tc(False)
        self.load_tc_config()
        self.unlink_hw_mgmt_thermal_files()
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self.control_tc(True)

    def control_tc(self, suspend):
        logger.log_notice(f'Set hw-management-tc to {"suspend" if suspend else "resume"}')
        utils.write_file('/run/hw-management/config/suspend', 1 if suspend else 0)

    def get_asic_temp(self, asic_name):
        """
        Read ASIC temperature from STATE_DB TEMPERATURE_INFO.

        Returns temperature as int scaled by TEMPERATURE_SCALE, 0 if
        missing or N/A, None on error.
        """
        temperature = None
        try:
            present, temperature = get_db_table_helper().get_temperature_info_table().hget(asic_name, 'temperature')
            if not present or temperature == 'N/A':
                return 0
            return int(float(temperature) * TEMPERATURE_SCALE)
        except Exception as e:
            logger.log_error(f'Failed to read ASIC {asic_name} temperature - {temperature} - {e}')
            return None

    def get_asic_temp_warning_threshold(self):
        return ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD

    def get_asic_temp_critical_threshold(self):
        return ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD

    def update_single_module(self, sfp):
        try:
            presence = sfp.get_presence()
            pre_presence = self._sfp_status.get(sfp.sdk_index)
            if presence:
                fault = 0
                temperature = sfp.get_temperature_from_db()
                if temperature > 0:
                    warning_thresh = sfp.get_warning_threshold_from_db()
                    critical_thresh = sfp.get_critical_threshold_from_db()
                    if warning_thresh > critical_thresh:
                        fault = ERROR_READ_THERMAL_DATA
                else:
                    if temperature == -1: # read failed
                        fault = ERROR_READ_THERMAL_DATA
                    temperature = 0
                    warning_thresh = 0
                    critical_thresh = 0

                vendor_name = sfp.get_vendor_name_from_db()
                part_number = sfp.get_part_number_from_db()

                vendor_info = {
                    'manufacturer': vendor_name,
                    'part_number': part_number
                }
                hw_management_independent_mode_update.thermal_data_set_module(
                    sfp.get_asic_index(),
                    sfp.sdk_index + 1,
                    int(temperature * TEMPERATURE_SCALE),
                    int(critical_thresh * TEMPERATURE_SCALE),
                    int(warning_thresh * TEMPERATURE_SCALE),
                    fault
                )
                hw_management_independent_mode_update.vendor_data_set_module(
                    sfp.get_asic_index(),
                    sfp.sdk_index + 1,
                    vendor_info
                )
            else:
                if pre_presence != presence:
                    # thermal control service requires to
                    # set value 0 to all temperature files when module is not present
                    hw_management_independent_mode_update.thermal_data_set_module(
                        sfp.get_asic_index(),
                        sfp.sdk_index + 1,
                        0,
                        0,
                        0,
                        0
                    )
                    hw_management_independent_mode_update.vendor_data_set_module(
                        sfp.get_asic_index(),
                        sfp.sdk_index + 1,
                        {'manufacturer': '', 'part_number': ''}
                    )

            if pre_presence != presence:
                self._sfp_status[sfp.sdk_index] = presence
        except Exception as e:
            logger.log_error(f'Failed to update module {sfp.sdk_index} thermal data - {e}')
            hw_management_independent_mode_update.thermal_data_set_module(
                sfp.get_asic_index(),
                sfp.sdk_index + 1,
                0,
                0,
                0,
                ERROR_READ_THERMAL_DATA
            )

    def update_module(self):
        # mlxsw can recreate these links while PMON keeps running.
        if DeviceDataManager.is_spc1():
            self._unlink_module_thermal_symlinks()

        for sfp in self._sfp_list:
            self.update_single_module(sfp)

    def update_asic(self):
        if DeviceDataManager.is_spc1():
            self._unlink_thermal_symlink('asic')

        # Pre-initialize so the except block below can't raise UnboundLocalError
        # if get_asic_count() fails before the loop assigns it.
        asic_index = 0
        try:
            for asic_index in range(DeviceDataManager.get_asic_count()):
                asic_temp = self.get_asic_temp(self._asic_names[asic_index])
                fault = 0
                if asic_temp is None:
                    # ready but read/parse failed → assume hot, force fans up
                    logger.log_error(f'Failed to read ASIC {asic_index} temperature, send fault to hw-management-tc')
                    asic_temp = ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD
                    fault = ERROR_READ_THERMAL_DATA
                elif asic_temp == 0:
                    # ASIC not ready (missing / N/A in STATE_DB; a real ASIC
                    # never reads 0). Write empty so hw-management-tc takes the
                    # recoverable SENSOR_READ_ERR path instead of latching a
                    # false EMERGENCY on 0.
                    asic_temp = ASIC_TEMP_NOT_READY

                hw_management_independent_mode_update.thermal_data_set_asic(
                    asic_index,
                    asic_temp,
                    ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD,
                    ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
                    fault
                )
        except Exception as e:
            # Unexpected failure: assume hot (warn threshold, never 0) so TC
            # drives fans up rather than latching a false EMERGENCY on 0.
            logger.log_error(f'Failed to update ASIC thermal data - {e}')
            hw_management_independent_mode_update.thermal_data_set_asic(
                asic_index,
                ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
                ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD,
                ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
                ERROR_READ_THERMAL_DATA
            )

    def unlink_hw_mgmt_thermal_files(self):
        if not DeviceDataManager.is_spc1():
            return

        logger.log_notice(f'Waiting for ASIC and modules thermal files to be created')
        if not utils.ensure_sysfs_mlxsw_ready():
            logger.log_error('Failed to wait for thermal files to be created')
            return
        logger.log_notice(f'All ASIC and modules thermal files are created')

        self._unlink_thermal_symlink('asic')
        self._unlink_module_thermal_symlinks()

    def _unlink_module_thermal_symlinks(self):
        for sfp in self._sfp_list:
            for suffix in MODULE_TEMP_SUFFIXES:
                if self._unlink_thermal_symlink(f'module{sfp.sdk_index + 1}_temp_{suffix}'):
                    # An absent module needs its zero values written again.
                    self._sfp_status.pop(sfp.sdk_index, None)

    @staticmethod
    def _unlink_thermal_symlink(filename):
        """Return whether PMON needs to recreate this thermal file."""
        path = os.path.join(THERMAL_DIR, filename)
        if not os.path.islink(path):
            return False
        try:
            os.unlink(path)
        except FileNotFoundError:
            # The driver removed the link concurrently.
            pass
        except OSError as e:
            logger.log_error(f'Failed to unlink thermal file {path}: {e}')
            return False
        return True
