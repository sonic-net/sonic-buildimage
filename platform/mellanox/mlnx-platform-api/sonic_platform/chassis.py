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
#############################################################################
# Mellanox
#
# Module contains an implementation of SONiC Platform Base API and
# provides the Chassis information which are available in the platform
#
#############################################################################


try:
    from sonic_platform_base.chassis_base import ChassisBase
    from sonic_py_common.logger import Logger
    from .inotify_helper import InotifyEventHelper
    from collections import defaultdict
    import os
    from sonic_py_common import device_info
    from functools import reduce
    from .utils import build_cpo_port_map
    from .utils import build_cpo_service_port_map
    from .utils import extract_RJ45_ports_index
    from .utils import extract_asic_id_map
    from . import module_host_mgmt_initializer
    from . import utils
    from .device_data import DeviceDataManager
    from .module_detection_flow import ModuleDetectionFlow
    from .sed_mgmt import SedMgmt
    import re
    import select
    import sys
    import threading
    import time
    from pathlib import Path
except ImportError as e:
    raise ImportError (str(e) + "- required module not found")


RJ45_TYPE = "RJ45"

VPD_DATA_FILE = "/var/run/hw-management/eeprom/vpd_data"
REVISION = "REV"
VPD_DATA_WAIT_TIMEOUT = 60  # Timeout in seconds for waiting for VPD data file

HWMGMT_SYSTEM_ROOT = '/var/run/hw-management/system/'

#reboot cause related definitions
REBOOT_CAUSE_ROOT = HWMGMT_SYSTEM_ROOT
REBOOT_CAUSE_MAX_WAIT_TIME = 45
REBOOT_CAUSE_CHECK_INTERVAL = 5
REBOOT_CAUSE_READY_FILE = '/run/hw-management/config/reset_attr_ready'

REBOOT_TYPE_KEXEC_FILE = "/proc/cmdline"
REBOOT_TYPE_KEXEC_PATTERN_WARM = ".*SONIC_BOOT_TYPE=(warm|fastfast).*"
REBOOT_TYPE_KEXEC_PATTERN_FAST = ".*SONIC_BOOT_TYPE=(fast|fast-reboot).*"

SYS_DISPLAY = "SYS_DISPLAY"
MALFUNCTION_SYSFS_READ_ERROR_DELAY_SECS = 1
MALFUNCTION_SYSFS_READ_ERROR_MIN_SLEEP_SECS = 0.5

# Global logger class instance
logger = Logger()

