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

import itertools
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
from sonic_platform.module_detection_flow import ModuleDetectionFlow

sonic_platform.chassis.extract_RJ45_ports_index = mock.MagicMock(return_value=[])
sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=None)
sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value=None)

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

    def test_get_sfp_ready_file(self):
        chassis = Chassis.__new__(Chassis)
        assert chassis.get_sfp_ready_file() == '/run/nv-syncd-shared/sfp_ready'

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
        # Test get_num_ports, it should not create any SFP objects
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)
        chassis = Chassis()
        assert chassis.get_num_ports() == 3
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

        # Without CPO ports, every in-range get_cpo() is a silent None, so
        # xcvrd asking for a CPO before an SFP on each port logs nothing.
        with mock.patch('sys.stderr') as stderr:
            for index in range(1, chassis.get_num_ports() + 1):
                assert chassis.get_cpo(index) is None
                assert chassis.get_sfp(index) is chassis._sfp_list[index - 1]
        stderr.write.assert_not_called()

        # Get all SFPs, with RJ45 ports
        sonic_platform.chassis.extract_RJ45_ports_index = mock.MagicMock(return_value=[0,1,2])
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)
        chassis = Chassis()
        assert chassis.get_num_ports() == 6
        sonic_platform.chassis.extract_RJ45_ports_index = mock.MagicMock(return_value=[])

        # Get all SFPs, with CPO ports
        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value={3: (0, 0, 0), 4: (1, 1, 0)})
        DeviceDataManager.get_sfp_count = mock.MagicMock(return_value=3)
        chassis = Chassis()
        assert chassis.get_num_ports() == 5
        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=None)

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

    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_sfp_count', mock.MagicMock(return_value=0))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis.wait_sfp_ready_for_use', mock.MagicMock(return_value=True))
    def test_cpo_sfp_list(self):
        """CPO ports go to _cpo_list, pluggables to _sfp_list, both indexed by port."""
        from sonic_platform.cpo import CpoPort
        from sonic_platform.sfp import SFP

        cpo_map = {
            0: (0, 0, 0),
            1: (0, 0, 1),
            2: (0, 0, 2),
            3: (0, 0, 3),
            4: (1, 1, 0),
        }
        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=cpo_map)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value={5: 16})

        chassis = Chassis()
        assert chassis.get_num_ports() == 6
        chassis.initialize_sfp()

        # Both lists are port indexed and hold None where the other one owns the port.
        assert len(chassis._sfp_list) == 6
        assert len(chassis._cpo_list) == 6
        assert [s is None for s in chassis._sfp_list] == [True] * 5 + [False]
        assert [c is None for c in chassis._cpo_list] == [False] * 5 + [True]

        assert isinstance(chassis._cpo_list[0], CpoPort)
        assert chassis._cpo_list[0].oe_id == 0
        assert chassis._cpo_list[0].els_id == 0
        assert chassis._cpo_list[0].bank_id == 0
        assert chassis._cpo_list[0].get_sdk_index() == 0
        assert isinstance(chassis._sfp_list[5], SFP)
        assert chassis._sfp_list[5].sdk_index == 16

        # The community accessors report each technology on its own.
        assert chassis.get_all_sfps() == [chassis._sfp_list[5]]
        assert chassis.get_num_sfps() == len(chassis.get_all_sfps()) == 1
        assert chassis.get_all_cpos() == chassis._cpo_list[:5]
        assert chassis.get_num_cpos() == len(chassis.get_all_cpos()) == 5
        assert chassis.get_cpo(1) is chassis._cpo_list[0]
        assert chassis.get_cpo(6) is None
        assert chassis.get_sfp(6) is chassis._sfp_list[5]
        assert chassis.get_sfp(1) is None
        # Index 0 must not wrap around to the last port, the service port here,
        # and the out of range error quotes the caller's 1-based range.
        for index in (0, -1, 7):
            with mock.patch('sys.stderr') as stderr:
                assert chassis.get_sfp(index) is None
            stderr.write.assert_called_once_with('SFP index {} out of range (1-6)\n'.format(index))
            with mock.patch('sys.stderr') as stderr:
                assert chassis.get_cpo(index) is None
            stderr.write.assert_called_once_with('CPO index {} out of range (1-6)\n'.format(index))
        # An in-range port of the other kind is not an error: the caller
        # learns the port's kind from the None, as with the base class.
        with mock.patch('sys.stderr') as stderr:
            assert chassis.get_sfp(1) is None
            assert chassis.get_cpo(6) is None
            assert chassis.get_sfp(6) is chassis._sfp_list[5]
            assert chassis.get_cpo(1) is chassis._cpo_list[0]
        stderr.write.assert_not_called()
        assert chassis.get_all_ports() == chassis._cpo_list[:5] + [chassis._sfp_list[5]]

        polling = chassis.get_sfp_list_for_polling()
        assert len(polling) == 3
        assert polling[0] is chassis._cpo_list[0]
        assert polling[1] is chassis._cpo_list[4]
        assert polling[2] is chassis._sfp_list[5]

        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=None)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value=None)

    def test_sfp_list_for_polling_without_cpo_ports_does_not_import_cpo(self):
        """Every Mellanox platform builds this list at its first SFP access, and
        the CPO module needs sonic-platform-common CPO support that a platform
        without CPO ports does not have to carry."""
        chassis = Chassis()
        chassis._sfp_list = [mock.MagicMock() for _ in range(3)]

        cpo_module = sys.modules.pop('sonic_platform.cpo', None)
        had_attr = hasattr(sonic_platform, 'cpo')
        cpo_attr = sonic_platform.__dict__.pop('cpo', None)
        try:
            with mock.patch.dict(sys.modules, {'sonic_platform.cpo': None}):
                assert chassis.get_sfp_list_for_polling() == chassis._sfp_list
        finally:
            if cpo_module is not None:
                sys.modules['sonic_platform.cpo'] = cpo_module
            if had_attr:
                sonic_platform.cpo = cpo_attr

    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_sfp_count', mock.MagicMock(return_value=0))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_simx_platform', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis.wait_sfp_ready_for_use', mock.MagicMock(return_value=True))
    def test_eeprom_ready_gate_covers_cpo_ports(self):
        """Every port that has an EEPROM answers the gate, CPO ports included.

        A CPO port lives in _cpo_list, so a gate that walks _sfp_list alone
        skips it and reports the chassis ready without having read a single
        optical engine. An RJ45 port stays out: it has no EEPROM to be ready.
        A CPO port answers with the inherited check, the same as a pluggable.
        """
        # Five ports: CPO at 0, 1 and 4, an RJ45 at 2, a pluggable at 3.
        cpo_map = {0: (0, 0, 0), 1: (0, 0, 1), 4: (1, 1, 0)}
        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=cpo_map)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value={3: 16})

        chassis = Chassis()
        chassis._RJ45_port_list = [2]
        chassis._RJ45_port_inited = True
        assert chassis.get_num_ports() == 5
        chassis.initialize_sfp()

        asked = []
        for port in chassis._all_ports():
            port.check_eeprom_ready_if_present = mock.MagicMock(
                side_effect=lambda port=port: asked.append(port) or True)

        assert chassis.wait_sfp_eeprom_ready() is True
        assert set(asked) == {chassis._cpo_list[0], chassis._cpo_list[1],
                              chassis._cpo_list[4], chassis._sfp_list[3]}
        assert chassis._sfp_list[2] not in asked

        # A single engine that cannot be read holds the whole gate closed.
        # The wait itself is stubbed so the test does not sit out its timeout.
        chassis._cpo_list[4].check_eeprom_ready_if_present = mock.MagicMock(return_value=False)
        with mock.patch('sonic_platform.chassis.utils.wait_until_conditions',
                        side_effect=lambda checks, *args, **kwargs: all(c() for c in checks)) as wait:
            assert chassis.wait_sfp_eeprom_ready() is False
        assert len(wait.call_args[0][0]) == 4

        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=None)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value=None)

    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_sfp_count', mock.MagicMock(return_value=0))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis.wait_sfp_ready_for_use', mock.MagicMock(return_value=True))
    def test_the_cpo_count_does_not_depend_on_being_asked_second(self):
        """The ports fill _cpo_list lazily, so a caller that asks for the count
        before it touches any port must still be told the truth."""
        cpo_map = {0: (0, 0, 0), 1: (0, 0, 1), 2: (1, 1, 0)}
        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=cpo_map)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value={3: 16})

        chassis = Chassis()

        # Nothing has touched a port yet; this is the first call made.
        assert chassis.get_num_cpos() == 3
        # And it still agrees once the ports have been fetched the long way.
        assert chassis.get_num_cpos() == len(chassis.get_all_cpos())

        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=None)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value=None)

    @mock.patch('sonic_platform.device_data.DeviceDataManager.get_sfp_count', mock.MagicMock(return_value=0))
    @mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode', mock.MagicMock(return_value=False))
    @mock.patch('sonic_platform.chassis.Chassis.wait_sfp_ready_for_use', mock.MagicMock(return_value=True))
    def test_a_single_cpo_port_can_be_initialized_on_its_own(self):
        """sfputil asks for one port at a time; that must not fill the wrong list."""
        from sonic_platform.cpo import CpoPort

        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value={0: (0, 0, 0)})
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value={1: 16})

        chassis = Chassis()
        chassis.initialize_single_sfp(0)

        assert isinstance(chassis._cpo_list[0], CpoPort)
        assert chassis._sfp_list[0] is None
        assert chassis._sfp_list[1] is None
        assert chassis.sfp_initialized_count == 1

        sonic_platform.chassis.build_cpo_port_map = mock.MagicMock(return_value=None)
        sonic_platform.chassis.build_cpo_service_port_map = mock.MagicMock(return_value=None)

    def test_construct_cpo_devices_takes_the_topology_from_chassis_base(self):
        """ChassisBase hands cpo.json down at construction; we keep the port map."""
        cpo_data = {
            "interfaces": {
                "Ethernet0": {
                    "associated_devices": [
                        {"device_id": "OE0", "bank": 0},
                        {"device_id": "ELS0", "bank": 0},
                    ]
                }
            }
        }
        from sonic_platform.utils import build_cpo_port_map

        chassis = Chassis()
        with mock.patch('sonic_platform.chassis.build_cpo_port_map', build_cpo_port_map), \
                mock.patch('sonic_platform.utils.get_port_name_to_index_map', return_value={"Ethernet0": 1}):
            chassis.construct_cpo_devices(cpo_data)

        assert chassis.cpo_port_map == {0: (0, 0, 0)}
        # No objects yet: they are built with the SFPs, on first access.
        assert chassis._cpo_list == []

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

    def test_modular_chassis_get_all_ports_returns_the_line_card_sfps(self):
        from sonic_platform.chassis import ModularChassis
        chassis = ModularChassis()
        line_cards = [MagicMock(), MagicMock()]
        line_cards[0].get_all_sfps.return_value = ['lc1_sfp1', 'lc1_sfp2']
        line_cards[1].get_all_sfps.return_value = ['lc2_sfp1', 'lc2_sfp2']
        chassis.get_all_modules = MagicMock(return_value=line_cards)

        assert chassis.get_all_ports() == ['lc1_sfp1', 'lc1_sfp2', 'lc2_sfp1', 'lc2_sfp2']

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
        sfp.index = sdk_index + 1
        sfp.asic_id = asic_id
        return sfp

    def _make_cpo_bank_ports(self, chassis, oe_id, first_index, asic_id='asic0'):
        """The four ports of one OE, one per bank, listed in the CPO port map of the chassis."""
        from sonic_platform.cpo import CpoPort
        if not chassis._cpo_port_map_inited:
            chassis._cpo_port_map = {}
            chassis._cpo_port_map_inited = True
        ports = []
        for bank_id in range(4):
            port = MagicMock(spec=CpoPort)
            port.index = first_index + bank_id
            port.sdk_index = oe_id
            port.bank_id = bank_id
            port.asic_id = asic_id
            chassis._cpo_port_map[port.index - 1] = (oe_id, oe_id, bank_id)
            ports.append(port)
        return ports

    def test_disable_polling_for_asic_removes_only_target_fds(self):
        chassis = Chassis()
        sfp_a0 = self._make_sfp(0, 'asic0')
        sfp_a1 = self._make_sfp(8, 'asic1')
        chassis._asic_modules_dict = {'asic0': {sfp_a0}, 'asic1': {sfp_a1}}
        chassis.poll_obj = mock.MagicMock()
        fd_a0 = mock.MagicMock()
        fd_a1 = mock.MagicMock()
        chassis.registered_fds = {
            10: (sfp_a0, fd_a0, 'hw_present'),
            20: (sfp_a1, fd_a1, 'hw_present'),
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
        chassis.get_sfp_list_for_polling = mock.MagicMock(return_value=[sfp])
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True), \
             mock.patch.object(ModuleDetectionFlow, 'refresh_poll_obj') as refresh:
            chassis._enable_polling_for_asic('asic0')

        refresh.assert_called_once_with(sfp, chassis.poll_obj, chassis.registered_fds,
                                        chassis._fds_before_first_poll)

    def test_enable_polling_for_asic_registers_one_port_per_oe(self):
        """The banks of an OE share one sx_core module, so its nodes are
        registered on the bank 0 port only - when the ASIC comes back just like
        on the first registration. Registering all four would poll each node
        four times and report every event four times."""
        chassis = Chassis()
        banks = self._make_cpo_bank_ports(chassis, oe_id=0, first_index=1)
        service = self._make_sfp(16, 'asic0')
        chassis._asic_modules_dict = {'asic0': set(banks) | {service}}
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True), \
             mock.patch.object(ModuleDetectionFlow, 'refresh_poll_obj') as refresh:
            chassis._enable_polling_for_asic('asic0')

        assert refresh.call_count == 2
        assert {call.args[0] for call in refresh.call_args_list} == {banks[0], service}

    def test_enable_polling_for_asic_legacy_filters_the_first_poll_event(self):
        """The legacy poll loop looks up the state stored before the first poll
        by port object, so the dummy event SDK sends on the re-registered fd
        must be dropped instead of being reported to xcvrd."""
        chassis = Chassis()
        sfp = self._make_sfp(0, 'asic0')
        sfp.get_module_status.return_value = '1'
        fd = MagicMock()
        fd.fileno.return_value = 10
        sfp.get_fd_for_polling_legacy.return_value = fd
        chassis._asic_modules_dict = {'asic0': {sfp}}
        chassis.poll_obj = MagicMock()
        chassis.poll_obj.poll.return_value = [(10, 0)]
        chassis.registered_fds = {}
        chassis.sfp_states_before_first_poll = {}

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=False):
            chassis._enable_polling_for_asic('asic0')
        assert chassis.sfp_states_before_first_poll == {sfp: '1'}

        with mock.patch('sonic_platform.chassis.time.monotonic', side_effect=itertools.count()):
            assert chassis.get_change_event_legacy(timeout=1) == {'sfp': {}}
        assert chassis.sfp_states_before_first_poll == {}

    def test_get_sfp_list_for_polling_keeps_bank_0_of_each_oe(self):
        chassis = Chassis()
        banks = self._make_cpo_bank_ports(chassis, oe_id=0, first_index=1)
        service = self._make_sfp(16, 'asic0')
        chassis._cpo_list = banks + [None]
        chassis._sfp_list = [None] * 4 + [service]

        assert chassis.get_sfp_list_for_polling() == [banks[0], service]

    def test_enable_polling_for_asic_swallows_refresh_errors(self):
        chassis = Chassis()
        sfp = self._make_sfp(3, 'asic0')
        chassis._asic_modules_dict = {'asic0': {sfp}}
        chassis.get_sfp_list_for_polling = mock.MagicMock(return_value=[sfp])
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}

        # Should not raise
        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True), \
             mock.patch.object(ModuleDetectionFlow, 'refresh_poll_obj',
                               side_effect=RuntimeError('boom')) as refresh:
            chassis._enable_polling_for_asic('asic0')
        refresh.assert_called_once()

    def test_enable_polling_for_asic_registers_only_polled_ports(self):
        # All banks of a CPO OE are filed under the ASIC, but only bank 0 is polled
        chassis = Chassis()
        bank0, bank1 = self._make_cpo_bank_ports(chassis, oe_id=0, first_index=1)[:2]
        other_asic = self._make_sfp(8, 'asic1')
        chassis._asic_modules_dict = {'asic0': {bank0, bank1}, 'asic1': {other_asic}}
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True), \
             mock.patch.object(ModuleDetectionFlow, 'refresh_poll_obj') as refresh:
            chassis._enable_polling_for_asic('asic0')

        refresh.assert_called_once_with(bank0, chassis.poll_obj, chassis.registered_fds,
                                        chassis._fds_before_first_poll)

    def test_enable_polling_for_asic_legacy_keys_first_poll_state_by_port(self):
        # The legacy poll loop looks the state before the first poll up by the port
        chassis = Chassis()
        sfp = self._make_sfp(3, 'asic0')
        sfp.get_module_status.return_value = '1'
        fd = mock.MagicMock()
        fd.fileno.return_value = 7
        sfp.get_fd_for_polling_legacy.return_value = fd
        chassis._asic_modules_dict = {'asic0': {sfp}}
        chassis._all_ports = mock.MagicMock(return_value=[sfp])
        chassis.poll_obj = mock.MagicMock()
        chassis.registered_fds = {}
        chassis.sfp_states_before_first_poll = {}

        with mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=False):
            chassis._enable_polling_for_asic('asic0')

        assert chassis.sfp_states_before_first_poll == {sfp: '1'}
        assert chassis.registered_fds == {7: (sfp, fd)}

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
        with mock.patch.object(ModuleDetectionFlow, 'get_wait_ready_task', return_value=wait_ready_task), \
             mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            changes = chassis.get_asic_change_event(timeout=1)

        # keyed by 1-based physical port index
        assert changes == {'1': '0'}
        wait_ready_task.cancel_wait.assert_called_once_with(0)
        chassis._disable_polling_for_asic.assert_called_once_with('asic0')
        chassis._enable_polling_for_asic.assert_not_called()
        chassis.module_host_mgmt_initializer.set_asic_ready_value.assert_called_once_with(0, False)

    @mock.patch('sonic_platform.chassis.os.path.exists', return_value=True)
    @mock.patch('sonic_platform.chassis.utils.read_int_from_file')
    @mock.patch('sonic_platform.chassis.InotifyEventHelper')
    def test_get_asic_change_event_is_keyed_by_port_index_on_a_cpo_platform(
            self, mock_inotify_cls, mock_read_int, _mock_exists):
        """Two OEs of four banks each and the service port: SDK modules 0, 1
        and 2, but front panel ports 1..8 and 9."""
        chassis = Chassis()
        ports = set()
        for oe_id in range(2):
            for bank_id in range(4):
                port = self._make_sfp(oe_id, 'asic0')
                port.index = oe_id * 4 + bank_id + 1
                ports.add(port)
        service = self._make_sfp(2, 'asic0')
        service.index = 9
        watcher, capture = self._setup_get_asic_change_event(
            chassis, asic_count=1, ready_value=0, sfps_by_asic={'asic0': ports | {service}})
        mock_inotify_cls.return_value = watcher
        chassis.capture_current_asic_states = mock.MagicMock(return_value=capture)
        mock_read_int.return_value = 0  # asic file content -> not ready

        chassis._disable_polling_for_asic = mock.MagicMock()
        wait_ready_task = mock.MagicMock()
        with mock.patch.object(ModuleDetectionFlow, 'get_wait_ready_task', return_value=wait_ready_task), \
             mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            changes = chassis.get_asic_change_event(timeout=1)

        assert changes == {str(index): '0' for index in range(1, 10)}
        # the reset waits are per sx_core module, so they stay on the SDK index
        assert {call.args[0] for call in wait_ready_task.cancel_wait.call_args_list} == {0, 1, 2}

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
        with mock.patch.object(ModuleDetectionFlow, 'get_wait_ready_task', return_value=wait_ready_task), \
             mock.patch.object(DeviceDataManager, 'is_module_host_management_mode', return_value=True):
            changes = chassis.get_asic_change_event(timeout=1)

        # keyed by 1-based physical port index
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

        with mock.patch.object(ModuleDetectionFlow, 'get_wait_ready_task') as mock_get_task:
            changes = chassis.get_asic_change_event(timeout=1)
            mock_get_task.assert_not_called()

        assert changes == {}
        chassis._disable_polling_for_asic.assert_not_called()
        chassis._enable_polling_for_asic.assert_not_called()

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

