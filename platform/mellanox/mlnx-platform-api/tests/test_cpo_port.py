#
# SPDX-FileCopyrightText: NVIDIA CORPORATION & AFFILIATES
# Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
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
"""Layer D: a CPO port composed rather than inherited.

The risk in dropping SFP from CpoPort's ancestry is silent loss of surface:
a method xcvrd or sfputil calls that used to arrive from SfpBase and now does
not, showing up as an AttributeError in pmon rather than at build time. So the
centre of this file is a surface check - every method of the community
contract must resolve, and the ones a CPO port cannot answer must raise rather
than quietly return None.

The rest pins the composition itself: identity held once on the optical
engine, EEPROM reaching the module through it, the engine carrying the port's
bank and the laser source its single one.
"""

import fcntl
import inspect
import os
import sys
import threading
if sys.version_info.major == 3:
    from unittest import mock
else:
    import mock

import pytest

test_path = os.path.dirname(os.path.abspath(__file__))
modules_path = os.path.dirname(test_path)
sys.path.insert(0, modules_path)

from sonic_platform_base.sfp_base import SfpBase
from sonic_platform_base.sonic_xcvr.cpo.cpo_base import CpoBase, OeId
from sonic_platform_base.sonic_xcvr.sfp_optoe_base import SfpOptoeBase

from sonic_platform.cpo_device import NvidiaSysfsElsfp, NvidiaSysfsOe
from sonic_platform.module_detection_flow import ModuleDetectionFlow
from sonic_platform.module_xcvr import ModuleXcvrMixin
from sonic_platform.module_sysfs import ModuleSysfsMixin
from sonic_platform.cpo import CPO_TYPE, CpoPort
from sonic_platform.sfp import SFP


# Everything xcvrd and sfputil invoke on a port object. Adding a call site
# upstream means adding it here; the point of the list is that the addition is
# a deliberate edit rather than a surprise in pmon.
CALLED_BY_XCVRD = (
    'freeze_vdm_stats',
    'get_lpmode',
    'get_presence',
    'get_temperature',
    'get_transceiver_dom_flags',
    'get_transceiver_dom_real_value',
    'get_transceiver_status',
    'get_transceiver_status_flags',
    'get_transceiver_threshold_info',
    'get_transceiver_vdm_flags',
    'get_transceiver_vdm_real_value_basic',
    'get_transceiver_vdm_real_value_statistic',
    'get_transceiver_pm',
    'get_transceiver_vdm_thresholds',
    'get_vdm_freeze_status',
    'get_vdm_unfreeze_status',
    'get_xcvr_api',
    'is_transceiver_vdm_supported',
    'is_vdm_statistic_supported',
    'remove_xcvr_api',
    'set_lpmode',
    'unfreeze_vdm_stats',
    'write_eeprom',
)

CALLED_BY_SFPUTIL = (
    'get_error_description',
    'get_lpmode',
    'get_lpmode_via_pin',
    'get_platform_specific_dom_format_map',
    'get_platform_specific_transceiver_info_format_map',
    'get_platform_specific_transceiver_status_format_map',
    'get_presence',
    'get_transceiver_info',
    'get_transceiver_info_firmware_versions',
    'get_transceiver_threshold_info',
    'get_xcvr_api',
    'read_eeprom',
    'reset',
    'set_lpmode',
    'set_lpmode_via_pin',
    'set_optoe_write_max',
    'set_power',
    'write_eeprom',
)

# A CPO port has no optoe driver behind it and no reset pin, so these cannot
# be answered. sfputil guards set_optoe_write_max with `except
# NotImplementedError` only, which is why absence would be worse than refusal.
UNSUPPORTED = (
    ('get_eeprom_path', ()),
    ('get_lpmode_via_pin', ()),
    ('get_reset_status', ()),
    ('set_lpmode_via_pin', (True,)),
    ('set_optoe_write_max', (64,)),
)


