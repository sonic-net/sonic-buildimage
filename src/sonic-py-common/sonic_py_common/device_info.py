import glob
import hashlib
import json
import os
import random
import re
import subprocess
from typing import List, Optional
from sonic_py_common.general import getstatusoutput_noshell_pipe
from swsscommon.swsscommon import ConfigDBConnector, SonicV2Connector


USR_SHARE_SONIC_PATH = "/usr/share/sonic"
HOST_DEVICE_PATH = USR_SHARE_SONIC_PATH + "/device"
CONTAINER_PLATFORM_PATH = USR_SHARE_SONIC_PATH + "/platform"

MACHINE_CONF_PATH = "/host/machine.conf"
SONIC_VERSION_YAML_PATH = "/etc/sonic/sonic_version.yml"

# Port configuration file names
PORT_CONFIG_FILE = "port_config.ini"
PLATFORM_JSON_FILE = "platform.json"

# CPO configuration file name
CPO_FILE = "cpo.json"

BMC_BUILD_CONFIG_FILE = '/etc/sonic/bmc_config.json'
GLOBAL_BMC_DATA_FILE = '/etc/sonic/bmc.json'

# BMC OS file name, located in the hardware SKU directory
BMC_OS_FILE = 'bmc_os.json'

BMC_OS_OPENBMC = 'openbmc'
BMC_OS_SONIC = 'sonic'
BMC_OS_DEFAULT = BMC_OS_SONIC
_VALID_BMC_OS_VALUES = frozenset({BMC_OS_OPENBMC, BMC_OS_SONIC})

# Fabric port configuration file names
FABRIC_MONITOR_CONFIG_FILE = "fabric_monitor_config.json"

# Fabric port configuration file names
FABRIC_PORT_CONFIG_FILE = "fabric_port_config.ini"

# HwSKU configuration file name
HWSKU_JSON_FILE = 'hwsku.json'

# Multi-NPU constants
# TODO: Move Multi-ASIC-related functions and constants to a "multi_asic.py" module
NPU_NAME_PREFIX = "asic"
NAMESPACE_PATH_GLOB = "/run/netns/*"
ASIC_CONF_FILENAME = "asic.conf"
PLATFORM_ENV_CONF_FILENAME = "platform_env.conf"
EXPECTED_ASIC_LIST_FILENAME = "platform_expected_asic_list.conf"
CHASSIS_DB_CONF_FILENAME = "chassisdb.conf"
FRONTEND_ASIC_SUB_ROLE = "FrontEnd"
BACKEND_ASIC_SUB_ROLE = "BackEnd"
VS_PLATFORM = "x86_64-kvm_x86_64-r0"

# Chassis STATE_DB keys
CHASSIS_INFO_TABLE = 'CHASSIS_INFO|chassis {}'
CHASSIS_INFO_CARD_NUM_FIELD = 'module_num'
CHASSIS_INFO_SERIAL_FIELD = 'serial'
CHASSIS_INFO_MODEL_FIELD = 'model'
CHASSIS_INFO_REV_FIELD = 'revision'
CHASSIS_INFO_SWITCH_HOST_SERIAL_FIELD = 'switch_host_serial'

# DPU constants
DPU_NAME_PREFIX = "dpu"

# Cacheable Objects
sonic_ver_info = {}
hw_info_dict = {}
hwsku_info = None
is_chassis_info = None

def get_localhost_info(field, config_db=None, use_tcp=True):
    try:
        # TODO: enforce caller to provide config_db explicitly and remove its default value
        if not config_db:
            config_db = ConfigDBConnector(use_unix_socket_path=not use_tcp)
            config_db.connect()

        metadata = config_db.get_table('DEVICE_METADATA')

        if 'localhost' in metadata and field in metadata['localhost']:
            return metadata['localhost'][field]
    except Exception:
        pass

    return None


def get_hostname(use_tcp=True):
    return get_localhost_info('hostname', use_tcp=use_tcp)


def get_machine_info():
    """
    Retreives data from the machine configuration file

    Returns:
        A dictionary containing the key/value pairs as found in the machine
        configuration file
    """
    if not os.path.isfile(MACHINE_CONF_PATH):
        return None

    machine_vars = {}
    with open(MACHINE_CONF_PATH) as machine_conf_file:
        for line in machine_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
                continue
            machine_vars[tokens[0]] = tokens[1].strip()

    return machine_vars

def get_platform(*, use_tcp=True, **kwargs):
    """
    Retrieve the device's platform identifier

    Args:
        use_tcp: use TCP for CONFIG_DB reads. Set to False for the local Unix socket.
        config_db: a connected ConfigDBConector object.
            If explicit None provided, this function will not read ConfigDB. This is useful before SonicDBConfig initializing.
            If not provided, this function may implicitly ready ConfigDB.
            Otherwise, this function will use it to read ConfigDB

    Returns:
        A string containing the device's platform identifier
    """

    # If we are running in a virtual switch Docker container, the environment
    # variable 'PLATFORM' will be defined and will contain the platform
    # identifier.
    platform_env = os.getenv("PLATFORM")
    if platform_env:
        return platform_env

    # If 'PLATFORM' env variable is not defined, we try to read the platform
    # identifier from machine.conf. This is critical for sonic-config-engine,
    # because it is responsible for populating this value in Config DB.
    machine_info = get_machine_info()
    if machine_info:
        if 'onie_platform' in machine_info:
            return machine_info['onie_platform']
        elif 'aboot_platform' in machine_info:
            return machine_info['aboot_platform']

    # If we fail to read from machine.conf, we may be running inside a Docker
    # container in SONiC, where the /host directory is not mounted. In this
    # case the value should already be populated in Config DB so we finally
    # try reading it from there.
    if 'config_db' in kwargs:
        config_db = kwargs['config_db']
        if config_db is None:
            return None
    else:
        config_db = None
    return get_localhost_info('platform', config_db=config_db, use_tcp=use_tcp)


def get_hwsku(*, use_tcp=True):
    """
    Retrieve the device's hardware SKU identifier

    Args:
        use_tcp: use TCP for CONFIG_DB reads. Set to False for the local Unix socket.

    Returns:
        A string containing the device's hardware SKU identifier
    """
    global hwsku_info

    # Cache the first valid answer so callers stop opening a CONFIG_DB connection on
    # every call. A falsy result means the lookup failed, so it is deliberately not
    # cached and the next call retries.
    #
    # Changing the HwSKU needs a config reload, which restarts everything under
    # sonic.target, so containerized callers always see the new value. Host daemons
    # outside that target (system-health, for one) are not restarted and keep the
    # cached value until they are.
    #
    # The slot is unsynchronized on purpose: racing threads may both perform the
    # read, but they store the same value, so the interleaving does not matter.
    if not hwsku_info:
        hwsku_info = get_localhost_info('hwsku', use_tcp=use_tcp)

    return hwsku_info