class Chassis(ChassisBase):
    """Platform-specific Chassis class"""

    # System status LED
    _led = None

    # System UID LED
    _led_uid = None

    chassis_instance = None

    def __init__(self):
        # ChassisBase.__init__ calls construct_cpo_devices(), which fills these in,
        # so they have to exist before the base constructor runs.
        self._cpo_port_map_inited = False
        self._cpo_port_map = None

        super(Chassis, self).__init__()

        # Initialize vpd data
        self.vpd_data = None

        # move the initialization of each components to their dedicated initializer
        # which will be called from platform
        #
        # Multiple scenarios need to be taken into consideration regarding the SFP modules initialization.
        # - Platform daemons
        #   - Can access multiple or all SFP modules
        # - sfputil
        #   - Sometimes can access only one SFP module
        #   - Call get_sfp to get one SFP module object
        #
        # We should initialize all SFP modules only if it is necessary because initializing SFP module is time-consuming.
        # This means,
        # - If get_sfp is called,
        #    - If the _sfp_list isn't initialized, initialize it first.
        #    - Only the SFP module being required should be initialized.
        # - If get_all_sfps is called,
        #    - If the _sfp_list isn't initialized, initialize it first.
        #    - All SFP modules need to be initialized.
        #      But the SFP modules that have already been initialized should not be initialized for the second time.
        #      This can caused by get_sfp being called before.
        #
        # Due to the complexity of SFP modules initialization, we have to introduce two initialized flags for SFP modules
        # - sfp_module_partial_initialized:
        #    - False: The _sfp_list is [] (SFP stuff has never been accessed)
        #    - True: The _sfp_list is a list whose length is number of SFP modules supported by the platform
        # - sfp_module_full_initialized:
        #    - False: All SFP modules have not been created
        #    - True: All SFP modules have been created
        #
        self.sfp_initialized_count = 0
        self.sfp_event = None
        self.reboot_cause_initialized = False

        self.sfp_module = None
        self.cpo_module = None
        self.sfp_lock = threading.Lock()

        # Build the sfp port map from cpo.json
        self._cpo_service_port_map_inited = False
        self._cpo_service_port_map = None

        # Build the RJ45 port list from platform.json and hwsku.json
        self._RJ45_port_inited = False
        self._RJ45_port_list = None

        # Mapping from SFP index to ASIC ID
        self._asic_id_map = None
        # Mapping asic ID to list of SFP indices
        # values are set of SFP indices to not have sfp duplications per asic
        self._asic_modules_dict = defaultdict(set)
        self._last_asic_ready_states = {}

        self._num_npus = device_info.get_num_npus()

        self.liquid_cooling = None

        Chassis.chassis_instance = self

        self.module_host_mgmt_initializer = module_host_mgmt_initializer.ModuleHostMgmtInitializer()
        utils.watch_shutdown_signals()
        self.poll_obj = None
        self.registered_fds = None
        # Module host management mode: the registered fds that were not polled
        # yet. Their first poll event is the dummy event of the SDK.
        self._fds_before_first_poll = set()
        # Ports whose presence node changed but read "present" again, a fast
        # removal and insertion: the poll reports them removed, and the next
        # call reports them inserted, so that xcvrd sees both changes.
        self._deferred_insert_ports = set()
        # Legacy mode: the module status last read for each polled port.
        self._legacy_last_module_status = {}
        # The laser sources are polled through a poll object of their own. See
        # get_elsfp_change_event for why it cannot share the one above.
        self.els_poll_obj = None
        self.els_registered_fds = None
        self.els_states_before_first_poll = None

        self._bmc = None
        self._bmc_data = None
        self._bmc_initialized = False

        logger.log_info("Chassis loaded successfully")

    def __del__(self):
        if self.sfp_event:
            self.sfp_event.deinitialize()


    @property
    def cpo_service_port_map(self):
        if not self._cpo_service_port_map_inited:
            self._cpo_service_port_map = build_cpo_service_port_map()
            self._cpo_service_port_map_inited = True
        return self._cpo_service_port_map

    @property
    def RJ45_port_list(self):
        if not self._RJ45_port_inited:
            self._RJ45_port_list = extract_RJ45_ports_index(self._num_npus)
            self._RJ45_port_inited = True
        return self._RJ45_port_list

    @property
    def cpo_port_map(self):
        if not self._cpo_port_map_inited:
            self._cpo_port_map = build_cpo_port_map()
            self._cpo_port_map_inited = True
        return self._cpo_port_map

    def construct_cpo_devices(self, cpo_data):
        """Take the parsed cpo.json handed down by ChassisBase.__init__.

        Only the port map is derived here. The CpoPort objects themselves are
        created lazily along with the SFP objects, since building them touches
        sysfs and every process importing the platform API would otherwise pay
        for it.

        Args:
            cpo_data: parsed cpo.json, or None on platforms that have no such file.
        """
        self._cpo_port_map = build_cpo_port_map(cpo_data)
        self._cpo_port_map_inited = True

    ##############################################
    # PSU methods
    ##############################################

    def initialize_psu(self):
        if not self._psu_list:
            from .psu import Psu, FixedPsu
            psu_count = DeviceDataManager.get_psu_count()
            if psu_count == 0:
                # For system with no PSU, for example, PDU system.
                return
            hot_swapable = DeviceDataManager.is_psu_hotswapable()

            # Initialize PSU list
            for index in range(psu_count):
                if hot_swapable:
                    psu = Psu(index)
                else:
                    psu = FixedPsu(index)
                self._psu_list.append(psu)

    def get_num_psus(self):
        """
        Retrieves the number of power supply units available on this chassis

        Returns:
            An integer, the number of power supply units available on this
            chassis
        """
        self.initialize_psu()
        return len(self._psu_list)

    def get_all_psus(self):
        """
        Retrieves all power supply units available on this chassis

        Returns:
            A list of objects derived from PsuBase representing all power
            supply units available on this chassis
        """
        self.initialize_psu()
        return self._psu_list

    def get_psu(self, index):
        """
        Retrieves power supply unit represented by (0-based) index <index>

        Args:
            index: An integer, the index (0-based) of the power supply unit to
            retrieve

        Returns:
            An object dervied from PsuBase representing the specified power
            supply unit
        """
        self.initialize_psu()
        return super(Chassis, self).get_psu(index)

    ##############################################
    # PDB methods
    ##############################################

    def initialize_pdb(self):
        if not self._pdb_list:
            pdb_count = DeviceDataManager.get_pdb_count()
            if pdb_count == 0:
                return
            from .pdb import Pdb
            for index in range(pdb_count):
                self._pdb_list.append(Pdb(index))

    def get_num_pdbs(self):
        """
        Retrieves the number of power distribution boards available on this chassis

        Returns:
            An integer, the number of PDBs available on this chassis
        """
        self.initialize_pdb()
        return len(self._pdb_list)

    def get_all_pdbs(self):
        """
        Retrieves all power distribution boards available on this chassis

        Returns:
            A list of objects derived from PdbBase representing all PDBs
            available on this chassis
        """
        self.initialize_pdb()
        return self._pdb_list

    def get_pdb(self, index):
        """
        Retrieves the PDB object at the specified (0-based) index

        Args:
            index: An integer, the index (0-based) of the PDB to retrieve

        Returns:
            An object derived from PdbBase representing the specified PDB
        """
        self.initialize_pdb()
        if index < 0 or index >= len(self._pdb_list):
            logger.log_error(f"PDB index {index} is out of range")
            return None
        return self._pdb_list[index]

    ##############################################
    # Fan methods
    ##############################################

    def initialize_fan(self):
        if not self._fan_drawer_list:
            from .fan import Fan
            from .fan_drawer import RealDrawer, VirtualDrawer

            drawer_num = DeviceDataManager.get_fan_drawer_count()
            if drawer_num == 0:
                # For system with no fan, for example, liquid cooling system.
                return
            utils.ensure_sysfs_labels_ready()
            hot_swapable = DeviceDataManager.is_fan_hotswapable()
            fan_num = DeviceDataManager.get_fan_count()
            fan_num_per_drawer = fan_num // drawer_num
            drawer_ctor = RealDrawer if hot_swapable else VirtualDrawer
            fan_index = 0
            for drawer_index in range(drawer_num):
                drawer = drawer_ctor(drawer_index)
                self._fan_drawer_list.append(drawer)
                for index in range(fan_num_per_drawer):
                    fan = Fan(fan_index, drawer, index + 1)
                    fan_index += 1
                    drawer._fan_list.append(fan)

    def get_num_fan_drawers(self):
        """
        Retrieves the number of fan drawers available on this chassis

        Returns:
            An integer, the number of fan drawers available on this chassis
        """
        return DeviceDataManager.get_fan_drawer_count()

    def get_all_fan_drawers(self):
        """
        Retrieves all fan drawers available on this chassis

        Returns:
            A list of objects derived from FanDrawerBase representing all fan
            drawers available on this chassis
        """
        self.initialize_fan()
        return self._fan_drawer_list

    def get_fan_drawer(self, index):
        """
        Retrieves fan drawers represented by (0-based) index <index>

        Args:
            index: An integer, the index (0-based) of the fan drawer to
            retrieve

        Returns:
            An object dervied from FanDrawerBase representing the specified fan
            drawer
        """
        self.initialize_fan()
        return super(Chassis, self).get_fan_drawer(index)

    ##############################################
    # SFP methods
    ##############################################

    def _get_asic_id_by_sfp_index(self, sfp_index):
        if not DeviceDataManager.is_multi_asic_platform():
            return 'asic0'
        if not self._asic_id_map:
            self._asic_id_map = extract_asic_id_map(DeviceDataManager.get_asic_count())
        return f'asic{self._asic_id_map.get(sfp_index)}'

    def _import_sfp_module(self):
        if not self.sfp_module:
            from . import sfp as sfp_module
            self.sfp_module = sfp_module
        return self.sfp_module

    def _import_cpo_module(self):
        if not self.cpo_module:
            from . import cpo as cpo_module
            self.cpo_module = cpo_module
        return self.cpo_module

    def _get_port(self, index):
        """The port object at (0-based) index, from whichever list owns it.

        A front panel port is driven either by a pluggable module or by a CPO
        optical engine, never by both, so at most one of the two lists holds an
        object at any index and the other holds None.
        """
        port = self._sfp_list[index] if index < len(self._sfp_list) else None
        if port is None and index < len(self._cpo_list):
            port = self._cpo_list[index]
        return port

    def _all_ports(self):
        """Every port created so far in index order, SFP and CPO alike.

        Does not initialize, so it is safe to call from the initialization path
        itself. Ports not yet created are simply absent.
        """
        ports = (self._get_port(index)
                 for index in range(max(len(self._sfp_list), len(self._cpo_list))))
        return [port for port in ports if port is not None]

    def _create_port(self, index):
        """Create the port object for (0-based) index and file it under its technology.

        Both lists must already be sized to the port count.
        """
        asic_id = self._get_asic_id_by_sfp_index(index)
        if self.cpo_port_map and index in self.cpo_port_map:
            oe_id, els_id, bank_id = self.cpo_port_map[index]
            cpo_module = self._import_cpo_module()
            port = cpo_module.CpoPort(index, bank_id, oe_id, els_id, asic_id=asic_id)
            self._cpo_list[index] = port
        else:
            sfp_module = self._import_sfp_module()
            if self.RJ45_port_list and index in self.RJ45_port_list:
                port = sfp_module.RJ45Port(index, asic_id=asic_id)
            else:
                port = sfp_module.SFP(index, asic_id=asic_id)
                if self.cpo_service_port_map and index in self.cpo_service_port_map:
                    port.sdk_index = self.cpo_service_port_map[index]
            self._sfp_list[index] = port
        self._asic_modules_dict[asic_id].add(port)

    def _allocate_port_lists(self, sfp_count):
        """Size both port lists so that any port index is addressable in either."""
        if not self._sfp_list:
            self._sfp_list = [None] * sfp_count
        if not self._cpo_list:
            self._cpo_list = [None] * sfp_count

    def initialize_single_sfp(self, index):
        sfp_count = self.get_num_ports()
        # Use double checked locking mechanism for:
        #     1. protect shared resources self._sfp_list and self._cpo_list
        #     2. performance (avoid locking every time)
        if index < sfp_count and self._get_port(index) is None:
            with self.sfp_lock:
                self._allocate_port_lists(sfp_count)
                if self._get_port(index) is None:
                    self._create_port(index)
                    self.sfp_initialized_count += 1

    def initialize_sfp(self):
        sfp_count = self.get_num_ports()
        # Use double checked locking mechanism for:
        #     1. protect shared resources self._sfp_list and self._cpo_list
        #     2. performance (avoid locking every time)
        if sfp_count != self.sfp_initialized_count:
            with self.sfp_lock:
                if sfp_count != self.sfp_initialized_count:
                    self._allocate_port_lists(sfp_count)
                    for index in range(sfp_count):
                        if self._get_port(index) is None:
                            self._create_port(index)
                    self.sfp_initialized_count = sfp_count

    def get_num_ports(self):
        """
        Retrieves the number of front panel ports on this chassis

        This counts every port, CPO ports included, because it is also the
        length of the port-indexed _sfp_list and _cpo_list and the range that
        callers walk with get_sfp() / get_cpo(). Safe to call before
        initialize_sfp(), as it reads the port maps rather than the port lists.

        Returns:
            An integer, the number of front panel ports on this chassis
        """
        num_ports = DeviceDataManager.get_sfp_count()
        if self.RJ45_port_list is not None:
            num_ports += len(self.RJ45_port_list)
        if self.cpo_port_map is not None:
            num_ports += len(self.cpo_port_map)
        if self.cpo_service_port_map is not None:
            num_ports += len(self.cpo_service_port_map)

        return num_ports

    def get_num_sfps(self):
        """
        Retrieves the number of sfps available on this chassis

        Returns:
            An integer, the number of sfps available on this chassis. Ports
            driven by an optical engine are not sfps and are counted by
            get_num_cpos() instead.
        """
        # The base class counts _sfp_list, which the ports populate lazily, so
        # the count has to wait for them the same way get_num_cpos() does.
        self.sfp_wait_ready_and_initialize()
        return super(Chassis, self).get_num_sfps()

    def get_module_sysfs_count(self):
        """
        Retrieves the number of sx_core module sysfs nodes backing this chassis.

        On CPO platforms all banks of an OE share a single sx_core module, so only
        bank 0 of each OE is counted, plus the service ports. Safe to call before
        initialize_sfp(), as it reads the port maps rather than the SFP list.

        Returns:
            An integer, the number of sx_core module sysfs nodes
        """
        cpo_port_map = self.cpo_port_map
        if not cpo_port_map:
            return self.get_num_ports()

        sdk_indices = {oe_id for oe_id, _els_id, bank_id in cpo_port_map.values() if bank_id == 0}
        sdk_indices |= set((self.cpo_service_port_map or {}).values())
        return max(sdk_indices) + 1

    def get_sfp_ready_file(self):
        SFP_READY_HOST_FILE = '/tmp/nv-syncd-shared/sfp_ready'
        SFP_READY_CONTAINER_FILE = '/tmp/sfp_ready'
        return SFP_READY_HOST_FILE if utils.is_host() else SFP_READY_CONTAINER_FILE

    def wait_sfp_eeprom_ready(self):
        if DeviceDataManager.is_simx_platform():
            return True

        eeprom_checks = []
        for index in range(max(len(self._sfp_list), len(self._cpo_list))):
            port = self._get_port(index)
            if not port:
                continue
            # An RJ45 port is the only one with no EEPROM to be ready. A CPO
            # port has one and answers for it the same way a pluggable does,
            # including which presence attribute its control mode implies.
            if self.RJ45_port_list and index in self.RJ45_port_list:
                continue
            eeprom_checks.append(lambda port=port: port.check_eeprom_ready_if_present())

        return utils.wait_until_conditions(eeprom_checks, 10, interval=1)

    def wait_sfp_ready_for_use(self):
        sfp_ready_file = self.get_sfp_ready_file()
        if os.path.exists(sfp_ready_file):
            return True

        if not DeviceDataManager.wait_sysfs_ready(len(self.get_sfp_list_for_polling())):
            if utils.get_shutdown_event().is_set():
                logger.log_notice('SFP readiness wait aborted: daemon is shutting down')
            else:
                logger.log_error('SFPs are not ready for usage')
            return False

        if not self.wait_sfp_eeprom_ready():
            if utils.get_shutdown_event().is_set():
                logger.log_notice('SFP EEPROM readiness wait aborted: daemon is shutting down')
            else:
                logger.log_error('SFPs are not ready for usage due to eeprom not ready')
            return False

        Path(sfp_ready_file).touch(exist_ok=True)

        logger.log_notice('SFPs are ready for usage')
        return True

    def sfp_wait_ready_and_initialize_legacy(self):
        self.initialize_sfp()
        self.wait_sfp_ready_for_use()

    def sfp_wait_ready_and_initialize(self):
        if DeviceDataManager.is_module_host_management_mode():
            self.module_host_mgmt_initializer.initialize(self)
        else:
            self.sfp_wait_ready_and_initialize_legacy()

    def get_all_sfps(self):
        """
        Retrieves all sfps available on this chassis

        Returns:
            A list of objects derived from SfpBase representing all sfps
            available on this chassis. Ports driven by an optical engine are
            not sfps and are reported by get_all_cpos() instead.
        """    
        self.sfp_wait_ready_and_initialize()
        return super(Chassis, self).get_all_sfps()

    def get_all_cpos(self):
        """
        Retrieves all CPO ports available on this chassis

        Returns:
            A list of objects derived from CpoBase representing all CPO ports
            available on this chassis
        """
        self.sfp_wait_ready_and_initialize()
        return super(Chassis, self).get_all_cpos()

    def get_num_cpos(self):
        """
        Retrieves the number of CPO ports available on this chassis

        Returns:
            An integer, the number of CPO ports available on this chassis
        """
        # The base class counts _cpo_list, which the ports populate lazily, so
        # the count has to wait for them like every other CPO accessor does.
        # Otherwise a caller asking before it touches a port is told zero.
        self.sfp_wait_ready_and_initialize()
        return super(Chassis, self).get_num_cpos()

    def get_all_ports(self):
        """
        Retrieves all front panel ports of this chassis, SFP and CPO alike

        Returns:
            A list of port objects in index order
        """
        self.sfp_wait_ready_and_initialize()
        return self._all_ports()

    def _is_valid_port_index(self, index, port_kind):
        """Whether (1-based) index <index> names a front panel port.

        The base class bounds-checks the 0-based list position, so an index
        of 0 would wrap to the last port and its error would quote a 0-based
        range. Checking here keeps both in the caller's 1-based terms.
        """
        num_ports = self.get_num_ports()
        if 1 <= index <= num_ports:
            return True
        sys.stderr.write("{} index {} out of range (1-{})\n".format(port_kind, index, num_ports))
        return False

    def get_cpo(self, index):
        """
        Retrieves the CPO port represented by (1-based) index <index>

        Args:
            index: An integer, the index (1-based) of the CPO port to retrieve.

        Returns:
            A CpoPort object, or None if the port at that index is not a CPO port
            or the index is out of range
        """
        if not self._is_valid_port_index(index, 'CPO'):
            return None
        self.sfp_wait_ready_and_initialize()
        return super(Chassis, self).get_cpo(index - 1)

    def get_sfp(self, index):
        """
        Retrieves sfp represented by (1-based) index <index>

        Args:
            index: An integer, the index (1-based) of the sfp to retrieve.
                   The index should be the sequence of a physical port in a chassis,
                   starting from 1.
                   For example, 1 for Ethernet0, 2 for Ethernet4 and so on.

        Returns:
            An object derived from SfpBase representing the specified sfp,
            or None if the port is not an SFP port or the index is out of range
        """
        if not self._is_valid_port_index(index, 'SFP'):
            return None
        self.sfp_wait_ready_and_initialize()
        return super(Chassis, self).get_sfp(index - 1)

    def get_port_or_cage_type(self, index):
        """
        Retrieves sfp port or cage type corresponding to physical port <index>

        Args:
            index: An integer (>=0), the index of the sfp to retrieve.
                   The index should correspond to the physical port in a chassis.
                   For example:-
                   1 for Ethernet0, 2 for Ethernet4 and so on for one platform.
                   0 for Ethernet0, 1 for Ethernet4 and so on for another platform.

        Returns:
            The masks of all types of port or cage that can be supported on the port
            Types are defined in sfp_base.py
            Eg.
                Both SFP and SFP+ are supported on the port, the return value should be 0x0a
                which is 0x02 | 0x08
        """
        index = index - 1
        if self.RJ45_port_list and index in self.RJ45_port_list:
            from sonic_platform_base.sfp_base import SfpBase
            return SfpBase.SFP_PORT_TYPE_BIT_RJ45
        raise NotImplementedError

    def capture_current_asic_states(self, dir_path, filenames):
        states = {}
        for name in filenames:
            path = os.path.join(dir_path, name)
            try:
                with open(path) as f:
                    states[name] = f.read().strip()
            except FileNotFoundError:
                states[name] = None
        return states

    def get_change_event(self, timeout=0):
        """
        Returns a nested dictionary containing all devices which have
        experienced a change at chassis level

        Args:
            timeout: Timeout in milliseconds (optional). If timeout == 0,
                this method will block until a change is detected.

        Returns:
            (bool, dict):
                - True if call successful, False if not; - Deprecated, will always return True
                - A nested dictionary where key is a device type,
                  value is a dictionary with key:value pairs in the format of
                  {'device_id':'device_event'},
                  where device_id is the device ID for this device and
                        device_event,
                             status='1' represents device inserted,
                             status='0' represents device removed.
                  Ex. {'fan':{'0':'0', '2':'1'}, 'sfp':{'11':'0'}}
                      indicates that fan 0 has been removed, fan 2
                      has been inserted and sfp 11 has been removed.
        """
        self.sfp_wait_ready_and_initialize()

        # if asic becomes not available, generate not present events for its modules and add to change_events_dict
        asic_events_dict = self.get_asic_change_event(timeout=500)

        if DeviceDataManager.is_module_host_management_mode():
            change_events_dict = self.get_change_event_for_module_host_management_mode(timeout)
        else:
            change_events_dict = self.get_change_event_legacy(timeout)

        if asic_events_dict:
            change_events_dict.setdefault('sfp', {}).update(asic_events_dict)
        return True, change_events_dict
    
    def _disable_polling_for_asic(self, asic_id):
        """
        Remove SFP fds of the received asic from self.poll_obj.

        Called when an ASIC transitions to not-ready so we stop polling its
        sysfs nodes without affecting other ASICs. Works for both module host
        management mode (3-tuple in registered_fds) and legacy mode (2-tuple).
        """
        # The ASIC up starts the flow of these ports again
        self._deferred_insert_ports.difference_update(self._asic_modules_dict.get(asic_id, ()))
        if not self.poll_obj or not self.registered_fds:
            return

        sdk_indices = {s.sdk_index for s in self._asic_modules_dict.get(asic_id, ())}
        if not sdk_indices:
            return
        for fileno, item in list(self.registered_fds.items()):
            # item = (sfp_object, fd) in legacy mode,
            #        or (sfp_object, fd, fd_type) in module host management mode.
            sdk_index = item[0].sdk_index
            fd = item[1]
            if sdk_index not in sdk_indices:
                continue
            self._fds_before_first_poll.discard(fd)
            try:
                self.poll_obj.unregister(fd)
            except (KeyError, ValueError, OSError):
                pass
            try:
                fd.close()
            except OSError:
                pass
            self.registered_fds.pop(fileno, None)

    def _enable_polling_for_asic(self, asic_id):
        """Re-register polling fds for SFPs of an ASIC that just became ready.

        Host-mgmt mode: ModuleDetectionFlow.refresh_poll_obj picks the right fds
        for the SFP's current state (FW vs SW control). Legacy mode: register the
        'present' fd as a 2-tuple, like the initial registration block does.
        """
        if not self.poll_obj:
            return
        host_mgmt = DeviceDataManager.is_module_host_management_mode()
        for s in self._asic_modules_dict.get(asic_id, ()):
            if not self._is_port_poll_owner(s):
                continue
            try:
                if host_mgmt:
                    ModuleDetectionFlow.refresh_poll_obj(s, self.poll_obj, self.registered_fds, self._fds_before_first_poll)
                else:
                    fd = s.get_fd_for_polling_legacy()
                    if fd is None:
                        continue
                    self.poll_obj.register(fd, select.POLLERR | select.POLLPRI)
                    self.registered_fds[fd.fileno()] = (s, fd)
                    self.sfp_states_before_first_poll[s] = s.get_module_status()
                    # The status read before the ASIC went down is not valid any more
                    self._legacy_last_module_status.pop(s, None)
            except Exception as e:
                logger.log_warning(f'Failed to enable polling for SFP {s.sdk_index}: {e}')

    def get_asic_change_event(self, timeout=500):
        changes = {}
        asic_count = DeviceDataManager.get_asic_count()
        asic_ready_dir = "/var/run/hw-management/config"
        filenames = {f"asic{asic_index}_ready" for asic_index in range(1, asic_count + 1)}

        asic_ready_watcher = InotifyEventHelper(asic_ready_dir, filenames)
        changed_paths = asic_ready_watcher.wait_for_events(timeout)
        after_states = self.capture_current_asic_states(asic_ready_dir, filenames)
        if len(self._last_asic_ready_states) != 0:
            # capture changes that happened before/after the event watcher started
            for name in filenames:
                if self._last_asic_ready_states[name] != after_states[name]:
                    changed_paths.append(os.path.join(asic_ready_dir, name))

        self._last_asic_ready_states = after_states

        # wait_ready_task only exists in module host management mode
        if changed_paths and DeviceDataManager.is_module_host_management_mode():
            wait_ready_task = ModuleDetectionFlow.get_wait_ready_task()
        else:
            wait_ready_task = None

        for path in changed_paths:
            name = os.path.basename(path)
            asic_index = int(name.split("asic")[1].split("_")[0]) - 1
            asic_id = f'asic{asic_index}'
            sfp_set = self._asic_modules_dict.get(asic_id, set())
            if not os.path.exists(path) or utils.read_int_from_file(path) == 0:
                # asic becomes not available: emit removal events for its modules,
                # cancel any pending reset waits, and unregister its polling fds
                value = '0'
                ready_asic_val = False
                if wait_ready_task is not None:
                    for s in sfp_set:
                        wait_ready_task.cancel_wait(s.sdk_index)
                self._disable_polling_for_asic(asic_id)
            else:
                value = '1'
                ready_asic_val = True
                self._enable_polling_for_asic(asic_id)
            self.module_host_mgmt_initializer.set_asic_ready_value(asic_index, ready_asic_val)
            # The change event dict is keyed by the 1-based physical port index,
            # which is not sdk_index + 1 on a CPO platform: the banks of an OE
            # share one sdk_index, and the service port follows the OEs in SDK
            # numbering but the CPO ports in front panel numbering.
            for s in sfp_set:
                changes[str(s.index)] = value

        return changes

    def get_sfp_list_for_polling(self):
        """Build the SFP list used to register poll fds in module-host mode.

        Non-CpoPort entries are kept in list order. CpoPort entries are collapsed
        to one port per virtual module (oe_id, els_id) by keeping only bank 0,
        since all banks of an OE share a single sx_core module.
        """
        return [port for port in self._all_ports() if self._is_port_poll_owner(port)]

    def _is_port_poll_owner(self, port):
        """Whether the port owns the poll fds of its sx_core module."""
        if not self.cpo_port_map:
            return True
        from . import cpo
        return not (isinstance(port, cpo.CpoPort) and port.bank_id != 0)

    def get_change_event_for_module_host_management_mode(self, timeout):
        """Get SFP change event when module host management mode is enabled.

        Args:
            timeout: Timeout in milliseconds (optional). If timeout == 0,
                this method will block until a change is detected.

        Returns:
            dict:
                - A nested dictionary where key is a device type,
                  value is a dictionary with key:value pairs in the format of
                  {'device_id':'device_event'},
                  where device_id is the device ID for this device and
                        device_event,
                             status='1' represents device inserted,
                             status='0' represents device removed.
                  Ex. {'fan':{'0':'0', '2':'1'}, 'sfp':{'11':'0'}}
                      indicates that fan 0 has been removed, fan 2
                      has been inserted and sfp 11 has been removed.
        """
        if not self.poll_obj:
            self.poll_obj = select.poll()
            self.registered_fds = {}
            self._fds_before_first_poll = set()

            # Skip SFPs whose ASIC is currently not ready -
            # their sysfs nodes may not exist or disappear.
            not_ready_sdk_indices = set()
            if self._last_asic_ready_states:
                for i in range(DeviceDataManager.get_asic_count()):
                    state = self._last_asic_ready_states.get(f"asic{i + 1}_ready")
                    if state is None or state == '0':
                        not_ready_sdk_indices.update(
                            s.sdk_index for s in self._asic_modules_dict.get(f"asic{i}", ())
                        )

            sfp_list_for_polling = self.get_sfp_list_for_polling()
            for s in sfp_list_for_polling:
                if s.sdk_index in not_ready_sdk_indices:
                    continue
                fds = ModuleDetectionFlow.get_fds_for_poling(s)
                for fd_type, fd in fds.items():
                    if fd is None:
                        self.poll_obj = None
                        self.registered_fds = {}
                        logger.log_warning('SFPs are not initialized, too early to get change event')
                        return True, {'sfp': {}}
                    self.poll_obj.register(fd, select.POLLERR | select.POLLPRI)
                    self.registered_fds[fd.fileno()] = (s, fd, fd_type)
                    self._fds_before_first_poll.add(fd)

            logger.log_debug(f'Registered SFP file descriptors for polling: {self.registered_fds}')
                    
        from . import sfp
        
        wait_forever = (timeout == 0)
        # poll timeout should be no more than 1000ms to ensure fast shutdown flow
        timeout = 1000.0 if timeout >= 1000 else float(timeout)
        port_dict = {}
        error_dict = {}
        begin = time.monotonic()
        wait_ready_task = ModuleDetectionFlow.get_wait_ready_task()

        for s in self._deferred_insert_ports:
            # the state changed since: nothing to insert
            if s.state not in (sfp.STATE_NOT_PRESENT, sfp.STATE_FCP_NOT_PRESENT):
                continue
            s.processing_insert_event = True
            ModuleDetectionFlow.on_event(s, sfp.EVENT_PRESENT)
            if ModuleDetectionFlow.in_stable_state(s):
                ModuleDetectionFlow.wait_sfp_eeprom_ready([s], 2)
                s.fill_change_event(port_dict)
                ModuleDetectionFlow.refresh_poll_obj(s, self.poll_obj, self.registered_fds, self._fds_before_first_poll)
        self._deferred_insert_ports.clear()
        if port_dict:
            logger.log_notice(f'Sending SFP change event: {port_dict}, error event: {error_dict}')
            self.reinit_sfps(port_dict)
            return {
                'sfp': port_dict,
                'sfp_error': error_dict
            }

        while True:
            iteration_begin = time.monotonic()
            has_read_error = False
            fds_events = self.poll_obj.poll(timeout)
            for fileno, _ in fds_events:
                if fileno not in self.registered_fds:
                    logger.log_error(f'Unknown file no {fileno} from poll event, registered files are {self.registered_fds}')
                    continue

                s, fd, fd_type = self.registered_fds[fileno]
                try:
                    fd.seek(0)
                except OSError as e:
                    logger.log_warning(f'Failed to seek file {fd_type} for SFP {s.get_sdk_index()}: {e}')
                    has_read_error = True
                    continue
                try:
                    fd_value = int(fd.read().strip())
                except (OSError, IOError, ValueError) as e:
                    logger.log_warning(f'Failed to read value from file {fd_type} for SFP {s.sdk_index}: {e}')
                    has_read_error = True
                    continue

                first_poll = fd in self._fds_before_first_poll
                self._fds_before_first_poll.discard(fd)

                # Detecting dummy event
                if ModuleDetectionFlow.is_dummy_event(s, fd_type, fd_value):
                    if first_poll or fd_type not in ('hw_present', 'present') or fd_value != 1 or \
                            s.state == sfp.STATE_RESETTING:
                        # Ignore dummy event for the first poll, assume SDK only provide 1 dummy event
                        logger.log_debug(f'Ignore dummy event {fd_type}:{fd_value} for SFP {s.sdk_index}')
                        continue
                    if fd_type == 'hw_present':
                        # The node changed after its first poll and reads 1 again:
                        # the module went out and came back before it was read.
                        # Report it removed now and inserted on the next call.
                        logger.log_notice(f'SFP {s.sdk_index} {fd_type} changed but reads 1 again, '
                                          f'handling it as removed and inserted')
                        self._deferred_insert_ports.add(s)
                        fd_value = 0
                    # else: a firmware control module recovered from an error,
                    # which the 'present' branch below reports as inserted

                logger.log_notice(f'Got SFP event: index={s.sdk_index}, type={fd_type}, value={fd_value}')
                if fd_type == 'hw_present':
                    # event could be EVENT_NOT_PRESENT or EVENT_PRESENT
                    event = sfp.EVENT_NOT_PRESENT if fd_value == 0 else sfp.EVENT_PRESENT
                    if fd_value == 1:
                        s.processing_insert_event = True
                    ModuleDetectionFlow.on_event(s, event)
                elif fd_type == 'present':
                    if str(fd_value) == sfp.SFP_STATUS_ERROR:
                        # FW control cable got an error, no need trigger state machine
                        sfp_status, error_desc = s.get_error_info_from_sdk_error_type()
                        port_dict[s.index] = sfp_status
                        if error_desc: 
                            error_dict[s.index] = error_desc
                        continue
                    elif str(fd_value) == sfp.SFP_STATUS_INSERTED:
                        # FW control cable got present, only case is that the cable is recovering
                        # from an error. FW control cable has no transition from "Not Present" to "Present"
                        # because "Not Present" cable is always "software control" and should always poll
                        # hw_present sysfs instead of present sysfs.
                        port_dict[s.index] = sfp.SFP_STATUS_INSERTED
                        continue
                    else:
                        ModuleDetectionFlow.on_event(s, sfp.EVENT_NOT_PRESENT)
                else:
                    # event could be EVENT_POWER_GOOD or EVENT_POWER_BAD
                    event = sfp.EVENT_POWER_BAD if fd_value == 0 else sfp.EVENT_POWER_GOOD
                    ModuleDetectionFlow.on_event(s, event)
                    
                if ModuleDetectionFlow.in_stable_state(s):
                    ModuleDetectionFlow.wait_sfp_eeprom_ready([s], 2)
                    s.fill_change_event(port_dict)
                    ModuleDetectionFlow.refresh_poll_obj(s, self.poll_obj, self.registered_fds, self._fds_before_first_poll)
                else:
                    logger.log_debug(f'SFP {s.sdk_index} does not reach stable state, state={s.state}')
                    
            ready_sfp_set = wait_ready_task.get_ready_set()
            sfp_list_for_polling = self.get_sfp_list_for_polling()
            for sfp_index in ready_sfp_set:
                s = sfp_list_for_polling[sfp_index]
                # Defensive guard: a stale wait_ready_task entry for an SFP
                # whose ASIC is no longer ready would crash refresh_poll_obj
                # when get_fd() returns None for missing sysfs nodes.
                asic_index = int(s.asic_id.replace('asic', ''))
                ready_path = f"/var/run/hw-management/config/asic{asic_index + 1}_ready"
                if not os.path.exists(ready_path) or utils.read_int_from_file(ready_path) == 0:
                    logger.log_info(
                        f'SFP {sfp_index} ready event ignored: ASIC {asic_index} became not ready'
                    )
                    continue
                ModuleDetectionFlow.on_event(s, sfp.EVENT_RESET_DONE)
                if ModuleDetectionFlow.in_stable_state(s):
                    ModuleDetectionFlow.wait_sfp_eeprom_ready([s], 2)
                    s.fill_change_event(port_dict)
                    ModuleDetectionFlow.refresh_poll_obj(s, self.poll_obj, self.registered_fds, self._fds_before_first_poll)
                else:
                    logger.log_error(f'SFP {sfp_index} failed to reach stable state, state={s.state}')
                    
            if port_dict:
                logger.log_notice(f'Sending SFP change event: {port_dict}, error event: {error_dict}')
                self.reinit_sfps(port_dict)
                return {
                    'sfp': port_dict,
                    'sfp_error': error_dict
                }
            else:
                now = time.monotonic()
                if has_read_error:
                    sleep_time = MALFUNCTION_SYSFS_READ_ERROR_DELAY_SECS - (now - iteration_begin)
                    if sleep_time > MALFUNCTION_SYSFS_READ_ERROR_MIN_SLEEP_SECS:
                        time.sleep(sleep_time)
                if not wait_forever:
                    elapse = now - begin
                    if elapse * 1000 >= timeout:
                        return {'sfp': {}}

    def get_change_event_legacy(self, timeout):
        """Get SFP change event when module host management is disabled.

        Args:
            timeout (int): polling timeout in ms

        Returns:
            dict:
                - A nested dictionary where key is a device type,
                  value is a dictionary with key:value pairs in the format of
                  {'device_id':'device_event'},
                  where device_id is the device ID for this device and
                        device_event,
                             status='1' represents device inserted,
                             status='0' represents device removed.
                  Ex. {'fan':{'0':'0', '2':'1'}, 'sfp':{'11':'0'}}
                      indicates that fan 0 has been removed, fan 2
                      has been inserted and sfp 11 has been removed.
        """
        if not self.poll_obj:
            self.poll_obj = select.poll()
            self.registered_fds = {}
            # SDK always sent event for the first time polling. Such event should not be sent to xcvrd.
            # Store SFP state before first time polling so that we can detect dummy event.
            self.sfp_states_before_first_poll = {}
            for s in self._all_ports():
                fd = s.get_fd_for_polling_legacy()
                if fd is None:
                    self.poll_obj = None
                    self.registered_fds = {}
                    self.sfp_states_before_first_poll = {}
                    logger.log_warning('SFPs are not initialized, too early to get change event')
                    return True, {'sfp': {}}

                self.poll_obj.register(fd, select.POLLERR | select.POLLPRI)
                self.registered_fds[fd.fileno()] = (s, fd)
                self.sfp_states_before_first_poll[s] = s.get_module_status()
                self._legacy_last_module_status[s] = self.sfp_states_before_first_poll[s]

            logger.log_debug(f'Registered SFP file descriptors for polling: {self.registered_fds}')
            
        from . import sfp
        
        wait_forever = (timeout == 0)
        # poll timeout should be no more than 1000ms to ensure fast shutdown flow
        timeout = 1000.0 if timeout >= 1000 else float(timeout)
        port_dict = {}
        error_dict = {}
        begin = time.monotonic()

        for s in self._deferred_insert_ports:
            sfp_status = s.get_module_status()
            self._legacy_last_module_status[s] = sfp_status
            if sfp_status == sfp.SFP_STATUS_UNKNOWN:
                continue
            if sfp_status == sfp.SFP_STATUS_ERROR:
                sfp_status, error_desc = s.get_error_info_from_sdk_error_type()
                if error_desc:
                    error_dict[s.index] = error_desc
            port_dict[s.index] = sfp_status
        self._deferred_insert_ports.clear()
        if port_dict:
            logger.log_notice(f'Sending SFP change event: {port_dict}, error event: {error_dict}')
            self.reinit_sfps(port_dict)
            return {
                'sfp': port_dict,
                'sfp_error': error_dict
            }

        while True:
            iteration_begin = time.monotonic()
            has_read_error = False
            fds_events = self.poll_obj.poll(timeout)
            for fileno, _ in fds_events:
                if fileno not in self.registered_fds:
                    logger.log_error(f'Unknown file no {fileno} from poll event, registered files are {self.registered_fds}')
                    continue
                
                s, fd = self.registered_fds[fileno]
                try:
                    fd.seek(0)
                except OSError as e:
                    logger.log_warning(f'Failed to seek module sysfs fd for SFP {s.get_sdk_index()}: {e}')
                    has_read_error = True
                    continue
                try:
                    fd.read()
                except (OSError, IOError) as e:
                    logger.log_warning(f'Failed to read module sysfs fd for SFP {s.sdk_index}: {e}')
                    has_read_error = True
                    continue

                sfp_status = s.get_module_status()
                last_status = self._legacy_last_module_status.get(s)
                self._legacy_last_module_status[s] = sfp_status

                if s in self.sfp_states_before_first_poll:
                    # Detecting dummy event
                    sfp_state_before_poll = self.sfp_states_before_first_poll[s]
                    self.sfp_states_before_first_poll.pop(s)
                    if sfp_state_before_poll == sfp_status:
                        # Ignore dummy event for the first poll, assume SDK only provide 1 dummy event
                        logger.log_debug(f'Ignore dummy event {sfp_status} for SFP {s.sdk_index}')
                        continue
                elif sfp_status == sfp.SFP_STATUS_INSERTED and last_status == sfp.SFP_STATUS_INSERTED:
                    # The SDK notifies the node only when it changes: the module
                    # went out, or into an error, and came back before it was
                    # read. Report it removed now and inserted on the next call.
                    logger.log_notice(f'SFP {s.sdk_index} present changed but the status reads '
                                      f'{sfp_status} again, handling it as removed and inserted')
                    self._deferred_insert_ports.add(s)
                    sfp_status = sfp.SFP_STATUS_REMOVED

                logger.log_notice(f'Got SFP event: index={s.sdk_index}, value={sfp_status}')
                if sfp_status == sfp.SFP_STATUS_UNKNOWN:
                    # in the following sequence, STATUS_UNKNOWN can be returned.
                    # so we shouldn't raise exception here.
                    # 1. some sfp module is inserted
                    # 2. sfp_event gets stuck and fails to fetch the change event instantaneously
                    # 3. and then the sfp module is removed
                    # 4. sfp_event starts to try fetching the change event
                    logger.log_notice("unknown module state, maybe the port suffers two adjacent insertion/removal")
                    continue

                if sfp_status == sfp.SFP_STATUS_ERROR:
                    sfp_status, error_desc = s.get_error_info_from_sdk_error_type()
                    if error_desc:
                        error_dict[s.index] = error_desc
                port_dict[s.index] = sfp_status

            if port_dict:
                logger.log_notice(f'Sending SFP change event: {port_dict}, error event: {error_dict}')
                self.reinit_sfps(port_dict)
                return {
                    'sfp': port_dict,
                    'sfp_error': error_dict
                }
            else:
                now = time.monotonic()
                if has_read_error:
                    sleep_time = MALFUNCTION_SYSFS_READ_ERROR_DELAY_SECS - (now - iteration_begin)
                    if sleep_time > MALFUNCTION_SYSFS_READ_ERROR_MIN_SLEEP_SECS:
                        time.sleep(sleep_time)
                if not wait_forever:
                    elapse = now - begin
                    if elapse * 1000 >= timeout:
                        return {'sfp': {}}

    def _register_els_fds(self):
        """Register the detection nodes of every vModule, or report that it is too early.

        The laser source has no change node of its own that is readable in both
        control modes, so this polls the ones the module detection flow does:
        hw_present and power_good under software control, present under
        firmware control. They are module attributes, so every bank of an OE
        reads the same ones. They are therefore registered once per vModule, on
        its bank 0 port, and their events reported for all of its banks;
        registering per port would put each node in the poll object four times
        and hand back four copies of every event.
        """
        self.els_poll_obj = select.poll()
        self.els_registered_fds = {}
        # The SDK sends one event per node the first time it is polled. Holding
        # the value from before that poll is what tells it apart from a real one.
        self.els_states_before_first_poll = {}

        for port in self._cpo_vmodule_ports():
            fds = ModuleDetectionFlow.get_fds_for_poling(port)
            if any(fd is None for fd in fds.values()):
                for fd in fds.values():
                    if fd is not None:
                        fd.close()
                self._reset_els_poll()
                logger.log_warning('CPO ports are not initialized, too early to get ELS change event')
                return False

            for fd_type, fd in fds.items():
                self.els_poll_obj.register(fd, select.POLLERR | select.POLLPRI)
                self.els_registered_fds[fd.fileno()] = (port, fd, fd_type)
                try:
                    self.els_states_before_first_poll[fd.fileno()] = self._read_poll_fd(fd)
                except (OSError, IOError, ValueError):
                    pass

        logger.log_debug(f'Registered ELS file descriptors for polling: {self.els_registered_fds}')
        return True

    def _reset_els_poll(self):
        for _, fd, _ in (self.els_registered_fds or {}).values():
            fd.close()
        self.els_poll_obj = None
        self.els_registered_fds = None
        self.els_states_before_first_poll = None

    def _cpo_vmodule_ports(self):
        """One CPO port per vModule: bank 0, the port the detection flow drives."""
        return [port for port in self._cpo_list if port is not None and port.bank_id == 0]

    @staticmethod
    def _read_poll_fd(fd):
        fd.seek(0)
        return int(fd.read().strip())

    @staticmethod
    def _els_status_from_event(port, fd_type, fd_value):
        """The port status a detection node value stands for.

        These are the values CpoPort.fill_change_event reports for the states
        the same value leads the detection flow to.

        Returns:
            (str, str): the status, and an error description or None
        """
        from sonic_platform_base.sfp_base import SfpBase
        from .module_sysfs import SFP_SYSFS_POWER_GOOD, SFP_STATUS_ERROR, SFP_STATUS_INSERTED, SFP_STATUS_REMOVED

        if fd_type == SFP_SYSFS_POWER_GOOD:
            if fd_value == 0:
                return str(SfpBase.SFP_ERROR_BIT_POWER_BUDGET_EXCEEDED | SfpBase.SFP_STATUS_BIT_INSERTED), None
            return SFP_STATUS_INSERTED, None
        if str(fd_value) == SFP_STATUS_ERROR:
            return port.get_error_info_from_sdk_error_type()
        if str(fd_value) == SFP_STATUS_REMOVED:
            return SFP_STATUS_REMOVED, None
        return SFP_STATUS_INSERTED, None

    def get_elsfp_change_event(self, timeout=0):
        """Change events for the laser sources of the CPO ports.

        Deliberately scoped rather than folded into get_change_event: it keeps
        its own poll object over its own fds. Sharing get_change_event's would
        break twice over. CPython refuses to enter poll() on one object from two
        threads at once - RuntimeError('concurrent poll() invocation') - and
        callers here wait with an effectively infinite timeout, so they are
        inside poll() almost all the time and would collide at once. And that
        object holds every front panel fd, so each caller would also be handed
        the other's events despite the two owning disjoint port sets.

        Args:
            timeout: Timeout in milliseconds. 0 blocks until a change is detected.

        Returns:
            (bool, dict): always True, and {'elsfp': {port_index: status}} naming
                the ports whose vModule changed state, plus
                {'elsfp_error': {port_index: description}} for the ones that
                report an error. The keys are the laser source's own rather than
                'sfp', so that a consumer watching both event sources can tell
                which of them it is being told about.
        """
        self.sfp_wait_ready_and_initialize()

        if not self.els_poll_obj and not self._register_els_fds():
            return True, {'elsfp': {}}

        wait_forever = (timeout == 0)
        # Cap the wait so a shutdown is not held up for the full timeout.
        timeout = 1000.0 if timeout >= 1000 else float(timeout)
        begin = time.monotonic()

        while True:
            iteration_begin = time.monotonic()
            has_read_error = False
            port_dict = {}
            error_dict = {}
            for fileno, _ in self.els_poll_obj.poll(timeout):
                if fileno not in self.els_registered_fds:
                    logger.log_error(f'Unknown file no {fileno} from ELS poll event, '
                                     f'registered files are {self.els_registered_fds}')
                    continue

                port, fd, fd_type = self.els_registered_fds[fileno]
                try:
                    fd_value = self._read_poll_fd(fd)
                except (OSError, IOError, ValueError) as e:
                    logger.log_warning(f'Failed to read {fd_type} for OE '
                                       f'{port.oe_id} ELS {port.els_id}: {e}')
                    has_read_error = True
                    continue

                if fileno in self.els_states_before_first_poll:
                    if self.els_states_before_first_poll.pop(fileno) == fd_value:
                        logger.log_debug(f'Ignore dummy ELS event {fd_type}:{fd_value} for OE '
                                         f'{port.oe_id} ELS {port.els_id}')
                        continue

                # The banks of an OE are the NUMBER_OF_BANKS ports that follow
                # its bank 0, as in CpoPort.fill_change_event.
                bank_indices = [port.index + i for i in range(port.NUMBER_OF_BANKS)]
                logger.log_notice(f'Got ELS event: OE={port.oe_id}, '
                                  f'ELS={port.els_id}, type={fd_type}, value={fd_value}, '
                                  f'ports={bank_indices}')
                status, error_desc = self._els_status_from_event(port, fd_type, fd_value)
                for index in bank_indices:
                    port_dict[index] = status
                    if error_desc:
                        error_dict[index] = error_desc

            if port_dict:
                logger.log_notice(f'Sending ELS change event: {port_dict}')
                events = {'elsfp': port_dict}
                if error_dict:
                    events['elsfp_error'] = error_dict
                return True, events

            now = time.monotonic()
            if has_read_error:
                sleep_time = MALFUNCTION_SYSFS_READ_ERROR_DELAY_SECS - (now - iteration_begin)
                if sleep_time > MALFUNCTION_SYSFS_READ_ERROR_MIN_SLEEP_SECS:
                    time.sleep(sleep_time)
            if not wait_forever and (now - begin) * 1000 >= timeout:
                return True, {'elsfp': {}}

    def reinit_sfps(self, port_dict):
        """
        Re-initialize SFP if there is any newly inserted SFPs
        :param port_dict: SFP event data
        :return:
        """
        from . import sfp
        for index, status in port_dict.items():
            if status == sfp.SFP_STATUS_REMOVED:
                try:
                    self._get_port(int(index) - 1).reinit()
                except Exception as e:
                    logger.log_error("Fail to re-initialize SFP {} - {}".format(index, repr(e)))

    def _show_capabilities(self):
        """
        This function is for debug purpose
        Some features require a xSFP module to support some capabilities but it's unrealistic to
        check those modules one by one.
        So this function is introduce to show some capabilities of all xSFP modules mounted on the device.
        """
        self.initialize_sfp()
        for s in self._all_ports():
            try:
                print("index {} tx disable {} dom {} calibration {} temp {} volt {} power (tx {} rx {})".format(s.index,
                    s.dom_tx_disable_supported,
                    s.dom_supported,
                    s.calibration,
                    s.dom_temp_supported,
                    s.dom_volt_supported,
                    s.dom_rx_power_supported,
                    s.dom_tx_power_supported
                    ))
            except:
                print("fail to retrieve capabilities for module index {}".format(s.index))

    ##############################################
    # THERMAL methods
    ##############################################

    def initialize_thermals(self):
        if not self._thermal_list:
            utils.ensure_sysfs_labels_ready()
            from .thermal import initialize_chassis_thermals
            # Initialize thermals
            self._thermal_list = initialize_chassis_thermals()

    def get_num_thermals(self):
        """
        Retrieves the number of thermals available on this chassis

        Returns:
            An integer, the number of thermals available on this chassis
        """
        self.initialize_thermals()
        return len(self._thermal_list)

    def get_all_thermals(self):
        """
        Retrieves all thermals available on this chassis

        Returns:
            A list of objects derived from ThermalBase representing all thermals
            available on this chassis
        """
        self.initialize_thermals()
        return self._thermal_list

    def get_thermal(self, index):
        """
        Retrieves thermal unit represented by (0-based) index <index>

        Args:
            index: An integer, the index (0-based) of the thermal to
            retrieve

        Returns:
            An object dervied from ThermalBase representing the specified thermal
        """
        self.initialize_thermals()
        return super(Chassis, self).get_thermal(index)

    ##############################################
    # EEPROM methods
    ##############################################

    def initialize_eeprom(self):
        if not self._eeprom:
            from .eeprom import Eeprom
            # Initialize EEPROM
            self._eeprom = Eeprom()

    def get_eeprom(self):
        """
        Retreives eeprom device on this chassis

        Returns:
            An object derived from WatchdogBase representing the hardware
            eeprom device
        """
        self.initialize_eeprom()
        return self._eeprom

    def get_name(self):
        """
        Retrieves the name of the device

        Returns:
            string: The name of the device
        """
        self.initialize_eeprom()
        return self._eeprom.get_product_name()

    def get_model(self):
        """
        Retrieves the model number (or part number) of the device

        Returns:
            string: Model/part number of device
        """
        model = None
        if self._read_model_from_vpd():
            if not self.vpd_data:
                self.vpd_data = self._parse_vpd_data(VPD_DATA_FILE)
            model = self.vpd_data.get(SYS_DISPLAY, "N/A")
            if model == "N/A" and DeviceDataManager.is_simx_platform():
                # vpd_data is not always produced on simx; fall back to the
                # ONIE TLV part number instead of returning "N/A".
                logger.log_notice(
                    "VPD SYS_DISPLAY unavailable on simx; "
                    "falling back to EEPROM part number")
                self.initialize_eeprom()
                model = self._eeprom.get_part_number()
        else:
            self.initialize_eeprom()
            model = self._eeprom.get_part_number()
        return model

    def get_base_mac(self):
        """
        Retrieves the base MAC address for the chassis

        Returns:
            A string containing the MAC address in the format
            'XX:XX:XX:XX:XX:XX'
        """
        self.initialize_eeprom()
        return self._eeprom.get_base_mac()

    def get_serial(self):
        """
        Retrieves the hardware serial number for the chassis

        Returns:
            A string containing the hardware serial number for this chassis.
        """
        self.initialize_eeprom()
        return self._eeprom.get_serial_number()

    def get_system_eeprom_info(self):
        """
        Retrieves the full content of system EEPROM information for the chassis

        Returns:
            A dictionary where keys are the type code defined in
            OCP ONIE TlvInfo EEPROM format and values are their corresponding
            values.
        """
        self.initialize_eeprom()
        return self._eeprom.get_system_eeprom_info()

    ##############################################
    # Component methods
    ##############################################

    def initialize_components(self):
        if not utils.is_host():
            return
        if not self._component_list:
            # Initialize component list
            from .component import ComponentONIE, ComponentSSD, ComponentBIOS, ComponentCPLD
            self._component_list.append(ComponentONIE())
            self._component_list.append(ComponentSSD())
            self._component_list.append(DeviceDataManager.get_bios_component())
            self._component_list.extend(DeviceDataManager.get_cpld_component_list())

        # Initialize BMC and its components
        if DeviceDataManager.is_platform_with_bmc():
            self.initialize_bmc()

    def get_num_components(self):
        """
        Retrieves the number of components available on this chassis

        Returns:
            An integer, the number of components available on this chassis
        """
        self.initialize_components()
        return len(self._component_list)

    def get_all_components(self):
        """
        Retrieves all components available on this chassis

        Returns:
            A list of objects derived from ComponentBase representing all components
            available on this chassis
        """
        self.initialize_components()
        return self._component_list

    def get_component(self, index):
        """
        Retrieves component represented by (0-based) index <index>

        Args:
            index: An integer, the index (0-based) of the component to retrieve

        Returns:
            An object dervied from ComponentBase representing the specified component
        """
        self.initialize_components()
        return super(Chassis, self).get_component(index)

    ##############################################
    # System LED methods
    ##############################################

    def initizalize_system_led(self):
        if not Chassis._led:
            from .led import SystemLed, \
                SystemUidLed
            Chassis._led = SystemLed()
            Chassis._led_uid = SystemUidLed()

    def set_status_led(self, color):
        """
        Sets the state of the system LED

        Args:
            color: A string representing the color with which to set the
                   system LED

        Returns:
            bool: True if system LED state is set successfully, False if not
        """
        self.initizalize_system_led()
        return False if not Chassis._led else Chassis._led.set_status(color)

    def get_status_led(self):
        """
        Gets the state of the system LED

        Returns:
            A string, one of the valid LED color strings which could be vendor
            specified.
        """
        self.initizalize_system_led()
        return None if not Chassis._led else Chassis._led.get_status()

    def set_uid_led(self, color):
        """
        Sets the state of the system UID LED

        Args:
            color: A string representing the color with which to set the
                   system UID LED

        Returns:
            bool: True if system LED state is set successfully, False if not
        """
        self.initizalize_system_led()
        return False if not Chassis._led_uid else Chassis._led_uid.set_status(color)

    def get_uid_led(self):
        """
        Gets the state of the system UID LED

        Returns:
            A string, one of the valid LED color strings which could be vendor
            specified.
        """
        self.initizalize_system_led()
        return None if not Chassis._led_uid else Chassis._led_uid.get_status()

    def get_watchdog(self):
        """
        Retrieves hardware watchdog device on this chassis

        Returns:
            An object derived from WatchdogBase representing the hardware
            watchdog device

        Note:
            We overload this method to ensure that watchdog is only initialized
            when it is referenced. Currently, only one daemon can open the watchdog.
            To initialize watchdog in the constructor causes multiple daemon
            try opening watchdog when loading and constructing a chassis object
            and fail. By doing so we can eliminate that risk.
        """
        try:
            if self._watchdog is None:
                from .watchdog import get_watchdog
                self._watchdog = get_watchdog()
        except Exception as e:
            logger.log_info("Fail to load watchdog due to {}".format(repr(e)))

        return self._watchdog


    def get_revision(self):
        """
        Retrieves the hardware revision of the device

        Returns:
            string: Revision value of device
        """
        if not self.vpd_data:
            self.vpd_data = self._parse_vpd_data(VPD_DATA_FILE)

        return self.vpd_data.get(REVISION, "N/A")

    def _parse_vpd_data(self, filename):
        """
        Read vpd_data and returns a dictionary of values

        Returns:
            A dictionary containing the dmi table of the switch chassis info
        """
        result = {}
        try:
            if not os.access(filename, os.R_OK):
                if DeviceDataManager.is_simx_platform():
                    # Skip the inotify wait on simx — vpd_data may not
                    # appear, and stalling every call is costly.
                    return result
                logger.log_info("VPD data file {} not accessible, waiting for creation".format(filename))
                if not utils.wait_for_file_creation(filename, VPD_DATA_WAIT_TIMEOUT):
                    logger.log_error("VPD data file {} not available after timeout".format(filename))
                    return result

            result = utils.read_key_value_file(filename, delimeter=": ")
                
        except Exception as e:
            logger.log_error("Fail to decode vpd_data {} due to {}".format(filename, repr(e)))

        return result

    def _read_model_from_vpd(self):
        """
        Returns if model number should be returned from VPD file

        Returns:
            Returns True if spectrum version is higher than Spectrum-4 according to sku number
        """
        sku = device_info.get_hwsku()
        sku_num = re.search('[0-9]{4}', sku).group()
        # fallback to spc1 in case sku number is not available
        if sku_num is None:
            sku_num = 2700
        return int(sku_num) >= 5000

    def _verify_reboot_cause(self, filename):
        '''
        Open and read the reboot cause file in
        /var/run/hwmanagement/system (which is defined as REBOOT_CAUSE_ROOT)
        If a reboot cause file doesn't exists, returns '0'.
        '''
        return bool(utils.read_int_from_file(os.path.join(REBOOT_CAUSE_ROOT, filename), log_func=None))

    def initialize_reboot_cause(self):
        sw_pwr_off_cause = self.REBOOT_CAUSE_POWER_DOWN_REQUEST_FROM_BMC \
            if DeviceDataManager.is_platform_with_bmc() else self.REBOOT_CAUSE_POWER_LOSS
        self.reboot_major_cause_dict = {
            'reset_main_pwr_fail'       :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_ac_pwr_fail'         :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_aux_pwr_or_ref'      :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_aux_pwr_or_reload'   :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_aux_pwr_or_fu'       :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_comex_pwr_fail'      :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_main_51v'            :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_mgmt_pwr_fail'       :   self.REBOOT_CAUSE_POWER_LOSS,
            'reset_sw_pwr_off'          :   sw_pwr_off_cause,
            'reset_asic_thermal'        :   self.REBOOT_CAUSE_THERMAL_OVERLOAD_ASIC,
            'reset_cpu_thermal'         :   self.REBOOT_CAUSE_THERMAL_OVERLOAD_CPU,
            'reset_comex_thermal'       :   self.REBOOT_CAUSE_THERMAL_OVERLOAD_CPU,
            'reset_hotswap_or_wd'       :   self.REBOOT_CAUSE_WATCHDOG,
            'reset_comex_wd'            :   self.REBOOT_CAUSE_WATCHDOG,
            'reset_swb_wd'              :   self.REBOOT_CAUSE_WATCHDOG,
            'reset_sff_wd'              :   self.REBOOT_CAUSE_WATCHDOG,
            'reset_hotswap_or_halt'     :   self.REBOOT_CAUSE_HARDWARE_OTHER,
            'reset_voltmon_upgrade_fail':   self.REBOOT_CAUSE_HARDWARE_OTHER,
            'reset_pwr_converter_fail'  :   self.REBOOT_CAUSE_HARDWARE_OTHER,
            'reset_swb_dc_dc_pwr_fail'  :   self.REBOOT_CAUSE_HARDWARE_OTHER,
            'reset_reload_bios'         :   self.REBOOT_CAUSE_HARDWARE_BIOS,
            'reset_fw_reset'            :   self.REBOOT_CAUSE_HARDWARE_RESET_FROM_ASIC,
            'reset_from_asic'           :   self.REBOOT_CAUSE_HARDWARE_RESET_FROM_ASIC,
            'reset_long_pb'             :   self.REBOOT_CAUSE_HARDWARE_BUTTON,
            'reset_short_pb'            :   self.REBOOT_CAUSE_HARDWARE_BUTTON
        }
        self.reboot_minor_cause_dict = {}
        self.reboot_by_software = 'reset_sw_reset'
        self.reboot_cause_initialized = True

    def _parse_warmfast_reboot_from_proc_cmdline(self):
        if os.path.isfile(REBOOT_TYPE_KEXEC_FILE):
            with open(REBOOT_TYPE_KEXEC_FILE) as cause_file:
                cause_file_kexec = cause_file.readline()
            m = re.search(REBOOT_TYPE_KEXEC_PATTERN_WARM, cause_file_kexec)
            if m and m.group(1):
                return 'warm-reboot'
            m = re.search(REBOOT_TYPE_KEXEC_PATTERN_FAST, cause_file_kexec)
            if m and m.group(1):
                return 'fast-reboot'
        return None

    def _is_reboot_cause_ready(self):
        return utils.read_int_from_file(REBOOT_CAUSE_READY_FILE, log_func=None) == 1

    def _wait_reboot_cause_ready(self):
        max_wait_time = REBOOT_CAUSE_MAX_WAIT_TIME
        while max_wait_time > 0:
            if self._is_reboot_cause_ready():
                return True
            time.sleep(REBOOT_CAUSE_CHECK_INTERVAL)
            max_wait_time -= REBOOT_CAUSE_CHECK_INTERVAL

        return False

    def get_reboot_cause(self):
        """
        Retrieves the cause of the previous reboot

        Returns:
            A tuple (string, string) where the first element is a string
            containing the cause of the previous reboot. This string must be
            one of the predefined strings in this class. If the first string
            is "REBOOT_CAUSE_HARDWARE_OTHER", the second string can be used
            to pass a description of the reboot cause.
        """
        #read reboot causes files in the following order

        # To avoid the leftover hardware reboot cause confusing the reboot cause determine service
        # Skip the hardware reboot cause check if warm/fast reboot cause found from cmdline
        if utils.is_host():
            reboot_cause = self._parse_warmfast_reboot_from_proc_cmdline()
            if reboot_cause:
                return self.REBOOT_CAUSE_NON_HARDWARE, ''

        if DeviceDataManager.is_simx_platform():
            # The ready flag may never be set on SimX, so check once without waiting
            if not self._is_reboot_cause_ready():
                logger.log_notice("Hardware reboot cause is not available on SimX, "
                                  "skipping the hardware reboot cause check")
                return self.REBOOT_CAUSE_NON_HARDWARE, ''
        elif not self._wait_reboot_cause_ready():
            logger.log_error("Hardware reboot cause is not ready")
            return self.REBOOT_CAUSE_NON_HARDWARE, ''

        if not self.reboot_cause_initialized:
            self.initialize_reboot_cause()

        for reset_file, reset_cause in self.reboot_major_cause_dict.items():
            if self._verify_reboot_cause(reset_file):
                logger.log_info("Hardware reboot cause: {}".format(reset_file))
                return reset_cause, ''

        for reset_file, reset_cause in self.reboot_minor_cause_dict.items():
            if self._verify_reboot_cause(reset_file):
                return self.REBOOT_CAUSE_HARDWARE_OTHER, reset_cause

        if self._verify_reboot_cause(self.reboot_by_software):
            logger.log_info("Hardware reboot cause: the system was rebooted due to software requesting")
        else:
            logger.log_info("Hardware reboot cause: no hardware reboot cause found")

        return self.REBOOT_CAUSE_NON_HARDWARE, ''

    def get_thermal_manager(self):
        from .thermal_manager import ThermalManager
        return ThermalManager

    def get_position_in_parent(self):
        """
		Retrieves 1-based relative physical position in parent device. If the agent cannot determine the parent-relative position
        for some reason, or if the associated value of entPhysicalContainedIn is '0', then the value '-1' is returned
		Returns:
		    integer: The 1-based relative physical position in parent device or -1 if cannot determine the position
		"""
        return -1

    def is_replaceable(self):
        """
        Indicate whether this device is replaceable.
        Returns:
            bool: True if it is replaceable.
        """
        return False

    def initialize_bmc(self):
        if self._bmc_initialized:
            return
        from .bmc import BMC
        self._bmc = BMC.get_instance()
        if self._bmc is not None:
            try:
                bmc_comp_list = self._bmc._get_component_list()
                self._component_list.extend(bmc_comp_list)
            except Exception as e:
                logger.log_error("Fail to get BMC component list")
        self._bmc_initialized = True

    def _initialize_bmc(self):
        self.initialize_components()
        self.initialize_bmc()

    def get_bmc(self):
        self._initialize_bmc()
        return self._bmc

    def get_sed_mgmt(self):
        """Return Mellanox SED password management instance."""
        if self._sed_mgmt is None:
            self._sed_mgmt = SedMgmt.get_instance()
        return self._sed_mgmt

    ##############################################
    # LiquidCooling methods
    ##############################################

    def is_liquid_cooled(self):
        """
        Gets back if the device is Liquid cooled or not

        Returns:
            A bool value, should return False by default.
            Air cooled devices return back False
            Liquid cooled devices return back True
        """
        return self.get_liquid_cooling().get_num_leak_sensors() > 0

    def initialize_liquid_cooling(self):
        if not self.liquid_cooling:
            from .liquid_cooling import LiquidCooling
            self.liquid_cooling = LiquidCooling()

    def get_liquid_cooling(self):
        self.initialize_liquid_cooling()
        return self.liquid_cooling