def _upstream_api_forwarders():
    """Upstream members whose whole body is 'ask the xcvr api'.

    Read out of the source rather than listed, so that a forwarder added
    upstream shows up here on the next run without anyone maintaining a list.
    """
    found = []
    for name, member in vars(SfpOptoeBase).items():
        if name.startswith('_') or not callable(member):
            continue
        try:
            body = [line.strip() for line in inspect.getsource(member).split('\n')
                    if line.strip()]
        except OSError:
            continue
        body = [line for line in body
                if not line.startswith(('def ', '#')) and '"""' not in line
                and "'''" not in line]
        if body and len(body) <= 3 and any('get_xcvr_api()' in l for l in body):
            found.append(name)
    return sorted(found)


@pytest.fixture
def cpo():
    return CpoPort(8, 2, 3, 1)


class TestAncestry:
    def test_a_cpo_port_is_composed_from_the_shared_layers(self):
        for layer in (ModuleXcvrMixin, ModuleSysfsMixin, CpoBase):
            assert issubclass(CpoPort, layer)

    def test_the_detection_flow_is_called_into_rather_than_inherited(self):
        assert not issubclass(CpoPort, ModuleDetectionFlow)
        # What a port owes the flow: the accessors StateMachine drives it through.
        for hook in ('get_state', 'change_state', 'on_action'):
            assert callable(getattr(CpoPort, hook, None)), hook

    def test_it_no_longer_borrows_the_pluggable_branch(self):
        assert not issubclass(CpoPort, SFP)
        assert not issubclass(CpoPort, SfpBase)
        assert not issubclass(CpoPort, SfpOptoeBase)


class TestSurface:
    @pytest.mark.parametrize('name', sorted(set(CALLED_BY_XCVRD + CALLED_BY_SFPUTIL)))
    def test_every_call_the_daemons_make_resolves(self, name):
        assert callable(getattr(CpoPort, name, None)), name

    def test_the_whole_api_forwarding_surface_is_covered(self):
        """Every question upstream answers by just asking the api, we answer too.

        The lists above are what the daemons call *today*, and a port that
        answers only those breaks in pmon the first time upstream adds a call
        site. This is the guard that catches that here instead: a forwarder
        appearing in SfpOptoeBase must appear in `module_xcvr` as well.
        """
        missing = [n for n in _upstream_api_forwarders() if not hasattr(CpoPort, n)]
        assert missing == [], 'write these out in module_xcvr: %s' % missing

    def test_what_needs_more_than_the_api_is_left_to_the_platform(self):
        """Upstream's non-forwarders reach for optoe state a CPO port lacks.

        Absent rather than inherited, so that wanting one is a deliberate edit
        rather than a silent read of the wrong hardware.
        """
        assert not hasattr(CpoPort, 'get_transceiver_bulk_status')

    @pytest.mark.parametrize('name', ('get_serial', 'get_voltage', 'get_tx_bias', 'get_rx_power'))
    def test_a_per_field_getter_resolves_past_device_base(self, name):
        """DeviceBase stubs satisfy hasattr but raise, so pin the real owner."""
        assert getattr(CpoPort, name) is getattr(ModuleXcvrMixin, name)

    @pytest.mark.parametrize('name', ('get_serial', 'get_voltage', 'get_tx_bias', 'get_rx_power'))
    def test_a_per_field_getter_asks_the_api(self, name, cpo):
        api = mock.MagicMock()
        with mock.patch.object(cpo, 'get_xcvr_api', return_value=api):
            assert getattr(cpo, name)() is getattr(api, name).return_value

    @pytest.mark.parametrize('name,raw,expected', [
        ('get_voltage', 'N/A', 0.0),
        ('get_tx_bias', ['N/A'] * 8, [0.0] * 8),
        ('get_rx_power', ['N/A'] * 8, [0.0] * 8),
    ])
    def test_a_per_field_getter_reports_unsupported_as_zero(self, name, raw, expected, cpo):
        api = mock.MagicMock()
        getattr(api, name).return_value = raw
        with mock.patch.object(cpo, 'get_xcvr_api', return_value=api):
            assert getattr(cpo, name)() == expected

    @pytest.mark.parametrize('name', ('get_serial', 'get_voltage', 'get_tx_bias', 'get_rx_power'))
    def test_a_per_field_getter_answers_nothing_without_an_api(self, name, cpo):
        with mock.patch.object(cpo, 'get_xcvr_api', return_value=None):
            assert getattr(cpo, name)() is None

    def test_a_cpo_port_is_not_replaceable(self, cpo):
        assert cpo.is_replaceable() is False

    @pytest.mark.parametrize('name,args', UNSUPPORTED)
    def test_what_it_cannot_answer_refuses_rather_than_lying(self, name, args, cpo):
        with pytest.raises(NotImplementedError):
            getattr(cpo, name)(*args)

    @pytest.mark.parametrize('name', [n for n in CALLED_BY_XCVRD
                                      if n.startswith('get_transceiver')])
    def test_an_aggregate_getter_asks_the_api(self, name, cpo):
        """The written-out forwarders answer from the api, like upstream's do."""
        api = mock.MagicMock()
        with mock.patch.object(cpo, 'get_xcvr_api', return_value=api):
            assert getattr(cpo, name)() is getattr(api, name).return_value

    @pytest.mark.parametrize('name', [n for n in CALLED_BY_XCVRD
                                      if n.startswith('get_transceiver')])
    def test_an_aggregate_getter_answers_nothing_without_an_api(self, name, cpo):
        with mock.patch.object(cpo, 'get_xcvr_api', return_value=None):
            assert getattr(cpo, name)() is None

    def test_the_api_lifecycle_comes_from_cpo_base(self):
        # get_xcvr_api must never be adopted from the community classes, or
        # the OE-defaulting version stops winning here.
        assert CpoPort.get_xcvr_api is CpoBase.get_xcvr_api
        assert CpoPort.refresh_xcvr_api is CpoBase.refresh_xcvr_api
        assert CpoPort.remove_xcvr_api is CpoBase.remove_xcvr_api

    def test_module_control_still_comes_from_the_sysfs_layer(self):
        assert CpoPort.set_power is ModuleSysfsMixin.set_power


