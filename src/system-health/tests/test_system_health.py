"""
    Unit test cases for system health checker. The current test case contains:
        1. test_user_defined_checker mocks the output of a user defined checker and verify class UserDefinedChecker
        2. test_service_checker mocks the output of monit service and verify class ServiceChecker
        3. test_hardware_checker mocks the hardware status data in db and verify class HardwareChecker
        4. Mocks and tests the system ready status and verify class Sysmonitor
    And there are class that are not covered by unit test. These class will be covered by sonic-mgmt regression test.
        1. HealthDaemon
        2. HealthCheckerManager
        3. Config
"""
import copy
import json
import os
import stat
import subprocess
import sys
import importlib.util
import importlib.machinery
import pytest
from swsscommon import swsscommon

from mock import Mock, MagicMock, patch, call
from sonic_py_common import device_info, multi_asic

from .mock_connector import MockConnector, MockRedisTransactioner, MockRedisCommand

swsscommon.SonicV2Connector = MockConnector
swsscommon.RedisTransactioner = MockRedisTransactioner
swsscommon.RedisCommand = MockRedisCommand
swsscommon.RestartWaiter = MagicMock()

test_path = os.path.dirname(os.path.abspath(__file__))
gnmi_path = os.path.join(test_path, 'gnmi')
dhcp_relay_path = os.path.join(test_path, 'dhcp_relay')
modules_path = os.path.dirname(test_path)
scripts_path = os.path.join(modules_path, 'scripts')
sys.path.insert(0, modules_path)
sys.path.insert(0, scripts_path)
from health_checker import utils
from health_checker.config import Config, sanitize_optional_containers
from health_checker.hardware_checker import HardwareChecker
from health_checker.health_checker import HealthChecker
from health_checker.manager import HealthCheckerManager
from health_checker.service_checker import ServiceChecker
from health_checker.user_defined_checker import UserDefinedChecker
from health_checker.sysmonitor import Sysmonitor
from health_checker.sysmonitor import MonitorStateDbTask
from health_checker.sysmonitor import MonitorSystemBusTask
from health_checker import sysmonitor as sysmonitor_module

def load_source(modname, filename):
    loader = importlib.machinery.SourceFileLoader(modname, filename)
    spec = importlib.util.spec_from_file_location(modname, filename, loader=loader)
    module = importlib.util.module_from_spec(spec)
    # The module is always executed and not cached in sys.modules.
    # Uncomment the following line to cache the module.
    sys.modules[module.__name__] = module
    loader.exec_module(module)
    return module

load_source('healthd', os.path.join(scripts_path, 'healthd'))
from healthd import HealthDaemon

mock_supervisorctl_output = """
snmpd                       RUNNING   pid 67, uptime 1:03:56
snmp-subagent               EXITED    Oct 19 01:53 AM
"""

mock_dhcp_relay_supervisorctl_output = """
dhcp-relay:dhcprelayd        RUNNING   pid 100, uptime 1:00:00
dhcp-relay:dhcp6relay        RUNNING   pid 101, uptime 1:00:00
"""

mock_dhcp_relay_supervisorctl_output_dhcp6relay_down = """
dhcp-relay:dhcprelayd        RUNNING   pid 100, uptime 1:00:00
dhcp-relay:dhcp6relay        EXITED    Oct 19 01:53 AM
"""

mock_dhcp_relay_supervisorctl_output_no_group_members = """
rsyslogd                     RUNNING   pid 50, uptime 0:00:01
supervisor-proc-exit-listener RUNNING   pid 51, uptime 0:00:01
"""
device_info.get_platform = MagicMock(return_value='unittest')

device_runtime_metadata = {"DEVICE_RUNTIME_METADATA": {"ETHERNET_PORTS_PRESENT":True}}

def no_op(*args, **kwargs):
    pass  # This function does nothing


@pytest.fixture(autouse=True)
def temporary_critical_process_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(ServiceChecker, 'CRITICAL_PROCESS_CACHE', str(tmp_path / 'critical_process_cache'))


def setup():
    if os.path.exists(ServiceChecker.CRITICAL_PROCESS_CACHE):
        os.remove(ServiceChecker.CRITICAL_PROCESS_CACHE)


def test_service_checker_critical_process_cache_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ServiceChecker,
        'CRITICAL_PROCESS_CACHE',
        str(tmp_path / 'system-health' / 'critical_process_cache'))
    checker = ServiceChecker()
    checker.container_critical_processes = {'snmp': ['snmpd']}
    checker.need_save_cache = True
    checker.save_critical_process_cache()

    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'r') as f:
        cache = json.load(f)
    assert cache == {
        'version': ServiceChecker.CRITICAL_PROCESS_CACHE_VERSION,
        'container_critical_processes': {'snmp': ['snmpd']}
    }
    cache_dir = os.path.dirname(ServiceChecker.CRITICAL_PROCESS_CACHE)
    assert stat.S_IMODE(os.stat(cache_dir).st_mode) == 0o700

    loaded_checker = ServiceChecker()
    assert loaded_checker.container_critical_processes == {'snmp': ['snmpd']}


def test_service_checker_ignores_invalid_critical_process_cache():
    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'w') as f:
        f.write('not json')

    checker = ServiceChecker()
    assert checker.container_critical_processes == {}


def test_service_checker_ignores_unknown_critical_process_cache_version():
    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'w') as f:
        json.dump({'version': 2, 'container_critical_processes': {'snmp': ['snmpd']}}, f)

    checker = ServiceChecker()
    assert checker.container_critical_processes == {}


def test_service_checker_ignores_invalid_critical_process_cache_data():
    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'w') as f:
        json.dump({
            'version': ServiceChecker.CRITICAL_PROCESS_CACHE_VERSION,
            'container_critical_processes': {'snmp': 'snmpd'}
        }, f)

    checker = ServiceChecker()
    assert checker.container_critical_processes == {}


@patch('os.geteuid', return_value=0)
@patch('os.fstat')
def test_service_checker_ignores_cache_owned_by_another_user(mock_fstat, mock_geteuid):
    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'w') as f:
        json.dump({
            'version': ServiceChecker.CRITICAL_PROCESS_CACHE_VERSION,
            'container_critical_processes': {'snmp': ['snmpd']}
        }, f)
    mock_fstat.return_value.st_uid = 1000

    checker = ServiceChecker()

    assert checker.container_critical_processes == {}


def test_service_checker_preserves_existing_cache_when_replace_fails(monkeypatch, tmp_path):
    old_cache = {
        'version': ServiceChecker.CRITICAL_PROCESS_CACHE_VERSION,
        'container_critical_processes': {'snmp': ['snmpd']}
    }
    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'w') as f:
        json.dump(old_cache, f)
    files_before_save = set(tmp_path.iterdir())

    checker = ServiceChecker()
    checker.container_critical_processes = {'swss': ['orchagent']}
    checker.need_save_cache = True
    monkeypatch.setattr(os, 'replace', Mock(side_effect=OSError('replace failed')))

    checker.save_critical_process_cache()

    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'r') as f:
        assert json.load(f) == old_cache
    assert checker.need_save_cache is True
    assert set(tmp_path.iterdir()) == files_before_save


def test_service_checker_removes_stale_cache_when_empty():
    with open(ServiceChecker.CRITICAL_PROCESS_CACHE, 'w') as f:
        json.dump({
            'version': ServiceChecker.CRITICAL_PROCESS_CACHE_VERSION,
            'container_critical_processes': {'snmp': ['snmpd']}
        }, f)

    checker = ServiceChecker()
    checker.container_critical_processes = {}
    checker.need_save_cache = True
    checker.save_critical_process_cache()

    assert not os.path.exists(ServiceChecker.CRITICAL_PROCESS_CACHE)


def test_sanitize_optional_containers():
    assert sanitize_optional_containers(None) == {}
    assert sanitize_optional_containers(['docker-image']) == {}
    assert sanitize_optional_containers({
        'valid': 'docker-valid',
        'empty-image': '',
        'null-image': None,
        '': 'docker-empty-name',
    }) == {'valid': 'docker-valid'}


@patch('sonic_py_common.device_info.is_disaggregated_chassis', MagicMock(return_value=False))
@patch('sonic_py_common.device_info.is_supervisor', MagicMock(return_value=False))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('sonic_py_common.multi_asic.get_asic_presence_list', MagicMock(return_value=[]))
@patch('health_checker.service_checker.ServiceChecker.load_critical_process_cache', MagicMock())
@patch('health_checker.service_checker.check_docker_image')
def test_optional_containers(mock_check_docker_image):
    feature_table = {
        container_name: {'state': 'enabled'}
        for container_name in ('otel', 'hft', 'telemetry', 'missing', 'present', 'invalid', 'regular')
    }
    config = Config()
    config.optional_containers = {
        'missing': 'docker-missing',
        'present': 'docker-present',
        'invalid': None,
    }
    mock_check_docker_image.side_effect = lambda image_name: image_name == 'docker-present'

    checker = ServiceChecker()
    expected, _ = checker.get_expected_running_containers(feature_table, config)

    assert expected == {'present', 'invalid', 'regular'}
    assert mock_check_docker_image.call_args_list == [
        call('docker-sonic-otel'),
        call('docker-hft'),
        call('docker-sonic-telemetry'),
        call('docker-missing'),
        call('docker-present'),
    ]

    config.optional_containers = ['invalid']
    expected, _ = checker.get_expected_running_containers(
        {'configured': {'state': 'enabled'}},
        config
    )
    assert expected == {'configured'}