class ModularChassis(Chassis):
    def __init__(self):
        super(ModularChassis, self).__init__()
        self.module_initialized_count = 0

    def is_modular_chassis(self):
        """
        Retrieves whether the sonic instance is part of modular chassis

        Returns:
            A bool value, should return False by default or for fixed-platforms.
            Should return True for supervisor-cards, line-cards etc running as part
            of modular-chassis.
        """
        return True

    ##############################################
    # Module methods
    ##############################################
    def initialize_single_module(self, index):
        count = self.get_num_modules()
        if index < count:
            if not self._module_list:
                self._module_list = [None] * count

            if not self._module_list[index]:
                from .module import Module
                self._module_list[index] = Module(index + 1)
                self.module_initialized_count += 1

    def initialize_modules(self):
        if not self._module_list:
            from .module import Module
            count = self.get_num_modules()
            for index in range(1, count + 1):
                self._module_list.append(Module(index))
            self.module_initialized_count = count
        elif self.module_initialized_count != len(self._module_list):
            from .module import Module
            for index in range(len(self._module_list)):
                if self._module_list[index] is None:
                    self._module_list[index] = Module(index + 1)
            self.module_initialized_count = len(self._module_list)

    def get_num_modules(self):
        """
        Retrieves the number of modules available on this chassis

        Returns:
            An integer, the number of modules available on this chassis
        """
        return DeviceDataManager.get_linecard_count()

    def get_all_modules(self):
        """
        Retrieves all modules available on this chassis

        Returns:
            A list of objects derived from ModuleBase representing all
            modules available on this chassis
        """
        self.initialize_modules()
        return self._module_list

    def get_module(self, index):
        """
        Retrieves module represented by (0-based) index <index>

        Args:
            index: An integer, the index (0-based) of the module to
            retrieve

        Returns:
            An object dervied from ModuleBase representing the specified
            module
        """
        self.initialize_single_module(index)
        return super(ModularChassis, self).get_module(index)

    @utils.default_return(-1)
    def get_module_index(self, module_name):
        """
        Retrieves module index from the module name

        Args:
            module_name: A string, prefixed by SUPERVISOR, LINE-CARD or FABRIC-CARD
            Ex. SUPERVISOR0, LINE-CARD1, FABRIC-CARD5

        Returns:
            An integer, the index of the ModuleBase object in the module_list
        """
        return int(module_name[len('LINE-CARD')-1:])

    ##############################################
    # SFP methods
    ##############################################

    def get_num_sfps(self):
        """
        Retrieves the number of sfps available on this chassis

        Returns:
            An integer, the number of sfps available on this chassis
        """
        return reduce(lambda x, y: x + y, (x.get_num_sfps() for x in self.get_all_modules()))

    def get_num_ports(self):
        """
        Retrieves the number of front panel ports on this chassis

        Returns:
            An integer, the number of line card SFPs. A modular chassis has no CPO ports.
        """
        return self.get_num_sfps()

    def get_all_sfps(self):
        """
        Retrieves all sfps available on this chassis

        Returns:
            A list of objects derived from SfpBase representing all sfps
            available on this chassis
        """
        return reduce(lambda x, y: x + y, (x.get_all_sfps() for x in self.get_all_modules()))

    def get_all_ports(self):
        """
        Retrieves all front panel ports of this chassis

        Returns:
            A list of the line card SFP objects. A modular chassis has no CPO ports.
        """
        return self.get_all_sfps()

    def get_sfp(self, index):
        """
        Retrieves sfp represented by (1-based) index <index>

        Args:
            index: An integer, the index (1-based) of the sfp to retrieve.
                   The index should be the sequence of a physical port in a chassis,
                   starting from 1.
                   For example, 1 for Ethernet0, 2 for Ethernet4 and so on.

        Returns:
            An object dervied from SfpBase representing the specified sfp
        """
        sfp_index = index % DeviceDataManager.get_linecard_max_port_count() - 1
        slot_id = int((index - sfp_index - 1) / 16) + 1
        module = self.get_module(slot_id - 1)
        if not module:
            return None

        return module.get_sfp(sfp_index - 1)