class TestComposition:
    def test_it_builds_one_optical_engine_and_one_laser_source(self, cpo):
        assert isinstance(cpo.oe, NvidiaSysfsOe)
        assert isinstance(cpo.elsfp, NvidiaSysfsElsfp)
        assert cpo.hardware_id.oe_id is OeId.NVIDIA_SPC6_CPO
        # The laser source declares no id of its own; the engine's id is what
        # the factories dispatch on for both halves.
        assert cpo.hardware_id.elsfp_id is None

    def test_both_devices_address_the_same_module(self, cpo):
        for device in (cpo.oe, cpo.elsfp):
            assert device.sdk_index == 3
            assert device.asic_index == 0

    def test_the_engine_takes_the_ports_bank_and_the_laser_source_its_only_one(self, cpo):
        assert cpo.oe.bank == 2
        assert cpo.elsfp.bank == 0

    def test_instantiating_the_devices_is_what_wires_the_api_factories(self, cpo):
        assert type(cpo.oe._api_factory).__name__ == 'OeApiFactory'
        assert type(cpo.elsfp._api_factory).__name__ == 'ElsfpApiFactory'

    def test_the_port_records_its_own_position_not_the_engines(self, cpo):
        assert cpo.index == 9
        assert cpo.els_id == 1
        assert cpo.sfp_type == CPO_TYPE

    def test_identity_is_a_view_on_the_engine_not_a_second_copy(self, cpo):
        # The duplicated sdk_index is what addressed the wrong module before.
        assert cpo.sdk_index == 3
        assert cpo.get_sdk_index() == 3
        assert cpo.oe_id == 3
        assert cpo.bank_id == 2
        assert 'sdk_index' not in vars(cpo)
        assert 'bank_id' not in vars(cpo)

        cpo.oe.sdk_index = 11
        assert cpo.sdk_index == 11
        assert cpo._module_attr_path('present') == '/sys/module/sx_core/asic0/module11/present'

    def test_a_multi_asic_port_keeps_its_asic_but_renders_under_asic0(self):
        with mock.patch('sonic_py_common.multi_asic.get_asic_index_from_namespace',
                        return_value=1):
            port = CpoPort(0, 0, 5, 0, asic_id='asic1')
        # sx_core gathers every ASIC's modules under 'asic0'; the index is only
        # identity, which hw-management's per-ASIC tree consumes.
        assert port.get_asic_index() == 1
        assert port._module_attr_path('status') == '/sys/module/sx_core/asic0/module5/status'