@patch('health_checker.utils.run_command')
def test_user_defined_checker(mock_run):
    mock_run.return_value = ''

    checker = UserDefinedChecker('')
    checker.check(None)
    assert checker._info[str(checker)][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    checker.reset()
    assert len(checker._info) == 0

    mock_run.return_value = '\n\n\n'
    checker.check(None)
    assert checker._info[str(checker)][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    valid_output = 'MyCategory\nDevice1:OK\nDevice2:Device2 is broken\n'
    mock_run.return_value = valid_output
    checker.check(None)
    assert checker.get_category() == 'MyCategory'
    assert 'Device1' in checker._info
    assert 'Device2' in checker._info
    assert checker._info['Device1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
    assert checker._info['Device2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=test_path))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_service_checker_single_asic(mock_config_db, mock_run, mock_docker_client):
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    mock_get_table.return_value = {
        'snmp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',

        }
    }
    mock_containers = MagicMock()
    mock_snmp_container = MagicMock()
    mock_snmp_container.name = 'snmp'
    mock_containers.list = MagicMock(return_value=[mock_snmp_container])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers

    mock_run.return_value = mock_supervisorctl_output

    checker = ServiceChecker()
    assert checker.get_category() == 'Services'
    config = Config()
    checker.check(config)
    assert 'snmp:snmpd' in checker._info
    assert checker._info['snmp:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'snmp:snmp-subagent' in checker._info
    assert checker._info['snmp:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    mock_get_table.return_value = {
        'new_service': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        },
        'snmp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',

        }
    }
    mock_ns_container = MagicMock()
    mock_ns_container.name = 'new_service'
    mock_containers.list = MagicMock(return_value=[mock_snmp_container, mock_ns_container])
    checker.check(config)
    assert 'new_service' in checker.container_critical_processes

    assert 'new_service:snmpd' in checker._info
    assert checker._info['new_service:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'new_service:snmp-subagent' in checker._info
    assert checker._info['new_service:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    mock_containers.list = MagicMock(return_value=[mock_snmp_container])
    checker.check(config)
    assert 'new_service' in checker._info
    assert checker._info['new_service'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    mock_containers.list = MagicMock(return_value=[mock_snmp_container, mock_ns_container])
    mock_run.return_value = None
    checker.check(config)
    assert 'new_service:snmpd' in checker._info
    assert checker._info['new_service:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'new_service:snmp-subagent' in checker._info
    assert checker._info['new_service:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    origin_container_critical_processes = copy.deepcopy(checker.container_critical_processes)
    checker.save_critical_process_cache()
    checker.load_critical_process_cache()
    assert origin_container_critical_processes == checker.container_critical_processes


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=dhcp_relay_path))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_service_checker_group_expansion(mock_config_db, mock_run, mock_docker_client):
    """Verify that group: entries in critical_processes are expanded to individual processes."""
    setup()
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    mock_get_table.return_value = {
        'dhcp_relay': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        }
    }
    mock_containers = MagicMock()
    mock_dhcp_relay_container = MagicMock()
    mock_dhcp_relay_container.name = 'dhcp_relay'
    mock_dhcp_relay_container.labels = {}
    mock_containers.list = MagicMock(return_value=[mock_dhcp_relay_container])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers

    # Both processes running: expect STATUS_OK for each
    mock_run.return_value = mock_dhcp_relay_supervisorctl_output
    checker = ServiceChecker()
    config = Config()
    checker.check(config)

    assert 'dhcp_relay:dhcp-relay:dhcprelayd' in checker._info
    assert checker._info['dhcp_relay:dhcp-relay:dhcprelayd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
    assert 'dhcp_relay:dhcp-relay:dhcp6relay' in checker._info
    assert checker._info['dhcp_relay:dhcp-relay:dhcp6relay'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    # dhcp6relay exits: expect STATUS_NOT_OK for it
    setup()
    mock_run.return_value = mock_dhcp_relay_supervisorctl_output_dhcp6relay_down
    checker = ServiceChecker()
    checker.check(config)

    assert 'dhcp_relay:dhcp-relay:dhcprelayd' in checker._info
    assert checker._info['dhcp_relay:dhcp-relay:dhcprelayd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
    assert 'dhcp_relay:dhcp-relay:dhcp6relay' in checker._info
    assert checker._info['dhcp_relay:dhcp-relay:dhcp6relay'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=dhcp_relay_path))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
def test_service_checker_group_expansion_retries_on_empty(mock_run, mock_docker_client):
    """If group expansion produces no members (e.g. supervisord still booting),
    fill_critical_process_by_container must not cache the empty result, so the
    next check cycle retries instead of latching the gap for the daemon lifetime."""
    setup()
    mock_containers = MagicMock()
    mock_dhcp_relay_container = MagicMock()
    mock_dhcp_relay_container.name = 'dhcp_relay'
    mock_dhcp_relay_container.labels = {}
    mock_containers.list = MagicMock(return_value=[mock_dhcp_relay_container])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers

    checker = ServiceChecker()

    # First fill: supervisorctl returns no group members (group still booting).
    mock_run.return_value = mock_dhcp_relay_supervisorctl_output_no_group_members
    checker.fill_critical_process_by_container('dhcp_relay')
    assert 'dhcp_relay' not in checker.container_critical_processes

    # docker exec failure (None) should also leave the container uncached.
    mock_run.return_value = None
    checker.fill_critical_process_by_container('dhcp_relay')
    assert 'dhcp_relay' not in checker.container_critical_processes

    # Subsequent fill once group members are up succeeds and caches all members.
    mock_run.return_value = mock_dhcp_relay_supervisorctl_output
    checker.fill_critical_process_by_container('dhcp_relay')
    assert checker.container_critical_processes['dhcp_relay'] == [
        'dhcp-relay:dhcprelayd',
        'dhcp-relay:dhcp6relay',
    ]


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=gnmi_path))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_service_checker_gnmi(mock_config_db, mock_run, mock_docker_client):
    setup()
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    mock_get_table.return_value = {
        'gnmi': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',

        }
    }
    mock_containers = MagicMock()
    mock_gnmi_container = MagicMock()
    mock_gnmi_container.name = 'gnmi'
    mock_containers.list = MagicMock(return_value=[mock_gnmi_container])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers

    mock_run.return_value = "gnmi-native                       RUNNING   pid 67, uptime 1:03:56"

    checker = ServiceChecker()
    assert checker.get_category() == 'Services'
    config = Config()
    checker.check(config)
    assert 'gnmi:gnmi-native' in checker._info
    assert checker._info['gnmi:gnmi-native'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=test_path))
@patch('health_checker.utils.run_command', MagicMock(return_value=mock_supervisorctl_output))
@patch('sonic_py_common.multi_asic.get_num_asics', MagicMock(return_value=3))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=True))
@patch('sonic_py_common.multi_asic.get_namespace_list', MagicMock(return_value=[str(x) for x in range(3)]))
@patch('sonic_py_common.multi_asic.get_current_namespace', MagicMock(return_value=''))
@patch('docker.DockerClient')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_service_checker_multi_asic(mock_config_db, mock_docker_client):
    mock_db_data = MagicMock()
    mock_db_data.get_table = MagicMock()
    mock_config_db.return_value = mock_db_data

    mock_db_data.get_table.return_value = {
        'snmp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'True',

        }
    }

    mock_containers = MagicMock()
    mock_snmp_container = MagicMock()
    mock_snmp_container.name = 'snmp'
    list_return_value = [mock_snmp_container]
    for i in range(3):
        mock_container = MagicMock()
        mock_container.name = 'snmp' + str(i)
        list_return_value.append(mock_container)

    mock_containers.list = MagicMock(return_value=list_return_value)
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers

    checker = ServiceChecker()

    config = Config()
    checker.check(config)
    assert 'snmp' in checker.container_critical_processes
    assert 'snmp:snmpd' in checker._info
    assert checker._info['snmp:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
    assert 'snmp0:snmpd' in checker._info
    assert checker._info['snmp0:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
    assert 'snmp1:snmpd' in checker._info
    assert checker._info['snmp1:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
    assert 'snmp2:snmpd' in checker._info
    assert checker._info['snmp2:snmpd'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'snmp:snmp-subagent' in checker._info
    assert checker._info['snmp:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert 'snmp0:snmp-subagent' in checker._info
    assert checker._info['snmp0:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert 'snmp1:snmp-subagent' in checker._info
    assert checker._info['snmp1:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert 'snmp2:snmp-subagent' in checker._info
    assert checker._info['snmp2:snmp-subagent'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK


@patch('swsscommon.swsscommon.ConfigDBConnector', MagicMock())
@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker.check_by_monit', MagicMock())
@patch('docker.DockerClient')
@patch('swsscommon.swsscommon.ConfigDBConnector.get_table')
def test_service_checker_no_critical_process(mock_get_table, mock_docker_client):
    mock_get_table.return_value = {
        'snmp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'True',

        }
    }
    mock_containers = MagicMock()
    mock_containers.list = MagicMock(return_value=[])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers

    checker = ServiceChecker()
    config = Config()
    checker.check(config)
    assert 'system' in checker._info
    assert checker._info['system'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

@patch('health_checker.service_checker.ServiceChecker.check_services', MagicMock())
@patch('health_checker.utils.run_command')
def test_service_checker_check_by_monit(mock_run):
    return_value = '''Monit 5.34.3 uptime: 23h 11m
 Service Name                     Status                      Type
 vlab-01                          OK                          System
 vlab-02                          Resource limit matched      System
 rsyslog                          OK                          Process
 root-overlay                     OK                          Filesystem
 var-log                          Does not exist              Filesystem
 routeCheck                       Status failed               Program
 diskCheck                        OK                          Program
 '''
    mock_run.side_effect = ['active', return_value]
    checker = ServiceChecker()
    config = Config()
    checker.check(config)
    assert 'vlab-01' in checker._info
    assert checker._info['vlab-01'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'vlab-02' in checker._info
    assert checker._info['vlab-02'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'rsyslog' in checker._info
    assert checker._info['rsyslog'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'root-overlay' in checker._info
    assert checker._info['root-overlay'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'var-log' in checker._info
    assert checker._info['var-log'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'routeCheck' in checker._info
    assert checker._info['routeCheck'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'diskCheck' in checker._info
    assert checker._info['diskCheck'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=test_path))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_service_checker_k8s_containers(mock_config_db, mock_run, mock_docker_client):
    """Test that service checker skips Kubernetes-managed containers (namespace=sonic)"""
    setup()
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    mock_get_table.return_value = {
        'snmp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        },
        'restapi': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        }
    }
    
    # Mock Kubernetes containers with labels
    mock_containers = MagicMock()
    mock_snmp_container = MagicMock()
    mock_snmp_container.name = 'k8s_snmp_snmp-pod-test_sonic_12345678-1234-1234-1234-123456789abc_0'
    mock_snmp_container.labels = {
        'io.kubernetes.pod.namespace': 'sonic',
        'io.kubernetes.docker.type': 'container',
        'io.kubernetes.container.name': 'snmp'
    }
    
    mock_restapi_container = MagicMock()
    mock_restapi_container.name = 'k8s_restapi_restapi-pod-test_sonic_87654321-4321-4321-4321-cba987654321_0'
    mock_restapi_container.labels = {
        'io.kubernetes.pod.namespace': 'sonic',
        'io.kubernetes.docker.type': 'container',
        'io.kubernetes.container.name': 'restapi'
    }
    
    # Mock POD container (should also be skipped)
    mock_pod_container = MagicMock()
    mock_pod_container.name = 'k8s_POD_snmp-pod-test_sonic_12345678-1234-1234-1234-123456789abc_0'
    mock_pod_container.labels = {
        'io.kubernetes.pod.namespace': 'sonic',
        'io.kubernetes.docker.type': 'container',
        'io.kubernetes.container.name': 'POD'
    }
    
    mock_containers.list = MagicMock(return_value=[mock_snmp_container, mock_restapi_container, mock_pod_container])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers
    
    mock_run.return_value = mock_supervisorctl_output
    
    checker = ServiceChecker()
    config = Config()
    checker.check(config)
    
    # Verify all K8s containers (namespace=sonic) are excluded from running containers
    running_containers = checker.get_current_running_containers()
    assert 'snmp' not in running_containers
    assert 'restapi' not in running_containers
    assert 'POD' not in running_containers
    
    # Verify k8s containers are NOT added to critical processes
    assert 'snmp' not in checker.container_critical_processes
    assert 'restapi' not in checker.container_critical_processes


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker._get_container_folder', MagicMock(return_value=test_path))
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_service_checker_mixed_containers(mock_config_db, mock_run, mock_docker_client):
    """Test that service checker handles both regular Docker and Kubernetes containers"""
    setup()
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    mock_get_table.return_value = {
        'swss': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        },
        'database': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        }
    }
    
    mock_containers = MagicMock()
    
    # Regular Docker container
    mock_swss_container = MagicMock()
    mock_swss_container.name = 'swss'
    mock_swss_container.labels = {}
    
    # Kubernetes container
    mock_database_container = MagicMock()
    mock_database_container.name = 'k8s_database_database-pod-test_sonic_12345678_0'
    mock_database_container.labels = {
        'io.kubernetes.pod.namespace': 'sonic',
        'io.kubernetes.docker.type': 'container',
        'io.kubernetes.container.name': 'database'
    }
    
    mock_containers.list = MagicMock(return_value=[mock_swss_container, mock_database_container])
    mock_docker_client_object = MagicMock()
    mock_docker_client.return_value = mock_docker_client_object
    mock_docker_client_object.containers = mock_containers
    
    mock_run.return_value = mock_supervisorctl_output
    
    checker = ServiceChecker()
    config = Config()
    checker.check(config)
    
    # Verify regular Docker container is in running containers
    running_containers = checker.get_current_running_containers()
    assert 'swss' in running_containers
    # K8s container (namespace=sonic) is skipped from running containers
    assert 'database' not in running_containers
    
    # Verify only regular Docker containers are monitored for critical processes
    assert 'swss' in checker.container_critical_processes
    assert 'database' not in checker.container_critical_processes  # k8s container, skipped entirely


def test_hardware_checker():
    MockConnector.data.update({
        'TEMPERATURE_INFO|ASIC': {
            'temperature': '20',
            'high_threshold': '21'
        }
    })

    MockConnector.data.update({
        'FAN_INFO|fan1': {
            'presence': 'True',
            'status': 'True',
            'speed': '60',
            'speed_target': '60',
            'is_under_speed': 'False',
            'is_over_speed': 'False',
            'direction': 'intake'
        },
        'FAN_INFO|fan2': {
            'presence': 'False',
            'status': 'True',
            'speed': '60',
            'speed_target': '60',
            'is_under_speed': 'False',
            'is_over_speed': 'False',
        },
        'FAN_INFO|fan3': {
            'presence': 'True',
            'status': 'False',
            'speed': '60',
            'speed_target': '60',
            'is_under_speed': 'False',
            'is_over_speed': 'False',
        },
        'FAN_INFO|fan4': {
            'presence': 'True',
            'status': 'True',
            'speed': '20',
            'speed_target': '60',
            'is_under_speed': 'True',
            'is_over_speed': 'False',
        },
        'FAN_INFO|fan5': {
            'presence': 'True',
            'status': 'True',
            'speed': '90',
            'speed_target': '60',
            'is_under_speed': 'False',
            'is_over_speed': 'True',
        },
        'FAN_INFO|fan6': {
            'presence': 'True',
            'status': 'True',
            'speed': '60',
            'speed_target': '60',
            'is_under_speed': 'False',
            'is_over_speed': 'False',
            'direction': 'exhaust'
        }
    })

    MockConnector.data.update({
        'PSU_INFO|PSU 1': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
        'PSU_INFO|PSU 2': {
            'presence': 'False',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
        'PSU_INFO|PSU 3': {
            'presence': 'True',
            'status': 'False',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
        'PSU_INFO|PSU 4': {
            'presence': 'True',
            'status': 'True',
            'temp': '101',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
        'PSU_INFO|PSU 5': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '12',
            'voltage_max_threshold': '15',
        },
        'PSU_INFO|PSU 6': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '12',
            'voltage_min_threshold': '12',
            'voltage_max_threshold': '15',
            'power_overload': 'True',
            'power': '101.0',
            'power_critical_threshold': '100.0',
            'power_warning_suppress_threshold': '90.0'
        },
        'PSU_INFO|PSU 7': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '12',
            'voltage_min_threshold': '12',
            'voltage_max_threshold': '15',
            'power_overload': 'True',
            'power': '101.0'
        },
        'PSU_INFO|PDB 1': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
        'PSU_INFO|PDB 2': {
            'presence': 'True',
            'status': 'False',
        },
        'PSU_INFO|PDB 3': {
            'presence': 'False',
            'status': 'True',
        },
    })

    MockConnector.data.update({
        'LIQUID_COOLING_INFO|liquid_cooling_1': {
            'leak_status': 'Yes',
            'leak_sensor_name': 'liquid_cooling_1'
        },
        'LIQUID_COOLING_INFO|liquid_cooling_2': {
            'leak_status': 'No',
            'leak_sensor_name': 'liquid_cooling_2'
        },
        'LIQUID_COOLING_INFO|liquid_cooling_3': {
            'leak_status': 'Yes',
            'leak_sensor_name': 'liquid_cooling_3'
        },
        'LIQUID_COOLING_INFO|liquid_cooling_4': {
            'leak_status': 'No',
            'leak_sensor_name': 'liquid_cooling_4'
        },
        'LIQUID_COOLING_INFO|liquid_cooling_5': {
            'leak_status': 'Yes',
            'leak_sensor_name': 'liquid_cooling_5'
        },
        'LIQUID_COOLING_INFO|liquid_cooling_6': {
            'leak_status': 'No',
            'leak_sensor_name': 'liquid_cooling_6'
        }
    })

    checker = HardwareChecker()
    assert checker.get_category() == 'Hardware'
    config = Config()
    config.include_devices = ['liquid_cooling']
    checker.check(config)

    assert 'ASIC' in checker._info
    assert checker._info['ASIC'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'fan1' in checker._info
    assert checker._info['fan1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'fan2' in checker._info
    assert checker._info['fan2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'fan3' in checker._info
    assert checker._info['fan3'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'fan4' in checker._info
    assert checker._info['fan4'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'fan5' in checker._info
    assert checker._info['fan5'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'fan6' in checker._info
    assert checker._info['fan6'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert checker._info['fan6'][HealthChecker.INFO_FIELD_OBJECT_MSG] == 'fan6 direction exhaust is not aligned with fan1 direction intake'

    assert 'PSU 1' in checker._info
    assert checker._info['PSU 1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'PSU 2' in checker._info
    assert checker._info['PSU 2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'PSU 3' in checker._info
    assert checker._info['PSU 3'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'PSU 4' in checker._info
    assert checker._info['PSU 4'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'PSU 5' in checker._info
    assert checker._info['PSU 5'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'PSU 6' in checker._info
    assert checker._info['PSU 6'][HealthChecker.INFO_FIELD_OBJECT_MSG] == 'System power exceeds threshold (100.0w)'
    assert checker._info['PSU 6'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'PSU 7' in checker._info
    assert checker._info['PSU 7'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert checker._info['PSU 7'][HealthChecker.INFO_FIELD_OBJECT_MSG] == 'System power exceeds threshold but power_critical_threshold is invalid'

    assert 'liquid_cooling_1' in checker._info
    assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'liquid_cooling_2' in checker._info
    assert checker._info['liquid_cooling_2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'liquid_cooling_3' in checker._info
    assert checker._info['liquid_cooling_3'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'liquid_cooling_4' in checker._info
    assert checker._info['liquid_cooling_4'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'liquid_cooling_5' in checker._info
    assert checker._info['liquid_cooling_5'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK

    assert 'liquid_cooling_6' in checker._info
    assert checker._info['liquid_cooling_6'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'PDB 1' in checker._info
    assert checker._info['PDB 1'][HealthChecker.INFO_FIELD_OBJECT_TYPE] == 'PSU'
    assert checker._info['PDB 1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK

    assert 'PDB 2' in checker._info
    assert checker._info['PDB 2'][HealthChecker.INFO_FIELD_OBJECT_TYPE] == 'PSU'
    assert checker._info['PDB 2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert 'out of power' in checker._info['PDB 2'][HealthChecker.INFO_FIELD_OBJECT_MSG]

    assert 'PDB 3' in checker._info
    assert checker._info['PDB 3'][HealthChecker.INFO_FIELD_OBJECT_TYPE] == 'PSU'
    assert checker._info['PDB 3'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
    assert 'missing' in checker._info['PDB 3'][HealthChecker.INFO_FIELD_OBJECT_MSG].lower()


def test_hardware_checker_liquid_cooling_leak_reported_every_cycle():
    """A sensor that keeps leaking is Not OK in every check, while the events are sent once per change."""
    leak_info = {
        'LIQUID_COOLING_INFO|liquid_cooling_1': {'leak_status': 'Yes', 'leak_sensor_name': 'liquid_cooling_1'},
        'LIQUID_COOLING_INFO|liquid_cooling_2': {'leak_status': 'No', 'leak_sensor_name': 'liquid_cooling_2'},
    }
    MockConnector.data.clear()
    MockConnector.data.update(copy.deepcopy(leak_info))

    checker = HardwareChecker()
    config = Config()
    config.include_devices = ['liquid_cooling']

    def published(mock_publish):
        return [c for c in mock_publish.call_args_list if c[0][0]]

    with patch.object(HardwareChecker, 'publish_events') as mock_publish:
        # The leak is held for several cycles: Not OK every time, leak event only in the first one
        for _ in range(3):
            checker.check(config)
            assert 'liquid_cooling_1' in checker._info
            assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
            assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_MSG] == 'Leakage sensor liquid_cooling_1 is leaking'
            assert checker._info['liquid_cooling_2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
        assert published(mock_publish) == [call(['liquid_cooling_1'], 'sensor report leaking event')]

        # The leak clears: OK again, recovered event sent exactly once
        mock_publish.reset_mock()
        MockConnector.data['LIQUID_COOLING_INFO|liquid_cooling_1']['leak_status'] = 'No'
        for _ in range(2):
            checker.check(config)
            assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
        assert published(mock_publish) == [call(['liquid_cooling_1'], 'leaking sensor report recovered')]

        # The sensor leaks again: Not OK and a new leak event
        mock_publish.reset_mock()
        MockConnector.data['LIQUID_COOLING_INFO|liquid_cooling_1']['leak_status'] = 'Yes'
        for _ in range(2):
            checker.check(config)
            assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
        assert published(mock_publish) == [call(['liquid_cooling_1'], 'sensor report leaking event')]


def test_hardware_checker_liquid_cooling_leak_through_faulty_sensor():
    """A leak that passes through N/A sends no second leak event, and the later No sends the recovered event."""
    MockConnector.data.clear()
    MockConnector.data.update({'LIQUID_COOLING_INFO|liquid_cooling_1': {'leak_status': 'Yes'}})
    sensor = MockConnector.data['LIQUID_COOLING_INFO|liquid_cooling_1']

    checker = HardwareChecker()
    config = Config()
    config.include_devices = ['liquid_cooling']

    with patch.object(HardwareChecker, 'publish_events') as mock_publish:
        for leak_status in ['Yes', 'N/A', 'Yes', 'N/A', 'No']:
            sensor['leak_status'] = leak_status
            checker.check(config)
            expected = HealthChecker.STATUS_OK if leak_status == 'No' else HealthChecker.STATUS_NOT_OK
            assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == expected
        assert [c for c in mock_publish.call_args_list if c[0][0]] == [
            call(['liquid_cooling_1'], 'sensor report leaking event'),
            call(['liquid_cooling_1'], 'leaking sensor report recovered'),
        ]


def test_hardware_checker_liquid_cooling_two_sensors_leaking():
    """Two sensors leaking together are both Not OK in every check, and each change sends one event."""
    MockConnector.data.clear()
    MockConnector.data.update({
        'LIQUID_COOLING_INFO|liquid_cooling_1': {'leak_status': 'Yes'},
        'LIQUID_COOLING_INFO|liquid_cooling_2': {'leak_status': 'Yes'},
    })

    checker = HardwareChecker()
    config = Config()
    config.include_devices = ['liquid_cooling']

    with patch.object(HardwareChecker, 'publish_events') as mock_publish:
        for _ in range(3):
            checker.check(config)
            for name in ['liquid_cooling_1', 'liquid_cooling_2']:
                assert checker._info[name][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
        assert [c for c in mock_publish.call_args_list if c[0][0]] == [
            call(['liquid_cooling_1', 'liquid_cooling_2'], 'sensor report leaking event'),
        ]

        mock_publish.reset_mock()
        MockConnector.data['LIQUID_COOLING_INFO|liquid_cooling_1']['leak_status'] = 'No'
        checker.check(config)
        assert checker._info['liquid_cooling_1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_OK
        assert checker._info['liquid_cooling_2'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK
        assert [c for c in mock_publish.call_args_list if c[0][0]] == [
            call(['liquid_cooling_1'], 'leaking sensor report recovered'),
        ]


def test_hardware_checker_liquid_cooling_unexpected_status():
    """A leak status other than Yes, No or N/A is reported Not OK instead of being skipped."""
    MockConnector.data.clear()
    MockConnector.data.update({
        'LIQUID_COOLING_INFO|liquid_cooling_1': {'leak_status': 'Unknown'},
        'LIQUID_COOLING_INFO|liquid_cooling_2': {'leak_status': ''},
    })

    checker = HardwareChecker()
    config = Config()
    config.include_devices = ['liquid_cooling']
    checker.check(config)
    for name in ['liquid_cooling_1', 'liquid_cooling_2']:
        assert checker._info[name][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK


def test_hardware_checker_liquid_cooling_reads_leaking_field():
    """The checker reads 'leaking' and falls back to the 'leak_status' alias."""
    MockConnector.data.clear()
    MockConnector.data.update({
        'LIQUID_COOLING_INFO|liquid_cooling_1': {'leaking': 'Yes'},
        'LIQUID_COOLING_INFO|liquid_cooling_2': {'leak_status': 'Yes'},
    })

    checker = HardwareChecker()
    config = Config()
    config.include_devices = ['liquid_cooling']
    checker.check(config)
    for name in ['liquid_cooling_1', 'liquid_cooling_2']:
        assert checker._info[name][HealthChecker.INFO_FIELD_OBJECT_MSG] == 'Leakage sensor {} is leaking'.format(name)


def test_hardware_checker_pdb_ignore():
    """PSU_INFO rows are skipped when the key name is listed in ignore_devices."""
    MockConnector.data.clear()
    MockConnector.data.update({
        'PSU_INFO|PDB 1': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
    })
    config = Config()
    config.ignore_devices = ['PDB 1']
    checker = HardwareChecker()
    checker.check(config)
    assert 'PDB 1' not in checker._info


def test_hardware_checker_psu_pdb_ignore_both_skips_psu_check():
    """When both 'psu' and 'pdb' are in ignore_devices, _check_psu_status returns without entries."""
    MockConnector.data.clear()
    MockConnector.data.update({
        'PSU_INFO|PSU 1': {
            'presence': 'True',
            'status': 'True',
            'temp': '55',
            'temp_threshold': '100',
            'voltage': '10',
            'voltage_min_threshold': '8',
            'voltage_max_threshold': '15',
        },
    })
    config = Config()
    config.ignore_devices = ['psu', 'pdb']
    checker = HardwareChecker()
    checker.check(config)
    assert 'PSU 1' not in checker._info


def test_hardware_checker_psu_ignore_no_psu_info():
    """Ignoring 'psu' on a platform with no PSU_INFO (e.g. a DPU) must not report a PSU failure."""
    MockConnector.data.clear()
    config = Config()
    config.ignore_devices = ['psu', 'fan']
    checker = HardwareChecker()
    checker.check(config)
    assert 'PSU' not in checker._info


def test_hardware_checker_psu_ignore_skips_psu_but_checks_pdb():
    """Ignoring only 'psu' skips PSU rows but still evaluates PDB rows."""
    MockConnector.data.clear()
    MockConnector.data.update({
        'PSU_INFO|PSU 1': {
            'presence': 'False',
            'status': 'True',
        },
        'PSU_INFO|PDB 1': {
            'presence': 'True',
            'status': 'False',
        },
    })
    config = Config()
    config.ignore_devices = ['psu']
    checker = HardwareChecker()
    checker.check(config)
    assert 'PSU 1' not in checker._info
    assert 'PDB 1' in checker._info
    assert checker._info['PDB 1'][HealthChecker.INFO_FIELD_OBJECT_STATUS] == HealthChecker.STATUS_NOT_OK


def test_config():
    config = Config()
    config._config_file = os.path.join(test_path, Config.CONFIG_FILE)

    assert config.config_file_exists()
    config.load_config()
    assert config.interval == 60
    assert 'dummy_service' in config.ignore_services
    assert 'psu.voltage' in config.ignore_devices
    assert len(config.user_defined_checkers) == 0
    assert 'liquid_cooling' in config.include_devices

    assert config.get_led_color('fault') == 'orange'
    assert config.get_led_color('normal') == 'green'
    assert config.get_led_color('booting') == 'orange_blink'
    assert config.get_bootup_timeout() == 300

    config._reset()
    assert not config.ignore_services
    assert not config.ignore_devices
    assert not config.user_defined_checkers
    assert not config.config_data
    assert not config.include_devices

    assert config.get_led_color('fault') == 'red'
    assert config.get_led_color('normal') == 'green'
    assert config.get_led_color('booting') == 'red'

    config._last_mtime  = 1
    config._config_file = 'notExistFile'
    config.load_config()
    assert not config._last_mtime


@patch('swsscommon.swsscommon.ConfigDBConnector', MagicMock())
@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('health_checker.service_checker.ServiceChecker.check', MagicMock())
@patch('health_checker.hardware_checker.HardwareChecker.check', MagicMock())
@patch('health_checker.user_defined_checker.UserDefinedChecker.check', MagicMock())
@patch('swsscommon.swsscommon.ConfigDBConnector.get_table', MagicMock())
@patch('health_checker.user_defined_checker.UserDefinedChecker.get_category', MagicMock(return_value='UserDefine'))
@patch('health_checker.user_defined_checker.UserDefinedChecker.get_info')
@patch('health_checker.service_checker.ServiceChecker.get_info')
@patch('health_checker.hardware_checker.HardwareChecker.get_info')
def test_manager(mock_hw_info, mock_service_info, mock_udc_info):
    chassis = MagicMock()
    chassis.set_status_led = MagicMock()

    manager = HealthCheckerManager()
    manager.config.user_defined_checkers = ['some check']
    assert len(manager._checkers) == 2

    mock_hw_info.return_value = {
        'ASIC': {
            'type': 'ASIC',
            'message': '',
            'status': 'OK'
        },
        'fan1': {
            'type': 'Fan',
            'message': '',
            'status': 'OK'
        },
    }
    mock_service_info.return_value = {
        'snmp:snmpd': {
            'type': 'Process',
            'message': '',
            'status': 'OK'
        }
    }
    mock_udc_info.return_value = {
        'udc': {
            'type': 'Database',
            'message': '',
            'status': 'OK'
        }
    }
    stat = manager.check(chassis)
    assert 'Services' in stat
    assert stat['Services']['snmp:snmpd']['status'] == 'OK'

    assert 'Hardware' in stat
    assert stat['Hardware']['ASIC']['status'] == 'OK'
    assert stat['Hardware']['fan1']['status'] == 'OK'

    assert 'UserDefine' in stat
    assert stat['UserDefine']['udc']['status'] == 'OK'

    mock_hw_info.side_effect = RuntimeError()
    mock_service_info.side_effect = RuntimeError()
    mock_udc_info.side_effect = RuntimeError()
    stat = manager.check(chassis)
    assert 'Internal' in stat
    assert stat['Internal']['ServiceChecker']['status'] == 'Not OK'
    assert stat['Internal']['HardwareChecker']['status'] == 'Not OK'
    assert stat['Internal']['UserDefinedChecker - some check']['status'] == 'Not OK'

    chassis.set_status_led.side_effect = NotImplementedError()
    manager._set_system_led(chassis)

    chassis.set_status_led.side_effect = RuntimeError()
    manager._set_system_led(chassis)

def test_utils():
    output = utils.run_command('some invalid command')
    assert not output

    output = utils.run_command('ls')
    assert output


@patch('subprocess.Popen')
def test_utils_argv_without_shell(mock_popen):
    command = ['systemctl', 'show', '--', 'sample.service']
    process = MagicMock()
    process.communicate.return_value = ('output', '')
    mock_popen.return_value = process

    assert utils.run_command(command) == 'output'
    mock_popen.assert_called_once_with(
        command,
        shell=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        start_new_session=True
    )


@patch('health_checker.utils.run_command')
def test_run_systemctl_show_uses_argv(mock_run_command):
    mock_run_command.return_value = 'Id=sample.service\nActiveState=active\n'
    sysmon = Sysmonitor()

    assert sysmon.run_systemctl_show('sample.service') == {
        'Id': 'sample.service',
        'ActiveState': 'active'
    }
    mock_run_command.assert_called_once_with([
        'systemctl',
        'show',
        '--property=Id,LoadState,UnitFileState,Type,ActiveState,SubState,Result,ConditionResult,ConditionTimestampMonotonic',
        '--',
        'sample.service'
    ])


@patch('health_checker.utils.run_command')
def test_run_systemctl_show_preserves_untrusted_service_name(mock_run_command):
    service_name = 'sample.service;touch /tmp/healthd-test-marker'
    mock_run_command.return_value = 'Id=sample.service\nActiveState=active\n'

    assert Sysmonitor().run_systemctl_show(service_name) == {
        'Id': 'sample.service',
        'ActiveState': 'active'
    }

    command = mock_run_command.call_args.args[0]
    assert command[-2:] == ['--', service_name]


@patch('health_checker.utils.logger.log_warning')
@patch('health_checker.utils.logger.log_notice')
@patch('health_checker.utils.logger.log_error')
@patch('os.killpg')
@patch('subprocess.Popen')
def test_utils_timeout(mock_popen, mock_killpg, mock_log_error, mock_log_notice, mock_log_warning):
    # Mock the spawned process
    from subprocess import TimeoutExpired
    mock_process = MagicMock()
    mock_process.pid = 1234
    mock_process.communicate.side_effect = [
        TimeoutExpired(cmd='cmd', timeout=0.01), # first call triggers timeout
        ('', '')                                 # second call during cleanup
    ]
    mock_popen.return_value = mock_process

    # Execute with a timeout to trigger the TimeoutExpired path
    output = utils.run_command('cmd', timeout=0.01)

    # Expectations
    assert output is None

    assert mock_process.communicate.call_count == 2
    mock_process.communicate.assert_has_calls([call(timeout=0.01), call(timeout=1)])

    from signal import SIGKILL
    mock_killpg.assert_called_once()
    mock_killpg.assert_called_with(mock_process.pid, SIGKILL)

    assert mock_log_notice.call_count == 2  # cleanup + done
    mock_log_warning.assert_called_once() # command timeout
    mock_log_error.assert_not_called() # no errors


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
@patch('sonic_py_common.device_info.get_device_runtime_metadata', MagicMock(return_value=device_runtime_metadata))
def test_get_all_service_list(mock_config_db, mock_run, mock_docker_client):
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    feature_table = {
        'radv': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        },
        'bgp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        },
        'pmon': {
            'state': 'disabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        }
    }
    mock_get_table.side_effect = {
        'FEATURE': feature_table,
        'DEVICE_METADATA': {'localhost': {'hwsku': 'test-sku'}},
    }.__getitem__
    sysmon = Sysmonitor()
    print("mock get table:{}".format(feature_table))
    result = sysmon.get_all_service_list()
    print("result get all service list:{}".format(result))
    assert 'radv.service' in result
    assert 'pmon.service' not in result


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=False))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
def test_get_app_ready_status(mock_config_db, mock_run, mock_docker_client):
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    mock_get_table.return_value = {
        'radv': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
            'check_up_status': 'True'
        },
        'bgp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
            'check_up_status': 'True'
        },
        'snmp': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
            'check_up_status': 'False'
        }
    }

    MockConnector.data.update({
        'FEATURE|radv': {
            'up_status': 'True',
            'fail_reason': '-',
            'update_time': '-'
        },
        'FEATURE|bgp': {
            'up_status': 'False',
            'fail_reason': 'some error',
            'update_time': '-'
        }})

    sysmon = Sysmonitor()
    result = sysmon.get_app_ready_status('radv')
    print(result)
    assert 'Up' in result
    result = sysmon.get_app_ready_status('bgp')
    print(result)
    assert 'Down' in result
    result = sysmon.get_app_ready_status('snmp')
    print(result)
    assert 'Up' in result


mock_srv_props={
'mock_radv.service':{'Type': 'simple', 'Result': 'success', 'Id': 'mock_radv.service', 'LoadState': 'loaded', 'ActiveState': 'active', 'SubState': 'running', 'UnitFileState': 'enabled'},
'mock_bgp.service':{'Type': 'simple', 'Result': 'success', 'Id': 'mock_bgp.service', 'LoadState': 'loaded', 'ActiveState': 'inactive', 'SubState': 'dead', 'UnitFileState': 'enabled'},
'mock_swss_generated.service':{'Type': 'simple', 'Result': 'success', 'Id': 'mock_swss_generated.service', 'LoadState': 'loaded', 'ActiveState': 'active', 'SubState': 'running', 'UnitFileState': 'generated'},
'mock_syncd_generated.service':{'Type': 'simple', 'Result': 'success', 'Id': 'mock_syncd_generated.service', 'LoadState': 'loaded', 'ActiveState': 'inactive', 'SubState': 'dead', 'UnitFileState': 'generated'}
}

@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(return_value=['mock_snmp.service', 'mock_bgp.service', 'mock_ns.service']))
@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_srv_props['mock_bgp.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value=('Down','-','-')))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.publish_system_status', MagicMock())
def test_check_unit_status():
    sysmon = Sysmonitor()
    sysmon.check_unit_status('mock_bgp.service')
    assert 'mock_bgp.service' in sysmon.dnsrvs_name


@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(side_effect=[
    ['mock_snmp.service', 'mock_bgp.service', 'mock_ns.service'],
    ['mock_snmp.service', 'mock_ns.service']
]))
@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_srv_props['mock_bgp.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value=('Down','-','-')))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.print_console_message', MagicMock())
def test_system_status_up_after_service_removed():
    sysmon = Sysmonitor()
    sysmon.publish_system_status('UP')

    sysmon.check_unit_status('mock_bgp.service')
    assert 'mock_bgp.service' in sysmon.dnsrvs_name
    result = swsscommon.SonicV2Connector.get(MockConnector, 0, "SYSTEM_READY|SYSTEM_STATE", 'Status')
    print("system status result before service was removed from system: {}".format(result))
    assert result == "DOWN"

    sysmon.check_unit_status('mock_bgp.service')
    assert 'mock_bgp.service' not in sysmon.dnsrvs_name
    result = swsscommon.SonicV2Connector.get(MockConnector, 0, "SYSTEM_READY|SYSTEM_STATE", 'Status')
    print("system status result after service was removed from system: {}".format(result))
    assert result == "UP"


@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(return_value=['mock_snmp.service']))
def test_check_unit_status_timer():
    sysmon = Sysmonitor()
    sysmon.state_db = MagicMock()
    sysmon.state_db.exists = MagicMock(return_value=1)
    sysmon.state_db.delete = MagicMock()
    sysmon.check_unit_status('mock_snmp.timer')
    assert not sysmon.state_db.delete.called


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_srv_props['mock_radv.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value=('Up','-','-')))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_ok():
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_radv.service')
    print("get_unit_status:{}".format(result))
    assert result == 'OK'


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_srv_props['mock_bgp.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value=('Up','-','-')))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_not_ok():
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_bgp.service')
    print("get_unit_status:{}".format(result))
    assert result == 'NOT OK'


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_srv_props['mock_swss_generated.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value=('Up','-','-')))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_generated_running_ok():
    """Test that active/running services with UnitFileState=generated are reported as OK."""
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_swss_generated.service')
    print("get_unit_status for generated running service:{}".format(result))
    assert result == 'OK'


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_srv_props['mock_syncd_generated.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value=('Up','-','-')))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_generated_inactive_not_ok():
    """Test that inactive services with UnitFileState=generated are reported as NOT OK."""
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_syncd_generated.service')
    print("get_unit_status for generated inactive service:{}".format(result))
    assert result == 'NOT OK'


@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(return_value=['mock_snmp.service', 'mock_ns.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_unit_status', MagicMock(return_value= 'OK'))
@patch('health_checker.sysmonitor.Sysmonitor.publish_system_status', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value='Up'))
def test_get_all_system_status_ok():
    sysmon = Sysmonitor()
    result = sysmon.get_all_system_status()
    print("result:{}".format(result))
    assert result == 'UP'


@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(return_value=['mock_snmp.service', 'mock_ns.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_unit_status', MagicMock(return_value= 'NOT OK'))
@patch('health_checker.sysmonitor.Sysmonitor.publish_system_status', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.get_app_ready_status', MagicMock(return_value='Up'))
def test_get_all_system_status_not_ok():
    sysmon = Sysmonitor()
    result = sysmon.get_all_system_status()
    print("result:{}".format(result))
    assert result == 'DOWN'

def test_post_unit_status():
    sysmon = Sysmonitor()
    sysmon.post_unit_status("mock_bgp", 'OK', 'Down', 'mock reason', '-')
    result = swsscommon.SonicV2Connector.get_all(MockConnector, 0, 'ALL_SERVICE_STATUS|mock_bgp')
    print(result)
    assert result['service_status'] == 'OK'
    assert result['app_ready_status'] == 'Down'
    assert result['fail_reason'] == 'mock reason'

def test_post_system_status():
    sysmon = Sysmonitor()
    sysmon.post_system_status("UP")
    result = swsscommon.SonicV2Connector.get(MockConnector, 0, "SYSTEM_READY|SYSTEM_STATE", 'Status')
    print("post system status result:{}".format(result))
    assert result == "UP"

    sysmon.post_system_status("DOWN")
    result = swsscommon.SonicV2Connector.get(MockConnector, 0, "SYSTEM_READY|SYSTEM_STATE", 'Status')
    print("post system status result:{}".format(result))
    assert result == "DOWN"

@patch('health_checker.sysmonitor.Sysmonitor.print_console_message', MagicMock())
@patch('health_checker.sysmonitor.Sysmonitor.post_system_status', MagicMock())
def test_publish_system_status_allowed_status():
    sysmon = Sysmonitor()
    sysmon.publish_system_status('UP')
    sysmon.publish_system_status('DOWN')

    expected_calls = [
        (("UP",), {}),
        (("DOWN",), {})
    ]
    for call_args in sysmon.post_system_status.call_args_list:
        assert call_args in expected_calls

@patch('health_checker.sysmonitor.Sysmonitor.print_console_message', MagicMock())
def test_publish_system_status():
    sysmon = Sysmonitor()
    sysmon.publish_system_status('UP')
    result = swsscommon.SonicV2Connector.get(MockConnector, 0, "SYSTEM_READY|SYSTEM_STATE", 'Status')
    assert result == "UP"

@patch('health_checker.sysmonitor.Sysmonitor.get_all_system_status', test_get_all_system_status_ok())
@patch('health_checker.sysmonitor.Sysmonitor.publish_system_status', test_publish_system_status())
def test_update_system_status():
    sysmon = Sysmonitor()
    sysmon.update_system_status()
    result = swsscommon.SonicV2Connector.get(MockConnector, 0, "SYSTEM_READY|SYSTEM_STATE", 'Status')
    assert result == "UP"

from sonic_py_common.task_base import ThreadTaskBase
import threading
import queue

myQ = queue.Queue()
def test_monitor_statedb_task():
    sysmon = MonitorStateDbTask(myQ)
    sysmon.SubscriberStateTable = MagicMock()
    sysmon.task_run()
    assert sysmon._task_thread is not None
    sysmon.task_stop()

@patch('health_checker.sysmonitor.MonitorSystemBusTask.subscribe_sysbus', MagicMock())
def test_monitor_sysbus_task():
    sysmon = MonitorSystemBusTask(myQ)
    sysmon.SubscriberStateTable = MagicMock()
    sysmon.task_run()
    assert sysmon._task_thread is not None
    sysmon.task_stop()

@patch('health_checker.sysmonitor.Sysmonitor._wait_for_monitor_subscriptions', MagicMock())
@patch('health_checker.sysmonitor.MonitorSystemBusTask.subscribe_sysbus', MagicMock())
@patch('health_checker.sysmonitor.MonitorStateDbTask.subscribe_statedb', MagicMock())
def test_system_service():
    sysmon = Sysmonitor()
    sysmon.task_run()
    assert sysmon._task_thread is not None
    sysmon.task_stop()


@patch('health_checker.sysmonitor.Sysmonitor._wait_for_monitor_subscriptions', MagicMock())
@patch('health_checker.sysmonitor.MonitorSystemBusTask')
@patch('health_checker.sysmonitor.MonitorStateDbTask')
@patch('health_checker.sysmonitor.time.monotonic')
@patch('health_checker.sysmonitor.Sysmonitor.update_system_status')
def test_system_service_periodic_backstop(mock_update_status, mock_monotonic,
                                          mock_statedb_task, mock_sysbus_task):
    from queue import Empty
    from health_checker.sysmonitor import PERIODIC_POLL_INTERVAL_SECS

    sysmon = Sysmonitor()
    sysmon.state_db = MagicMock()
    sysmon.myQ = MagicMock()

    # Idle event queue: two get() timeouts (queue.Empty) then a "stop" to exit the loop.
    sysmon.myQ.get.side_effect = [Empty, Empty, "stop"]

    # monotonic() return values, in call order:
    #   1) initial last_full_scan_ts
    #   2) 1st idle check  -> interval not yet elapsed -> no backstop
    #   3) 2nd idle check  -> interval elapsed -> backstop fires update_system_status()
    #   4) reset last_full_scan_ts after the backstop
    interval = PERIODIC_POLL_INTERVAL_SECS
    mock_monotonic.side_effect = [0, interval - 1, interval, interval]

    sysmon.system_service()

    # update_system_status() is called once at startup, then once more by the
    # periodic backstop after the monotonic interval elapses on an idle queue.
    assert mock_update_status.call_count == 2
def test_wait_for_monitor_subscriptions_completes_when_both_events_signaled():
    """_wait_for_monitor_subscriptions returns once dbus and STATE_DB listeners have signaled ready."""
    sysmon = Sysmonitor()
    dbus_ready = threading.Event()
    statedb_ready = threading.Event()
    dbus_ready.set()
    statedb_ready.set()
    sysmon._wait_for_monitor_subscriptions(dbus_ready, statedb_ready)


@patch.object(sysmonitor_module, 'SUBSCRIPTION_READY_TIMEOUT_SEC', 0.05)
def test_wait_for_monitor_subscriptions_system_exit_when_dbus_not_ready():
    sysmon = Sysmonitor()
    dbus_ready = threading.Event()
    statedb_ready = threading.Event()
    statedb_ready.set()
    try:
        sysmon._wait_for_monitor_subscriptions(dbus_ready, statedb_ready)
    except SystemExit as exc:
        assert exc.code == 1
    else:
        assert False, 'expected SystemExit when dbus ready event is never set'


@patch.object(sysmonitor_module, 'SUBSCRIPTION_READY_TIMEOUT_SEC', 0.05)
def test_wait_for_monitor_subscriptions_system_exit_when_statedb_not_ready():
    sysmon = Sysmonitor()
    dbus_ready = threading.Event()
    statedb_ready = threading.Event()
    dbus_ready.set()
    try:
        sysmon._wait_for_monitor_subscriptions(dbus_ready, statedb_ready)
    except SystemExit as exc:
        assert exc.code == 1
    else:
        assert False, 'expected SystemExit when STATE_DB ready event is never set'


def test_monitor_statedb_subscribe_sets_subscription_ready_event():
    """FEATURE subscriber sets subscription_ready after SubscriberStateTable is registered."""
    ready = threading.Event()
    task = MonitorStateDbTask(myQ, subscription_ready=ready)
    task.task_stopping_event.set()
    with patch('health_checker.sysmonitor.swsscommon.DBConnector', MagicMock()), \
            patch('health_checker.sysmonitor.swsscommon.SubscriberStateTable', MagicMock(return_value=MagicMock())), \
            patch('health_checker.sysmonitor.swsscommon.Select', MagicMock(return_value=MagicMock())):
        task.subscribe_statedb()
    assert ready.is_set()


def test_monitor_system_bus_subscribe_sets_subscription_ready_event():
    """systemd Manager Subscribe + JobRemoved hook registers before MainLoop.run(); ready is set."""
    ready = threading.Event()
    task = MonitorSystemBusTask(myQ, subscription_ready=ready)
    with patch('dbus.mainloop.glib.DBusGMainLoop', MagicMock()), \
            patch('dbus.SystemBus', MagicMock()), \
            patch('dbus.Interface') as mock_interface, \
            patch('gi.repository.GLib.MainLoop') as mock_main_loop:
        manager = MagicMock()
        mock_interface.return_value = manager
        mock_main_loop.return_value.run = MagicMock()
        task.subscribe_sysbus()
    manager.Subscribe.assert_called_once()
    manager.connect_to_signal.assert_called_once_with('JobRemoved', task.on_job_removed)
    assert ready.is_set()


@patch('sonic_py_common.device_info.get_device_runtime_metadata', MagicMock(return_value=device_runtime_metadata))
def test_get_service_from_feature_table():
    sysmon = Sysmonitor()
    sysmon.config_db = MagicMock()
    sysmon.config_db.get_table = MagicMock()
    sysmon.config_db.get_table.side_effect = [
        {
            'bgp': {},
            'swss': {}
        },
        {
            'localhost': {
                'type': 'ToRRouter'
            }
        },
        {
            'bgp': {'state': "{% if not (DEVICE_METADATA is defined and DEVICE_METADATA['localhost'] is defined and DEVICE_METADATA['localhost']['type'] is defined and DEVICE_METADATA['localhost']['type'] is not in ['ToRRouter', 'EPMS', 'MgmtTsToR', 'MgmtToRRouter', 'BmcMgmtToRRouter']) %}enabled{% else %}disabled{% endif %}"},
            'swss': {'state': 'disabled'}
        },
        {
            'localhost': {
                'type': 'ToRRouter'
            }
        }
    ]
    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)
    assert 'bgp.service' in dir_list
    assert 'swss.service' not in dir_list


def test_get_render_value_for_field_literal_skips_template():
    sysmon = Sysmonitor()
    with patch('health_checker.sysmonitor.ImmutableSandboxedEnvironment') as mock_env:
        result = sysmon.get_render_value_for_field(
            'enabled', {}, ['enabled', 'disabled', 'always_enabled', 'always_disabled'])
        assert result == 'enabled'
        mock_env.assert_not_called()


def test_get_render_value_for_field_sandboxes_templates():
    sysmon = Sysmonitor()
    device_config = {
        'DEVICE_METADATA': {
            'localhost': {
                'type': 'ToRRouter'
            }
        }
    }
    expected = ['enabled', 'disabled', 'always_enabled', 'always_disabled']
    template = (
        "{% if DEVICE_METADATA is defined and DEVICE_METADATA['localhost']['type'] == 'ToRRouter' %}"
        "disabled{% else %}enabled{% endif %}"
    )
    assert sysmon.get_render_value_for_field(template, device_config, expected) == 'disabled'

    try:
        sysmon.get_render_value_for_field(
            "{% for x in ().__class__.__bases__ %}{{ x }}{% endfor %}", {}, expected)
        assert False, 'unsafe template access must be rejected'
    except Exception as e:
        from jinja2.exceptions import SecurityError
        assert isinstance(e, SecurityError)


@patch('sonic_py_common.device_info.get_device_runtime_metadata', MagicMock(return_value=device_runtime_metadata))
@patch('health_checker.sysmonitor.time.sleep', MagicMock())
def test_get_service_from_feature_table_skips_invalid_state():
    sysmon = Sysmonitor()
    sysmon.config_db = MagicMock()
    sysmon.config_db.get_table = MagicMock(side_effect=[
        {
            'snmp': {'state': 'enabled'},
            'bad': {'state': "{% for x in ().__class__.__bases__ %}{{ x }}{% endfor %}"},
            'div': {'state': "{{ 1 // 0 }}"},
            'swss': {'state': 'disabled'},
            'lldp': {'state': 'enabled'},
        },
        {
            'localhost': {
                'type': 'ToRRouter'
            }
        }
    ])
    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)
    assert 'snmp.service' in dir_list
    assert 'bad.service' not in dir_list
    assert 'div.service' not in dir_list
    assert 'swss.service' not in dir_list
    assert 'lldp.service' in dir_list


@patch('sonic_py_common.device_info.get_device_runtime_metadata',
       MagicMock(return_value=device_runtime_metadata))
@patch('health_checker.sysmonitor.time.sleep', MagicMock())
def test_get_service_from_feature_table_skips_missing_state_after_retries():
    sysmon = Sysmonitor()
    sysmon.config_db = MagicMock()
    feature_table = {
        'snmp': {'state': 'enabled'},
        'missing': {},
        'lldp': {'state': 'enabled'},
    }
    metadata = {'localhost': {'type': 'ToRRouter'}}
    sysmon.config_db.get_table = MagicMock(side_effect=[
        feature_table, metadata,
        feature_table, metadata,
        feature_table, metadata,
    ])

    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)

    assert dir_list == ['snmp.service', 'lldp.service']
    assert sysmon.config_db.get_table.call_count == 6


@patch('sonic_py_common.device_info.get_device_runtime_metadata',
       MagicMock(return_value=device_runtime_metadata))
@patch('health_checker.sysmonitor.time.sleep')
def test_get_service_from_feature_table_retries_undefined_template_context(sleep):
    sysmon = Sysmonitor()
    sysmon._last_hwsku = 'test-sku'
    sysmon.config_db = MagicMock()
    template = "{{ DEVICE_METADATA['localhost']['type'] }}"
    sysmon.config_db.get_table = MagicMock(side_effect=[
        {'bgp': {'state': template}},
        {},
        {'bgp': {'state': 'enabled'}},
        {'localhost': {'type': 'ToRRouter'}},
    ])

    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)

    assert dir_list == ['bgp.service']
    assert sysmon.config_db.get_table.call_count == 4
    sleep.assert_called_once_with(1)


@patch('sonic_py_common.device_info.get_device_runtime_metadata',
       MagicMock(return_value=device_runtime_metadata))
@patch('health_checker.sysmonitor.time.sleep', MagicMock())
def test_get_service_from_feature_table_skips_undefined_after_retries():
    sysmon = Sysmonitor()
    sysmon._last_hwsku = 'test-sku'
    sysmon.config_db = MagicMock()
    feature_table = {
        'bad': {'state': "{{ DEVICE_METADATA['localhost']['type'] }}"},
        'lldp': {'state': 'enabled'},
    }
    metadata = {'localhost': {'hwsku': 'test-sku'}}
    sysmon.config_db.get_table = MagicMock(side_effect=[
        feature_table, metadata,
        feature_table, metadata,
        feature_table, metadata,
    ])

    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)

    assert dir_list == ['lldp.service']
    assert sysmon.config_db.get_table.call_count == 6


@patch('sonic_py_common.device_info.get_device_runtime_metadata',
       MagicMock(return_value=device_runtime_metadata))
@patch('health_checker.sysmonitor.time.sleep')
def test_get_service_from_feature_table_skips_permanent_undefined_keeps_later_services(sleep):
    sysmon = Sysmonitor()
    sysmon.config_db = MagicMock()
    sysmon.config_db.get_table = MagicMock(side_effect=[
        {
            'bad': {'state': "{{ MISSING['x'] }}"},
            'snmp': {'state': 'enabled'},
            'swss': {'state': 'disabled'},
        },
        {
            'localhost': {
                'type': 'ToRRouter'
            }
        }
    ])

    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)

    assert 'snmp.service' in dir_list
    assert 'bad.service' not in dir_list
    assert 'swss.service' not in dir_list
    sleep.assert_not_called()
    assert sysmon.config_db.get_table.call_count == 2


@patch('sonic_py_common.device_info.get_device_runtime_metadata',
       MagicMock(return_value=device_runtime_metadata))
@patch('health_checker.sysmonitor.time.sleep')
def test_get_service_from_feature_table_discards_partial_snapshot_on_retry(sleep):
    sysmon = Sysmonitor()
    sysmon._last_hwsku = 'test-sku'
    sysmon.config_db = MagicMock()
    template = "{{ DEVICE_METADATA['localhost']['type'] }}"
    sysmon.config_db.get_table = MagicMock(side_effect=[
        {
            'snmp': {'state': 'enabled'},
            'bgp': {'state': template},
        },
        {},
        {
            'snmp': {'state': 'disabled'},
            'bgp': {'state': 'enabled'},
        },
        {
            'localhost': {
                'type': 'ToRRouter'
            }
        },
    ])

    dir_list = []
    sysmon.get_service_from_feature_table(dir_list)

    assert 'bgp.service' in dir_list
    assert 'snmp.service' not in dir_list
    sleep.assert_called_once_with(1)


def test_feature_rendering_on_supervisor_with_tcp_disabled(tmp_path, monkeypatch):
    platform = tmp_path / 'test-platform'
    hwsku = platform / 'test-sku'
    hwsku.mkdir(parents=True)
    (platform / 'platform_env.conf').write_text('supervisor=1\n')
    (platform / 'chassisdb.conf').touch()
    (hwsku / 'port_config.ini').touch()
    monkeypatch.setattr(device_info, 'get_platform', lambda **kwargs: platform.name)
    monkeypatch.setattr(device_info, 'HOST_DEVICE_PATH', str(tmp_path))
    monkeypatch.setattr(device_info, 'CONTAINER_PLATFORM_PATH', str(tmp_path / 'unused'))
    connector = MagicMock(side_effect=ConnectionError('TCP disabled'))
    monkeypatch.setattr(device_info, 'ConfigDBConnector', connector)

    monitor = Sysmonitor()
    monitor.config_db = MagicMock()
    port_service_state = (
        "{% if DEVICE_RUNTIME_METADATA['ETHERNET_PORTS_PRESENT'] %}"
        "enabled{% else %}disabled{% endif %}"
    )
    supervisor_service_state = (
        "{% if DEVICE_RUNTIME_METADATA.get('CHASSIS_METADATA', {}).get('module_type') == 'supervisor' %}"
        "enabled{% else %}disabled{% endif %}"
    )
    monitor.config_db.get_table.side_effect = [
        {'port-service': {'state': port_service_state},
         'supervisor-service': {'state': supervisor_service_state}},
        {'localhost': {'type': 'LeafRouter', 'switch_type': 'voq', 'hwsku': hwsku.name}},
    ]

    services = []
    monitor.get_service_from_feature_table(services)

    assert services == ['port-service.service', 'supervisor-service.service']
    assert monitor.config_db.get_table.call_args_list == [call('FEATURE'), call('DEVICE_METADATA')]
    connector.assert_not_called()


@patch('health_checker.sysmonitor.time.sleep')
def test_feature_rendering_retries_empty_startup_metadata(mock_sleep, tmp_path, monkeypatch):
    platform = tmp_path / 'test-platform'
    hwsku = platform / 'test-sku'
    hwsku.mkdir(parents=True)
    (hwsku / 'port_config.ini').touch()
    monkeypatch.setattr(device_info, 'get_platform', lambda **kwargs: platform.name)
    monkeypatch.setattr(device_info, 'HOST_DEVICE_PATH', str(tmp_path))
    monkeypatch.setattr(device_info, 'CONTAINER_PLATFORM_PATH', str(tmp_path / 'unused'))
    connector = MagicMock(side_effect=ConnectionError('TCP disabled'))
    monkeypatch.setattr(device_info, 'ConfigDBConnector', connector)

    monitor = Sysmonitor()
    monitor.config_db = MagicMock()
    state = (
        "{% if DEVICE_RUNTIME_METADATA['ETHERNET_PORTS_PRESENT'] %}"
        "enabled{% else %}disabled{% endif %}"
    )
    feature_table = {'bgp': {'state': state}, 'teamd': {'state': state}}
    metadata = {'localhost': {'type': 'ToRRouter', 'switch_type': 'npu', 'hwsku': hwsku.name}}
    monitor.config_db.get_table.side_effect = [feature_table, {}, feature_table, metadata]

    services = []
    monitor.get_service_from_feature_table(services)

    assert services == ['bgp.service', 'teamd.service']
    assert monitor.config_db.get_table.call_args_list == [call('FEATURE'), call('DEVICE_METADATA')] * 2
    mock_sleep.assert_called_once_with(1)
    connector.assert_not_called()


@pytest.mark.parametrize('hwsku_fields', [{}, {'hwsku': ''}], ids=['missing', 'empty'])
def test_feature_rendering_keeps_hwsku_during_reload(tmp_path, monkeypatch, hwsku_fields):
    platform = tmp_path / 'test-platform'
    hwsku = platform / 'test-sku'
    hwsku.mkdir(parents=True)
    (hwsku / 'port_config.ini').touch()
    monkeypatch.setattr(device_info, 'get_platform', lambda **kwargs: platform.name)
    monkeypatch.setattr(device_info, 'HOST_DEVICE_PATH', str(tmp_path))
    monkeypatch.setattr(device_info, 'CONTAINER_PLATFORM_PATH', str(tmp_path / 'unused'))
    connector = MagicMock(side_effect=ConnectionError('TCP disabled'))
    monkeypatch.setattr(device_info, 'ConfigDBConnector', connector)

    monitor = Sysmonitor()
    monitor.config_db = MagicMock()
    state = (
        "{% if DEVICE_RUNTIME_METADATA['ETHERNET_PORTS_PRESENT'] %}"
        "enabled{% else %}disabled{% endif %}"
    )
    feature_table = {'bgp': {'state': state}, 'teamd': {'state': state}}
    metadata = {'type': 'ToRRouter', 'switch_type': 'npu'}
    monitor.config_db.get_table.side_effect = [
        feature_table, {'localhost': dict(metadata, hwsku=hwsku.name)},
        feature_table, {'localhost': dict(metadata, **hwsku_fields)},
    ]

    for _ in range(2):
        services = []
        monitor.get_service_from_feature_table(services)
        assert services == ['bgp.service', 'teamd.service']

    assert monitor.config_db.get_table.call_args_list == [call('FEATURE'), call('DEVICE_METADATA')] * 2
    connector.assert_not_called()


@patch('healthd.time.time')
@patch('healthd.HealthDaemon.log_notice', side_effect=lambda *args, **kwargs: None)
@patch('healthd.HealthDaemon.log_warning', side_effect=lambda *args, **kwargs: None)
def test_healthd_check_interval(mock_log_warning, mock_log_notice, mock_time):
    daemon = HealthDaemon()
    manager = MagicMock()
    manager.check = MagicMock()
    manager.config = MagicMock()
    chassis = MagicMock()
    daemon._process_stat = MagicMock()
    daemon.stop_event = MagicMock()
    daemon.stop_event.wait = MagicMock()

    daemon.stop_event.wait.return_value = False
    manager.config.interval = 60
    mock_time.side_effect = [0, 3, 0, 61, 0, 1]
    mock_log_notice.side_effect = no_op
    mock_log_warning.side_effect = no_op
    assert daemon._run_checker(manager, chassis)
    daemon.stop_event.wait.assert_called_with(57)
    assert daemon._run_checker(manager, chassis)
    daemon.stop_event.wait.assert_called_with(1)

    daemon.stop_event.wait.return_value = True
    assert not daemon._run_checker(manager, chassis)


@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(return_value=['mock_snmp.service']))
@patch('health_checker.sysmonitor.Sysmonitor.publish_system_status', MagicMock())
def test_check_unit_status_multi_dot_unit_name():
    """Test that check_unit_status does not crash on unit names with multiple dots.

    Systemd device/mount units can have names like 'sys-devices-pci0000:00.device'
    which contain multiple dots. Using str.split('.') would raise ValueError
    (too many values to unpack). Using rsplit('.', 1) correctly handles this.
    Regression test for issue #25291.
    """
    sysmon = Sysmonitor()
    # These should not raise ValueError
    sysmon.check_unit_status('sys-devices-pci0000:00-0000:00:1f.0.device')
    sysmon.check_unit_status('dev-disk-by\\x2did-wwn\\x2d0x5001.mount')
    sysmon.check_unit_status('run-user-1000.mount')
    # Normal service name should still work
    sysmon.check_unit_status('mock_snmp.timer')


# --- Tests for multi-ASIC sysready fixes (issue #4936496) ---

mock_condition_unmet_props = {
    'Type': 'notify', 'Result': 'success',
    'Id': 'mock_smartmon.service', 'LoadState': 'loaded',
    'ActiveState': 'inactive', 'SubState': 'dead',
    'UnitFileState': 'enabled', 'ConditionResult': 'no',
    # A condition-skipped unit records when systemd evaluated its condition.
    'ConditionTimestampMonotonic': '863854692'
}

# A stopped static service can be garbage-collected and subsequently reloaded
# by systemd. In that state ConditionResult=no with a zero timestamp does not
# mean it was skipped by a condition, and must be reported as down.
mock_condition_unmet_gc_props = {
    'Type': 'simple', 'Result': 'success',
    'Id': 'mock_snmp.service', 'LoadState': 'loaded',
    'ActiveState': 'inactive', 'SubState': 'dead',
    'UnitFileState': 'static', 'ConditionResult': 'no',
    'ConditionTimestampMonotonic': '0'
}

mock_condition_met_inactive_props = {
    'Type': 'simple', 'Result': 'success',
    'Id': 'mock_down.service', 'LoadState': 'loaded',
    'ActiveState': 'inactive', 'SubState': 'dead',
    'UnitFileState': 'enabled', 'ConditionResult': 'yes'
}

mock_masked_props = {
    'Type': '', 'Result': 'success',
    'Id': 'mock_bgp.service', 'LoadState': 'masked',
    'ActiveState': 'inactive', 'SubState': 'dead',
    'UnitFileState': 'masked', 'ConditionResult': 'yes'
}


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_condition_unmet_props))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_condition_unmet_ok():
    """A service whose condition was evaluated and failed stays non-blocking."""
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_smartmon.service')
    assert result == 'OK'
    sysmon.post_unit_status.assert_called_once()
    call_args = sysmon.post_unit_status.call_args[0]
    assert call_args[1] == 'OK'              # service_status
    assert call_args[2] == 'OK'              # app_ready_status
    assert call_args[3] == 'condition-unmet'  # fail_reason


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_condition_unmet_gc_props))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_stopped_static_gc_not_ok():
    """A stopped static service must be reported as Down, not condition-skipped."""
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_snmp.service')
    assert result == 'NOT OK'
    sysmon.post_unit_status.assert_called_once()
    call_args = sysmon.post_unit_status.call_args[0]
    assert call_args[1] == 'Down'        # service_status
    assert call_args[2] == 'Down'        # app_ready_status
    assert call_args[3] == 'Inactive'    # fail_reason


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_condition_met_inactive_props))
@patch('health_checker.sysmonitor.Sysmonitor.post_unit_status', MagicMock())
def test_get_unit_status_condition_met_inactive_not_ok():
    """Inactive service with ConditionResult=yes should still be NOT OK."""
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_down.service')
    assert result == 'NOT OK'


@patch('health_checker.sysmonitor.Sysmonitor.run_systemctl_show', MagicMock(return_value=mock_masked_props))
def test_get_unit_status_masked_returns_none():
    """Masked (not-loaded) service should return None from get_unit_status."""
    sysmon = Sysmonitor()
    result = sysmon.get_unit_status('mock_bgp.service')
    assert result is None


@patch('health_checker.sysmonitor.Sysmonitor.get_all_service_list', MagicMock(return_value=['mock_bgp.service', 'mock_snmp.service']))
@patch('health_checker.sysmonitor.Sysmonitor.get_unit_status', MagicMock(return_value=None))
@patch('health_checker.sysmonitor.Sysmonitor.publish_system_status', MagicMock())
def test_check_unit_status_masked_cleanup():
    """When get_unit_status returns None (masked), check_unit_status should:
       1. Remove the service from dnsrvs_name
       2. Delete stale ALL_SERVICE_STATUS entry from STATE_DB
    """
    sysmon = Sysmonitor()
    sysmon.dnsrvs_name = {'mock_bgp.service'}

    # Use a real MagicMock for state_db so delete/exists work
    sysmon.state_db = MagicMock()
    sysmon.state_db.STATE_DB = 0
    sysmon.state_db.exists = MagicMock(return_value=1)
    sysmon.state_db.delete = MagicMock()

    sysmon.check_unit_status('mock_bgp.service')

    assert 'mock_bgp.service' not in sysmon.dnsrvs_name
    sysmon.state_db.delete.assert_called_once_with(0, 'ALL_SERVICE_STATUS|mock_bgp')


@patch('swsscommon.swsscommon.ConfigDBConnector.connect', MagicMock())
@patch('sonic_py_common.multi_asic.is_multi_asic', MagicMock(return_value=True))
@patch('docker.DockerClient')
@patch('health_checker.utils.run_command')
@patch('swsscommon.swsscommon.ConfigDBConnector')
@patch('sonic_py_common.device_info.get_device_runtime_metadata', MagicMock(return_value=device_runtime_metadata))
def test_get_all_service_list_multi_asic(mock_config_db, mock_run, mock_docker_client):
    """On multi-ASIC, host-level services with has_global_scope=False should be
       pruned from the monitored list. Services with has_global_scope=True should remain.
    """
    mock_db_data = MagicMock()
    mock_get_table = MagicMock()
    mock_db_data.get_table = mock_get_table
    mock_config_db.return_value = mock_db_data
    feature_table = {
        'bgp': {
            'state': 'enabled',
            'has_global_scope': 'False',
            'has_per_asic_scope': 'True',
        },
        'radv': {
            'state': 'enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'False',
        },
        'syncd': {
            'state': 'enabled',
            'has_global_scope': 'false',   # lowercase — must also be handled
            'has_per_asic_scope': 'True',
        },
        'database': {
            'state': 'always_enabled',
            'has_global_scope': 'True',
            'has_per_asic_scope': 'True',
        },
    }
    mock_get_table.side_effect = {
        'FEATURE': feature_table,
        'DEVICE_METADATA': {'localhost': {'hwsku': 'test-sku'}},
    }.__getitem__
    sysmon = Sysmonitor()
    result = sysmon.get_all_service_list()
    # Host-level services with has_global_scope=False should be pruned
    assert 'bgp.service' not in result
    assert 'syncd.service' not in result
    # Global-scope services should remain
    assert 'radv.service' in result
    assert 'database.service' in result


@patch('health_checker.bmc_checker.device_info')
@patch('health_checker.bmc_checker.swsscommon')
def test_bmc_checker(mock_swss, mock_devinfo):
    from health_checker.bmc_checker import BmcChecker

    # No address configured
    mock_devinfo.get_bmc_address.return_value = None
    checker = BmcChecker()
    checker.check(Config())
    assert checker._info['BMC']['status'] == 'Not OK'

    # Link pre-check: link down
    mock_devinfo.get_bmc_address.return_value = '169.254.100.1'
    mock_swss.DBConnector.side_effect = None
    checker = BmcChecker()
    mock_chassis = MagicMock()
    mock_chassis.get_bmc_if_link_status.return_value = (False, 'bmc0 link is down')
    checker.check(Config(), mock_chassis)
    assert checker._info['BMC-Connectivity']['status'] == 'Not OK'
    assert 'bmc0 link is down' in checker._info['BMC-Connectivity']['message']

    # Link pre-check: peer unreachable
    mock_chassis.get_bmc_if_link_status.return_value = (
        False, 'bmc0 peer 169.254.100.1 unreachable')
    checker = BmcChecker()
    checker.check(Config(), mock_chassis)
    assert 'peer 169.254.100.1 unreachable' in checker._info['BMC-Connectivity']['message']

    # Link OK, connection failure
    mock_chassis.get_bmc_if_link_status.return_value = (True, '')
    mock_swss.DBConnector.side_effect = Exception('Connection refused')
    checker = BmcChecker()
    checker.check(Config(), mock_chassis)
    assert 'Cannot connect' in checker._info['BMC-Connectivity']['message']

    # Link OK, successful pull with mixed status (flat hash)
    mock_swss.DBConnector.side_effect = None
    mock_db = MagicMock()
    mock_db.hgetall.return_value = {
        'summary': 'Not OK',
        'last_updated': '2026-09-29T10:00:00Z',
        'polling_interval': '300',
        'database': '',
        'pmon': 'pmon is not running',
    }
    mock_swss.DBConnector.return_value = mock_db
    checker = BmcChecker()
    checker.check(Config(), mock_chassis)
    assert checker._info['database']['status'] == 'OK'
    assert checker._info['pmon']['status'] == 'Not OK'
    assert 'BMC-LastUpdate' in checker._info
    assert 'BMC-RefreshInterval' in checker._info


def test_get_bmc_if_link_status():
    from unittest.mock import mock_open
    from sonic_platform_base.chassis_base import ChassisBase

    chassis = ChassisBase()
    dev_patch = 'sonic_platform_base.chassis_base.device_info'
    sub_patch = 'sonic_platform_base.chassis_base.subprocess.run'
    bmc_data = {'bmc_if_name': 'bmc0', 'bmc_addr': '169.254.100.1'}

    # Not a BMC platform
    with patch(dev_patch) as m:
        m.is_switch_host.return_value = False
        m.is_switch_bmc.return_value = False
        assert chassis.get_bmc_if_link_status() == (False, "Platform does not support BMC")

    # BMC interface not configured
    with patch(dev_patch) as m:
        m.is_switch_host.return_value = True
        m.is_switch_bmc.return_value = False
        m.get_bmc_data.return_value = {}
        assert chassis.get_bmc_if_link_status() == (False, "BMC interface not configured in bmc.json")

    # bmc0 link down (sysfs operstate != up)
    with patch(dev_patch) as m, \
         patch('builtins.open', mock_open(read_data='down\n')):
        m.is_switch_host.return_value = True
        m.is_switch_bmc.return_value = False
        m.get_bmc_data.return_value = bmc_data
        link_state, message = chassis.get_bmc_if_link_status()
        assert link_state is False
        assert 'link is down' in message

    # bmc0 link up, ping fails
    with patch(dev_patch) as m, \
         patch('builtins.open', mock_open(read_data='up\n')), \
         patch(sub_patch, return_value=MagicMock(returncode=1)):
        m.is_switch_host.return_value = True
        m.is_switch_bmc.return_value = False
        m.get_bmc_data.return_value = bmc_data
        link_state, message = chassis.get_bmc_if_link_status()
        assert link_state is False
        assert 'unreachable' in message

    # bmc0 link up, ping OK
    with patch(dev_patch) as m, \
         patch('builtins.open', mock_open(read_data='up\n')), \
         patch(sub_patch, return_value=MagicMock(returncode=0)):
        m.is_switch_host.return_value = True
        m.is_switch_bmc.return_value = False
        m.get_bmc_data.return_value = bmc_data
        link_state, message = chassis.get_bmc_if_link_status()
        assert link_state is True
        assert message == ''


def test_healthd_full_stats():
    MockConnector.data = {}
    daemon = HealthDaemon()
    config = MagicMock()
    config.interval = 60
    stat = {
        'Services': {
            'redis': {'type': 'Process', 'status': 'OK', 'message': ''},
            'syncd': {'type': 'Process', 'status': 'Not OK',
                      'message': 'syncd is not running'},
        },
    }
    daemon._process_stat(MagicMock(), config, stat)
    table = MockConnector.data['SYSTEM_HEALTH_INFO']
    assert table['redis'] == ''
    assert table['syncd'] == 'syncd is not running'
    assert table['summary'] in ('OK', 'Not OK')
    assert 'last_updated' in table
    assert table['polling_interval'] == '60'