def get_platform_and_hwsku():
    """
    Convenience function which retrieves both the device's platform identifier
    and hardware SKU identifier

    Returns:
        A tuple of two strings, the first containing the device's
        platform identifier, the second containing the device's
        hardware SKU identifier
    """
    platform = get_platform()
    hwsku = get_hwsku()

    return (platform, hwsku)


def get_platform_json_data():
    """
    Retrieve the data from platform.json file

    Returns:
        A dictionary containing the key/value pairs as found in the platform.json file
    """
    platform = get_platform()
    if not platform:
        return None

    try:
        platform_path = get_path_to_platform_dir()
    except OSError:
        return None

    if not platform_path:
        return None

    platform_json = os.path.join(platform_path, PLATFORM_JSON_FILE)
    if not os.path.isfile(platform_json):
        return None

    try:
        with open(platform_json, 'r') as f:
            platform_data = json.loads(f.read())
            return platform_data
    except (json.JSONDecodeError, IOError, TypeError, ValueError):
        # Handle any file reading and JSON parsing errors
        return None


def get_cpo_data() -> Optional[dict]:
    """
    Retrieve the data from the cpo.json file in the platform directory.

    Lane fields are normalized from comma-separated strings ("41,42") into
    lists of ints ([41, 42]); all other fields, including vendor-specific
    ones, are returned verbatim. None is returned if the file does not exist
    or cannot be parsed.
    """
    if not get_platform():
        return None

    try:
        cpo_file = os.path.join(get_path_to_platform_dir(), CPO_FILE)
    except OSError:
        return None

    if not os.path.isfile(cpo_file):
        return None

    try:
        with open(cpo_file, 'r') as f:
            cpo_data = json.loads(f.read())
    except (json.JSONDecodeError, IOError, TypeError, ValueError):
        # Handle any file reading and JSON parsing errors
        return None

    _normalize_cpo_data(cpo_data)
    return cpo_data


def _parse_lane_string(lane_string: str) -> List[int]:
    """'41,42,43' -> [41, 42, 43]; tolerates spaces and a trailing comma."""
    return [int(tok) for tok in lane_string.split(',') if tok.strip() != '']


def _normalize_cpo_data(cpo_data: dict) -> None:
    """
    In-place normalization of the known lane fields from comma-separated
    strings to lists of ints. All other fields (vendor-specific included) are
    left untouched.

    Example input:
        {
            "devices": {
                "OE1": {
                    "device_type": "optical_engine",
                    "asic_lanes": "41,42,43,44",
                    "i2c_path": "/sys/bus/i2c/devices/32-0050"
                },
                "ELS1": {
                    "device_type": "external_laser_source",
                    "laser_to_asic_lane_mapping": {
                        "1": "41,42",
                        "2": "43,44"
                    }
                }
            }
        }

    After _normalize_cpo_data(...) the same dict becomes:
        {
            "devices": {
                "OE1": {
                    "device_type": "optical_engine",
                    "asic_lanes": [41, 42, 43, 44],
                    "i2c_path": "/sys/bus/i2c/devices/32-0050"
                },
                "ELS1": {
                    "device_type": "external_laser_source",
                    "laser_to_asic_lane_mapping": {
                        1: [41, 42],
                        2: [43, 44]
                    }
                }
            }
        }
    """
    for device in cpo_data.get('devices', {}).values():
        device_type = device['device_type']
        if device_type == 'optical_engine':
            device['asic_lanes'] = _parse_lane_string(device['asic_lanes'])
        elif device_type == 'external_laser_source':
            device['laser_to_asic_lane_mapping'] = {
                int(laser): _parse_lane_string(lanes)
                for laser, lanes in device['laser_to_asic_lane_mapping'].items()
            }
        else:
            raise ValueError(f'Unrecognized device_type: {device_type}')


def get_asic_conf_file_path():
    """
    Retrieves the path to the ASIC configuration file on the device

    Returns:
        A string containing the path to the ASIC configuration file on success,
        None on failure
    """
    def asic_conf_path_candidates():
        yield os.path.join(CONTAINER_PLATFORM_PATH, ASIC_CONF_FILENAME)

        # Note: this function is critical for is_multi_asic() and SonicDBConfig initializing
        #   No explicit reading ConfigDB
        platform = get_platform(config_db=None)
        if platform:
            yield os.path.join(HOST_DEVICE_PATH, platform, ASIC_CONF_FILENAME)

    for asic_conf_file_path in asic_conf_path_candidates():
        if os.path.isfile(asic_conf_file_path):
            return asic_conf_file_path

    return None


def _get_platform_from_metadata(localhost_metadata):
    """Keep local platform precedence and reuse supplied metadata for the DB fallback."""
    if localhost_metadata is None:
        return get_platform()
    return get_platform(config_db=None) or localhost_metadata.get('platform')


def get_platform_env_conf_file_path(localhost_metadata=None):
    """
    Retrieves the path to the PLATFORM ENV configuration file on the device

    Args:
        localhost_metadata: optional localhost snapshot, used instead of reading CONFIG_DB.

    Returns:
        A string containing the path to the PLATFORM ENV configuration file on success,
        None on failure
    """
    platform_env_conf_path_candidates = []

    platform_env_conf_path_candidates.append(os.path.join(CONTAINER_PLATFORM_PATH, PLATFORM_ENV_CONF_FILENAME))

    platform = _get_platform_from_metadata(localhost_metadata)
    if platform:
        platform_env_conf_path_candidates.append(os.path.join(HOST_DEVICE_PATH, platform, PLATFORM_ENV_CONF_FILENAME))

    for platform_env_conf_file_path in platform_env_conf_path_candidates:
        if os.path.isfile(platform_env_conf_file_path):
            return platform_env_conf_file_path

    return None


def get_chassis_db_conf_file_path(localhost_metadata=None):
    """
    Retrieves the path to the Chassis DB configuration file on the device

    Args:
        localhost_metadata: optional localhost snapshot, used instead of reading CONFIG_DB.

    Returns:
        A string containing the path to the Chassis DB configuration file on success,
        None on failure
    """
    chassis_db_conf_path_candidates = []

    chassis_db_conf_path_candidates.append(os.path.join(CONTAINER_PLATFORM_PATH, CHASSIS_DB_CONF_FILENAME))

    platform = _get_platform_from_metadata(localhost_metadata)
    if platform:
        chassis_db_conf_path_candidates.append(os.path.join(HOST_DEVICE_PATH, platform, CHASSIS_DB_CONF_FILENAME))

    for chassis_db_conf_file_path in chassis_db_conf_path_candidates:
        if os.path.isfile(chassis_db_conf_file_path):
            return chassis_db_conf_file_path

    return None


