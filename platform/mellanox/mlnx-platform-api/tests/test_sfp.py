#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2019-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
import errno
import os
import pytest
import shutil
import sys
if sys.version_info.major == 3:
    from unittest import mock
else:
    import mock

test_path = os.path.dirname(os.path.abspath(__file__))
modules_path = os.path.dirname(test_path)
sys.path.insert(0, modules_path)

from sonic_platform.cpo import CpoPort, CPO_TYPE
from sonic_platform.sfp import SFP, RJ45Port, SX_PORT_MODULE_STATUS_INITIALIZING, SX_PORT_MODULE_STATUS_PLUGGED, SX_PORT_MODULE_STATUS_UNPLUGGED, SX_PORT_MODULE_STATUS_PLUGGED_WITH_ERROR, SX_PORT_MODULE_STATUS_PLUGGED_DISABLED, STATE_SW_CONTROL, STATE_NOT_PRESENT, SFP_STATUS_INSERTED, SFP_STATUS_REMOVED
from sonic_platform.chassis import Chassis
from sonic_platform.module_detection_flow import ModuleDetectionFlow
from sonic_platform.module_xcvr import SFP_SW_CONTROL
from sonic_platform.sfp import STATE_RESETTING


class TestSfp:
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_linecard_count', mock.MagicMock(return_value=8))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_linecard_max_port_count')
    def test_sfp_index(self, mock_max_port):
        sfp = SFP(0)
        assert sfp.is_replaceable()
        assert sfp.sdk_index == 0
        assert sfp.index == 1

        mock_max_port.return_value = 16
        sfp = SFP(sfp_index=0, slot_id=1, linecard_port_count=16, lc_name='LINE-CARD1')
        assert sfp.sdk_index == 0
        assert sfp.index == 1

        sfp = SFP(sfp_index=5, slot_id=3, linecard_port_count=16, lc_name='LINE-CARD1')
        assert sfp.sdk_index == 5
        assert sfp.index == 38

        sfp = SFP(sfp_index=1, slot_id=1, linecard_port_count=4, lc_name='LINE-CARD1')
        assert sfp.sdk_index == 1
        assert sfp.index == 5

    @mock.patch('sonic_platform.sfp.SFP.is_sw_control')
    @mock.patch('sonic_platform.sfp.SFP.read_eeprom', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.sfp.SFP._get_module_info')
    @mock.patch('sonic_platform.chassis.Chassis.get_num_sfps', mock.MagicMock(return_value=2))
    @mock.patch('sonic_platform.chassis.extract_RJ45_ports_index', mock.MagicMock(return_value=[]))
    @mock.patch('sonic_platform.chassis.build_cpo_port_map', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.build_cpo_service_port_map', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.sfp.SFP.get_xcvr_api', mock.MagicMock(return_value=None))
    def test_sfp_get_error_status(self, mock_get_error_code, mock_control):
        sfp = SFP(1)
        mock_control.return_value = False
        description_dict = sfp._get_error_description_dict()
        for error in description_dict.keys():
            mock_get_error_code.return_value = (SX_PORT_MODULE_STATUS_PLUGGED_WITH_ERROR, error)
            description = sfp.get_error_description()

            assert description == description_dict[error]

        mock_get_error_code.return_value = (SX_PORT_MODULE_STATUS_PLUGGED_WITH_ERROR, -1)
        description = sfp.get_error_description()
        assert description == "Unknown error (-1)"

        expected_description_list = [
            (SX_PORT_MODULE_STATUS_INITIALIZING, "Initializing"),
            (SX_PORT_MODULE_STATUS_PLUGGED, "OK"),
            (SX_PORT_MODULE_STATUS_UNPLUGGED, "Unplugged"),
            (SX_PORT_MODULE_STATUS_PLUGGED_DISABLED, "Disabled")
        ]
        for oper_code, expected_description in expected_description_list:
            mock_get_error_code.return_value = (oper_code, -1)
            description = sfp.get_error_description()

            assert description == expected_description

        mock_control.return_value = True
        description = sfp.get_error_description()
        assert description == None

        mock_control.side_effect = RuntimeError('')
        description = sfp.get_error_description()
        assert description == 'Initializing'

        mock_control.side_effect = NotImplementedError('')
        description = sfp.get_error_description()
        assert description == 'Not supported'

    @mock.patch('sonic_platform.sfp.SFP._get_page_and_page_offset')
    @mock.patch('sonic_platform.sfp.SFP._is_write_protected')
    def test_sfp_write_eeprom(self, mock_limited_eeprom, mock_get_page):
        sfp = SFP(0)
        assert not sfp.write_eeprom(0, 1, bytearray())

        mock_get_page.return_value = (None, None, None)
        assert not sfp.write_eeprom(0, 1, bytearray([1]))

        mock_get_page.return_value = (0, '/tmp/mock_page', 0)
        mock_limited_eeprom.return_value = True
        assert not sfp.write_eeprom(0, 1, bytearray([1]))

        mock_limited_eeprom.return_value = False
        mo = mock.mock_open()
        print('after mock open')
        with mock.patch('sonic_platform.nvidia_sysfs_eeprom.open', mo):
            handle = mo()
            handle.write.return_value = 1
            assert sfp.write_eeprom(0, 1, bytearray([1]))

            handle.seek.assert_called_once_with(0)
            handle.write.assert_called_once_with(bytearray([1]))
            handle.write.return_value = -1
            assert not sfp.write_eeprom(0, 1, bytearray([1]))

            handle.write.side_effect = OSError('')
            assert not sfp.write_eeprom(0, 1, bytearray([1]))

        mo = mock.mock_open()
        print('after mock open')
        with mock.patch('sonic_platform.nvidia_sysfs_eeprom.open', mo):
            handle = mo()
            handle.write.side_effect = [128, 128, 64]
            handle.seek.side_effect = [0, 128, 0, 128, 0]
            bytes_to_write = bytearray([0]*128 + [1]*128 + [2]*64)
            assert sfp.write_eeprom(0, 320, bytes_to_write)
            expected_calls = [mock.call(bytes_to_write), mock.call(bytes_to_write[128:]), mock.call(bytes_to_write[256:])]
            handle.write.assert_has_calls(expected_calls)

    @mock.patch('sonic_platform.sfp.SFP._get_page_and_page_offset')
    def test_sfp_read_eeprom(self, mock_get_page):
        sfp = SFP(0)
        mock_get_page.return_value = (None, None, None)
        assert sfp.read_eeprom(0, 1) is None

        mock_get_page.return_value = (0, '/tmp/mock_page', 0)
        mo = mock.mock_open()
        with mock.patch('sonic_platform.nvidia_sysfs_eeprom.open', mo):
            handle = mo()
            assert sfp.read_eeprom(0, 0) == bytearray(0)

            handle.read.return_value = b'\x00'
            assert sfp.read_eeprom(0, 1) == bytearray([0])
            handle.seek.assert_called_once_with(0)

            handle.read.side_effect = OSError('')
            assert sfp.read_eeprom(0, 1) is None

        mo = mock.mock_open()
        with mock.patch('sonic_platform.nvidia_sysfs_eeprom.open', mo):
            handle = mo()
            handle.read.side_effect = [b'\x00'*128, b'\x01'*128, b'\x02'*64]
            handle.seek.side_effect = [0, 128, 0, 128, 0]
            assert sfp.read_eeprom(0, 320) == bytearray([0]*128 + [1]*128 + [2]*64)

    @mock.patch('sonic_platform.sfp.SFP._get_eeprom_path', mock.MagicMock(return_value = None))
    @mock.patch('sonic_platform.sfp.SFP._get_sfp_type_str')
    @mock.patch('sonic_platform.sfp.SFP.is_sw_control')
    def test_is_write_protected(self, mock_sw_control, mock_get_type_str):
        sfp = SFP(0)
        mock_sw_control.return_value = True
        assert not sfp._is_write_protected(page=0, page_offset=26, num_bytes=1)

        mock_sw_control.return_value = False
        mock_get_type_str.return_value = 'cmis'
        assert sfp._is_write_protected(page=0, page_offset=26, num_bytes=1)
        assert not sfp._is_write_protected(page=0, page_offset=27, num_bytes=1)

        # not exist page
        assert not sfp._is_write_protected(page=3, page_offset=0, num_bytes=1)

        # invalid sfp type str
        mock_get_type_str.return_value = 'invalid'
        assert not sfp._is_write_protected(page=0, page_offset=0, num_bytes=1)

    def test_get_sfp_type_str(self):
        sfp = SFP(0)
        expect_sfp_types = ['cmis', 'sff8636', 'sff8472']
        mock_eeprom_path = '/tmp/mock_eeprom'
        mock_dir = '/tmp/mock_eeprom/0/i2c-0x50'
        os.makedirs(os.path.join(mock_dir), exist_ok=True)
        for expect_sfp_type in expect_sfp_types:
            source_eeprom_file = os.path.join(test_path, 'input_platform', expect_sfp_type + '_page0')
            shutil.copy(source_eeprom_file, os.path.join(mock_dir, 'data'))
            assert sfp._get_sfp_type_str(mock_eeprom_path) == expect_sfp_type
            sfp._sfp_type_str = None

        os.system('rm -rf {}'.format(mock_eeprom_path))
        assert sfp._get_sfp_type_str('invalid') is None

    @mock.patch('os.path.exists')
    @mock.patch('sonic_platform.sfp.SFP._get_eeprom_path')
    @mock.patch('sonic_platform.sfp.SFP._get_sfp_type_str')
    def test_get_page_and_page_offset(self, mock_get_type_str, mock_eeprom_path, mock_path_exists):
        sfp = SFP(0)
        mock_path_exists.return_value = False
        page_num, page, page_offset = sfp._get_page_and_page_offset(0)
        assert page_num is None
        assert page is None
        assert page_offset is None

        mock_path_exists.return_value = True
        mock_eeprom_path.return_value = '/tmp'
        page_num, page, page_offset = sfp._get_page_and_page_offset(255)
        assert page_num == 0
        assert page == '/tmp/0/i2c-0x50/data'
        assert page_offset is 255

        mock_get_type_str.return_value = 'cmis'
        page_num, page, page_offset = sfp._get_page_and_page_offset(256)
        assert page_num == 1
        assert page == '/tmp/1/data'
        assert page_offset is 0

        mock_get_type_str.return_value = 'sff8472'
        page_num, page, page_offset = sfp._get_page_and_page_offset(511)
        assert page_num == -1
        assert page == '/tmp/0/i2c-0x51/data'
        assert page_offset is 255

        page_num, page, page_offset = sfp._get_page_and_page_offset(512)
        assert page_num == 1
        assert page == '/tmp/1/data'
        assert page_offset is 0

    # Every case below reads a per-ASIC ready file, which only host management
    # mode does, so say so here instead of inheriting whatever another test file
    # last left in the read_only_cache.
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode',
                mock.MagicMock(return_value=True))
    @mock.patch('sonic_platform.sfp.SFP._read_eeprom')
    @mock.patch('sonic_platform.sfp.SFP.is_sw_control')
    @mock.patch('sonic_platform.sfp.os.path.exists')
    @mock.patch('sonic_platform.utils.read_int_from_file')
    def test_sfp_get_presence(self, mock_read_int, mock_exists, mock_is_sw_control, mock_read_eeprom):
        # Test case 1: asic_ready config file not ready (returns 0)
        sfp = SFP(0, asic_id='asic0')
        mock_read_int.return_value = 0
        assert not sfp.get_presence()
        mock_read_eeprom.assert_not_called()
        # Verify it checked /var/run/hw-management/config/asic1_ready
        mock_read_int.assert_called_with('/var/run/hw-management/config/asic1_ready', log_func=None)

        # Test case 2: asic_ready config file ready (returns 1), but asic's ready file does not exist
        sfp = SFP(0, asic_id='asic2')
        mock_read_int.reset_mock()
        mock_read_int.return_value = 1  # asic_ready config file = 1
        mock_exists.return_value = False  # per-ASIC ready file not present
        assert not sfp.get_presence()
        mock_read_eeprom.assert_not_called()
        mock_exists.assert_called()

        # Test case 3: ready, sw_control=True; hw_present alone decides presence
        sfp = SFP(0, asic_id='asic0')
        mock_read_int.reset_mock()
        mock_exists.reset_mock()
        mock_read_eeprom.reset_mock()
        mock_is_sw_control.return_value = True
        mock_exists.return_value = True
        mock_read_int.side_effect = [1, 0]  # config file ready=1, hw_present=0
        assert not sfp.get_presence()
        mock_read_int.side_effect = [1, 1]  # config file ready=1, hw_present=1
        assert sfp.get_presence()
        # EEPROM is not consulted in software control mode
        mock_read_eeprom.assert_not_called()
        # Verify the presence file path was checked with hw_present
        assert mock_read_int.call_args_list[-1] == mock.call('/sys/module/sx_core/asic0/module0/hw_present', log_func=None)

        # Test case 4: asic_ready config file ready, asic's ready file exists, sw_control=False, presence=1.
        # A firmware-controlled module is only present if its EEPROM is also readable.
        sfp = SFP(0, asic_id='asic0')
        mock_read_int.reset_mock()
        mock_is_sw_control.return_value = False
        mock_read_int.side_effect = [1, 1]  # config file ready=1, present=1
        mock_read_eeprom.return_value = (0, None)  # EEPROM readable -> present
        assert sfp.get_presence()
        mock_read_int.reset_mock()
        mock_read_int.side_effect = [1, 1]  # config file ready=1, present=1
        mock_read_eeprom.return_value = (None, errno.EIO)  # EEPROM not readable -> not present
        assert not sfp.get_presence()
        # Verify the presence file path was checked with present (not hw_present)
        assert mock_read_int.call_args_list[-1] == mock.call('/sys/module/sx_core/asic0/module0/present', log_func=None)

        # Test case 5: asic's ready file exists, presence=0
        sfp = SFP(0, asic_id='asic0')
        mock_read_int.reset_mock()
        mock_is_sw_control.return_value = False
        mock_read_int.side_effect = [1, 0]  # config file ready=1, present=0
        mock_read_eeprom.reset_mock()
        assert not sfp.get_presence()
        mock_read_eeprom.assert_not_called()

        # Test case 6: asic's per-ASIC ready file does not exist
        sfp = SFP(0, asic_id='asic0')
        mock_read_int.reset_mock()
        mock_read_int.side_effect = None  # clear exhausted side_effect from previous case
        mock_read_int.return_value = 1
        mock_exists.return_value = False
        assert not sfp.get_presence()

        # The same body answers a CPO port. Its own is_sw_control and _read_eeprom
        # are mocked, not SFP's, since both come from the shared layers.
        cpo = CpoPort(0, 0, 0, 0, asic_id='asic0')
        cpo.is_sw_control = mock.MagicMock(return_value=False)
        cpo._read_eeprom = mock.MagicMock(return_value=(0, None))
        mock_exists.return_value = True
        mock_read_int.side_effect = [1, 0]  # config file ready=1, present=0
        assert not cpo.get_presence()
        cpo._read_eeprom.assert_not_called()

        mock_read_int.side_effect = [1, 2]  # config file ready=1, present=2
        assert cpo.get_presence()

    @mock.patch('sonic_platform.utils.read_int_from_file')
    @mock.patch('sonic_platform.sfp.SFP._read_eeprom')
    def test_check_eeprom_ready_if_present(self, mock_read, mock_read_int):
        sfp = SFP(0)

        # Absent: treat as ready without reading EEPROM
        mock_read_int.return_value = 0
        mock_read.return_value = (None, errno.EIO)
        assert sfp.check_eeprom_ready_if_present()
        mock_read.assert_not_called()

        # Present (sysfs 1): ready only when EEPROM is readable
        mock_read_int.return_value = 1
        mock_read.return_value = (None, errno.EIO)
        assert not sfp.check_eeprom_ready_if_present()
        mock_read.return_value = (0, None)
        assert sfp.check_eeprom_ready_if_present()

        # Plugged with error (sysfs 2): treat as ready without reading EEPROM
        mock_read_int.return_value = 2
        mock_read.reset_mock()
        mock_read.return_value = (None, errno.EIO)
        assert sfp.check_eeprom_ready_if_present()
        mock_read.assert_not_called()

        # Software control checks hw_present: 0 is ready without EEPROM read, 1 checks EEPROM
        with mock.patch.object(SFP, 'is_sw_control', return_value=True):
            mock_read_int.reset_mock()
            mock_read.reset_mock()
            mock_read_int.return_value = 0
            mock_read.return_value = (None, errno.EIO)
            assert sfp.check_eeprom_ready_if_present()
            mock_read.assert_not_called()
            assert mock_read_int.call_args == mock.call('/sys/module/sx_core/asic0/module0/hw_present', log_func=None)

            mock_read_int.return_value = 1
            mock_read.return_value = (None, errno.EIO)
            assert not sfp.check_eeprom_ready_if_present()
            mock_read.return_value = (0, None)
            assert sfp.check_eeprom_ready_if_present()

        # CPO port with present=2 (plugged with error): treat as ready without reading EEPROM
        cpo = CpoPort(0, 0, 0, 0, asic_id='asic0')
        cpo.is_sw_control = mock.MagicMock(return_value=False)
        cpo._read_eeprom = mock.MagicMock(return_value=(None, errno.EIO))
        mock_read_int.return_value = 2
        assert cpo.check_eeprom_ready_if_present()
        cpo._read_eeprom.assert_not_called()

    @mock.patch('sonic_platform.utils.read_int_from_file')
    def test_rj45_get_presence(self, mock_read_int):
        sfp = RJ45Port(0)
        mock_read_int.return_value = 0
        assert not sfp.get_presence()
        mock_read_int.assert_called_with('/sys/module/sx_core/asic0/module0/present')

        mock_read_int.return_value = 1
        assert sfp.get_presence()

    @mock.patch('sonic_platform.sfp.SFP.get_xcvr_api')
    def test_dummy_apis(self, mock_get_xcvr_api):
        mock_api = mock.MagicMock()
        mock_api.NUM_CHANNELS = 4
        mock_get_xcvr_api.return_value = mock_api

        sfp = SFP(0)
        assert sfp.get_rx_los() == [False] * 4
        assert sfp.get_tx_fault() == [False] * 4

        mock_get_xcvr_api.return_value = None
        assert sfp.get_rx_los() is None
        assert sfp.get_tx_fault() is None

    @mock.patch('sonic_platform.utils.write_file')
    def test_reset(self, mock_write):
        sfp = SFP(0)
        sfp.is_sw_control = mock.MagicMock(return_value=False)
        mock_write.return_value = True
        assert sfp.reset()
        mock_write.assert_called_with('/sys/module/sx_core/asic0/module0/reset', '1')
        sfp.is_sw_control.return_value = True
        assert sfp.reset()
        sfp.is_sw_control.side_effect = Exception('')
        assert not sfp.reset()

    @mock.patch('sonic_platform.sfp.SFP.read_eeprom')
    def test_get_xcvr_api(self, mock_read):
        sfp = SFP(0)
        api = sfp.get_xcvr_api()
        assert api is None

        # Mock EEPROM reads with proper side_effect to handle different offsets
        def eeprom_side_effect(offset, length):
            if (offset, length) == (0, 1):
                return bytearray([0x18])  # Module ID (CMIS)
            if (offset, length) == (129, 16):
                return b'INNOLIGHT       '  # Vendor name (padded to 16 bytes)
            if (offset, length) == (148, 16):
                return b'T-DL8CNT-NCI    '  # Vendor part number (padded to 16 bytes)
            # Return zeros for any other reads
            return bytearray([0] * length)

        mock_read.side_effect = eeprom_side_effect
        api = sfp.get_xcvr_api()
        assert api is not None

    def test_rj45_basic(self):
        sfp = RJ45Port(0)
        assert not sfp.get_lpmode()
        assert not sfp.reset()
        assert not sfp.set_lpmode(True)
        assert not sfp.get_error_description()
        assert not sfp.get_reset_status()
        assert sfp.read_eeprom(0, 0) is None
        assert sfp.get_transceiver_info()
        assert sfp.get_transceiver_bulk_status()
        assert sfp.get_transceiver_threshold_info()
        sfp.reinit()

    def test_cpo_get_sdk_index(self):
        sfp = CpoPort(8, 2, 3, 1)
        assert sfp.get_sdk_index() == 3
        assert sfp.index == 9
        assert sfp.oe_id == 3
        assert sfp.els_id == 1
        assert sfp.bank_id == 2

    def test_cpo_refresh_xcvr_api(self):
        sfp = CpoPort(0, 1, 0, 0)
        # The api defaults to the OE's, and refreshing covers both devices.
        sfp.oe._api_factory = mock.MagicMock()
        sfp.elsfp._api_factory = mock.MagicMock()
        sfp.refresh_xcvr_api()
        sfp.oe._api_factory.create_api.assert_called_once_with()
        sfp.elsfp._api_factory.create_api.assert_called_once_with()
        assert sfp.get_xcvr_api() is sfp.oe._api_factory.create_api.return_value

        sfp.remove_xcvr_api()
        assert sfp.oe._api is None
        assert sfp.elsfp._api is None

    def test_cpo_the_bank_reaches_the_api(self):
        # The api reads the bank off the device it was built from, so a port
        # on bank 2 no longer silently gets a bank-0 api.
        sfp = CpoPort(0, 2, 5, 0)
        assert sfp.oe.bank == 2
        assert sfp.elsfp.bank == CpoPort.ELSFP_BANK
        assert sfp.bank_id == 2

    def test_cpo_fill_change_event(self):
        sfp = CpoPort(0, 0, 0, 0)
        sfp.state = STATE_SW_CONTROL
        port_dict = {}
        sfp.fill_change_event(port_dict)
        assert port_dict == {
            1: SFP_STATUS_INSERTED,
            2: SFP_STATUS_INSERTED,
            3: SFP_STATUS_INSERTED,
            4: SFP_STATUS_INSERTED,
        }

        sfp.state = STATE_NOT_PRESENT
        port_dict = {}
        sfp.fill_change_event(port_dict)
        assert port_dict == {
            1: SFP_STATUS_REMOVED,
            2: SFP_STATUS_REMOVED,
            3: SFP_STATUS_REMOVED,
            4: SFP_STATUS_REMOVED,
        }

    def test_cpo_sfp_type(self):
        sfp = CpoPort(0, 0, 0, 0)
        assert sfp.sfp_type == CPO_TYPE

    @mock.patch('os.path.exists')
    @mock.patch('sonic_platform.utils.read_int_from_file')
    def test_get_temperature(self, mock_read, mock_exists):
        sfp = SFP(0)
        sfp.is_sw_control = mock.MagicMock(return_value=True)
        mock_exists.return_value = False
        assert sfp.get_temperature() == None

        mock_exists.return_value = True
        assert sfp.get_temperature() == None

        mock_read.return_value = None
        sfp.is_sw_control.return_value = False
        assert sfp.get_temperature() == None

        mock_read.return_value = 448
        assert sfp.get_temperature() == 56.0

        # A read failure (e.g. is_sw_control() raising 'control sysfs does not exist')
        # must return None, not 0.0, so it is not masqueraded as a genuine 0 degC
        # reading and hidden from thermalctld (#5133826).
        sfp.is_sw_control.side_effect = Exception('control sysfs does not exist')
        assert sfp.get_temperature() is None

    @mock.patch('sonic_platform.utils.read_int_from_file')
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode')
    def test_is_sw_control(self, mock_mode, mock_read):
        sfp = SFP(0)
        mock_mode.return_value = False
        assert not sfp.is_sw_control()
        mock_mode.return_value = True

        mock_read.return_value = 0
        assert not sfp.is_sw_control()
        mock_read.return_value = 1
        assert sfp.is_sw_control()

    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=True))
    @mock.patch('sonic_platform.utils.read_int_from_file')
    @mock.patch('sonic_platform.sfp.SFP.is_sw_control', mock.MagicMock(return_value=True))
    def test_get_lpmode_cmis_host_mangagement(self, mock_read):
        sfp = SFP(0)
        sfp.get_xcvr_api = mock.MagicMock(return_value=None)
        assert not sfp.get_lpmode()

        mock_api = mock.MagicMock()
        sfp.get_xcvr_api.return_value = mock_api
        mock_api.get_lpmode = mock.MagicMock(return_value=False)
        assert not sfp.get_lpmode()

        mock_api.get_lpmode.return_value = True
        assert sfp.get_lpmode()

    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=True))
    @mock.patch('sonic_platform.sfp.SFP.is_sw_control', mock.MagicMock(return_value=True))
    def test_set_lpmode_cmis_host_mangagement(self):
        sfp = SFP(0)
        sfp.get_xcvr_api = mock.MagicMock(return_value=None)
        assert not sfp.set_lpmode(False)

        mock_api = mock.MagicMock()
        sfp.get_xcvr_api.return_value = mock_api
        mock_api.get_lpmode = mock.MagicMock(return_value=False)
        assert sfp.set_lpmode(False)
        assert not sfp.set_lpmode(True)

    def test_determine_control_type(self):
        sfp = SFP(0)
        sfp.get_xcvr_api = mock.MagicMock(return_value=None)
        assert sfp.determine_control_type() == 0

        sfp.get_xcvr_api.return_value = 1 # Just make it not None
        sfp.is_supported_for_software_control = mock.MagicMock(return_value=True)
        assert sfp.determine_control_type() == 1

        sfp.is_supported_for_software_control.return_value = False
        assert sfp.determine_control_type() == 0

    def test_check_power_capability(self):
        sfp = SFP(0)
        sfp.get_module_max_power = mock.MagicMock(return_value=-1)
        assert not sfp.check_power_capability()

        sfp.get_module_max_power.return_value = 48
        sfp.get_power_limit = mock.MagicMock(return_value=48)
        assert sfp.check_power_capability()

        sfp.get_power_limit.return_value = 1
        assert not sfp.check_power_capability()

    def test_get_module_max_power(self):
        sfp = SFP(0)
        sfp.is_cmis_api = mock.MagicMock(return_value=True)
        sfp.read_eeprom = mock.MagicMock(return_value=bytearray([48]))
        assert sfp.get_module_max_power() == 48

        sfp.is_cmis_api.return_value = False
        sfp.is_sff_api = mock.MagicMock(return_value=True)
        sfp.read_eeprom.return_value = bytearray([128])
        assert sfp.get_module_max_power() == 2.5 * 4

        sfp.read_eeprom.return_value = bytearray([32])
        assert sfp.get_module_max_power() == 3.2 * 4

        # Simulate invalid value
        sfp.read_eeprom.return_value = bytearray([33])
        assert sfp.get_module_max_power() == -1

        # Simulate unsupported module type
        sfp.is_sff_api .return_value = False
        assert sfp.get_module_max_power() == -1

    def test_update_i2c_frequency(self):
        sfp = SFP(0)
        sfp.get_frequency_support = mock.MagicMock(return_value=False)
        sfp.set_frequency = mock.MagicMock()
        sfp.update_i2c_frequency()
        sfp.set_frequency.assert_not_called()

        sfp.get_frequency_support.return_value = True
        sfp.update_i2c_frequency()
        sfp.set_frequency.assert_not_called()

        sfp.is_cmis_api = mock.MagicMock(return_value=True)
        sfp.read_eeprom = mock.MagicMock(return_value=bytearray([0]))
        sfp.update_i2c_frequency()
        sfp.set_frequency.assert_called_with(0)

        sfp.is_cmis_api.return_value = False
        sfp.is_sff_api = mock.MagicMock(return_value=True)
        sfp.update_i2c_frequency()
        sfp.set_frequency.assert_called_with(0)

    def test_disable_tx_for_sff_optics(self):
        sfp = SFP(0)
        mock_api = mock.MagicMock()
        sfp.get_xcvr_api = mock.MagicMock(return_value=mock_api)
        mock_api.tx_disable = mock.MagicMock()
        sfp.disable_tx_for_sff_optics()
        mock_api.tx_disable.assert_not_called()

        sfp.is_sff_api = mock.MagicMock(return_value=True)
        mock_api.get_tx_disable_support = mock.MagicMock(return_value=True)
        sfp.disable_tx_for_sff_optics()
        mock_api.tx_disable.assert_called_with(True)

    @mock.patch('sonic_platform.utils.read_int_from_file')
    def test_get_error_info_from_sdk_error_type(self, mock_read):
        sfp = SFP(0)
        # Unknown error
        mock_read.return_value = -1
        sfp_state, error_desc = sfp.get_error_info_from_sdk_error_type()
        assert sfp_state == '2'
        assert 'Unknown error' in error_desc

        mock_read.return_value = 2
        sfp_state, error_desc = sfp.get_error_info_from_sdk_error_type()
        assert sfp_state == '11'
        assert error_desc is None

        new_pmpe_error_cases = [
            (15, SFP.SFP_MLNX_ERROR_BIT_BOOT_ERROR, SFP.SFP_MLNX_ERROR_DESCRIPTION_BOOT_ERROR),
            (16, SFP.SFP_MLNX_ERROR_BIT_RECOVERY_ERROR, SFP.SFP_MLNX_ERROR_DESCRIPTION_RECOVERY_ERROR),
            (17, SFP.SFP_MLNX_ERROR_BIT_SUBMODULE_FAILURE, SFP.SFP_MLNX_ERROR_DESCRIPTION_SUBMODULE_FAILURE),
            (19, SFP.SFP_MLNX_ERROR_BIT_ELS_CRITICAL_INDICATION, SFP.SFP_MLNX_ERROR_DESCRIPTION_ELS_CRITICAL_INDICATION),
        ]
        for error_code, error_bit, expected_desc in new_pmpe_error_cases:
            mock_read.return_value = error_code
            sfp_state, error_desc = sfp.get_error_info_from_sdk_error_type()
            assert sfp_state == str(error_bit | SFP.SFP_STATUS_BIT_INSERTED)
            assert error_desc == expected_desc

    @mock.patch('sonic_platform.chassis.extract_RJ45_ports_index', mock.MagicMock(return_value=[]))
    @mock.patch('sonic_platform.chassis.build_cpo_port_map', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.build_cpo_service_port_map', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_sfp_count', mock.MagicMock(return_value=1))
    def test_initialize_sfp_modules(self):
        # Create a mock wait_ready_task to avoid starting a real thread
        mock_wait_task = mock.MagicMock()
        mock_wait_task.empty.return_value = False
        mock_wait_task.is_alive.return_value = True
        mock_wait_task.get_ready_set.return_value = set()

        with mock.patch.object(ModuleDetectionFlow, 'get_wait_ready_task', return_value=mock_wait_task):
            c = Chassis()
            c.initialize_sfp()
            s = c._sfp_list[0]
            s.get_hw_present = mock.MagicMock(return_value=True)
            s.get_power_on = mock.MagicMock(return_value=False)
            s.get_reset_state = mock.MagicMock(return_value=True)
            s.get_power_good = mock.MagicMock(return_value=True)
            s.determine_control_type = mock.MagicMock(return_value=1) # software control
            s.set_control_type = mock.MagicMock()
            ModuleDetectionFlow.initialize_sfp_modules(c._sfp_list)
            assert ModuleDetectionFlow.in_stable_state(s)
            # Verify the mock task was used correctly
            mock_wait_task.start_once.assert_called_once()

    @mock.patch('sonic_platform.chassis.extract_RJ45_ports_index', mock.MagicMock(return_value=[]))
    @mock.patch('sonic_platform.chassis.build_cpo_port_map', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.build_cpo_service_port_map', mock.MagicMock(return_value=None))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_sfp_count', mock.MagicMock(return_value=1))
    @mock.patch('sonic_platform.module_detection_flow.ModuleDetectionFlow.wait_sfp_eeprom_ready', mock.MagicMock())
    def test_initialize_sfp_modules_again(self):
        # A module that was initialized before an ASIC reset is in a later state,
        # and the ASIC reset powered it off. A new initialization must power it on
        # and reset it again.
        mock_wait_task = mock.MagicMock()
        mock_wait_task.empty.return_value = True

        with mock.patch.object(ModuleDetectionFlow, 'get_wait_ready_task', return_value=mock_wait_task):
            c = Chassis()
            c.initialize_sfp()
            s = c._sfp_list[0]
            s.state = STATE_SW_CONTROL
            s.get_control_type = mock.MagicMock(return_value=SFP_SW_CONTROL)
            s.get_hw_present = mock.MagicMock(return_value=True)
            s.get_power_on = mock.MagicMock(return_value=False)
            s.set_power = mock.MagicMock()
            s.set_hw_reset = mock.MagicMock()
            ModuleDetectionFlow.initialize_sfp_modules(c._sfp_list)
            s.set_power.assert_called_once_with(True)
            s.set_hw_reset.assert_called_once_with(1)
            assert s.state == STATE_RESETTING

    @mock.patch('sonic_platform.sfp.SFP.is_sw_control', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.utils.read_int_from_file')
    def test_get_lpmode(self, mock_read_int):
        sfp = SFP(0)
        mock_read_int.return_value = 1
        assert sfp.get_lpmode()
        mock_read_int.assert_called_with('/sys/module/sx_core/asic0/module0/power_mode')

        mock_read_int.return_value = 2
        assert not sfp.get_lpmode()

    @mock.patch('sonic_platform.sfp.SFP.is_sw_control', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.utils.write_file')
    @mock.patch('sonic_platform.utils.read_int_from_file')
    def test_set_lpmode(self, mock_read_int, mock_write):
        sfp = SFP(0)
        mock_read_int.return_value = 1
        assert sfp.set_lpmode(False)
        assert mock_write.call_count == 0

        assert sfp.set_lpmode(True)
        mock_write.assert_called_with('/sys/module/sx_core/asic0/module0/power_mode_policy', '3')

    def test_reinit_if_sn_changed(self):
        sfp = SFP(0)
        sfp.get_xcvr_api = mock.MagicMock(return_value=None)
        assert not sfp.reinit_if_sn_changed()

        sfp.get_xcvr_api.return_value = mock.MagicMock()
        sfp.get_xcvr_api.return_value.xcvr_eeprom.read = mock.MagicMock(return_value='1234567890')
        assert sfp.reinit_if_sn_changed()

        sfp.get_xcvr_api.return_value.xcvr_eeprom.read.return_value = '1234567891'
        assert sfp.reinit_if_sn_changed()

    @pytest.mark.parametrize("data_from_db, expected", [
        ((False, None), 0),
        ((True, 'None'), -1),
        ((True, '25.5'), 25.5),
        ((True, '0.0'), 0.0),
        ((True, '-10.5'), -10.5),
    ])
    def test_get_temperature_from_db(self, data_from_db, expected):
        sfp = SFP(0)

        sfp._get_data_from_db = mock.MagicMock(return_value=data_from_db)
        assert sfp.get_temperature_from_db() == expected

    @pytest.mark.parametrize("data_from_db, expected", [
        ((False, None), 0),
        ((True, 'N/A'), 0),
        ((False, '10.5'), 0),
        ((True, '25.5'), 25.5),
        ((True, '0.0'), 0.0),
        ((True, '-10.5'), -10.5),
    ])
    def test_get_warning_threshold_from_db(self, data_from_db, expected):
        sfp = SFP(0)

        sfp._get_data_from_db = mock.MagicMock(return_value=data_from_db)
        assert sfp.get_warning_threshold_from_db() == expected

    @pytest.mark.parametrize("data_from_db, expected", [
        ((False, None), 0),
        ((True, 'N/A'), 0),
        ((False, '10.5'), 0),
        ((True, '25.5'), 25.5),
        ((True, '0.0'), 0.0),
        ((True, '-10.5'), -10.5),
    ])
    def test_get_critical_threshold_from_db(self, data_from_db, expected):
        sfp = SFP(0)

        sfp._get_data_from_db = mock.MagicMock(return_value=data_from_db)
        assert sfp.get_critical_threshold_from_db() == expected

    @pytest.mark.parametrize("data_from_db, expected", [
        ((False, None), ''),
        ((True, 'Mellanox'), 'Mellanox'),
        ((True, ''), ''),
    ])
    def test_get_vendor_name_from_db(self, data_from_db, expected):
        sfp = SFP(0)
        sfp._get_data_from_db = mock.MagicMock(return_value=data_from_db)
        assert sfp.get_vendor_name_from_db() == expected

    @pytest.mark.parametrize("data_from_db, expected", [
        ((False, None), ''),
        ((True, 'Mellanox'), 'Mellanox'),
        ((True, ''), ''),
    ])
    def test_get_part_number_from_db(self, data_from_db, expected):
        sfp = SFP(0)
        sfp._get_data_from_db = mock.MagicMock(return_value=data_from_db)
        assert sfp.get_part_number_from_db() == expected

    def test_get_data_from_db(self):
        sfp = SFP(0)
        sfp.get_logical_port = mock.MagicMock(return_value=None)
        assert sfp._get_data_from_db(None, None) == (False, None)

        sfp.get_logical_port.return_value = 'Ethernet0'
        mock_table = mock.MagicMock()
        def mock_get_table():
            return mock_table
        mock_table.hget = mock.MagicMock(return_value=(True, '25.5'))
        assert sfp._get_data_from_db(mock_get_table, 'temperature') == (True, '25.5')

    def test_get_logical_port(self):
        sfp = SFP(0)
        sfp.get_port_config_done = mock.MagicMock(return_value=False)
        assert sfp.get_logical_port() is None

        sfp.get_port_config_done.return_value = True
        sfp.build_port_mapping = mock.MagicMock()
        assert sfp.get_logical_port() is None

        sfp.port_mapping = {1: 'Ethernet0'}
        assert sfp.get_logical_port() == 'Ethernet0'

    @mock.patch('sonic_platform.module_xcvr.get_db_table_helper')
    def test_get_port_config_done(self, mock_db_table_helper):
        sfp = SFP(0)
        app_db = mock.MagicMock()
        app_db.exists = mock.MagicMock(return_value=False)
        mock_db_table_helper.return_value.get_appl_db = mock.MagicMock(return_value=app_db)
        assert not sfp.get_port_config_done('')

        app_db.exists.return_value = True
        assert sfp.get_port_config_done('')
