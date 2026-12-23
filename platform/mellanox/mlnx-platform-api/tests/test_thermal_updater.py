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

import time
from unittest import mock

from sonic_platform import utils
from sonic_platform.thermal_updater import ThermalUpdater, hw_management_independent_mode_update, clean_thermal_data
from sonic_platform.thermal_updater import ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD, \
                                           ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD, \
                                           ASIC_TEMP_NOT_READY, \
                                           ERROR_READ_THERMAL_DATA


mock_tc_config = """
{
    "dev_parameters": {
        "asic\\\\d*": {
            "pwm_min": 20,
            "pwm_max": 100,
            "val_min": "!70000",
            "val_max": "!105000",
            "poll_time": 3
        },
        "module\\\\d+": {
            "pwm_min": 20,
            "pwm_max": 100,
            "val_min": 60000,
            "val_max": 80000,
            "poll_time": 20
        }
    }
}
"""


class TestThermalUpdater:
    @mock.patch('sonic_platform.thermal_updater.logger')
    def test_load_tc_config_non_exists(self, mock_logger):
        updater = ThermalUpdater(None)
        updater.load_tc_config()
        assert updater._timer._timestamp_queue.qsize() == 2

    @mock.patch('sonic_platform.thermal_updater.logger')
    def test_load_tc_config_mocked(self, mock_logger):
        updater = ThermalUpdater(None)
        mock_os_open = mock.mock_open(read_data=mock_tc_config)
        with mock.patch('sonic_platform.utils.open', mock_os_open):
            updater.load_tc_config()
        assert updater._timer._timestamp_queue.qsize() == 2
        # Verify that debug logs were called with the correct parameters
        assert mock_logger.log_notice.call_count >= 2  # At least ASIC and Module parameter logs

    def test_find_matching_key(self):
        """Test _find_matching_key method for regex pattern matching"""
        updater = ThermalUpdater(None)

        # Test with asic pattern - should match 'asic\d*' keys
        dev_parameters = {
            'asic\\d*': {'poll_time': 3},
            'module\\d+': {'poll_time': 20},
            'sensor_amb': {'poll_time': 30}
        }

        # Test matching asic pattern
        key, value = updater._find_matching_key(dev_parameters, r'asic\\d*')
        assert key == 'asic\\d*'
        assert value == {'poll_time': 3}

        # Test matching module pattern
        key, value = updater._find_matching_key(dev_parameters, r'module\\d+')
        assert key == 'module\\d+'
        assert value == {'poll_time': 20}

        # Test non-matching pattern
        key, value = updater._find_matching_key(dev_parameters, r'nonexistent')
        assert key is None
        assert value is None

        # Test with empty dict
        key, value = updater._find_matching_key({}, r'asic\\d*')
        assert key is None
        assert value is None

    @mock.patch('sonic_platform.thermal_updater.logger')
    @mock.patch('sonic_platform.thermal_updater.ThermalUpdater.update_asic', mock.MagicMock())
    @mock.patch('sonic_platform.thermal_updater.ThermalUpdater.update_module', mock.MagicMock())
    @mock.patch('sonic_platform.utils.write_file')
    def test_start_stop(self, mock_write, mock_logger):
        mock_sfp = mock.MagicMock()
        mock_sfp.sdk_index = 1
        updater = ThermalUpdater([mock_sfp])
        updater.start()
        mock_write.assert_called_once_with('/run/hw-management/config/suspend', 0)
        utils.wait_until(updater._timer.is_alive, timeout=5)

        mock_write.reset_mock()
        updater.stop()
        assert not updater._timer.is_alive()
        mock_write.assert_called_once_with('/run/hw-management/config/suspend', 1)

    @mock.patch('sonic_platform.thermal_updater.utils.read_int_from_file', return_value=1)
    @mock.patch('sonic_platform.thermal_updater.get_db_table_helper')
    def test_update_asic(self, mock_get_db_table_helper, mock_read_int):
        hw_management_independent_mode_update.reset_mock()
        mock_temp_table = mock.MagicMock()
        mock_db_table_helper = mock.MagicMock()
        mock_db_table_helper.get_temperature_info_table.return_value = mock_temp_table
        mock_get_db_table_helper.return_value = mock_db_table_helper

        mock_temp_table.hget.return_value = (True, 8)
        updater = ThermalUpdater(None)
        assert updater.get_asic_temp('ASIC') == 8000
        assert updater.get_asic_temp_warning_threshold() == ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD
        assert updater.get_asic_temp_critical_threshold() == ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD
        updater.update_asic()
        hw_management_independent_mode_update.thermal_data_set_asic.assert_called_once_with(
            0,
            8000,
            ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD,
            ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
            0
        )

        mock_temp_table.hget.return_value = (False, None)
        assert updater.get_asic_temp('ASIC') == 0

        mock_temp_table.hget.return_value = (True, 'N/A')
        assert updater.get_asic_temp('ASIC') == 0
        assert updater.get_asic_temp_warning_threshold() == ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD
        assert updater.get_asic_temp_critical_threshold() == ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD

    @mock.patch('sonic_platform.thermal_updater.get_db_table_helper')
    def test_update_asic_not_ready(self, mock_get_db_table_helper):
        hw_management_independent_mode_update.reset_mock()
        mock_temp_table = mock.MagicMock()
        mock_db_table_helper = mock.MagicMock()
        mock_db_table_helper.get_temperature_info_table.return_value = mock_temp_table
        mock_get_db_table_helper.return_value = mock_db_table_helper

        # ASIC not present in STATE_DB yet (startup not-ready window)
        mock_temp_table.hget.return_value = (False, None)

        updater = ThermalUpdater(None)
        updater.update_asic()
        # not-ready remaps 0 -> '' so hw-management-tc takes the recoverable
        # SENSOR_READ_ERR path, never 0 (which would latch a false EMERGENCY).
        hw_management_independent_mode_update.thermal_data_set_asic.assert_called_once_with(
            0,
            ASIC_TEMP_NOT_READY,
            ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD,
            ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
            0
        )

    @mock.patch('sonic_platform.thermal_updater.get_db_table_helper')
    def test_update_asic_read_error(self, mock_get_db_table_helper):
        hw_management_independent_mode_update.reset_mock()
        mock_temp_table = mock.MagicMock()
        mock_db_table_helper = mock.MagicMock()
        mock_db_table_helper.get_temperature_info_table.return_value = mock_temp_table
        mock_get_db_table_helper.return_value = mock_db_table_helper

        # ASIC present but the read/parse fails -> get_asic_temp() returns None
        mock_temp_table.hget.side_effect = Exception('db read failed')

        updater = ThermalUpdater(None)
        updater.update_asic()
        # read error -> assume hot: warn threshold temperature + fault, never 0.
        hw_management_independent_mode_update.thermal_data_set_asic.assert_called_once_with(
            0,
            ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
            ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD,
            ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
            ERROR_READ_THERMAL_DATA
        )

    @mock.patch('sonic_platform.thermal_updater.logger')
    def test_update_asic_exception_assumes_hot(self, mock_logger):
        hw_management_independent_mode_update.reset_mock()
        # Construct before patching get_asic_count so __init__ succeeds.
        updater = ThermalUpdater(None)
        # Fail inside update_asic before the loop assigns asic_index.
        with mock.patch('sonic_platform.thermal_updater.DeviceDataManager.get_asic_count',
                        side_effect=Exception('boom')):
            updater.update_asic()  # must not raise UnboundLocalError
        # assume hot: fake temperature to warn threshold, keep real thresholds
        # (same shape as the None path), never 0.
        hw_management_independent_mode_update.thermal_data_set_asic.assert_called_once_with(
            0,
            ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
            ASIC_DEFAULT_TEMP_CRITICAL_THRESHOLD,
            ASIC_DEFAULT_TEMP_WARNNING_THRESHOLD,
            ERROR_READ_THERMAL_DATA
        )
        mock_logger.log_error.assert_called()

    def test_update_module(self):
        from sonic_platform.sfp import SFP
        sfp = SFP(0)
        
        hw_management_independent_mode_update.reset_mock()
        sfp.get_presence = mock.MagicMock(return_value=True)
        sfp.get_temperature_from_db = mock.MagicMock(return_value=30.0)
        sfp.get_warning_threshold_from_db = mock.MagicMock(return_value=25.0)
        sfp.get_critical_threshold_from_db = mock.MagicMock(return_value=30.0)
        sfp.get_vendor_name_from_db = mock.MagicMock(return_value='Mellanox')
        sfp.get_part_number_from_db = mock.MagicMock(return_value='SFP-10G-SR')
        
        updater = ThermalUpdater([sfp])
        updater.update_module()
        hw_management_independent_mode_update.thermal_data_set_module.assert_called_with(0, sfp.sdk_index + 1, 30000, 30000, 25000, 0)
        hw_management_independent_mode_update.vendor_data_set_module.assert_called_with(0, sfp.sdk_index + 1, {'manufacturer': 'Mellanox', 'part_number': 'SFP-10G-SR'})
        
        sfp.get_warning_threshold_from_db.return_value = 25.0        
        sfp.get_critical_threshold_from_db.return_value = 20
        updater.update_module()
        hw_management_independent_mode_update.thermal_data_set_module.assert_called_with(0, sfp.sdk_index + 1, 30000, 20000, 25000, 254000)
        
        sfp.get_temperature_from_db.return_value = 0.0
        updater.update_module()
        hw_management_independent_mode_update.thermal_data_set_module.assert_called_with(0, sfp.sdk_index + 1, 0, 0, 0, 0)
        
        sfp.get_temperature_from_db.return_value = -1
        updater.update_module()
        hw_management_independent_mode_update.thermal_data_set_module.assert_called_with(0, sfp.sdk_index + 1, 0, 0, 0, 254000)
        
        sfp.get_presence.return_value = False
        updater.update_module()
        hw_management_independent_mode_update.thermal_data_set_module.assert_called_with(0, sfp.sdk_index + 1, 0, 0, 0, 0)
        hw_management_independent_mode_update.vendor_data_set_module.assert_called_with(0, sfp.sdk_index + 1, {'manufacturer': '', 'part_number': ''})
        
        sfp.get_presence.side_effect = Exception('test exception')
        updater.update_module()
        hw_management_independent_mode_update.thermal_data_set_module.assert_called_with(0, sfp.sdk_index + 1, 0, 0, 0, 254000)

    @mock.patch('sonic_platform.thermal_updater.clean_thermal_data')
    @mock.patch('sonic_platform.thermal_updater.atexit.register')
    def test_registers_exit_cleanup(self, mock_register, mock_clean):
        hw_management_independent_mode_update.reset_mock()
        sfp = mock.MagicMock()
        ThermalUpdater([sfp])

        mock_register.assert_called_once()
        exit_callback = mock_register.call_args[0][0]

        # Ensure clean routine is not run during construction/start
        mock_clean.assert_not_called()

        # Simulate process exit and confirm cleanup uses the bound SFP list
        exit_callback()
        mock_clean.assert_called_once_with([sfp])

    @mock.patch('sonic_platform.thermal_updater.DeviceDataManager.is_spc1', return_value=True)
    @mock.patch('sonic_platform.thermal_updater.utils.ensure_sysfs_mlxsw_ready', return_value=True)
    def test_unlink_hw_mgmt_thermal_files_waits_for_mlxsw_sysfs(self, ready, spc1, tmp_path):
        updater = ThermalUpdater([mock.Mock(sdk_index=0)])
        targets = ['asic', 'module1_temp_input', 'module1_temp_fault',
                   'module1_temp_crit', 'module1_temp_emergency']
        others = ['asic1', 'asic_temp_norm', 'asic_temp_trip_crit', 'module1_temp_trip_crit',
                  'module2_temp_input', 'fan1_speed_get']
        for name in targets + others:
            (tmp_path / name).symlink_to(tmp_path / 'driver')

        with mock.patch('sonic_platform.thermal_updater.THERMAL_DIR', str(tmp_path)):
            updater.unlink_hw_mgmt_thermal_files()

        ready.assert_called_once()
        assert all(not (tmp_path / name).is_symlink() for name in targets)
        assert all((tmp_path / name).is_symlink() for name in others)

    @mock.patch('sonic_platform.thermal_updater.logger')
    @mock.patch('sonic_platform.thermal_updater.DeviceDataManager.is_spc1', return_value=True)
    @mock.patch('sonic_platform.thermal_updater.utils.ensure_sysfs_mlxsw_ready', return_value=False)
    def test_unlink_hw_mgmt_thermal_files_mlxsw_sysfs_timeout(self, ready, spc1, mock_logger):
        updater = ThermalUpdater([])
        with mock.patch.object(updater, '_unlink_thermal_symlink') as unlink:
            updater.unlink_hw_mgmt_thermal_files()
            unlink.assert_not_called()
        ready.assert_called_once()
        mock_logger.log_error.assert_called_once_with(
            'Failed to wait for thermal files to be created')

    @mock.patch('sonic_platform.thermal_updater.DeviceDataManager.is_spc1', return_value=True)
    def test_reclaim_thermal_links_after_driver_restart(self, spc1, tmp_path):
        ports = [mock.Mock(sdk_index=i) for i in (0, 2)]
        for sfp in ports:
            sfp.get_presence.return_value = False
            sfp.get_asic_index.return_value = 0
        updater = ThermalUpdater(ports)
        updater.get_asic_temp = mock.Mock(return_value=51000)
        updater._sfp_status = {0: False, 2: False}
        source = tmp_path / 'temp1_input'
        source.write_text('42000')
        asic = tmp_path / 'asic'
        asic.symlink_to(source)
        other = tmp_path / 'asic_temp_norm'
        other.symlink_to(source)
        regular = tmp_path / 'module1_temp_input'
        regular.write_text('0')
        trip = tmp_path / 'module3_temp_trip_crit'
        trip.symlink_to(source)

        with mock.patch('sonic_platform.thermal_updater.THERMAL_DIR', str(tmp_path)), \
                mock.patch.object(hw_management_independent_mode_update, 'thermal_data_set_module') as write:
            updater.update_asic()
            assert not asic.is_symlink()
            # mlxsw may publish module links later than the ASIC link.
            links = [tmp_path / f'module3_temp_{suffix}' for suffix in ('input', 'fault', 'crit', 'emergency')]
            for path in links:
                path.symlink_to(source)
            updater.update_module()
            assert all(not path.is_symlink() for path in links)
            updater.update_module()
            write.assert_called_once_with(0, 3, 0, 0, 0, 0)
            assert other.is_symlink() and trip.is_symlink()
            assert regular.read_text() == '0'
            assert source.read_text() == '42000'

    @mock.patch('sonic_platform.thermal_updater.DeviceDataManager.is_spc1', return_value=True)
    def test_cleanup_precedes_first_module_update(self, spc1, tmp_path):
        ports = [mock.Mock(sdk_index=i) for i in (0, 1)]
        updater = ThermalUpdater(ports)
        link = tmp_path / 'module2_temp_input'
        link.symlink_to(tmp_path / 'driver')
        links_seen = []

        with mock.patch('sonic_platform.thermal_updater.THERMAL_DIR', str(tmp_path)), \
                mock.patch.object(updater, 'update_single_module',
                                  side_effect=lambda sfp: links_seen.append(link.is_symlink())):
            updater.update_module()

        assert links_seen == [False, False]
        spc1.assert_called_once_with()

    @mock.patch('sonic_platform.thermal_updater.DeviceDataManager.is_spc1', return_value=False)
    def test_non_spc1_skips_thermal_cleanup(self, spc1):
        updater = ThermalUpdater([mock.Mock(sdk_index=0)])
        updater.get_asic_temp = mock.Mock(return_value=51000)
        with mock.patch.object(updater, '_unlink_thermal_symlink') as unlink, \
                mock.patch.object(updater, 'update_single_module'):
            updater.update_asic()
            updater.update_module()
            unlink.assert_not_called()

    @mock.patch('sonic_platform.thermal_updater.logger')
    def test_thermal_link_cleanup_retries_failed_unlink(self, mock_logger, tmp_path):
        link = tmp_path / 'module1_temp_crit'
        link.symlink_to(tmp_path / 'missing')
        with mock.patch('sonic_platform.thermal_updater.THERMAL_DIR', str(tmp_path)):
            with mock.patch('sonic_platform.thermal_updater.os.unlink', side_effect=PermissionError):
                assert not ThermalUpdater._unlink_thermal_symlink(link.name)
            mock_logger.log_error.assert_called_once()
            assert ThermalUpdater._unlink_thermal_symlink(link.name)
            assert not link.is_symlink()
            link.symlink_to(tmp_path / 'missing')
            with mock.patch('sonic_platform.thermal_updater.os.unlink', side_effect=FileNotFoundError):
                assert ThermalUpdater._unlink_thermal_symlink(link.name)
            mock_logger.log_error.assert_called_once()