def get_path_to_platform_dir(*, use_tcp=True):
    """
    Retreives the paths to the device's platform directory

    Args:
        use_tcp: use TCP for CONFIG_DB reads. Set to False for the local Unix socket.

    Returns:
        A string containing the path to the platform directory of the device
    """
    # Get platform
    platform = get_platform(use_tcp=use_tcp)

    # Determine whether we're running in a container or on the host
    platform_path_host = os.path.join(HOST_DEVICE_PATH, platform)

    if os.path.isdir(CONTAINER_PLATFORM_PATH):
        platform_path = CONTAINER_PLATFORM_PATH
    elif os.path.isdir(platform_path_host):
        platform_path = platform_path_host
    else:
        raise OSError("Failed to locate platform directory")

    return platform_path


def get_path_to_hwsku_dir():
    """
    Retreives the path to the device's hardware SKU data directory

    Returns:
        A string, containing the path to the hardware SKU directory of the device
    """

    # Get Platform path first
    platform_path = get_path_to_platform_dir()

    # Get hwsku
    hwsku = get_hwsku()

    hwsku_path = os.path.join(platform_path, hwsku)

    return hwsku_path


def get_path_to_fabric_monitor_config_file(hwsku=None, asic=None):
    """
    Retrieves the path to the device's fabric monitor configuration file

    Args:
        hwsku: a string, it is allowed to be passed in args because when loading the
              initial configuration on the device, the HwSKU is not yet present in ConfigDB.
        asic: a string , asic argument should be passed on multi-ASIC devices only,
              it should be omitted on single-ASIC platforms.

    Returns:
        A string containing the path the the device's fabric monitor configuration file
    """

    """
    This platform check is performed to make sure we return a None
    in case of unit-tests within sonic-cfggen where platform is not expected to be
    present because tests are not run on actual Hardware/Container.
    TODO: refactor sonic-cfggen such that we can remove this check
    """

    platform = get_platform()
    if not platform:
        return None

    if hwsku:
        try:
           platform_path = get_path_to_platform_dir()
        except OSError:
           return None
        hwsku_path = os.path.join(platform_path, hwsku)
    else:
        (platform_path, hwsku_path) = get_paths_to_platform_and_hwsku_dirs()

    fabric_monitor_config_candidates = []

    # Check for 'hwsku.json' file presence first
    hwsku_json_file = os.path.join(hwsku_path, HWSKU_JSON_FILE)

    # Check for 'fabric_monitor_config.json' file presence
    fabric_monitor_config_candidates.append(os.path.join(hwsku_path, FABRIC_MONITOR_CONFIG_FILE))

    for candidate in fabric_monitor_config_candidates:
        if os.path.isfile(candidate):
            return candidate

    return None


def get_path_to_fabric_port_config_file(hwsku=None, asic=None):
    """
    Retrieves the path to the device's fabric port configuration file

    Args:
        hwsku: a string, it is allowed to be passed in args because when loading the
              initial configuration on the device, the HwSKU is not yet present in ConfigDB.
        asic: a string , asic argument should be passed on multi-ASIC devices only,
              it should be omitted on single-ASIC platforms.

    Returns:
        A string containing the path the the device's fabric port configuration file
    """

    """
    This platform check is performed to make sure we return a None
    in case of unit-tests within sonic-cfggen where platform is not expected to be
    present because tests are not run on actual Hardware/Container.
    TODO: refactor sonic-cfggen such that we can remove this check
    """

    platform = get_platform()
    if not platform:
        return None

    if hwsku:
        try:
           platform_path = get_path_to_platform_dir()
        except OSError:
           return None
        hwsku_path = os.path.join(platform_path, hwsku)
    else:
        (platform_path, hwsku_path) = get_paths_to_platform_and_hwsku_dirs()

    fabric_port_config_candidates = []

    # Check for 'hwsku.json' file presence first
    hwsku_json_file = os.path.join(hwsku_path, HWSKU_JSON_FILE)

    # if 'hwsku.json' file is available, Check for 'platform.json' file presence,
    # if 'platform.json' is available, APPEND it. Otherwise, SKIP it.

    # Check for 'fabric_port_config.ini' file presence in a few locations
    if asic:
        # Check if there is a file that is specific for the asic.
        fabric_port_config_candidates.append(os.path.join(hwsku_path, asic, FABRIC_PORT_CONFIG_FILE))
        # Check if there is a file for the hardware type.
        fabric_port_config_candidates.append(os.path.join(hwsku_path, FABRIC_PORT_CONFIG_FILE))
    else:
        fabric_port_config_candidates.append(os.path.join(hwsku_path, FABRIC_PORT_CONFIG_FILE))

    for candidate in fabric_port_config_candidates:
        if os.path.isfile(candidate):
            return candidate

    return None


def get_paths_to_platform_and_hwsku_dirs(*, use_tcp=True):
    """
    Retreives the paths to the device's platform and hardware SKU data
    directories

    Args:
        use_tcp: use TCP for CONFIG_DB reads. Set to False for the local Unix socket.

    Returns:
        A tuple of two strings, the first containing the path to the platform
        directory of the device, the second containing the path to the hardware
        SKU directory of the device
    """

    # Get Platform path first
    platform_path = get_path_to_platform_dir(use_tcp=use_tcp)

    # Get hwsku
    hwsku = get_hwsku(use_tcp=use_tcp)

    hwsku_path = os.path.join(platform_path, hwsku)

    return (platform_path, hwsku_path)