class TestElsUnsupportedControls:
    """The ELS has no reset or low-power control on this platform.

    The base class would forward both to the ELSFP API, which writes the
    module control byte and reports success for a module that ignores it.
    """

    @pytest.mark.parametrize('method, args', [
        ('reset', ()),
        ('set_lpmode', (True,)),
        ('set_lpmode', (False,)),
    ])
    def test_the_els_refuses_the_control_without_touching_the_api(self, method, args):
        els = NvidiaSysfsElsfp(mock.MagicMock(), sdk_index=0)
        with mock.patch.object(NvidiaSysfsElsfp, 'get_api') as get_api:
            with pytest.raises(NotImplementedError):
                getattr(els, method)(*args)
        get_api.assert_not_called()

    def test_the_oe_reset_is_not_affected(self):
        assert 'reset' in NvidiaSysfsOe.__dict__
        assert NvidiaSysfsOe.reset is not NvidiaSysfsElsfp.reset


class TestCdbLock:
    def test_the_firmware_lock_is_the_cdb_lock_of_the_module(self, cpo):
        assert cpo.oe.CDB_LOCK_DIR == cpo.elsfp.CDB_LOCK_DIR == '/var/lock/nvidia-cpo'
        assert cpo.oe.FIRMWARE_CDB_LOCK_TIMEOUT == cpo.elsfp.FIRMWARE_CDB_LOCK_TIMEOUT == 2

    @staticmethod
    def _device(kind, index):
        device_class = NvidiaSysfsOe if kind == 'oe' else NvidiaSysfsElsfp
        return device_class(mock.MagicMock(), sdk_index=index)

    @staticmethod
    def _held_by_another_process(lock_file):
        fd = os.open(lock_file, os.O_RDWR | os.O_CREAT)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(fd)

    @pytest.mark.parametrize('first, second, blocked', [
        (('els', 0), ('els', 0), True),
        (('els', 0), ('oe', 0), True),
        (('oe', 0), ('oe', 0), True),
        (('els', 0), ('els', 1), False),
        (('els', 0), ('oe', 1), False),
        (('oe', 0), ('oe', 1), False),
    ])
    def test_one_firmware_operation_per_module(self, tmp_path, first, second, blocked):
        """Run in another thread, as another process would, the second waits 0.1 s and fails."""
        result = []

        def second_operation():
            try:
                with self._device(*second)._firmware_lock():
                    result.append('ran')
            except RuntimeError as err:
                result.append(str(err))

        with mock.patch.object(NvidiaSysfsOe, 'CDB_LOCK_DIR', str(tmp_path)), \
                mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', str(tmp_path)), \
                mock.patch.object(NvidiaSysfsOe, 'FIRMWARE_CDB_LOCK_TIMEOUT', 0.1), \
                mock.patch.object(NvidiaSysfsElsfp, 'FIRMWARE_CDB_LOCK_TIMEOUT', 0.1):
            with self._device(*first)._firmware_lock():
                thread = threading.Thread(target=second_operation)
                thread.start()
                thread.join(5)
        if blocked:
            assert result == ['The CDB of the module is busy: another firmware operation is in progress']
        else:
            assert result == ['ran']

    def test_a_firmware_operation_holds_the_cdb_lock_file_of_its_module(self, tmp_path):
        elsfp = self._device('els', 9)
        with mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', str(tmp_path)):
            with elsfp._firmware_lock():
                assert self._held_by_another_process(str(tmp_path / 'cdb9.lock'))
                assert not self._held_by_another_process(str(tmp_path / 'cdb8.lock'))
            assert not self._held_by_another_process(str(tmp_path / 'cdb9.lock'))

    def test_a_firmware_operation_waits_for_a_command_of_another_process(self, tmp_path):
        lock_file = str(tmp_path / 'cdb9.lock')
        fd = os.open(lock_file, os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        timer = threading.Timer(0.3, os.close, (fd,))
        timer.start()
        with mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', str(tmp_path)):
            with self._device('els', 9)._firmware_lock():
                pass
        timer.join()

    @pytest.mark.parametrize('method, args', [
        ('download_firmware', ('/tmp/fw.bin',)),
        ('upgrade_firmware', ('/tmp/fw.bin',)),
        ('run_firmware', ()),
        ('commit_firmware', ()),
        ('get_firmware_info', ()),
    ])
    def test_each_firmware_operation_holds_the_lock_throughout(self, tmp_path, method, args):
        from sonic_platform_base.sonic_xcvr.cdb_firmware import CdbFirmwareMixin

        lock_file = str(tmp_path / 'cdb9.lock')
        held = []

        def operation(device, *args):
            held.append(self._held_by_another_process(lock_file))
            return True

        def blocks(device, *args):
            for block in (1, 2):
                held.append(self._held_by_another_process(lock_file))
                yield block

        generator = method in ('download_firmware', 'upgrade_firmware')
        with mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', str(tmp_path)), \
                mock.patch.object(CdbFirmwareMixin, method, blocks if generator else operation), \
                mock.patch.object(NvidiaSysfsElsfp, '_is_sw_control', return_value=True):
            result = getattr(self._device('els', 9), method)(*args)
            if generator:
                assert list(result) == [1, 2]
            else:
                assert result is True
        assert held and all(held)
        assert not self._held_by_another_process(lock_file)

    def test_the_commands_of_a_firmware_operation_reenter_its_lock(self, tmp_path):
        from sonic_platform_base.sonic_xcvr.api.nvidia.cpo_els import NvidiaCpoElsCmisApi

        elsfp = self._device('els', 9)
        api = NvidiaCpoElsCmisApi.__new__(NvidiaCpoElsCmisApi)
        api.xcvr_eeprom = mock.MagicMock(reader=elsfp.read_eeprom, writer=elsfp.write_eeprom)
        with mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', str(tmp_path)):
            with elsfp._firmware_lock():
                with api.cdb_lock():
                    pass
                assert self._held_by_another_process(str(tmp_path / 'cdb9.lock'))


class TestFirmwareManagement:
    @pytest.mark.parametrize('caller', ('oe', 'port'))
    def test_lpmode_configuration_is_rejected_under_firmware_control(self, cpo, caller):
        cpo.oe.get_api = mock.MagicMock()
        with mock.patch.object(cpo.oe, '_is_sw_control', return_value=False):
            with pytest.raises(
                    OSError,
                    match='lpmode configuration is not supported on firmware control'):
                (cpo.oe if caller == 'oe' else cpo).set_lpmode(True)
        cpo.oe.get_api.assert_not_called()

    @pytest.mark.parametrize('operation', [
        lambda oe: list(oe.download_firmware('/tmp/fw.bin')),
        lambda oe: list(oe.upgrade_firmware('/tmp/fw.bin')),
        lambda oe: oe.run_firmware(),
        lambda oe: oe.commit_firmware(),
    ])
    def test_the_engine_has_no_firmware_management(self, operation, cpo):
        cpo.oe.get_api = mock.MagicMock()
        with pytest.raises(NotImplementedError):
            operation(cpo.oe)
        cpo.oe.get_api.assert_not_called()

    @pytest.mark.parametrize('method, args', [
        ('download_firmware', ('/tmp/fw.bin',)),
        ('upgrade_firmware', ('/tmp/fw.bin',)),
        ('run_firmware', ()),
        ('commit_firmware', ()),
    ])
    @pytest.mark.parametrize('host_mgmt, control, sw_control', [
        (True, 1, True),
        # A module that was not ready at detection stays under firmware control.
        (True, 0, False),
        (False, 1, False),
    ])
    def test_els_firmware_operations_require_sw_control(self, cpo, method, args, host_mgmt, control, sw_control):
        cpo.elsfp.get_api = mock.MagicMock()
        cpo.elsfp._get_cdb_fw_api = mock.MagicMock(side_effect=RuntimeError('reached the device'))
        with mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode',
                        return_value=host_mgmt), \
                mock.patch('sonic_platform.utils.read_int_from_file', return_value=control), \
                mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', None):
            with pytest.raises(RuntimeError) as exc:
                result = getattr(cpo.elsfp, method)(*args)
                if inspect.isgenerator(result):
                    list(result)
        if sw_control:
            assert str(exc.value) == 'reached the device'
        else:
            assert str(exc.value) == 'Firmware operations require the module to be under software control'
            cpo.elsfp._get_cdb_fw_api.assert_not_called()
            cpo.elsfp.get_api.assert_not_called()

    def test_firmware_info_does_not_require_sw_control(self, cpo):
        api = mock.MagicMock()
        api.get_module_fw_info.return_value = {'status': True, 'info': 'Active Firmware: 42.50.1003\n'}
        cpo.elsfp.get_api = mock.MagicMock(return_value=api)
        with mock.patch('sonic_platform.device_data.DeviceDataManager.is_module_host_management_mode',
                        return_value=False), \
                mock.patch.object(NvidiaSysfsElsfp, 'CDB_LOCK_DIR', None):
            assert cpo.elsfp.get_firmware_info() == {'Active Firmware': '42.50.1003'}

    def test_the_engine_reports_its_firmware_info(self, cpo):
        api = mock.MagicMock()
        api.get_module_fw_info.return_value = {
            'status': True, 'info': 'Active Firmware: 95.10.762\nInactive Firmware: 95.5.762\n', 'result': ()}
        cpo.oe.get_api = mock.MagicMock(return_value=api)
        with mock.patch.object(NvidiaSysfsOe, 'CDB_LOCK_DIR', None):
            info = cpo.oe.get_firmware_info()
        assert info == {'Active Firmware': '95.10.762', 'Inactive Firmware': '95.5.762'}