class TestElsfpChangeEvent:
    """The laser source event source exists to be scoped: its own poll object
    over its own fds. These cover the ways that scoping can be lost, and how it
    reads the detection nodes it shares with the module detection flow.
    """

    @staticmethod
    def _make_cpo_port(index, oe_id, asic_id='asic0'):
        port = mock.MagicMock()
        port.index = index
        port.oe_id = oe_id
        port.els_id = oe_id
        port.bank_id = (index - 1) % 4
        port.NUMBER_OF_BANKS = 4
        port.get_asic_id.return_value = asic_id
        return port

    def _make_oe_ports(self, oe_count):
        return [self._make_cpo_port(i + 1, oe_id=i // 4) for i in range(oe_count * 4)]

    @staticmethod
    def _make_fd(value):
        fd = mock.MagicMock()
        fd.read.return_value = value
        return fd

    def _make_chassis(self, ports):
        chassis = Chassis()
        chassis._cpo_list = ports
        chassis.sfp_wait_ready_and_initialize = mock.MagicMock()
        return chassis

    @staticmethod
    def _sw_control_fds(hw_present='1', power_good='1'):
        """What the detection flow polls under software control, fresh per call."""
        return lambda port: {
            'hw_present': TestElsfpChangeEvent._make_fd(hw_present),
            'power_good': TestElsfpChangeEvent._make_fd(power_good),
        }

    def _poll_once(self, chassis, fds_for_poling, fire, after_registration=None):
        """Register, then fire the nodes fire() picks once and go quiet."""
        with mock.patch('sonic_platform.chassis.select.poll') as mock_poll, \
                mock.patch.object(ModuleDetectionFlow, 'get_fds_for_poling', side_effect=fds_for_poling):
            poll_obj = mock_poll.return_value
            assert chassis._register_els_fds() is True
            fired = fire(chassis.els_registered_fds)
            if after_registration:
                after_registration(chassis.els_registered_fds)
            pending = [[(fileno, 0) for fileno in fired]]
            poll_obj.poll.side_effect = lambda *_: pending.pop(0) if pending else []
            return chassis.get_elsfp_change_event(timeout=1)[1]

    @staticmethod
    def _nodes(registered, fd_type):
        return [fileno for fileno, entry in registered.items() if entry[2] == fd_type]

    def test_the_detection_nodes_are_registered_on_bank_0_of_each_vmodule_only(self):
        """Four ports share an OE and therefore its nodes. Registering per port
        would poll each node four times and quadruple every event, and bank 0 is
        the port whose state picks the nodes."""
        ports = self._make_oe_ports(2)
        chassis = self._make_chassis([None] + ports)

        with mock.patch('sonic_platform.chassis.select.poll') as mock_poll, \
                mock.patch.object(ModuleDetectionFlow, 'get_fds_for_poling',
                                  side_effect=self._sw_control_fds()) as get_fds:
            assert chassis._register_els_fds() is True

        # 8 ports over 2 OEs -> 2 vModules x (hw_present, power_good)
        assert [call.args[0] for call in get_fds.call_args_list] == [ports[0], ports[4]]
        assert mock_poll.return_value.register.call_count == 4
        assert sorted((entry[0].index, entry[2]) for entry in chassis.els_registered_fds.values()) == \
            [(1, 'hw_present'), (1, 'power_good'), (5, 'hw_present'), (5, 'power_good')]

    def test_it_does_not_touch_the_shared_poll_object(self):
        """Sharing get_change_event's poll object is what made two state tasks
        collide inside poll(), so this must leave it alone."""
        chassis = self._make_chassis(self._make_oe_ports(1))
        chassis.poll_obj = None
        chassis.registered_fds = None

        with mock.patch('sonic_platform.chassis.select.poll'), \
                mock.patch.object(ModuleDetectionFlow, 'get_fds_for_poling',
                                  side_effect=self._sw_control_fds()):
            chassis._register_els_fds()

        assert chassis.poll_obj is None
        assert chassis.registered_fds is None
        assert chassis.els_poll_obj is not None

    def test_too_early_reports_nothing_rather_than_half_registering(self):
        """A port whose sysfs is not up yet answers None, and a partly built
        poll object would go on being used as if it were complete."""
        ports = self._make_oe_ports(2)
        chassis = self._make_chassis(ports)
        opened = []

        def fds_for_poling(port):
            fds = {'hw_present': self._make_fd('1'),
                   'power_good': None if port is ports[4] else self._make_fd('1')}
            opened.extend(fd for fd in fds.values() if fd is not None)
            return fds

        with mock.patch('sonic_platform.chassis.select.poll'), \
                mock.patch.object(ModuleDetectionFlow, 'get_fds_for_poling', side_effect=fds_for_poling):
            assert chassis._register_els_fds() is False

        assert chassis.els_poll_obj is None
        assert chassis.els_registered_fds is None
        # nothing opened on the way is left behind
        assert all(fd.close.called for fd in opened)

    def test_the_first_poll_dummy_event_is_ignored(self):
        """The SDK fires every node once on first poll. Reporting that as a real
        change would make every consumer re-read all its static pages at start."""
        chassis = self._make_chassis(self._make_oe_ports(1))

        events = self._poll_once(chassis, self._sw_control_fds(), fire=lambda registered: list(registered))

        assert events == {'elsfp': {}}

    def test_hw_present_dropping_is_reported_as_removed_for_every_bank_of_the_oe(self):
        """All four banks sit behind the node that changed, so all four need to
        hear about it."""
        chassis = self._make_chassis(self._make_oe_ports(1))

        def drop_hw_present(registered):
            for fileno in self._nodes(registered, 'hw_present'):
                registered[fileno][1].read.return_value = '0'

        events = self._poll_once(chassis, self._sw_control_fds(),
                                 fire=lambda registered: self._nodes(registered, 'hw_present'),
                                 after_registration=drop_hw_present)

        assert events == {'elsfp': {1: '0', 2: '0', 3: '0', 4: '0'}}

    def test_power_good_dropping_is_reported_as_a_power_error(self):
        """Power bad is what CpoPort.fill_change_event reports as the power
        budget error, so this stream must say the same."""
        chassis = self._make_chassis(self._make_oe_ports(1))

        def drop_power_good(registered):
            for fileno in self._nodes(registered, 'power_good'):
                registered[fileno][1].read.return_value = '0'

        events = self._poll_once(chassis, self._sw_control_fds(),
                                 fire=lambda registered: self._nodes(registered, 'power_good'),
                                 after_registration=drop_power_good)

        power_error = str(SfpBase.SFP_ERROR_BIT_POWER_BUDGET_EXCEEDED | SfpBase.SFP_STATUS_BIT_INSERTED)
        assert events == {'elsfp': {index: power_error for index in (1, 2, 3, 4)}}

    def test_power_good_recovering_is_reported_as_inserted(self):
        chassis = self._make_chassis(self._make_oe_ports(1))

        def raise_power_good(registered):
            for fileno in self._nodes(registered, 'power_good'):
                registered[fileno][1].read.return_value = '1'

        events = self._poll_once(chassis, self._sw_control_fds(power_good='0'),
                                 fire=lambda registered: self._nodes(registered, 'power_good'),
                                 after_registration=raise_power_good)

        assert events == {'elsfp': {1: '1', 2: '1', 3: '1', 4: '1'}}

    def test_a_firmware_control_error_carries_its_description(self):
        """Under firmware control only present is polled, and its error value
        is decoded the same way the detection flow decodes it."""
        ports = self._make_oe_ports(1)
        ports[0].get_error_info_from_sdk_error_type.return_value = ('6', 'Power budget exceeded')
        chassis = self._make_chassis(ports)

        def present_error(registered):
            for fileno in self._nodes(registered, 'present'):
                registered[fileno][1].read.return_value = '2'

        events = self._poll_once(chassis, lambda port: {'present': self._make_fd('1')},
                                 fire=lambda registered: self._nodes(registered, 'present'),
                                 after_registration=present_error)

        assert events == {
            'elsfp': {1: '6', 2: '6', 3: '6', 4: '6'},
            'elsfp_error': {1: 'Power budget exceeded', 2: 'Power budget exceeded',
                            3: 'Power budget exceeded', 4: 'Power budget exceeded'},
        }

    def test_a_node_that_cannot_be_read_is_skipped(self):
        """A read error on one node must not take the other nodes down with it."""
        chassis = self._make_chassis(self._make_oe_ports(2))

        def break_oe0_and_drop_oe1(registered):
            for fileno in self._nodes(registered, 'hw_present'):
                port, fd, _ = registered[fileno]
                if port.oe_id == 0:
                    fd.read.side_effect = OSError(22, 'Invalid argument')
                else:
                    fd.read.return_value = '0'

        events = self._poll_once(chassis, self._sw_control_fds(),
                                 fire=lambda registered: self._nodes(registered, 'hw_present'),
                                 after_registration=break_oe0_and_drop_oe1)

        assert events == {'elsfp': {5: '0', 6: '0', 7: '0', 8: '0'}}

    def test_a_node_that_keeps_failing_backs_off_instead_of_spinning(self):
        """A node that failed to read stays ready, so poll() hands it back at
        once. Without the back-off of the main poller the loop spins at full
        CPU and logs a warning per pass until the timeout."""
        import errno
        from sonic_platform.chassis import MALFUNCTION_SYSFS_READ_ERROR_DELAY_SECS

        chassis = self._make_chassis(self._make_oe_ports(1))
        clock = [0.0]

        def monotonic():
            clock[0] += 0.001
            return clock[0]

        def sleep(secs):
            clock[0] += secs

        with mock.patch('sonic_platform.chassis.select.poll') as mock_poll, \
                mock.patch.object(ModuleDetectionFlow, 'get_fds_for_poling',
                                  side_effect=self._sw_control_fds()), \
                mock.patch('sonic_platform.chassis.time.monotonic', side_effect=monotonic), \
                mock.patch('sonic_platform.chassis.time.sleep', side_effect=sleep) as mock_sleep, \
                mock.patch('sonic_platform.chassis.logger') as mock_logger:
            poll_obj = mock_poll.return_value
            assert chassis._register_els_fds() is True
            broken = self._nodes(chassis.els_registered_fds, 'hw_present')[0]
            chassis.els_registered_fds[broken][1].read.side_effect = OSError(errno.EBUSY, 'Device or resource busy')
            poll_obj.poll.return_value = [(broken, 0)]

            assert chassis.get_elsfp_change_event(timeout=1000) == (True, {'elsfp': {}})

        assert poll_obj.poll.call_count == 2
        assert [call.args[0] for call in mock_sleep.call_args_list] == \
            pytest.approx([MALFUNCTION_SYSFS_READ_ERROR_DELAY_SECS] * 2, abs=0.01)
        assert mock_logger.log_warning.call_count == 2