def get_path_to_port_config_file(hwsku=None, asic=None, *, use_tcp=True):
    """
    Retrieves the path to the device's port configuration file

    Args:
        hwsku: a string, it is allowed to be passed in args because when loading the
              initial configuration on the device, the HwSKU is not yet present in ConfigDB.
        asic: a string , asic argument should be passed on multi-ASIC devices only,
              it should be omitted on single-ASIC platforms.
        use_tcp: use TCP for CONFIG_DB reads. Set to False for the local Unix socket.

    Returns:
        A string containing the path the the device's port configuration file
    """

    """
    This platform check is performed to make sure we return a None
    in case of unit-tests within sonic-cfggen where platform is not expected to be
    present because tests are not run on actual Hardware/Container.
    TODO: refactor sonic-cfggen such that we can remove this check
    """

    platform = get_platform(use_tcp=use_tcp)
    if not platform:
        return None

    if hwsku:
        platform_path = get_path_to_platform_dir(use_tcp=use_tcp)
        hwsku_path = os.path.join(platform_path, hwsku)
    else:
        (platform_path, hwsku_path) = get_paths_to_platform_and_hwsku_dirs(use_tcp=use_tcp)

    port_config_candidates = []

    # Check for 'hwsku.json' file presence first
    hwsku_json_file = os.path.join(hwsku_path, HWSKU_JSON_FILE)
    if asic:
        asic_hwsku_json_file = os.path.join(hwsku_path, asic, HWSKU_JSON_FILE)
        if os.path.isfile(asic_hwsku_json_file):
            hwsku_json_file = asic_hwsku_json_file

    # if 'hwsku.json' file is available, Check for 'platform.json' file presence,
    # if 'platform.json' is available, APPEND it. Otherwise, SKIP it.

    """
    This length check for interfaces in platform.json is performed to make sure
    the cfggen does not fail if port configuration information is not present
    TODO: once platform.json has all the necessary port config information
          remove this check
    """

    if os.path.isfile(hwsku_json_file):
        if os.path.isfile(os.path.join(platform_path, PLATFORM_JSON_FILE)):
            json_file = os.path.join(platform_path, PLATFORM_JSON_FILE)
            platform_data = json.loads(open(json_file).read())
            interfaces = platform_data.get('interfaces', None)
            if interfaces is not None and len(interfaces) > 0:
                port_config_candidates.append(os.path.join(platform_path, PLATFORM_JSON_FILE))

    # Check for 'port_config.ini' file presence in a few locations
    if asic:
        port_config_candidates.append(os.path.join(hwsku_path, asic, PORT_CONFIG_FILE))
    else:
        port_config_candidates.append(os.path.join(hwsku_path, PORT_CONFIG_FILE))

    for candidate in port_config_candidates:
        if os.path.isfile(candidate):
            return candidate

    return None

def get_path_to_system_port_config_file(hwsku=None, asic=None):
    """
    Retrieves the path to the device's port configuration file that has system port info
    Args:
        hwsku: a string, it is allowed to be passed in args because when loading the
              initial configuration on the device, the HwSKU is not yet present in ConfigDB.
        asic: a string , asic argument should be passed on multi-ASIC devices only,
              it should be omitted on single-ASIC platforms.
    Returns:
        A string containing the path the the device's system port configuration file
    """

    """
    This platform check is performed to make sure we return a None
    in case of unit-tests within sonic-cfggen where platform is not expected to be
    present because tests are not run on actual Hardware/Container.
    TODO: refactor sonic-cfggen such that we can remove this check
    """

    platform = get_platform()
    if not platform:
        return None

    if hwsku:
        platform_path = get_path_to_platform_dir()
        hwsku_path = os.path.join(platform_path, hwsku)
    else:
        (_, hwsku_path) = get_paths_to_platform_and_hwsku_dirs()

    # Check for 'port_config.ini' file presence
    port_configs = None
    if asic:
       port_configs = os.path.join(hwsku_path, asic, PORT_CONFIG_FILE)
    else:
        port_configs = os.path.join(hwsku_path, PORT_CONFIG_FILE)

    if not os.path.isfile(port_configs):
        port_configs = None

    return port_configs

def get_sonic_version_info():
    if not os.path.isfile(SONIC_VERSION_YAML_PATH):
        return None

    global sonic_ver_info
    if sonic_ver_info:
        return sonic_ver_info

    import yaml  # lazy: keep yaml (~3.2MB) off the module import surface
    with open(SONIC_VERSION_YAML_PATH) as stream:
        if yaml.__version__ >= "5.1":
            sonic_ver_info = yaml.full_load(stream)
        else:
            sonic_ver_info = yaml.safe_load(stream)

    return sonic_ver_info

def get_sonic_version_file():
    if not os.path.isfile(SONIC_VERSION_YAML_PATH):
        return None

    return SONIC_VERSION_YAML_PATH


# Get hardware information
def get_platform_info(config_db=None, use_tcp=True):
    """
    Get hardware information. Cache complete results for the default host lookup.
    """
    global hw_info_dict

    use_host_cache = config_db is None
    if use_host_cache and hw_info_dict:
        return hw_info_dict

    from .multi_asic import get_asic_presence_list

    version_info = get_sonic_version_info()

    hw_info = {}
    if use_host_cache:
        hw_info['platform'] = get_platform(config_db=None)
        hw_info['hwsku'] = hwsku_info
    else:
        hw_info['platform'] = get_platform()
        hw_info['hwsku'] = get_hwsku()
    if version_info:
        hw_info['asic_type'] = version_info.get('asic_type')
    try:
        hw_info['asic_count'] = len(get_asic_presence_list())
    except:
        hw_info['asic_count'] = 'N/A'

    try:
        # TODO: enforce caller to provide config_db explicitly and remove its default value
        if use_host_cache:
            config_db = ConfigDBConnector(use_unix_socket_path=not use_tcp)
            config_db.connect()

        metadata = config_db.get_table('DEVICE_METADATA')["localhost"]
        if use_host_cache:
            if not hw_info['platform']:
                hw_info['platform'] = metadata.get('platform')
            hw_info['hwsku'] = metadata.get('hwsku') or hw_info['hwsku']
        switch_type = metadata.get('switch_type')
        if switch_type:
            hw_info['switch_type'] = switch_type
        if use_host_cache and hw_info['platform'] and hw_info['hwsku']:
            hw_info_dict = hw_info
    except Exception:
        pass

    return hw_info


def get_chassis_info(use_tcp=True):
    """
    This function is used to get the Chassis serial / model / rev number
    """

    chassis_info_dict = {}

    try:
        # Init statedb connection
        db = SonicV2Connector(use_unix_socket_path=not use_tcp)
        db.connect(db.STATE_DB)
        table = CHASSIS_INFO_TABLE.format(1)

        chassis_info_dict['serial'] = db.get(db.STATE_DB, table, CHASSIS_INFO_SERIAL_FIELD)
        chassis_info_dict['model'] = db.get(db.STATE_DB, table, CHASSIS_INFO_MODEL_FIELD)
        chassis_info_dict['revision'] = db.get(db.STATE_DB, table, CHASSIS_INFO_REV_FIELD)
        chassis_info_dict['switch_host_serial'] = db.get(db.STATE_DB, table, CHASSIS_INFO_SWITCH_HOST_SERIAL_FIELD)
    except Exception:
        pass

    return chassis_info_dict