class SmartSwitchChassis(Chassis):
    def __init__(self):
        super(SmartSwitchChassis, self).__init__()
        self.module_initialized_count = 0
        self.module_name_index_map = {}
        self.initialize_modules()

    def is_modular_chassis(self):
        """
        Retrieves whether the sonic instance is part of modular chassis

        Returns:
            A bool value, should return False by default or for fixed-platforms.
            Should return True for supervisor-cards, line-cards etc running as part
            of modular-chassis.
            For SmartSwitch platforms this should return True even if they are
            fixed-platforms, as they are treated like a modular chassis as the
            DPU cards are treated like line-cards of a modular-chassis.
        """
        return False

    ##############################################
    # Module methods
    ##############################################
    def initialize_single_module(self, index):
        count = self.get_num_modules()
        if index < 0:
            raise RuntimeError(f"Invalid index = {index} for module initialization with total module count = {count}")
        if index >= count:
            return
        if not self._module_list:
            self._module_list = [None] * count
        if not self._module_list[index]:
            from .module import DpuModule
            module = DpuModule(index)
            self._module_list[index] = module
            self.module_name_index_map[module.get_name()] = index
            self.module_initialized_count += 1

    def initialize_modules(self):
        count = self.get_num_modules()
        for index in range(count):
            self.initialize_single_module(index=index)

    def get_num_modules(self):
        """
        Retrieves the number of modules available on this chassis
        On a SmarSwitch chassis this includes the number of DPUs.

        Returns:
            An integer, the number of modules available on this chassis
        """
        return DeviceDataManager.get_dpu_count()

    def get_all_modules(self):
        """
        Retrieves all modules available on this chassis. On a SmarSwitch
        chassis this includes the number of DPUs.

        Returns:
            A list of objects derived from ModuleBase representing all
            modules available on this chassis
        """
        self.initialize_modules()
        return self._module_list

    def get_module(self, index):
        """
        Retrieves module represented by (0-based) index <index>
        On a SmartSwitch index:0 will fetch switch, index:1 will fetch
        DPU0 and so on

        Args:
            index: An integer, the index (0-based) of the module to
            retrieve

        Returns:
            An object dervied from ModuleBase representing the specified
            module
        """
        self.initialize_single_module(index)
        return super(SmartSwitchChassis, self).get_module(index)

    def get_module_index(self, module_name):
        """
        Retrieves module index from the module name

        Args:
            module_name: A string, prefixed by SUPERVISOR, LINE-CARD or FABRIC-CARD
            Ex. SUPERVISOR0, LINE-CARD1, FABRIC-CARD5
            SmartSwitch Example: SWITCH, DPU1, DPU2 ... DPUX

        Returns:
            An integer, the index of the ModuleBase object in the module_list
        """
        return self.module_name_index_map[module_name.upper()]

    ##############################################
    # SmartSwitch methods
    ##############################################

    def get_dpu_id(self, name):
        """
        Retrieves the DPU ID for the given dpu-module name.
        Returns None for non-smartswitch chassis.
        Returns:
            An integer, indicating the DPU ID Ex: name:DPU0 return value 1,
            name:DPU1 return value 2, name:DPUX return value X+1
        """
        module = self.get_module(self.get_module_index(name))
        return module.get_dpu_id()

    def is_smartswitch(self):
        """
        Retrieves whether the sonic instance is part of smartswitch
        Returns:
            Returns:True for SmartSwitch and False for other platforms
        """
        return True

    def init_midplane_switch(self):
        """
        Initializes the midplane functionality of the modular chassis. For
        example, any validation of midplane, populating any lookup tables etc
        can be done here. The expectation is that the required kernel modules,
        ip-address assignment etc are done before the pmon, database dockers
        are up.

        Returns:
            A bool value, should return True if the midplane initialized
            successfully.
        """
        return True

    def get_module_dpu_data_port(self, index):
        """
        Retrieves the DPU data port NPU-DPU association represented for
        the DPU index. Platforms that need to overwrite the platform.json
        file will use this API. This is valid only on the Switch and not on DPUs
        Args:
        index: An integer, the index of the module to retrieve
        Returns:
            A string giving the NPU-DPU port association:
            Ex: For index: 1 will return the dup0 port association which is
            "Ethernet-BP0: Ethernet0" where the string left of ":" (Ethernet-BP0)
            is the NPU port and the string right of ":" (Ethernet0) is the DPU port
        """
        platform_dpus_data = DeviceDataManager.get_platform_dpus_data()
        module = self._module_list[index]
        module_name = module.get_name()
        return platform_dpus_data[module_name.lower()]["interface"]
