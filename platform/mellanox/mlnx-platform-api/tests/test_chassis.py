#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2021-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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

import os
import random
import sys
import subprocess
import threading
import pytest

from mock import MagicMock
if sys.version_info.major == 3:
    from unittest import mock
else:
    import mock

test_path = os.path.dirname(os.path.abspath(__file__))
modules_path = os.path.dirname(test_path)
sys.path.insert(0, modules_path)

import sonic_platform.chassis
from sonic_platform_base.sfp_base import SfpBase
from sonic_platform.chassis import Chassis, SmartSwitchChassis
from sonic_platform.device_data import DeviceDataManager

sonic_platform.chassis.extract_RJ45_ports_index = mock.MagicMock(return_value=[])
sonic_platform.chassis.extract_cpo_ports_index = mock.MagicMock(return_value=[])

class TestChassis:
    """Test class to test chassis.py. The test cases covers:
        1. PSU related API
        2. Fan drawer related API
        3. SFP related API (Except modular chassis SFP related API)
        4. Reboot cause related API

    Thermal, Eeprom, Watchdog, Component, System LED related API will be tested in seperate class
    """
    @classmethod
    def setup_class(cls):
        os.environ["MLNX_PLATFORM_API_UNIT_TESTING"] = "1"

    def test_psu(self):
        from sonic_platform.psu import Psu, FixedPsu
        # Test creating hot swapable PSU
        DeviceDataManager.get_psu_count = mock.MagicMock(return_value=2)
        DeviceDataManager.is_psu_hotswapable = mock.MagicMock(return_value=True)
        chassis = Chassis()
        chassis.initialize_psu()
        assert len(chassis._psu_list) == 2
        assert len(list(filter(lambda x: isinstance(x, Psu) ,chassis._psu_list))) == 2

        # Test creating fixed PSU
        DeviceDataManager.get_psu_count = mock.MagicMock(return_value=3)
        DeviceDataManager.is_psu_hotswapable = mock.MagicMock(return_value=False)
        chassis._psu_list = []
        chassis.initialize_psu()
        assert len(chassis._psu_list) == 3
        assert len(list(filter(lambda x: isinstance(x, FixedPsu) ,chassis._psu_list))) == 3

        # Test chassis.get_all_psus
        chassis._psu_list = []
        psu_list = chassis.get_all_psus()
        assert len(psu_list) == 3

        # Test chassis.get_psu
        chassis._psu_list = []
        psu = chassis.get_psu(0)
        assert psu and isinstance(psu, FixedPsu)
        psu = chassis.get_psu(3)
        assert psu is None

        # Test chassis.get_num_psus
        chassis._psu_list = []
        assert chassis.get_num_psus() == 3

    @mock.patch('sonic_platform.chassis.utils.ensure_sysfs_labels_ready', return_value=True)
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_fan_drawer_sysfs_count')
    def test_fan(self, mock_sysfs_count, mock_ensure_sysfs):
        from sonic_platform.fan_drawer import VirtualDrawer

        # Test creating fixed fan
        mock_sysfs_count.return_value = 4
        with mock.patch('sonic_platform.device_data.utils.read_int_from_file', return_value=0), \
             mock.patch.object(DeviceDataManager, 'get_fan_count', return_value=4):
            assert DeviceDataManager.get_fan_drawer_count() == 1
            chassis = Chassis()
            chassis.initialize_fan()
            assert len(chassis._fan_drawer_list) == 1
            assert len(list(filter(lambda x: isinstance(x, VirtualDrawer), chassis._fan_drawer_list))) == 1
            assert chassis.get_fan_drawer(0).get_num_fans() == 4

    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis.wait_sfp_ready_for_use', mock.MagicMock(return_value=True))
    def test_sfp(self):
        # Test get_num_sfps, it should not create any SFP objects
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)
        chassis = Chassis()
        assert chassis.get_num_sfps() == 3
        assert len(chassis._sfp_list) == 0


        # Get all SFPs, but there are SFP already created, only None SFP created
        sfp_list = chassis.get_all_sfps()
        assert len(sfp_list) == 3
        assert chassis.sfp_initialized_count == 3
        assert list(filter(lambda x: x is not None, sfp_list))

        # Get all SFPs, no SFP yet, all SFP created
        chassis._sfp_list = []
        chassis.sfp_initialized_count = 0
        sfp_list = chassis.get_all_sfps()
        assert len(sfp_list) == 3
        assert chassis.sfp_initialized_count == 3

        # Get all SFPs, with RJ45 ports
        sonic_platform.chassis.extract_RJ45_ports_index = mock.MagicMock(return_value=[0,1,2])
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)
        chassis = Chassis()
        assert chassis.get_num_sfps() == 6
        sonic_platform.chassis.extract_RJ45_ports_index = mock.MagicMock(return_value=[])

        # Get all SFPs, with CPO ports
        sonic_platform.chassis.extract_cpo_ports_index = mock.MagicMock(return_value=[3, 4])
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)
        chassis = Chassis()
        assert chassis.get_num_sfps() == 5
        sonic_platform.chassis.extract_cpo_ports_index = mock.MagicMock(return_value=[])

    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis.wait_sfp_ready_for_use', mock.MagicMock(return_value=True))
    def test_create_sfp_in_multi_thread(self):
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)

        iteration_num = 100
        while iteration_num > 0:
            chassis = Chassis()
            assert chassis.sfp_initialized_count == 0
            t1 = threading.Thread(target=lambda: chassis.get_sfp(1))
            t2 = threading.Thread(target=lambda: chassis.get_sfp(1))
            t3 = threading.Thread(target=lambda: chassis.get_all_sfps())
            t4 = threading.Thread(target=lambda: chassis.get_all_sfps())
            threads = [t1, t2, t3, t4]
            random.shuffle(threads)
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            assert len(chassis.get_all_sfps()) == 3
            assert chassis.sfp_initialized_count == 3
            for index, s in enumerate(chassis.get_all_sfps()):
                assert s.sdk_index == index
            iteration_num -= 1

    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis._wait_reboot_cause_ready', MagicMock(return_value=True))
    def test_reboot_cause(self):
        from sonic_platform import utils
        from sonic_platform.chassis import REBOOT_CAUSE_ROOT
        chassis = Chassis()
        major, minor = chassis.get_reboot_cause()
        assert major == chassis.REBOOT_CAUSE_NON_HARDWARE
        assert minor == ''

        mock_file_content = {}
        def read_int_from_file(file_path, *args, **kwargs):
            return mock_file_content[file_path]

        utils.read_int_from_file = read_int_from_file

        for key, value in chassis.reboot_major_cause_dict.items():
            file_path = os.path.join(REBOOT_CAUSE_ROOT, key)
            mock_file_content[file_path] = 1
            major, minor = chassis.get_reboot_cause()
            assert major == value
            assert minor == ''
            mock_file_content[file_path] = 0

        for key, value in chassis.reboot_minor_cause_dict.items():
            file_path = os.path.join(REBOOT_CAUSE_ROOT, key)
            mock_file_content[file_path] = 1
            major, minor = chassis.get_reboot_cause()
            assert major == chassis.REBOOT_CAUSE_HARDWARE_OTHER
            assert minor == value
            mock_file_content[file_path] = 0

        utils.is_host = mock.MagicMock(return_value=True)
        chassis._parse_warmfast_reboot_from_proc_cmdline = mock.MagicMock(return_value='warm-reboot')
        for key, value in chassis.reboot_major_cause_dict.items():
            file_path = os.path.join(REBOOT_CAUSE_ROOT, key)
            mock_file_content[file_path] = 1
            major, minor = chassis.get_reboot_cause()
            assert major == chassis.REBOOT_CAUSE_NON_HARDWARE
            assert minor == ''
            mock_file_content[file_path] = 0

        for key, value in chassis.reboot_minor_cause_dict.items():
            file_path = os.path.join(REBOOT_CAUSE_ROOT, key)
            mock_file_content[file_path] = 1
            major, minor = chassis.get_reboot_cause()
            assert major == chassis.REBOOT_CAUSE_NON_HARDWARE
            assert minor == value
            mock_file_content[file_path] = 0

    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis._wait_reboot_cause_ready', MagicMock(return_value=True))
    @mock.patch('sonic_platform.chassis.Chassis._parse_warmfast_reboot_from_proc_cmdline', MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_platform_with_bmc')
    def test_reboot_cause_sw_pwr_off(self, mock_platform_with_bmc):
        from sonic_platform import utils
        from sonic_platform.chassis import REBOOT_CAUSE_ROOT

        sw_pwr_off_path = os.path.join(REBOOT_CAUSE_ROOT, 'reset_sw_pwr_off')
        utils.read_int_from_file = lambda file_path, *args, **kwargs: int(file_path == sw_pwr_off_path)

        for with_bmc, expected in ((True, Chassis.REBOOT_CAUSE_POWER_DOWN_REQUEST_FROM_BMC),
                                   (False, Chassis.REBOOT_CAUSE_POWER_LOSS)):
            mock_platform_with_bmc.return_value = with_bmc
            major, minor = Chassis().get_reboot_cause()
            assert major == expected
            assert minor == ''

    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis._wait_reboot_cause_ready', MagicMock(return_value=False))
    def test_reboot_cause_timeout(self):
        chassis = Chassis()
        major, minor = chassis.get_reboot_cause()
        assert major == chassis.REBOOT_CAUSE_NON_HARDWARE
        assert minor == ''

    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis._parse_warmfast_reboot_from_proc_cmdline', MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.Chassis._wait_reboot_cause_ready', MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.logger')
    def test_reboot_cause_timeout_logs_error_on_hardware(self, mock_logger):
        # Real hardware keeps the wait and the error when the flag never appears
        major, minor = Chassis().get_reboot_cause()
        assert major == Chassis.REBOOT_CAUSE_NON_HARDWARE
        assert minor == ''
        mock_logger.log_error.assert_called_once_with("Hardware reboot cause is not ready")

    @staticmethod
    def _make_reset_cause_tree(tmp_path, ready_content=None, reset_files=None):
        """Build a fake reset cause tree; ready_content None means no config/ dir."""
        config_dir = tmp_path / 'config'
        system_dir = tmp_path / 'system'
        system_dir.mkdir()
        if ready_content is not None:
            config_dir.mkdir()
            (config_dir / 'reset_attr_ready').write_bytes(ready_content)
        for name, content in (reset_files or {}).items():
            (system_dir / name).write_bytes(content)
        return str(config_dir / 'reset_attr_ready'), str(system_dir) + '/'

    @pytest.mark.parametrize('ready_content, reset_files', [
        (None, None),
        (b'', None),
        (b'0\n', None),
        (b'2\n', None),
        (b'ready\n', None),
        # Reset attributes are not read while the ready flag is not set
        (b'', {'reset_sw_pwr_off': b'1\n'}),
    ], ids=['no-config-dir', 'empty-ready-flag', 'ready-flag-0', 'ready-flag-2', 'ready-flag-malformed',
            'ready-flag-empty-with-attr'])
    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=True))
    @mock.patch('sonic_platform.chassis.Chassis._parse_warmfast_reboot_from_proc_cmdline', MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.time.sleep')
    @mock.patch('sonic_platform.chassis.logger')
    def test_reboot_cause_simx_not_ready_no_wait(self, mock_logger, mock_sleep, tmp_path, ready_content, reset_files):
        from sonic_platform import utils
        ready_file, system_root = self._make_reset_cause_tree(tmp_path, ready_content, reset_files)
        with mock.patch('sonic_platform.chassis.REBOOT_CAUSE_READY_FILE', ready_file), \
                mock.patch('sonic_platform.chassis.REBOOT_CAUSE_ROOT', system_root), \
                mock.patch('sonic_platform.utils.read_int_from_file', wraps=utils.read_int_from_file) as mock_read_int:
            major, minor = Chassis().get_reboot_cause()
        assert major == Chassis.REBOOT_CAUSE_NON_HARDWARE
        assert minor == ''
        # The ready flag is read once and nothing else is read
        mock_read_int.assert_called_once_with(ready_file, log_func=None)
        mock_sleep.assert_not_called()
        mock_logger.log_error.assert_not_called()
        mock_logger.log_notice.assert_called_once()

    @pytest.mark.parametrize('reset_content, expected', [
        (b'1\n', Chassis.REBOOT_CAUSE_POWER_LOSS),
        # NUL-padded attribute: not an integer, so it reads as 0
        (b'1\n' + b'\x00' * 4094, Chassis.REBOOT_CAUSE_NON_HARDWARE),
    ], ids=['clean-attr', 'nul-padded-attr'])
    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=True))
    @mock.patch('sonic_platform.chassis.DeviceDataManager.is_platform_with_bmc', MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis._parse_warmfast_reboot_from_proc_cmdline', MagicMock(return_value=None))
    @mock.patch('sonic_platform.chassis.time.sleep')
    @mock.patch('sonic_platform.chassis.logger')
    def test_reboot_cause_simx_mock_tree_ready(self, mock_logger, mock_sleep, tmp_path, reset_content, expected):
        # With the ready flag set, SimX keeps reading the reset attributes as before
        ready_file, system_root = self._make_reset_cause_tree(tmp_path, b'1\n', {'reset_sw_pwr_off': reset_content})
        with mock.patch('sonic_platform.chassis.REBOOT_CAUSE_READY_FILE', ready_file), \
                mock.patch('sonic_platform.chassis.REBOOT_CAUSE_ROOT', system_root):
            major, minor = Chassis().get_reboot_cause()
        assert major == expected
        assert minor == ''
        mock_sleep.assert_not_called()
        mock_logger.log_error.assert_not_called()
        mock_logger.log_notice.assert_not_called()

    @pytest.mark.parametrize('is_simx', [True, False], ids=['simx', 'hardware'])
    @mock.patch('sonic_platform.chassis.Chassis._parse_warmfast_reboot_from_proc_cmdline', MagicMock(return_value='warm-reboot'))
    @mock.patch('sonic_platform.utils.is_host', MagicMock(return_value=True))
    @mock.patch('sonic_platform.chassis.Chassis._wait_reboot_cause_ready')
    @mock.patch('sonic_platform.chassis.Chassis._is_reboot_cause_ready')
    @mock.patch('sonic_platform.chassis.logger')
    def test_reboot_cause_warm_reboot_skips_ready_check(self, mock_logger, mock_is_ready, mock_wait_ready, is_simx):
        # The warm/fast reboot check still runs before the ready flag is looked at on either path
        with mock.patch('sonic_platform.chassis.DeviceDataManager.is_simx_platform', MagicMock(return_value=is_simx)):
            major, minor = Chassis().get_reboot_cause()
        assert major == Chassis.REBOOT_CAUSE_NON_HARDWARE
        assert minor == ''
        mock_is_ready.assert_not_called()
        mock_wait_ready.assert_not_called()
        mock_logger.log_notice.assert_not_called()
        mock_logger.log_error.assert_not_called()

    @mock.patch('sonic_platform.utils.read_int_from_file')
    @mock.patch('sonic_platform.chassis.time.sleep')
    def test_wait_reboot_cause_ready(self, mock_sleep, mock_read_int):
        from sonic_platform.chassis import REBOOT_CAUSE_MAX_WAIT_TIME, REBOOT_CAUSE_CHECK_INTERVAL
        chassis = Chassis()
        mock_read_int.return_value = 1
        assert chassis._wait_reboot_cause_ready()
        mock_sleep.assert_not_called()

        # The flag appears while polling
        mock_read_int.side_effect = [0, 0, 1]
        assert chassis._wait_reboot_cause_ready()
        assert mock_sleep.call_count == 2

        # The flag never appears: poll for the full wait time, then give up
        mock_sleep.reset_mock()
        mock_read_int.reset_mock()
        mock_read_int.side_effect = None
        mock_read_int.return_value = 0
        assert not chassis._wait_reboot_cause_ready()
        assert mock_read_int.call_count == REBOOT_CAUSE_MAX_WAIT_TIME // REBOOT_CAUSE_CHECK_INTERVAL
        assert mock_sleep.call_count == REBOOT_CAUSE_MAX_WAIT_TIME // REBOOT_CAUSE_CHECK_INTERVAL
        mock_sleep.assert_called_with(REBOOT_CAUSE_CHECK_INTERVAL)

    def test_parse_warmfast_reboot_from_proc_cmdline(self):
        chassis = Chassis()
        with mock.patch("builtins.open", mock.mock_open(read_data="SONIC_BOOT_TYPE=warm")):
            assert chassis._parse_warmfast_reboot_from_proc_cmdline() == "warm-reboot"

        with mock.patch("builtins.open", mock.mock_open(read_data="SONIC_BOOT_TYPE=fast")):
            assert chassis._parse_warmfast_reboot_from_proc_cmdline() == "fast-reboot"

        with mock.patch("builtins.open", mock.mock_open(read_data="SONIC_BOOT_TYPE=None")):
            assert chassis._parse_warmfast_reboot_from_proc_cmdline() == None

    def test_module(self):
        from sonic_platform.chassis import ModularChassis
        # Test get_num_modules, it should not create any SFP objects
        DeviceDataManager.get_linecard_count = mock.MagicMock(return_value=3)
        chassis = ModularChassis()
        assert chassis.is_modular_chassis()
        assert chassis.get_num_modules() == 3
        assert len(chassis._module_list) == 0

        # Index out of bound, return None
        m = chassis.get_module(3)
        assert m is None
        assert len(chassis._module_list) == 0

        # Get one Module, other Module in list should be initialized to None
        m = chassis.get_module(0)
        assert m is not None
        assert len(chassis._module_list) == 3
        assert chassis._module_list[1] is None
        assert chassis._module_list[2] is None
        assert chassis.module_initialized_count == 1

        # Get the Module again, no new Module created
        m1 = chassis.get_module(0)
        assert id(m) == id(m1)

        # Get another Module, module_initialized_count increase
        m2 = chassis.get_module(1)
        assert m2 is not None
        assert chassis._module_list[2] is None
        assert chassis.module_initialized_count == 2

        # Get all SFPs, but there are SFP already created, only None SFP created
        module_list = chassis.get_all_modules()
        assert len(module_list) == 3
        assert chassis.module_initialized_count == 3
        assert list(filter(lambda x: x is not None, module_list))
        assert id(m1) == id(module_list[0])
        assert id(m2) == id(module_list[1])

        # Get all SFPs, no SFP yet, all SFP created
        chassis._module_list = []
        chassis.module_initialized_count = 0
        module_list = chassis.get_all_modules()
        assert len(module_list) == 3
        assert chassis.module_initialized_count == 3

    def test_get_port_or_cage_type(self):
        chassis = Chassis()
        chassis._RJ45_port_inited = True
        chassis._RJ45_port_list = [0]
        assert SfpBase.SFP_PORT_TYPE_BIT_RJ45 == chassis.get_port_or_cage_type(1)

        exceptionRaised = False
        try:
            chassis.get_port_or_cage_type(2)
        except NotImplementedError:
            exceptionRaised = True

        assert exceptionRaised

    def test_parse_vpd(self):
        chassis = Chassis()
        content = chassis._parse_vpd_data(os.path.join(test_path, 'vpd_data_file'))
        assert content.get('REV') == 'A7'

    def test_smartswitch(self):
        orig_dpu_count = DeviceDataManager.get_dpu_count
        DeviceDataManager.get_dpu_count = mock.MagicMock(return_value=4)
        chassis = SmartSwitchChassis()

        assert not chassis.is_modular_chassis()
        assert chassis.is_smartswitch()
        assert chassis.init_midplane_switch()

        chassis._module_list = None
        chassis.module_initialized_count = 0
        chassis.module_name_index_map = {}
        with pytest.raises(RuntimeError, match="Invalid index = -1 for module"
                           " initialization with total module count = 4"):
            chassis.initialize_single_module(-1)
            chassis.get_module(-1)
        with pytest.raises(KeyError):
            chassis.get_module_index('DPU1')
            chassis.get_module_index('DPU2')
            chassis.get_dpu_id("DPU1")
            chassis.get_dpu_id("DPU2")
            chassis.get_dpu_id("DPU3")

        DeviceDataManager.get_dpu_count = mock.MagicMock(return_value=0)
        assert chassis.get_num_modules() == 0
        with pytest.raises(TypeError):
            chassis.get_module(0)
        chassis.initialize_modules()
        assert chassis.get_all_modules() is None

        DeviceDataManager.get_dpu_count = mock.MagicMock(return_value=4)
        from sonic_platform.module import DpuModule
        assert isinstance(chassis.get_module(0), DpuModule)
        assert chassis.get_module(4) is None

        chassis.initialize_modules()
        assert chassis.get_module_index('DPU0') == 0
        assert chassis.get_module_index('DPU3') == 3
        with pytest.raises(KeyError):
            chassis.get_module_index('DPU10')
            chassis.get_module_index('ABC')

        assert chassis.get_num_modules() == 4
        module_list = chassis.get_all_modules()
        assert len(module_list) == 4
        pl_data = {
            "dpu0": {
                "interface": {"Ethernet224": "Ethernet0"}
            },
            "dpu1": {
                "interface": {"Ethernet232": "Ethernet0"}
            },
            "dpu2": {
                "interface": {"EthernetX": "EthernetY"}
            }
        }
        orig_dpus_data = DeviceDataManager.get_platform_dpus_data
        DeviceDataManager.get_platform_dpus_data = mock.MagicMock(return_value=pl_data)
        chassis.get_module_dpu_data_port(0) == str({"Ethernet232": "Ethernet0"})
        with pytest.raises(IndexError):
            assert chassis.get_module_dpu_data_port(5)
            assert chassis.get_module_dpu_data_port(-1)

        assert chassis.get_dpu_id("DPU1") == 1
        assert chassis.get_dpu_id("DPU3") == 3
        assert chassis.get_dpu_id("DPU2") == 2
        with pytest.raises(KeyError):
            chassis.get_dpu_id('DPU15')
            chassis.get_dpu_id('ABC')
        DeviceDataManager.get_platform_dpus_data = orig_dpus_data
        DeviceDataManager.get_dpu_count = orig_dpu_count

    @mock.patch('sonic_platform.chassis.utils.is_host', mock.MagicMock(return_value=True))
    def test_initialize_components_bmc(self):
        chassis = Chassis()
        chassis._component_list = []

        with mock.patch.object(DeviceDataManager, 'is_platform_with_bmc', return_value=True), \
             mock.patch.object(DeviceDataManager, 'get_bios_component', return_value=MagicMock()), \
             mock.patch.object(DeviceDataManager, 'get_cpld_component_list', return_value=[]), \
             mock.patch('sonic_platform.chassis.Chassis.initialize_bmc') as mock_init_bmc:
            chassis.initialize_components()
            mock_init_bmc.assert_called_once()

        chassis._component_list = []
        with mock.patch.object(DeviceDataManager, 'is_platform_with_bmc', return_value=False), \
             mock.patch.object(DeviceDataManager, 'get_bios_component', return_value=MagicMock()), \
             mock.patch.object(DeviceDataManager, 'get_cpld_component_list', return_value=[]), \
             mock.patch('sonic_platform.chassis.Chassis.initialize_bmc') as mock_init_bmc:
            chassis.initialize_components()
            mock_init_bmc.assert_not_called()

    def _make_sfp(self, sdk_index, asic_id='asic0'):
        sfp = MagicMock()
        sfp.sdk_index = sdk_index
        sfp.asic_id = asic_id
        return sfp

    def test_disable_polling_for_asic_removes_only_target_fds(self):
        chassis = Chassis()
        sfp_a0 = self._make_sfp(0, 'asic0')
        sfp_a1 = self._make_sfp(8, 'asic1')
        chassis._asic_modules_dict = {'asic0': {sfp_a0}, 'asic1': {sfp_a1}}
        chassis.poll_obj = mock.MagicMock()
        fd_a0 = mock.MagicMock()
        fd_a1 = mock.MagicMock()
        chassis.registered_fds = {
            10: (0, fd_a0, 'hw_present'),
            20: (8, fd_a1, 'hw_present'),
        }

        chassis._disable_polling_for_asic('asic1')

        chassis.poll_obj.unregister.assert_called_once_with(fd_a1)
        fd_a1.close.assert_called_once()
        fd_a0.close.assert_not_called()
        assert 10 in chassis.registered_fds
        assert 20 not in chassis.registered_fds

    def test_disable_polling_for_asic_no_poll_obj_is_noop(self):
        chassis = Chassis()
        chassis.poll_obj = None
        chassis.registered_fds = {1: (0, mock.MagicMock(), 'hw_present')}
        chassis._asic_modules_dict = {'asic0': {self._make_sfp(0)}}

        chassis._disable_polling_for_asic('asic0')

        assert chassis.registered_fds == {1: chassis.registered_fds[1]}

    def test_enable_polling_for_asic_calls_refresh(self):
        chassis = Chassis()
        sfp = self._make_sfp(3, 'asic0')
        chassis._asic_modules_dict = {'asic0': {sfp}}
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            chassis._enable_polling_for_asic('asic0')

        sfp.refresh_poll_obj.assert_called_once_with(chassis.poll_obj, chassis.registered_fds)

    def test_enable_polling_for_asic_swallows_refresh_errors(self):
        chassis = Chassis()
        sfp = self._make_sfp(3, 'asic0')
        sfp.refresh_poll_obj.side_effect = RuntimeError('boom')
        chassis._asic_modules_dict = {'asic0': {sfp}}
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}

        # Should not raise
        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            chassis._enable_polling_for_asic('asic0')
        sfp.refresh_poll_obj.assert_called_once()

    def _setup_get_asic_change_event(self, chassis, asic_count, ready_value, sfps_by_asic):
        """Prepare mocks shared by get_asic_change_event tests.

        Forces a delta between previous and current asicN_ready states for
        asic1 (1-based file naming -> asic_index 0).
        """
        DeviceDataManager.get_asic_count = mock.MagicMock(return_value=asic_count)
        chassis._asic_modules_dict = sfps_by_asic
        chassis.module_host_mgmt_initializer = mock.MagicMock()
        chassis._last_asic_ready_states = {f'asic{i}_ready': '1' for i in range(1, asic_count + 1)}

        watcher = mock.MagicMock()
        watcher.wait_for_events.return_value = []
        capture = {f'asic{i}_ready': '1' for i in range(1, asic_count + 1)}
        capture['asic1_ready'] = str(ready_value)
        return watcher, capture

    @mock.patch('sonic_platform.chassis.os.path.exists', return_value=True)
    @mock.patch('sonic_platform.chassis.utils.read_int_from_file')
    @mock.patch('sonic_platform.chassis.InotifyEventHelper')
    def test_get_asic_change_event_down_disables_and_cancels_waits(
            self, mock_inotify_cls, mock_read_int, _mock_exists):
        chassis = Chassis()
        sfp_a0 = self._make_sfp(0, 'asic0')
        watcher, capture = self._setup_get_asic_change_event(
            chassis, asic_count=1, ready_value=0, sfps_by_asic={'asic0': {sfp_a0}})
        mock_inotify_cls.return_value = watcher
        chassis.capture_current_asic_states = mock.MagicMock(return_value=capture)
        mock_read_int.return_value = 0  # asic file content -> not ready

        chassis._disable_polling_for_asic = mock.MagicMock()
        chassis._enable_polling_for_asic = mock.MagicMock()

        wait_ready_task = mock.MagicMock()
        with mock.patch('sonic_platform.sfp.SFP.get_wait_ready_task', return_value=wait_ready_task), \
             mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            changes = chassis.get_asic_change_event(timeout=1)

        # keyed by 1-based physical port index, i.e. sdk_index + 1
        assert changes == {'1': '0'}
        wait_ready_task.cancel_wait.assert_called_once_with(0)
        chassis._disable_polling_for_asic.assert_called_once_with('asic0')
        chassis._enable_polling_for_asic.assert_not_called()
        chassis.module_host_mgmt_initializer.set_asic_ready_value.assert_called_once_with(0, False)

    @mock.patch('sonic_platform.chassis.os.path.exists', return_value=True)
    @mock.patch('sonic_platform.chassis.utils.read_int_from_file')
    @mock.patch('sonic_platform.chassis.InotifyEventHelper')
    def test_get_asic_change_event_up_enables_polling(
            self, mock_inotify_cls, mock_read_int, _mock_exists):
        chassis = Chassis()
        sfp_a0 = self._make_sfp(0, 'asic0')
        watcher, capture = self._setup_get_asic_change_event(
            chassis, asic_count=1, ready_value=1, sfps_by_asic={'asic0': {sfp_a0}})
        # Previous state was not ready -> delta will be detected
        chassis._last_asic_ready_states = {'asic1_ready': '0'}
        mock_inotify_cls.return_value = watcher
        chassis.capture_current_asic_states = mock.MagicMock(return_value=capture)
        mock_read_int.return_value = 1  # asic file content -> ready

        chassis._disable_polling_for_asic = mock.MagicMock()
        chassis._enable_polling_for_asic = mock.MagicMock()

        wait_ready_task = mock.MagicMock()
        with mock.patch('sonic_platform.sfp.SFP.get_wait_ready_task', return_value=wait_ready_task), \
             mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            changes = chassis.get_asic_change_event(timeout=1)

        # keyed by 1-based physical port index, i.e. sdk_index + 1
        assert changes == {'1': '1'}
        chassis._enable_polling_for_asic.assert_called_once_with('asic0')
        chassis._disable_polling_for_asic.assert_not_called()
        wait_ready_task.cancel_wait.assert_not_called()
        chassis.module_host_mgmt_initializer.set_asic_ready_value.assert_called_once_with(0, True)

    @mock.patch('sonic_platform.chassis.os.path.exists', return_value=True)
    @mock.patch('sonic_platform.chassis.utils.read_int_from_file', return_value=1)
    @mock.patch('sonic_platform.chassis.InotifyEventHelper')
    def test_get_asic_change_event_no_change_no_helpers(
            self, mock_inotify_cls, _mock_read_int, _mock_exists):
        chassis = Chassis()
        DeviceDataManager.get_asic_count = mock.MagicMock(return_value=1)
        chassis._asic_modules_dict = {'asic0': set()}
        chassis.module_host_mgmt_initializer = mock.MagicMock()
        chassis._last_asic_ready_states = {'asic1_ready': '1'}

        watcher = mock.MagicMock()
        watcher.wait_for_events.return_value = []
        mock_inotify_cls.return_value = watcher
        chassis.capture_current_asic_states = mock.MagicMock(return_value={'asic1_ready': '1'})

        chassis._disable_polling_for_asic = mock.MagicMock()
        chassis._enable_polling_for_asic = mock.MagicMock()

        with mock.patch('sonic_platform.sfp.SFP.get_wait_ready_task') as mock_get_task:
            changes = chassis.get_asic_change_event(timeout=1)
            mock_get_task.assert_not_called()

        assert changes == {}
        chassis._disable_polling_for_asic.assert_not_called()
        chassis._enable_polling_for_asic.assert_not_called()

    @pytest.mark.parametrize('host_mgmt_mode', [True, False])
    @pytest.mark.parametrize('asic_events, expected_sfp_events', [
        ({}, {}),
        ({'1': '0'}, {'1': '0'}),
    ])
    @mock.patch('sonic_platform.chassis.select.poll')
    def test_get_change_event_sfp_not_initialized(self, mock_poll, asic_events, expected_sfp_events, host_mgmt_mode):
        chassis = Chassis()
        sfp = self._make_sfp(0)
        sfp.get_fds_for_poling.return_value = {'hw_present': None}
        sfp.get_fd_for_polling_legacy.return_value = None
        chassis._sfp_list = [sfp]
        chassis._last_asic_ready_states = {}
        chassis.poll_obj = None
        chassis.sfp_wait_ready_and_initialize = mock.MagicMock()
        chassis.get_asic_change_event = mock.MagicMock(return_value=asic_events)

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=host_mgmt_mode):
            assert chassis.get_change_event(1000) == (True, {'sfp': expected_sfp_events})

        assert chassis.poll_obj is None
        if host_mgmt_mode:
            sfp.get_fds_for_poling.assert_called_once()
        else:
            sfp.get_fd_for_polling_legacy.assert_called_once()

    @mock.patch('sonic_platform.thermal.initialize_chassis_thermals')
    @mock.patch('sonic_platform.chassis.utils.ensure_sysfs_labels_ready')
    def test_initialize_thermals_sysfs_labels_ready(self, mock_ensure,
                                                   mock_init_chassis_thermals):
        """Sysfs labels ready: ensure_sysfs_labels_ready called, thermals initialized."""
        mock_ensure.return_value = True
        mock_init_chassis_thermals.return_value = [MagicMock(), MagicMock()]

        chassis = Chassis()
        chassis._thermal_list = []
        chassis.initialize_thermals()

        mock_ensure.assert_called_once()
        mock_init_chassis_thermals.assert_called_once()
        assert len(chassis._thermal_list) == 2

    @mock.patch('sonic_platform.thermal.initialize_chassis_thermals')
    @mock.patch('sonic_platform.chassis.utils.ensure_sysfs_labels_ready')
    def test_initialize_thermals_wait_sysfs_labels_ready_timeout(self, mock_ensure,
                                                                mock_init_chassis_thermals):
        """Sysfs labels ready file never appears: timeout logged but thermals still initialized."""
        mock_ensure.return_value = False
        mock_init_chassis_thermals.return_value = [MagicMock()]

        chassis = Chassis()
        chassis._thermal_list = []
        chassis.initialize_thermals()

        mock_ensure.assert_called_once()
        mock_init_chassis_thermals.assert_called_once()
        assert len(chassis._thermal_list) == 1

    @mock.patch('sonic_platform.device_data.utils.read_int_from_file', return_value=0)
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_fan_count', return_value=4)
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_fan_drawer_count', return_value=1)
    @mock.patch('sonic_platform.chassis.utils.ensure_sysfs_labels_ready')
    def test_initialize_fan_sysfs_labels_ready(self, mock_ensure, mock_drawer_count,
                                               mock_fan_count, mock_read_int):
        """Fan init waits for sysfs labels ready before creating fan drawers."""
        mock_ensure.return_value = True

        chassis = Chassis()
        chassis._fan_drawer_list = []
        chassis.initialize_fan()

        mock_ensure.assert_called_once()
        assert len(chassis._fan_drawer_list) == 1

    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_fan_drawer_count', return_value=0)
    @mock.patch('sonic_platform.chassis.utils.ensure_sysfs_labels_ready')
    def test_initialize_fan_no_wait_when_no_fan_drawer(self, mock_ensure, mock_drawer_count):
        """Liquid cooling system with no fans should not wait for sysfs labels."""
        chassis = Chassis()
        chassis._fan_drawer_list = []
        chassis.initialize_fan()

        mock_ensure.assert_not_called()
        assert len(chassis._fan_drawer_list) == 0

    @mock.patch('sonic_platform.device_data.utils.read_int_from_file', return_value=0)
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_fan_count', return_value=4)
    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_fan_drawer_count', return_value=1)
    @mock.patch('sonic_platform.chassis.utils.ensure_sysfs_labels_ready')
    def test_initialize_fan_wait_sysfs_labels_ready_timeout(self, mock_ensure, mock_drawer_count,
                                                            mock_fan_count, mock_read_int):
        """Fan init proceeds even if sysfs labels ready times out."""
        mock_ensure.return_value = False

        chassis = Chassis()
        chassis._fan_drawer_list = []
        chassis.initialize_fan()

        mock_ensure.assert_called_once()
        assert len(chassis._fan_drawer_list) == 1