def is_yang_config_validation_enabled(config_db):
    return get_localhost_info('yang_config_validation', config_db) == 'enable'

#
# Multi-NPU functionality
#

def get_num_npus():
    asic_conf_file_path = get_asic_conf_file_path()
    if asic_conf_file_path is None:
        return 1
    with open(asic_conf_file_path) as asic_conf_file:
        for line in asic_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
               continue
            if tokens[0].lower() == 'num_asic':
                num_npus = tokens[1].strip()
        return int(num_npus)


def is_multi_npu():
    num_npus = get_num_npus()
    return (num_npus > 1)


def is_chassis_config_absent(localhost_metadata=None):
    chassis_db_conf_file_path = get_chassis_db_conf_file_path(localhost_metadata)
    if chassis_db_conf_file_path is None:
        return True

    return False


def _get_chassis_metadata_field(field, localhost_metadata):
    if localhost_metadata is None:
        return get_localhost_info(field)
    return localhost_metadata.get(field)


def is_voq_chassis(localhost_metadata=None):
    switch_type = _get_chassis_metadata_field('switch_type', localhost_metadata)
    single_voq = is_chassis_config_absent(localhost_metadata)

    return bool(switch_type and (switch_type == 'voq' or switch_type == 'fabric') and not single_voq)


def is_packet_chassis(localhost_metadata=None):
    switch_type = _get_chassis_metadata_field('switch_type', localhost_metadata)
    return True if switch_type and switch_type == 'chassis-packet' else False


def is_disaggregated_chassis(localhost_metadata=None):
    platform_env_conf_file_path = get_platform_env_conf_file_path(localhost_metadata)
    if platform_env_conf_file_path is None:
        return False
    with open(platform_env_conf_file_path) as platform_env_conf_file:
        for line in platform_env_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
               continue
            if tokens[0] == 'disaggregated_chassis':
                val = tokens[1].strip()
                if val == '1':
                    return True
        return False


def is_virtual_chassis(localhost_metadata=None):
    switch_type = _get_chassis_metadata_field('switch_type', localhost_metadata)
    asic_type = (get_sonic_version_info() or {}).get('asic_type')
    # A single-asic "pizza box" VOQ vlab has switch_type=voq but no chassis_db
    # config (chassisdb.conf absent), so it is not a virtual chassis.
    single_asic = is_chassis_config_absent(localhost_metadata)
    if asic_type == "vs" and switch_type in ["dummy-sup", "voq", "chassis-packet"]  and not single_asic:
        return True
    else:
        return False


def _get_localhost_metadata(use_tcp=True):
    """Read localhost metadata once; return None on a missing entry or failure."""
    try:
        config_db = ConfigDBConnector(use_unix_socket_path=not use_tcp)
        config_db.connect()
        return config_db.get_table('DEVICE_METADATA').get('localhost')
    except Exception:
        return None


def clear_is_chassis_cache():
    """Forget the cached result so the next lookup reads CONFIG_DB again."""
    global is_chassis_info
    is_chassis_info = None


def is_chassis(localhost_metadata=None):
    """Return chassis status, caching complete lookups without supplied metadata.

    Supplied metadata bypasses the cache and does not update it. Tests patching
    chassis helpers must call clear_is_chassis_cache() before and after each scenario.
    Caching requires both a device type and a resolved platform.
    """
    global is_chassis_info

    use_cache = localhost_metadata is None
    if use_cache and is_chassis_info is not None:
        return is_chassis_info

    if localhost_metadata is None:
        localhost_metadata = _get_localhost_metadata() or {}

    device_type = localhost_metadata.get('type')
    if device_type == 'SpineRouter':
        result = True
    else:
        result = bool((is_voq_chassis(localhost_metadata) and not is_disaggregated_chassis(localhost_metadata))
                      or is_packet_chassis(localhost_metadata)
                      or is_virtual_chassis(localhost_metadata))

    # An unresolved platform can hide host-device chassis files; retry instead of caching.
    if use_cache and device_type and _get_platform_from_metadata(localhost_metadata):
        is_chassis_info = result
    return result


def is_smartswitch():
    # Get platform
    platform = get_platform()
    if not platform:
        return False

    # Retrieve platform.json data
    platform_data = get_platform_json_data()
    if platform_data:
        return "DPUS" in platform_data

    return False


def is_dpu():
    # Get platform
    platform = get_platform()
    if not platform:
        return False

    # Retrieve platform.json data
    platform_data = get_platform_json_data()
    if platform_data:
        return 'DPU' in platform_data

    return False


def is_platform_env_key_present(key):
    """Return True if <key>=1 is set in platform_env.conf, False otherwise."""
    platform_env_conf_file_path = get_platform_env_conf_file_path()
    if platform_env_conf_file_path is None:
        return False
    with open(platform_env_conf_file_path) as platform_env_conf_file:
        for line in platform_env_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
                continue
            if tokens[0].strip().lower() == key.strip().lower():
                return tokens[1].strip() == '1'
    return False


def is_switch_host():
    """Return True if this system is the Switch-Host (switch_host=1 in platform_env.conf)."""
    return is_platform_env_key_present('switch_host')


def is_switch_bmc():
    """Return True if this system is the Switch BMC (switch_bmc=1 in platform_env.conf)."""
    return is_platform_env_key_present('switch_bmc')



def is_supervisor():
    platform_env_conf_file_path = get_platform_env_conf_file_path()
    if platform_env_conf_file_path is None:
        return False
    with open(platform_env_conf_file_path) as platform_env_conf_file:
        for line in platform_env_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
               continue
            if tokens[0].lower() == 'supervisor':
                val = tokens[1].strip()
                if val == '1':
                    return True
        return False

# Check if this platform has macsec capability.
def is_macsec_supported():
    supported = 0
    platform_env_conf_file_path = get_platform_env_conf_file_path()

    # platform_env.conf file not present for platform
    if platform_env_conf_file_path is None:
        return supported

    # Else open the file check for keyword - generate system port config -
    with open(platform_env_conf_file_path) as platform_env_conf_file:
        for line in platform_env_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
               continue
            if tokens[0].lower() == 'macsec_enabled':
                supported = tokens[1].strip()
                break
    return int(supported)

# Check if this platform needs to generate voq configs.
def is_generate_voq():
    platform_env_conf_file_path = get_platform_env_conf_file_path()

    # platform_env.conf file not present for platform
    if platform_env_conf_file_path is None:
        return False

    # Else open the file check for keyword - macsec_enabled -
    with open(platform_env_conf_file_path) as platform_env_conf_file:
        for line in platform_env_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
               continue
            if tokens[0].lower() == 'generate_system_port_config':
                val = tokens[1].strip()
                if val == '1':
                    return True

    return False