class TestEeprom:
    def test_reads_reach_the_module_through_the_optical_engine(self, cpo):
        with mock.patch.object(cpo.oe, 'read_eeprom', return_value=b'\x18') as read:
            assert cpo.read_eeprom(128, 1) == b'\x18'
        read.assert_called_once_with(128, 1)

    def test_the_quiet_read_keeps_its_log_switch(self, cpo):
        # check_eeprom_ready_if_present depends on being able to ask quietly.
        with mock.patch.object(cpo.oe, '_read_eeprom', return_value=(None, None)) as read:
            assert cpo._read_eeprom(0, 1, log_on_error=False) == (None, None)
        read.assert_called_once_with(0, 1, False)

    def test_writes_reach_the_module_through_the_optical_engine(self, cpo):
        with mock.patch.object(cpo.oe, 'write_eeprom', return_value=True) as write:
            assert cpo.write_eeprom(0, 1, bytearray([1]))
        write.assert_called_once_with(0, 1, bytearray([1]))

    def test_the_engine_renders_the_banked_path(self, cpo):
        assert cpo.oe._get_eeprom_path(bank_id=2) == \
            '/sys/module/sx_core/asic0/module3/bank2/eeprom/pages'


class TestDetectionFlow:
    def test_a_cpo_port_starts_the_flow_at_its_engine(self, cpo):
        assert cpo.get_state() is not None
        assert cpo.processing_insert_event is False

    def test_one_engine_reports_for_all_the_ports_it_carries(self, cpo):
        from sonic_platform import module_detection_flow as mdf

        cpo.state = mdf.STATE_SW_CONTROL
        port_dict = {}
        cpo.fill_change_event(port_dict)
        assert port_dict == {i: mdf.SFP_STATUS_INSERTED
                             for i in range(cpo.index, cpo.index + CpoPort.NUMBER_OF_BANKS)}