# Get voq cofig data - number of cores
def get_num_asic_cores():
    platform_env_conf_file_path = get_platform_env_conf_file_path()

    num_cores = 0
    # platform_env.conf file not present for platform
    if platform_env_conf_file_path is None:
        return num_cores

    # Else open the file check for keyword - macsec_enabled -
    with open(platform_env_conf_file_path) as platform_env_conf_file:
        for line in platform_env_conf_file:
            tokens = line.split('=')
            if len(tokens) < 2:
               continue
            if tokens[0].lower() == 'num_cores':
                num_cores = int(tokens[1].strip())

    return num_cores
# Get the chassis_db_address from the file /etc/sonic/chassisdb_address
def get_chassis_db_address():
    chassis_db_address_file_path = "/etc/sonic/chassisdb_address"
    chassis_db_address = None

    # The file /etc/sonic/chassisdb_address is not present
    if not os.path.isfile(chassis_db_address_file_path):
        return chassis_db_address

    with open(chassis_db_address_file_path) as chassis_db_addr_conf:
        for line in chassis_db_addr_conf:
            tokens = line.split('=')
            if len(tokens) < 2:
                continue
            if tokens[0].lower() == 'chassis_db_address':
                chassis_db_address = tokens[1].strip()
                break

    return chassis_db_address


def get_smartswitch_midplane_ip():
    """Parse /usr/lib/systemd/network/bridge-midplane.network to get the NPU bridge-midplane IP.
    This file is deployed on both NPU and DPU sides of a smartswitch."""
    network_file = "/usr/lib/systemd/network/bridge-midplane.network"
    if not os.path.isfile(network_file):
        return None

    with open(network_file) as f:
        for line in f:
            tokens = line.split('=')
            if len(tokens) < 2:
                continue
            if tokens[0].strip().lower() == 'address':
                # Strip prefix length (e.g. "169.254.200.254/24" -> "169.254.200.254")
                return tokens[1].strip().split('/')[0]

    return None


def get_device_runtime_metadata(hwsku=None, localhost_metadata=None):
    chassis_options = {}
    if localhost_metadata is not None:
        chassis_options['localhost_metadata'] = localhost_metadata
        hwsku = hwsku or localhost_metadata.get('hwsku')

    chassis_metadata = {}
    if is_chassis(**chassis_options):
        chassis_metadata = {'CHASSIS_METADATA': {'module_type' : 'supervisor' if is_supervisor() else 'linecard',
                                                'chassis_type': 'voq' if is_voq_chassis(**chassis_options) else 'packet'}}

    has_ports = False
    if hwsku or localhost_metadata is None:
        has_ports = bool(get_path_to_port_config_file(hwsku=hwsku, asic="0" if is_multi_npu() else None))
    port_metadata = {'ETHERNET_PORTS_PRESENT': has_ports}
    macsec_support_metadata = {'MACSEC_SUPPORTED': True if is_macsec_supported() else False}
    runtime_metadata = {}
    runtime_metadata.update(chassis_metadata)
    runtime_metadata.update(port_metadata)
    runtime_metadata.update(macsec_support_metadata)
    return {'DEVICE_RUNTIME_METADATA': runtime_metadata }


def get_npu_id_from_name(npu_name):
    if npu_name.startswith(NPU_NAME_PREFIX):
        return npu_name[len(NPU_NAME_PREFIX):]
    else:
        return None


def get_namespaces():
    """
    In a multi NPU platform, each NPU is in a Linux Namespace.
    This method returns list of all the Namespace present on the device
    """
    from natsort import natsorted  # lazy: keep this ~4.2MB dependency off the module import surface
    ns_list = []
    for path in glob.glob(NAMESPACE_PATH_GLOB):
        ns = os.path.basename(path)
        ns_list.append(ns)
    return natsorted(ns_list)


def get_all_namespaces(config_db=None):
    """
    In case of Multi-Asic platform, Each ASIC will have a linux network namespace created.
    So we loop through the databases in different namespaces and depending on the sub_role
    decide whether this is a front end ASIC/namespace or a back end one.
    """
    front_ns = []
    back_ns = []
    num_npus = get_num_npus()

    if is_multi_npu():
        for npu in range(num_npus):
            namespace = "{}{}".format(NPU_NAME_PREFIX, npu)
            # TODO: enforce caller to provide config_db explicitly and remove its default value
            if not config_db:
                config_db = ConfigDBConnector(use_unix_socket_path=True, namespace=namespace)
                config_db.connect()

            metadata = config_db.get_table('DEVICE_METADATA')
            if metadata['localhost']['sub_role'] == FRONTEND_ASIC_SUB_ROLE:
                front_ns.append(namespace)
            elif metadata['localhost']['sub_role'] == BACKEND_ASIC_SUB_ROLE:
                back_ns.append(namespace)

    return {'front_ns':front_ns, 'back_ns':back_ns}


def _valid_mac_address(mac):
    return bool(re.match("^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$", mac))


def run_command(cmd):
    proc = subprocess.Popen(cmd, universal_newlines=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    (out, err) = proc.communicate()
    return (out, err)


def run_command_pipe(cmd0, cmd1, cmd2):
    exitcodes, out = getstatusoutput_noshell_pipe(cmd0, cmd1, cmd2)
    if exitcodes == [0, 0, 0]:
        err = None
    else:
        err = out
    return (out, err)

def _modify_mac_for_asic(mac, namespace=None):
    if namespace is None:
        return mac
    if namespace in get_namespaces():
        asic_id = namespace[-1]
        mac = mac[:-1] + asic_id
    return mac

def generate_mac_for_vs(hostname, namespace):
    mac = None
    if hostname is None:
        # return random mac address randomize each byte of mac address b/w 0-255
        mac = "22:%02x:%02x:%02x:%02x:%02x" % (random.randint(0, 255), random.randint(0, 255), random.randint(0, 255), random.randint(0, 255), random.randint(0, 255))
    else:
        # Calculate the SHA-256 hash of the UTF-8 encoded hostname
        hash_value = hashlib.sha256(hostname.encode('utf-8')).digest()

        # Extract the last 6 bytes (48 bits) from the hash value
        mac_bytes = hash_value[-6:]
        # Set the first octet to 02 to indicate a locally administered MAC address
        mac_bytes = bytearray([0x22, mac_bytes[1], mac_bytes[2], mac_bytes[3], mac_bytes[4], mac_bytes[5]])
        # Format the MAC address with colons
        mac = ':'.join('{:02x}'.format(byte) for byte in mac_bytes)

    return _modify_mac_for_asic(mac, namespace)

def get_system_mac(namespace=None, hostname=None):
    hw_mac_entry_outputs = []
    syseeprom_cmd = ["sudo", "decode-syseeprom", "-m"]
    iplink_cmd0 = ["ip", 'link', 'show', 'eth0']
    iplink_cmd1 = ['grep', 'ether']
    iplink_cmd2 = ['awk', '{print $2}']
    version_info = get_sonic_version_info()
    platform = get_platform()

    if platform == VS_PLATFORM:
        return generate_mac_for_vs(hostname, namespace)

    if (version_info['asic_type'] in ['mellanox', 'nvidia-bluefield']):
        # With Mellanox ONIE release(2019.05-5.2.0012) and above
        # "onie_base_mac" was added to /host/machine.conf:
        # onie_base_mac=e4:1d:2d:44:5e:80
        # So we have another way to get the mac address besides decode syseeprom
        # By this can mitigate the dependency on the hw-management service
        base_mac_key = "onie_base_mac"
        machine_vars = get_machine_info()
        if machine_vars is not None and base_mac_key in machine_vars:
            mac = machine_vars[base_mac_key]
            mac = mac.strip()
            if _valid_mac_address(mac):
                return mac

        (mac, err) = run_command(syseeprom_cmd)
        hw_mac_entry_outputs.append((mac, err))
    elif (version_info['asic_type'] in ['marvell-prestera', 'nokia-vs', 'micas-vs']):
        # Try valid mac in eeprom, else fetch it from eth0
        machine_key = "onie_machine"
        machine_vars = get_machine_info()
        (mac, err) = run_command(syseeprom_cmd)
        hw_mac_entry_outputs.append((mac, err))
        if machine_vars is not None and machine_key in machine_vars:
            hwsku = machine_vars[machine_key]
            profile_file = HOST_DEVICE_PATH + '/' + platform + '/' + hwsku + '/profile.ini'
            if os.path.exists(profile_file):
                profile_cmd0 = ['cat', profile_file]
                profile_cmd1 = ['grep', 'switchMacAddress']
                profile_cmd2 = ['cut', '-f2', '-d', '=']
                (mac, err) = run_command_pipe(profile_cmd0, profile_cmd1, profile_cmd2)
                hw_mac_entry_outputs.append((mac, err))
        else:
            profile_cmd = ["false"]
            (mac, err) = run_command(profile_cmd)
            hw_mac_entry_outputs.append((mac, err))
        (mac, err) = run_command_pipe(iplink_cmd0, iplink_cmd1, iplink_cmd2)
        hw_mac_entry_outputs.append((mac, err))
    elif (version_info['asic_type'] in ('cisco-8000', 'cisco')):
        # Try to get valid MAC from profile.ini first, else fetch it from syseeprom or eth0
        if namespace is not None:
            profile_cmd0 = ['cat', HOST_DEVICE_PATH + '/' + platform + '/profile.ini']
            profile_cmd1 = ['grep', str(namespace)+'switchMacAddress']
            profile_cmd2 = ['cut', '-f2', '-d', '=']
            (mac, err) = run_command_pipe(profile_cmd0, profile_cmd1, profile_cmd2)
        else:
            profile_cmd = ["false"]
            (mac, err) = run_command(profile_cmd)
        hw_mac_entry_outputs.append((mac, err))
        (mac, err) = run_command_pipe(iplink_cmd0, iplink_cmd1, iplink_cmd2)
        hw_mac_entry_outputs.append((mac, err))
        mac_found = False
        for (mac, err) in hw_mac_entry_outputs:
            if err:
                continue
            mac = mac.strip()
            if _valid_mac_address(mac):
                mac_found = True
                break
        # If mac not found, fetch from syseeprom
        if not mac_found:
            hw_mac_entry_outputs = []
            (mac, err) = run_command(syseeprom_cmd)
            hw_mac_entry_outputs.append((mac, err))
    elif (version_info['asic_type'] == 'pensando'):
        iplink_cmd0 = ["ip", 'link', 'show', 'eth0-midplane']
        (mac, err) = run_command_pipe(iplink_cmd0, iplink_cmd1, iplink_cmd2)
        hw_mac_entry_outputs.append((mac, err))
    else:
        mac_address_cmd = ["cat", "/sys/class/net/eth0/address"]
        if namespace is not None:
            mac_address_cmd = ['sudo', 'ip', 'netns', 'exec', str(namespace)] + mac_address_cmd
        (mac, err) = run_command(mac_address_cmd)
        hw_mac_entry_outputs.append((mac, err))

    for (mac, err) in hw_mac_entry_outputs:
        if err:
            continue
        mac = mac.strip()
        if _valid_mac_address(mac):
            break

    if not _valid_mac_address(mac):
        return None

    # Align last byte of MAC if necessary
    if version_info and version_info['asic_type'] == 'centec':
        mac_tmp = mac.replace(':','')
        mac_tmp = "{:012x}".format(int(mac_tmp, 16) + 1)
        mac_tmp = re.sub("(.{2})", "\\1:", mac_tmp, 0, re.DOTALL)
        mac = mac_tmp[:-1]
    return mac.strip() if mac else None


def get_system_routing_stack():
    """
    Retrieves the routing stack being utilized on this device

    Returns:
        A string containing the name of the routing stack in use on the device
    """
    cmd0 = ['sudo', 'docker', 'ps']
    cmd1 = ['grep', 'bgp']
    cmd2 = ['awk', '{print$2}']
    cmd3 = ['cut', '-d', '-', '-f3']
    cmd4 = ['cut', '-d', ':', '-f1']

    try:
        _, result = getstatusoutput_noshell_pipe(cmd0, cmd1, cmd2, cmd3, cmd4)
    except OSError as e:
        raise OSError("Cannot detect routing stack")

    return result


# Check if System warm reboot or Container warm restart is enabled.
def is_warm_restart_enabled(container_name, use_tcp=True):
    state_db = SonicV2Connector(use_unix_socket_path=not use_tcp, host='127.0.0.1')
    state_db.connect(state_db.STATE_DB, False)

    TABLE_NAME_SEPARATOR = '|'
    prefix = 'WARM_RESTART_ENABLE_TABLE' + TABLE_NAME_SEPARATOR

    # Get the system warm reboot enable state
    _hash = '{}{}'.format(prefix, 'system')
    wr_system_state = state_db.get(state_db.STATE_DB, _hash, "enable")
    wr_enable_state = True if wr_system_state == "true" else False

    # Get the container warm reboot enable state
    _hash = '{}{}'.format(prefix, container_name)
    wr_container_state = state_db.get(state_db.STATE_DB, _hash, "enable")
    wr_enable_state |= True if wr_container_state == "true" else False

    state_db.close(state_db.STATE_DB)
    return wr_enable_state


def get_bmc_data():
    """
    Get BMC network configuration from /etc/sonic/bmc.json.

    This file is populated at boot by config-setup from either the
    platform-specific bmc.json or the image-wide template fallback.

    Returns:
        A dict with bmc_if_name, bmc_if_addr, bmc_addr and bmc_net_mask,
        or None if /etc/sonic/bmc.json is not found.
    """
    try:
        if os.path.exists(GLOBAL_BMC_DATA_FILE):
            with open(GLOBAL_BMC_DATA_FILE, "r") as f:
                return json.load(f)
        return None
    except Exception:
        return None


def get_bmc_address():
    """
    Return the IP address of the BMC.

    Reads 'bmc_addr' from bmc.json (/etc/sonic/bmc.json or platform bmc.json).
    Use this on a Switch-Host to connect to the BMC's Redis over TCP.

    Returns:
        IP address string, or None if bmc.json is unavailable.
    """
    bmc_data = get_bmc_data()
    if not bmc_data:
        return None
    return bmc_data.get('bmc_addr')


def get_bmc_os():
    """
    Return the BMC operating system used for Switch-Host communication.

    Reads 'os' from bmc_os.json in the hardware SKU directory. When the file
    is missing, unreadable or holds an invalid value, returns BMC_OS_DEFAULT (sonic).

    Returns:
        BMC_OS_OPENBMC or BMC_OS_SONIC.
    """
    try:
        bmc_os_file = os.path.join(get_path_to_hwsku_dir(), BMC_OS_FILE)
        with open(bmc_os_file, "r") as f:
            bmc_os = json.load(f).get('os')
        if bmc_os in _VALID_BMC_OS_VALUES:
            return bmc_os
    except Exception:
        pass
    return BMC_OS_DEFAULT


def get_switch_host_address():
    """
    Return the IP address of the switch-host's BMC interface.

    Reads 'bmc_if_addr' from bmc.json (/etc/sonic/bmc.json or platform bmc.json).
    Use this on a Switch-BMC to connect to the switch-host's Redis over TCP.

    Returns:
        IP address string, or None if bmc.json is unavailable.
    """
    bmc_data = get_bmc_data()
    if not bmc_data:
        return None
    return bmc_data.get('bmc_if_addr')


def get_bmc_build_config():
    """
    Get BMC build-time configuration
    
    Returns:
        A dictionary containing the BMC build configuration, or empty dict if not available
    """
    try:
        if os.path.exists(BMC_BUILD_CONFIG_FILE):
            with open(BMC_BUILD_CONFIG_FILE, "r") as f:
                return json.load(f)
        return None
    except Exception:
        return None


# Check if System fast reboot is enabled.
def is_fast_reboot_enabled():
    state_db = SonicV2Connector(host='127.0.0.1')
    state_db.connect(state_db.STATE_DB, False)

    TABLE_NAME_SEPARATOR = '|'
    prefix = 'FAST_RESTART_ENABLE_TABLE' + TABLE_NAME_SEPARATOR

    # Get the system warm reboot enable state
    _hash = '{}{}'.format(prefix, 'system')
    fb_system_state = state_db.get(state_db.STATE_DB, _hash, "enable")
    fb_enable_state = True if fb_system_state == "true" else False

    state_db.close(state_db.STATE_DB)
    return fb_enable_state


def is_frontend_port_present_in_host():
    if is_supervisor():
        return False
    if is_multi_npu():
        namespace_id = os.getenv("NAMESPACE_ID")
        if not namespace_id:
            return False
    return True


def get_dpu_info():
    """
    Retrieves the DPU information from platform.json file.

    Returns:
        A dictionary containing the DPU information.
    """

    platform = get_platform()
    if not platform:
        return {}

    # Retrieve platform.json data
    platform_data = get_platform_json_data()
    if not platform_data:
        return {}

    if "DPUS" in platform_data:
        return platform_data["DPUS"]
    elif 'DPU' in platform_data:
        return platform_data['DPU']
    else:
        return {}


def get_num_dpus():
    """
    Retrieves the number of DPUs from platform.json file.

    Returns:
        A integer to indicate the number of DPUs.
    """

    if is_dpu():
        return 0

    dpu_info = get_dpu_info()
    if dpu_info is not None and len(dpu_info) > 0:
        return len(dpu_info)

    return 0


def get_dpu_list():
    """
    Retrieves the list of DPUs from platform.json file.

    Returns:
        A list indicating the list of DPUs.
        For example, ['dpu0', 'dpu1', 'dpu2']
    """

    if is_dpu():
        return []

    dpu_info = get_dpu_info()
    if dpu_info is not None and len(dpu_info) > 0:
        return list(dpu_info)

    return []

def get_expected_asic_list_file_path():
    """
    Retrieves the path to the ASIC configuration file on the device

    Returns:
        A string containing the path to the ASIC configuration file on success,
        None on failure
    """
    def asic_list_path_candidates():
        yield os.path.join(CONTAINER_PLATFORM_PATH, EXPECTED_ASIC_LIST_FILENAME)

        # Note: this function is critical for is_multi_asic() and SonicDBConfig initializing
        #   No explicit reading ConfigDB
        platform = get_platform(config_db=None)
        if platform:
            yield os.path.join(HOST_DEVICE_PATH, platform, EXPECTED_ASIC_LIST_FILENAME)

    for asic_list_file_path in asic_list_path_candidates():
        if os.path.isfile(asic_list_file_path):
            return asic_list_file_path

    return None

def get_expected_asic_list():
    """
    @summary: This function returns list of asic IDs for all NPUs expected to be up on Supervisor
              based on fabric present. The list is read from EXPECTED_ASIC_LIST_FILENAME provided
              by platform.

    @return: List of asic ID integers
             e.g., [0, 1, 4, 5, 8, 9, 10, 11, 12, 13]
    """
    asic_list = []

    asic_list_file = get_expected_asic_list_file_path()
    if asic_list_file is None or not os.path.exists(asic_list_file):
        return asic_list

    import yaml  # lazy: keep yaml (~3.2MB) off the module import surface
    try:
        with open(asic_list_file) as file:
            asic_list = yaml.safe_load(file)

        # Ensure it's a list
        if not isinstance(asic_list, list):
            asic_list = []

    except (yaml.YAMLError, IOError, TypeError, ValueError):
        asic_list = []

    return asic_list
