import os
import sys

# TODO: Remove this if/else block once we no longer support Python 2
if sys.version_info.major == 3:
    from unittest import mock
else:
    # Expect the 'mock' package for python 2
    # https://pypi.python.org/pypi/mock
    import mock

import pytest
import json

from sonic_py_common import device_info

from .mock_swsscommon import SonicV2Connector

# TODO: Remove this if/else block once we no longer support Python 2
if sys.version_info.major == 3:
    BUILTINS = "builtins"
else:
    BUILTINS = "__builtin__"

MACHINE_CONF_CONTENTS = """\
onie_version=2016.11-5.1.0008-9600
onie_vendor_id=33049
onie_machine_rev=0
onie_arch=x86_64
onie_config_version=1
onie_build_date="2017-04-26T11:01+0300"
onie_partition_type=gpt
onie_kernel_version=4.10.11
onie_firmware=auto
onie_switch_asic=mlnx
onie_skip_ethmgmt_macs=yes
onie_machine=mlnx_msn2700
onie_platform=x86_64-mlnx_msn2700-r0"""

EXPECTED_GET_MACHINE_INFO_RESULT = {
    'onie_arch': 'x86_64',
    'onie_skip_ethmgmt_macs': 'yes',
    'onie_platform': 'x86_64-mlnx_msn2700-r0',
    'onie_machine_rev': '0',
    'onie_version': '2016.11-5.1.0008-9600',
    'onie_machine': 'mlnx_msn2700',
    'onie_config_version': '1',
    'onie_partition_type': 'gpt',
    'onie_build_date': '"2017-04-26T11:01+0300"',
    'onie_switch_asic': 'mlnx',
    'onie_vendor_id': '33049',
    'onie_firmware': 'auto',
    'onie_kernel_version': '4.10.11'
}

SONIC_VERISON_YML = """\
---
build_version: 'test_branch.1-a8fbac59d'
debian_version: '11.4'
kernel_version: '5.10.0-18-2-amd64'
asic_type: mellanox
asic_subtype: 'mellanox'
commit_id: 'a8fbac59d'
branch: 'test_branch'
release: 'master'
libswsscommon: 1.0.0
sonic_utilities: 1.2"""

SONIC_VERISON_YML_RESULT = {
    'build_version': 'test_branch.1-a8fbac59d',
    'debian_version': '11.4',
    'kernel_version': '5.10.0-18-2-amd64',
    'asic_type': 'mellanox',
    'asic_subtype': 'mellanox',
    'commit_id': 'a8fbac59d',
    'branch': 'test_branch',
    'release': 'master',
    'libswsscommon': '1.0.0',
    'sonic_utilities': 1.2
}

class TestDeviceInfo(object):
    @pytest.fixture(scope="class", autouse=True)
    def sanitize_environment(self):
        # Clear environment variables, in case a variable is set in the test
        # environment (e.g., PLATFORM) which could modify the behavior of sonic-py-common
        with mock.patch.dict(os.environ, {}, clear=True):
            yield

    @pytest.fixture(autouse=True)
    def clear_chassis_info(self):
        device_info.clear_is_chassis_cache()
        yield
        device_info.clear_is_chassis_cache()

    @pytest.fixture
    def chassis_paths(self, tmp_path, monkeypatch):
        monkeypatch.delenv("PLATFORM", raising=False)
        monkeypatch.setattr(device_info, "MACHINE_CONF_PATH", str(tmp_path / "machine.conf"))
        monkeypatch.setattr(device_info, "HOST_DEVICE_PATH", str(tmp_path / "device"))
        monkeypatch.setattr(device_info, "CONTAINER_PLATFORM_PATH", str(tmp_path / "platform"))
        platform_dir = tmp_path / "device" / "test-platform"
        platform_dir.mkdir(parents=True)
        return platform_dir

    def test_get_machine_info(self):
        with mock.patch("os.path.isfile") as mock_isfile:
            mock_isfile.return_value = True
            open_mocked = mock.mock_open(read_data=MACHINE_CONF_CONTENTS)
            with mock.patch("{}.open".format(BUILTINS), open_mocked):
                result = device_info.get_machine_info()
                assert result == EXPECTED_GET_MACHINE_INFO_RESULT
                open_mocked.assert_called_once_with("/host/machine.conf")

    def test_get_platform(self):
        with mock.patch("sonic_py_common.device_info.get_machine_info") as get_machine_info_mocked:
            get_machine_info_mocked.return_value = EXPECTED_GET_MACHINE_INFO_RESULT
            result = device_info.get_platform()
            assert result == "x86_64-mlnx_msn2700-r0"

    @pytest.mark.parametrize("options,native_options", [({}, False), ({"use_tcp": False}, True)])
    def test_get_chassis_info(self, options, native_options):
        with mock.patch.object(device_info, "SonicV2Connector", return_value=SonicV2Connector()) as connector:
            result = device_info.get_chassis_info(**options)
            connector.assert_called_once_with(use_unix_socket_path=native_options)
            truth = {"serial": SonicV2Connector.TEST_SERIAL,
                     "model": SonicV2Connector.TEST_MODEL,
                     "revision": SonicV2Connector.TEST_REV,
                     "switch_host_serial": SonicV2Connector.TEST_SWITCH_HOST_SERIAL}
            assert result == truth

    @mock.patch("os.path.isfile")
    def test_get_sonic_version(self, mock_isfile):
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data=SONIC_VERISON_YML)
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            for _ in range(0,5):
                assert device_info.get_sonic_version_info() == SONIC_VERISON_YML_RESULT
            # Assert the file was read only once
            open_mocked.assert_called_once_with(device_info.SONIC_VERSION_YAML_PATH)

    @mock.patch("sonic_py_common.device_info._get_localhost_metadata")
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent")
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info")
    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis")
    def test_is_chassis(self, mock_is_disaggregated_chassis, mock_localhost_info,
                        mock_version_info, mock_is_chassis_config_absent, mock_metadata):
        def metadata():
            value = mock_localhost_info.return_value
            return {"type": value, "switch_type": value, "platform": "test-platform"} if value else None

        mock_metadata.side_effect = metadata
        mock_localhost_info.return_value = "npu"
        mock_version_info.return_value = {"asic_type": "mellanox"}
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = False
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == False
        assert device_info.is_voq_chassis() == False
        assert device_info.is_packet_chassis() == False

        mock_localhost_info.return_value = "voq"
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = False
        assert device_info.is_voq_chassis() == True
        assert device_info.is_packet_chassis() == False
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == True

        mock_localhost_info.return_value = "voq"
        mock_is_disaggregated_chassis.return_value = True
        mock_is_chassis_config_absent.return_value = False
        assert device_info.is_voq_chassis() == True
        assert device_info.is_packet_chassis() == False
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == False

        mock_localhost_info.return_value = "voq"
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = True
        assert device_info.is_voq_chassis() == False
        assert device_info.is_packet_chassis() == False
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == False

        mock_localhost_info.return_value = "chassis-packet"
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = False
        assert device_info.is_voq_chassis() == False
        assert device_info.is_packet_chassis() == True
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == True

        mock_localhost_info.return_value = "SpineRouter"
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = False
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == True

        mock_localhost_info.return_value = "dummy-sup"
        mock_version_info.return_value = {"asic_type": "vs"}
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = False
        assert device_info.is_voq_chassis() == False
        assert device_info.is_packet_chassis() == False
        assert device_info.is_virtual_chassis() == True
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == True

        mock_localhost_info.return_value = None
        mock_version_info.return_value = None
        mock_is_disaggregated_chassis.return_value = False
        mock_is_chassis_config_absent.return_value = False
        assert device_info.is_voq_chassis() == False
        assert device_info.is_packet_chassis() == False
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() == False

    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent")
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info")
    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    def test_is_virtual_chassis_single_node(self, mock_localhost_info, mock_version_info, mock_is_chassis_config_absent):
        # A single-node vlab has no chassisdb.conf, so it is not a virtual
        # chassis regardless of its switch_type
        mock_version_info.return_value = {"asic_type": "vs"}
        mock_is_chassis_config_absent.return_value = True
        for switch_type in ["dummy-sup", "voq", "chassis-packet"]:
            mock_localhost_info.return_value = switch_type
            assert device_info.is_virtual_chassis() == False

        # Same setup with chassisdb.conf present is a virtual chassis
        mock_is_chassis_config_absent.return_value = False
        for switch_type in ["dummy-sup", "voq", "chassis-packet"]:
            mock_localhost_info.return_value = switch_type
            assert device_info.is_virtual_chassis() == True
    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    def test_get_hwsku_is_cached(self, mock_localhost_info):
        """A valid HwSKU is read from CONFIG_DB once and reused afterwards."""
        device_info.hwsku_info = None
        try:
            mock_localhost_info.return_value = "Mellanox-SN2700"
            for _ in range(5):
                assert device_info.get_hwsku() == "Mellanox-SN2700"
            mock_localhost_info.assert_called_once_with("hwsku", use_tcp=True)
        finally:
            device_info.hwsku_info = None

    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    def test_get_hwsku_does_not_cache_failure(self, mock_localhost_info):
        """A failed lookup must be retried, not cached, so a transient CONFIG_DB
           error does not pin an empty HwSKU for the lifetime of the process."""
        device_info.hwsku_info = None
        try:
            mock_localhost_info.return_value = None
            assert device_info.get_hwsku() is None
            assert device_info.get_hwsku() is None
            assert mock_localhost_info.call_count == 2

            mock_localhost_info.return_value = "Mellanox-SN2700"
            assert device_info.get_hwsku() == "Mellanox-SN2700"
            assert mock_localhost_info.call_count == 3
            # Now that a valid value is known, no further reads happen.
            assert device_info.get_hwsku() == "Mellanox-SN2700"
            assert mock_localhost_info.call_count == 3
        finally:
            device_info.hwsku_info = None

    @pytest.mark.parametrize("lookup, kwargs, expected_cache", [
        pytest.param("get_path_to_platform_dir", {}, None, id="platform-dir"),
        pytest.param("get_paths_to_platform_and_hwsku_dirs", {}, "test-sku", id="platform-and-hwsku-dirs"),
        pytest.param("get_path_to_port_config_file", {}, "test-sku", id="port-config"),
        pytest.param(
            "get_path_to_port_config_file", {"hwsku": "test-sku"}, None,
            id="port-config-explicit-hwsku",
        ),
    ])
    def test_device_paths_read_cold_metadata_over_unix(self, lookup, kwargs, expected_cache, tmp_path, monkeypatch):
        monkeypatch.delenv("PLATFORM", raising=False)
        monkeypatch.setattr(device_info, "MACHINE_CONF_PATH", str(tmp_path / "machine.conf"))
        monkeypatch.setattr(device_info, "HOST_DEVICE_PATH", str(tmp_path))
        monkeypatch.setattr(device_info, "CONTAINER_PLATFORM_PATH", str(tmp_path / "container-platform"))
        monkeypatch.setattr(device_info, "hwsku_info", None)
        platform_dir = tmp_path / "test-platform"
        hwsku_dir = platform_dir / "test-sku"
        hwsku_dir.mkdir(parents=True)
        port_config = hwsku_dir / "port_config.ini"
        port_config.touch()
        expected = {
            "get_path_to_platform_dir": str(platform_dir),
            "get_paths_to_platform_and_hwsku_dirs": (str(platform_dir), str(hwsku_dir)),
            "get_path_to_port_config_file": str(port_config),
        }
        connector = mock.Mock()
        db_hwsku = "database-sku" if "hwsku" in kwargs else "test-sku"
        connector.return_value.get_table.return_value = {
            "localhost": {"platform": "test-platform", "hwsku": db_hwsku},
        }
        monkeypatch.setattr(device_info, "ConfigDBConnector", connector)

        assert getattr(device_info, lookup)(use_tcp=False, **kwargs) == expected[lookup]
        assert connector.call_args_list
        assert all(
            call == mock.call(use_unix_socket_path=True) for call in connector.call_args_list
        ), connector.call_args_list
        assert device_info.hwsku_info == expected_cache

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_is_cached(self, mock_version_info, mock_config_absent,
                                  mock_disaggregated, mock_cfg_db):
        """is_chassis() is called once per port by some CLI commands. A non-chassis
           answer is cached too, so CONFIG_DB is not read again on every call."""
        mock_cfg_db.return_value.get_table.return_value = {"localhost": {"type": "LeafRouter", "platform": "test-platform"}}
        assert device_info.is_chassis() is False
        reads_by_first_call = mock_cfg_db.call_count
        # type and switch_type come from one read of DEVICE_METADATA
        assert reads_by_first_call == 1

        for _ in range(99):
            assert device_info.is_chassis() is False
        # Only the first call reads CONFIG_DB
        assert mock_cfg_db.call_count == reads_by_first_call

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_does_not_cache_failure(self, mock_version_info, mock_config_absent,
                                               mock_disaggregated, mock_cfg_db):
        """A failed lookup must be retried, not cached, so a transient CONFIG_DB error
           does not pin a wrong answer for the lifetime of the process."""
        reachable = False
        good = mock.MagicMock()
        good.get_table.return_value = {"localhost": {"type": "LeafRouter", "platform": "test-platform", "switch_type": "chassis-packet"}}

        def connector(**kwargs):
            if not reachable:
                raise Exception("CONFIG_DB not reachable")
            return good

        mock_cfg_db.side_effect = connector

        assert device_info.is_chassis() is False
        assert device_info.is_chassis_info is None

        reachable = True
        assert device_info.is_chassis() is True
        assert device_info.is_chassis_info is True

        # Now cached: CONFIG_DB is not read again
        reads_by_second_call = mock_cfg_db.call_count
        assert device_info.is_chassis() is True
        assert mock_cfg_db.call_count == reads_by_second_call

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_does_not_cache_partial_failure(self, mock_version_info, mock_config_absent,
                                                       mock_disaggregated, mock_cfg_db):
        """A read that fails after a successful one must not pin a wrong answer. The type and
           the switch type come from the same snapshot, so a failure on a later connection
           cannot leave a cached False behind a successful type read."""
        good = mock.MagicMock()
        good.get_table.return_value = {"localhost": {"type": "LeafRouter", "platform": "test-platform", "switch_type": "voq"}}
        # Fails on the first connection after the cache is cleared, then recovers
        mock_cfg_db.side_effect = [Exception("CONFIG_DB not reachable"), good]

        assert device_info.is_chassis() is False
        assert device_info.is_chassis_info is None

        assert device_info.is_chassis() is True
        assert device_info.is_chassis_info is True

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_caches_absent_switch_type(self, mock_version_info, mock_config_absent,
                                                  mock_disaggregated, mock_cfg_db):
        """A switch_type that is unset in a successfully read snapshot is a real answer,
           unlike a failed read, and is cached."""
        mock_cfg_db.return_value.get_table.return_value = {"localhost": {"type": "LeafRouter", "platform": "test-platform"}}
        assert device_info.is_chassis() is False
        assert device_info.is_chassis_info is False

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_does_not_cache_snapshot_without_type(self, mock_version_info, mock_config_absent,
                                                             mock_disaggregated, mock_cfg_db):
        """get_table() can return an incomplete table; without the device type the snapshot
           is treated as incomplete and retried."""
        mock_cfg_db.return_value.get_table.return_value = {}
        assert device_info.is_chassis() is False
        assert device_info.is_chassis_info is None

    @pytest.mark.parametrize("switch_type", ["voq", "chassis-packet"])
    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_later_connection_failure_cannot_poison_cache(
            self, mock_version_info, mock_config_absent, mock_disaggregated, mock_cfg_db, switch_type):
        """The device type is read successfully and a later CONFIG_DB connection fails. The
           switch_type checks reuse the snapshot instead of opening that connection, so the
           failure is never seen and cannot turn a chassis into a cached False."""
        good = mock.MagicMock()
        good.get_table.return_value = {"localhost": {"type": "LeafRouter", "platform": "test-platform", "switch_type": switch_type}}
        # The first connection works; any further one fails, as the voq and packet lookups
        # did when they each opened their own connection.
        mock_cfg_db.side_effect = [good, Exception("CONFIG_DB not reachable"),
                                   Exception("CONFIG_DB not reachable")]

        assert device_info.is_chassis() is True
        assert device_info.is_chassis_info is True
        assert mock_cfg_db.call_count == 1
        # Cached, and still correct after the connector has failed
        assert device_info.is_chassis() is True

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    def test_is_chassis_passes_snapshot_to_checks(
            self, mock_localhost_info, mock_version_info, mock_config_absent,
            mock_disaggregated, mock_cfg_db):
        """The checks receive the metadata snapshot without another CONFIG_DB read."""
        metadata = {"type": "LeafRouter", "platform": "test-platform", "switch_type": "voq"}
        mock_cfg_db.return_value.get_table.return_value = {"localhost": metadata}
        with mock.patch("sonic_py_common.device_info.is_voq_chassis", return_value=False) as voq, \
             mock.patch("sonic_py_common.device_info.is_packet_chassis", return_value=False) as packet, \
             mock.patch("sonic_py_common.device_info.is_virtual_chassis", return_value=False) as virtual:
            assert device_info.is_chassis() is False
        voq.assert_called_once_with(metadata)
        packet.assert_called_once_with(metadata)
        virtual.assert_called_once_with(metadata)
        mock_localhost_info.assert_not_called()

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_clear_is_chassis_cache_isolates_patched_helpers(
            self, mock_version_info, mock_config_absent, mock_disaggregated, mock_cfg_db):
        """Clearing the cache lets each test scenario use its own chassis helpers."""
        mock_cfg_db.return_value.get_table.return_value = {"localhost": {"type": "LeafRouter", "platform": "test-platform"}}
        assert device_info.is_chassis() is False
        with mock.patch.object(device_info, "is_voq_chassis", mock.MagicMock(return_value=True)):
            device_info.clear_is_chassis_cache()
            assert device_info.is_chassis() is True
        device_info.clear_is_chassis_cache()
        assert device_info.is_chassis() is False

    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={"asic_type": "vs"})
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    def test_chassis_checks_use_given_metadata(self, mock_localhost_info, mock_config_absent,
                                              mock_version_info):
        """Supplied metadata is used directly, including an absent switch_type."""
        assert device_info.is_voq_chassis({"switch_type": "voq"}) is True
        assert device_info.is_voq_chassis({"switch_type": "fabric"}) is True
        assert device_info.is_voq_chassis({"switch_type": "chassis-packet"}) is False
        assert device_info.is_packet_chassis({"switch_type": "chassis-packet"}) is True
        assert device_info.is_packet_chassis({"switch_type": "voq"}) is False
        assert device_info.is_virtual_chassis({"switch_type": "dummy-sup"}) is True
        assert device_info.is_virtual_chassis({"switch_type": "npu"}) is False
        for check in (device_info.is_voq_chassis, device_info.is_packet_chassis,
                      device_info.is_virtual_chassis):
            assert check({}) is False
            assert check({"switch_type": None}) is False
        mock_localhost_info.assert_not_called()

        mock_localhost_info.return_value = "voq"
        assert device_info.is_voq_chassis() is True
        mock_localhost_info.assert_called_once_with("switch_type")

    @pytest.mark.parametrize("cached_result", [None, False, True])
    @pytest.mark.parametrize("metadata, expected", [
        ({}, False),
        ({"type": "LeafRouter"}, False),
        ({"type": "SpineRouter"}, True),
        ({"type": "LeafRouter", "switch_type": "voq"}, True),
        ({"type": "LeafRouter", "switch_type": "chassis-packet"}, True),
    ])
    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.get_localhost_info")
    @mock.patch("sonic_py_common.device_info.is_disaggregated_chassis", return_value=False)
    @mock.patch("sonic_py_common.device_info.is_chassis_config_absent", return_value=False)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={})
    def test_is_chassis_uses_explicit_metadata(
            self, mock_version_info, mock_config_absent, mock_disaggregated,
            mock_localhost_info, mock_cfg_db, metadata, expected, cached_result):
        """A supplied snapshot bypasses the cache and does not seed or overwrite it."""
        device_info.is_chassis_info = cached_result

        assert device_info.is_chassis(localhost_metadata=metadata) is expected

        assert device_info.is_chassis_info is cached_result
        mock_cfg_db.assert_not_called()
        mock_localhost_info.assert_not_called()

    @pytest.mark.parametrize("options, native_options", [({}, False), ({"use_tcp": False}, True)])
    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    def test_get_localhost_metadata_uses_requested_transport(self, mock_cfg_db, options, native_options):
        metadata = {"type": "LeafRouter"}
        mock_cfg_db.return_value.get_table.return_value = {"localhost": metadata}

        assert device_info._get_localhost_metadata(**options) is metadata

        mock_cfg_db.assert_called_once_with(use_unix_socket_path=native_options)
        mock_cfg_db.return_value.connect.assert_called_once_with()
        mock_cfg_db.return_value.get_table.assert_called_once_with("DEVICE_METADATA")

    @pytest.mark.parametrize("switch_type, asic_type, disaggregated, has_chassis_config, expected", [
        ("voq", "mellanox", False, True, True),
        ("fabric", "mellanox", False, True, True),
        ("voq", "mellanox", True, True, False),
        ("dummy-sup", "vs", False, True, True),
        ("voq", "mellanox", False, False, False),
    ])
    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    def test_is_chassis_reuses_snapshot_platform(
            self, mock_cfg_db, chassis_paths, switch_type, asic_type,
            disaggregated, has_chassis_config, expected):
        """File checks must not depend on a later CONFIG_DB connection succeeding."""
        if has_chassis_config:
            (chassis_paths / device_info.CHASSIS_DB_CONF_FILENAME).touch()
        (chassis_paths / device_info.PLATFORM_ENV_CONF_FILENAME).write_text(
            "disaggregated_chassis={}\n".format(int(disaggregated)))
        good = mock.Mock()
        good.get_table.return_value = {"localhost": {
            "type": "LeafRouter", "switch_type": switch_type, "platform": "test-platform"}}
        mock_cfg_db.side_effect = [good, RuntimeError("CONFIG_DB unavailable after snapshot")]

        with mock.patch.object(device_info, "get_sonic_version_info", return_value={"asic_type": asic_type}):
            assert device_info.is_chassis() is expected
            assert device_info.is_chassis_info is expected
            assert device_info.is_chassis() is expected
        mock_cfg_db.assert_called_once_with(use_unix_socket_path=False)
        good.get_table.assert_called_once_with("DEVICE_METADATA")

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info", return_value={"asic_type": "mellanox"})
    def test_is_chassis_retries_snapshot_without_platform(
            self, mock_version_info, mock_cfg_db, chassis_paths):
        (chassis_paths / device_info.CHASSIS_DB_CONF_FILENAME).touch()
        metadata = {"type": "LeafRouter", "switch_type": "voq"}
        mock_cfg_db.return_value.get_table.side_effect = [
            {"localhost": metadata},
            {"localhost": dict(metadata, platform="test-platform")},
        ]

        assert device_info.is_chassis() is False
        assert device_info.is_chassis_info is None
        assert device_info.is_chassis() is True
        assert device_info.is_chassis_info is True
        assert device_info.is_chassis() is True
        assert mock_cfg_db.call_count == 2

    @pytest.mark.parametrize("platform_source", ["snapshot", "machine", "environment", "container"])
    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    def test_chassis_file_paths_preserve_platform_priority(
            self, mock_cfg_db, chassis_paths, platform_source, monkeypatch):
        base = chassis_paths.parents[1]
        paths = {
            "snapshot": chassis_paths,
            "machine": base / "device" / "machine-platform",
            "environment": base / "device" / "environment-platform",
            "container": base / "platform",
        }
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True)
            (path / device_info.CHASSIS_DB_CONF_FILENAME).touch()
            (path / device_info.PLATFORM_ENV_CONF_FILENAME).touch()
        # Only the container case has files at the fixed container path.
        if platform_source != "container":
            for path in paths["container"].iterdir():
                path.unlink()
        if platform_source in ("machine", "environment", "container"):
            (base / "machine.conf").write_text("onie_platform=machine-platform\n")
        if platform_source in ("environment", "container"):
            monkeypatch.setenv("PLATFORM", "environment-platform")
        metadata = {"platform": "test-platform"}

        assert device_info.get_chassis_db_conf_file_path(metadata) == str(
            paths[platform_source] / device_info.CHASSIS_DB_CONF_FILENAME)
        assert device_info.get_platform_env_conf_file_path(metadata) == str(
            paths[platform_source] / device_info.PLATFORM_ENV_CONF_FILENAME)
        mock_cfg_db.assert_not_called()

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    def test_chassis_file_paths_keep_database_fallback(self, mock_cfg_db, chassis_paths):
        (chassis_paths / device_info.CHASSIS_DB_CONF_FILENAME).touch()
        (chassis_paths / device_info.PLATFORM_ENV_CONF_FILENAME).touch()
        mock_cfg_db.return_value.get_table.return_value = {
            "localhost": {"platform": "test-platform"}}

        assert device_info.get_chassis_db_conf_file_path() == str(
            chassis_paths / device_info.CHASSIS_DB_CONF_FILENAME)
        assert device_info.get_platform_env_conf_file_path() == str(
            chassis_paths / device_info.PLATFORM_ENV_CONF_FILENAME)
        assert mock_cfg_db.call_count == 2

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    def test_get_localhost_info_is_not_cached(self, mock_cfg_db):
        mock_cfg_db.return_value.get_table.side_effect = [
            {"localhost": {"hostname": "sonic"}}, {"localhost": {"hostname": "renamed"}}]

        assert device_info.get_localhost_info("hostname") == "sonic"
        assert device_info.get_localhost_info("hostname") == "renamed"
        assert mock_cfg_db.call_count == 2

    @mock.patch("sonic_py_common.device_info.ConfigDBConnector", autospec=True)
    @mock.patch("sonic_py_common.device_info.get_sonic_version_info")
    @mock.patch("sonic_py_common.device_info.get_machine_info")
    def test_get_platform_info(self, mock_machine_info, mock_sonic_ver, mock_cfg_db, monkeypatch):
        monkeypatch.setattr(device_info, "hw_info_dict", {})
        monkeypatch.setattr(device_info, "hwsku_info", None)
        mock_cfg_inst = mock_cfg_db.return_value
        mock_cfg_inst.get_table.return_value = {"localhost": {"switch_type": "npu", "hwsku": "Mellanox-SN2700"}}
        mock_sonic_ver.return_value = SONIC_VERISON_YML_RESULT
        mock_machine_info.return_value = {"onie_platform" : "x86_64-mlnx_msn2700-r0"}
        for _ in range(0,5):
            hw_info_dict = device_info.get_platform_info()
            assert hw_info_dict["asic_type"] == "mellanox"
            assert hw_info_dict["platform"] == "x86_64-mlnx_msn2700-r0"
            assert hw_info_dict["hwsku"] == "Mellanox-SN2700"
            assert hw_info_dict["switch_type"] == "npu"
        mock_sonic_ver.assert_called_once()
        mock_cfg_inst.get_table.assert_called_once_with("DEVICE_METADATA")

    def test_get_platform_info_uses_unix_for_all_metadata(self, monkeypatch):
        monkeypatch.delenv("PLATFORM", raising=False)
        monkeypatch.setattr(device_info, "get_machine_info", lambda: {})
        monkeypatch.setattr(device_info, "hw_info_dict", {})
        monkeypatch.setattr(device_info, "hwsku_info", None)
        unix_db = mock.Mock()
        unix_db.get_table.return_value = {
            "localhost": {"platform": "test-platform", "hwsku": "test-sku", "switch_type": "dpu"}
        }

        with mock.patch.object(device_info, "ConfigDBConnector", return_value=unix_db) as connector:
            info = device_info.get_platform_info(use_tcp=False)
        connector.assert_called_once_with(use_unix_socket_path=True)
        unix_db.connect.assert_called_once_with()
        assert info["platform"] == "test-platform"
        assert info["hwsku"] == "test-sku"
        assert info["switch_type"] == "dpu"
        unix_db.get_table.assert_called_once_with("DEVICE_METADATA")

    @pytest.mark.parametrize(
        "metadata,expected_hwsku",
        [({}, "cached-sku"), ({"hwsku": ""}, "cached-sku"), ({"hwsku": "current-sku"}, "current-sku")],
        ids=["missing", "empty", "current"],
    )
    def test_get_platform_info_uses_cached_hwsku_as_fallback(self, monkeypatch, metadata, expected_hwsku):
        monkeypatch.setattr(device_info, "hw_info_dict", {})
        monkeypatch.setattr(device_info, "hwsku_info", "cached-sku")
        monkeypatch.setattr(device_info, "get_platform", mock.Mock(return_value="test-platform"))
        unix_db = mock.Mock()
        unix_db.get_table.return_value = {"localhost": metadata}

        with mock.patch.object(device_info, "ConfigDBConnector", return_value=unix_db) as connector:
            info = device_info.get_platform_info(use_tcp=False)
            assert info["hwsku"] == expected_hwsku
            assert device_info.get_platform_info(use_tcp=False) is info

        connector.assert_called_once_with(use_unix_socket_path=True)
        unix_db.get_table.assert_called_once_with("DEVICE_METADATA")

    @pytest.mark.parametrize("host_platform", ["host-platform", None])
    def test_get_platform_info_uses_host_platform_and_hwsku_with_supplied_connector(self, monkeypatch, host_platform):
        monkeypatch.delenv("PLATFORM", raising=False)
        monkeypatch.setattr(device_info, "get_machine_info", lambda: {})
        monkeypatch.setattr(device_info, "hw_info_dict", {})
        monkeypatch.setattr(device_info, "hwsku_info", None)
        host_db = mock.Mock()
        host_metadata = {"hwsku": "host-sku", "switch_type": "npu"}
        if host_platform is not None:
            host_metadata["platform"] = host_platform
        host_db.get_table.return_value = {"localhost": host_metadata}
        asic_db = mock.Mock()
        asic_db.get_table.return_value = {
            "localhost": {"platform": "asic-platform", "hwsku": "asic-sku", "switch_type": "voq"}
        }
        monkeypatch.setattr(device_info, "ConfigDBConnector", mock.Mock(return_value=host_db))

        info = device_info.get_platform_info(config_db=asic_db)
        assert info["platform"] == host_platform
        assert info["hwsku"] == "host-sku"
        assert info["switch_type"] == "voq"
        assert not device_info.hw_info_dict
        assert device_info.get_hwsku() == "host-sku"
        asic_db.connect.assert_not_called()
        asic_db.get_table.assert_called_once_with("DEVICE_METADATA")

    @pytest.mark.parametrize("read_host_first", [False, True])
    def test_platform_info_keeps_supplied_connector_out_of_host_cache(self, monkeypatch, read_host_first):
        monkeypatch.setattr(device_info, "hw_info_dict", {})
        monkeypatch.setattr(device_info, "hwsku_info", None)
        monkeypatch.setattr(device_info, "get_platform", mock.Mock(return_value="test-platform"))
        monkeypatch.setattr(device_info, "get_hwsku", mock.Mock(return_value="test-sku"))
        host_db = mock.Mock()
        host_db.get_table.return_value = {"localhost": {"switch_type": "npu", "hwsku": "test-sku"}}
        supplied_db = mock.Mock()
        supplied_db.get_table.return_value = {"localhost": {"switch_type": "voq"}}
        monkeypatch.setattr(device_info, "ConfigDBConnector", mock.Mock(return_value=host_db))

        if read_host_first:
            assert device_info.get_platform_info()["switch_type"] == "npu"
        assert device_info.get_platform_info(config_db=supplied_db)["switch_type"] == "voq"
        assert device_info.get_platform_info()["switch_type"] == "npu"
        supplied_db.connect.assert_not_called()
        supplied_db.get_table.assert_called_once_with("DEVICE_METADATA")
        host_db.get_table.assert_called_once_with("DEVICE_METADATA")

    @pytest.mark.parametrize(
        "first_metadata",
        [None, {"localhost": {"switch_type": "npu"}}],
        ids=["connection-failed", "incomplete-metadata"],
    )
    def test_platform_info_retries_failed_host_lookup(self, monkeypatch, first_metadata):
        monkeypatch.setattr(device_info, "hw_info_dict", {})
        monkeypatch.setattr(device_info, "hwsku_info", None)
        monkeypatch.setattr(device_info, "get_platform", mock.Mock(return_value="test-platform"))
        first_db = mock.Mock()
        if first_metadata is None:
            first_db.connect.side_effect = ConnectionError("CONFIG_DB unavailable")
        else:
            first_db.get_table.return_value = first_metadata
        unix_db = mock.Mock()
        unix_db.get_table.return_value = {"localhost": {"switch_type": "npu", "hwsku": "test-sku"}}
        connector = mock.Mock(side_effect=[first_db, unix_db])
        monkeypatch.setattr(device_info, "ConfigDBConnector", connector)

        partial_info = device_info.get_platform_info()
        assert partial_info["hwsku"] is None
        assert not device_info.hw_info_dict

        info = device_info.get_platform_info(use_tcp=False)
        assert info["hwsku"] == "test-sku"
        assert info["switch_type"] == "npu"
        assert device_info.get_platform_info() is info
        assert connector.call_args_list == [
            mock.call(use_unix_socket_path=False),
            mock.call(use_unix_socket_path=True),
        ]
        unix_db.connect.assert_called_once_with()
        unix_db.get_table.assert_called_once_with("DEVICE_METADATA")

    @mock.patch("os.path.isfile")
    @mock.patch("{}.open".format(BUILTINS))
    @mock.patch("sonic_py_common.device_info.get_path_to_platform_dir")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_get_platform_json_data(self, mock_get_platform, mock_get_path_to_platform_dir, mock_open, mock_isfile):
        mock_get_platform.return_value = "x86_64-mlnx_msn2700-r0"
        mock_get_path_to_platform_dir.return_value = "/usr/share/sonic/device"
        mock_isfile.return_value = True
        platform_json_data = {
            "chassis": {
                "name": "MSN2700"
            }
        }
        open_mocked = mock.mock_open(read_data=json.dumps(platform_json_data))
        mock_open.side_effect = open_mocked

        result = device_info.get_platform_json_data()
        assert result == platform_json_data
        assert mock_open.call_count == 1

        # Test case where platform is None
        mock_get_platform.return_value = None
        result = device_info.get_platform_json_data()
        assert result is None

        # Test case where platform path is None
        mock_get_platform.return_value = "x86_64-mlnx_msn2700-r0"
        mock_get_path_to_platform_dir.return_value = None
        result = device_info.get_platform_json_data()
        assert result is None

        # Test case where platform.json file does not exist
        mock_get_path_to_platform_dir.return_value = "/usr/share/sonic/device"
        mock_isfile.return_value = False
        result = device_info.get_platform_json_data()
        assert result is None

        # Test case where JSON decoding fails
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="invalid json")
        mock_open.side_effect = open_mocked
        result = device_info.get_platform_json_data()
        assert result is None

        # Test case where the platform directory cannot be located
        mock_get_path_to_platform_dir.side_effect = OSError("Failed to locate platform directory")
        result = device_info.get_platform_json_data()
        assert result is None
        mock_get_path_to_platform_dir.side_effect = None

    @mock.patch("os.path.isfile")
    @mock.patch("{}.open".format(BUILTINS))
    @mock.patch("sonic_py_common.device_info.get_path_to_platform_dir")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_get_cpo_data(self, mock_get_platform, mock_get_platform_dir, mock_open, mock_isfile):
        mock_get_platform.return_value = "x86_64-vendor_cpo-r0"
        mock_get_platform_dir.return_value = "/usr/share/sonic/device/x86_64-vendor_cpo-r0"

        cpo_data = {
            "devices": {
                "OE1": {
                    "device_type": "optical_engine",
                    "max_banks": 2,
                    "asic_lanes": "41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56",
                    "i2c_path": "/sys/bus/i2c/devices/32-0050"
                },
                "ELS1": {
                    "device_type": "external_laser_source",
                    "lasers": 4,
                    "max_banks": 1,
                    "laser_to_asic_lane_mapping": {
                        "1": "41,42,43,44",
                        "2": "45,46,47,48",
                        "3": "49,50,51,52",
                        "4": "53,54,55,56"
                    },
                    # example vendor-specific field; must pass through verbatim.
                    "elsfp_sysfs_path": "/sys/bus/i2c/devices/33-0051"
                }
            },
            "interfaces": {
                "Ethernet0": {
                    "associated_devices": [
                        {"device_id": "OE1", "bank": 0},
                        {"device_id": "ELS1", "bank": 0}
                    ]
                },
                "Ethernet8": {
                    "associated_devices": [
                        {"device_id": "OE1", "bank": 1},
                        {"device_id": "ELS1", "bank": 0}
                    ]
                }
            }
        }

        # Happy path: lane strings normalized, vendor field untouched.
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data=json.dumps(cpo_data))
        mock_open.side_effect = open_mocked
        result = device_info.get_cpo_data()
        assert result["devices"]["OE1"]["asic_lanes"] == [41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56]
        assert result["devices"]["ELS1"]["laser_to_asic_lane_mapping"] == {
            1: [41, 42, 43, 44],
            2: [45, 46, 47, 48],
            3: [49, 50, 51, 52],
            4: [53, 54, 55, 56],
        }
        assert result["devices"]["ELS1"]["elsfp_sysfs_path"] == "/sys/bus/i2c/devices/33-0051"
        assert result["interfaces"]["Ethernet0"]["associated_devices"] == [
            {"device_id": "OE1", "bank": 0},
            {"device_id": "ELS1", "bank": 0},
        ]
        assert result["interfaces"]["Ethernet8"]["associated_devices"] == [
            {"device_id": "OE1", "bank": 1},
            {"device_id": "ELS1", "bank": 0},
        ]

        # The file is read from the platform directory.
        opened_path = mock_open.call_args[0][0]
        assert opened_path == "/usr/share/sonic/device/x86_64-vendor_cpo-r0/cpo.json"

        # Returns None when the file does not exist.
        mock_isfile.return_value = False
        assert device_info.get_cpo_data() is None

        # Returns None when the platform directory cannot be located.
        mock_isfile.return_value = True
        mock_get_platform_dir.side_effect = OSError("Failed to locate platform directory")
        assert device_info.get_cpo_data() is None
        mock_get_platform_dir.side_effect = None

        # Returns None when platform is not set.
        mock_isfile.return_value = True
        mock_open.side_effect = mock.mock_open(read_data=json.dumps(cpo_data))
        mock_get_platform.return_value = None
        assert device_info.get_cpo_data() is None

        # Returns None when the JSON is invalid.
        mock_get_platform.return_value = "x86_64-vendor_cpo-r0"
        mock_open.side_effect = mock.mock_open(read_data="invalid json")
        assert device_info.get_cpo_data() is None

    @mock.patch("sonic_py_common.device_info.get_platform_json_data")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_is_smartswitch(self, mock_get_platform, mock_get_platform_json_data):
        # Test case where platform is None
        mock_get_platform.return_value = None
        assert device_info.is_smartswitch() == False

        # Test case where platform.json data is None
        mock_get_platform.return_value="x86_64-mlnx_msn2700-r0"
        mock_get_platform_json_data.return_value=None
        assert device_info.is_smartswitch() == False

        # Test case where platform.json data does not contain "DPUS"
        mock_get_platform_json_data.return_value={}
        assert device_info.is_smartswitch() == False

        # Test case where platform.json data contains "DPUS"
        mock_get_platform_json_data.return_value={"DPUS": {}}
        assert device_info.is_smartswitch() == True

    @mock.patch("sonic_py_common.device_info.get_platform_json_data")
    @mock.patch("sonic_py_common.device_info.is_smartswitch")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_is_dpu(self, mock_get_platform, mock_is_smartswitch, mock_get_platform_json_data):
        # Test case where platform is None
        mock_get_platform.return_value=None
        assert device_info.is_dpu() == False

        # Test case where platform is not a smart switch
        mock_get_platform.return_value="x86_64-mlnx_msn2700-r0"
        mock_is_smartswitch.return_value=False
        assert device_info.is_dpu() == False

        # Test case where platform is a smart switch but no DPU data in platform.json
        mock_is_smartswitch.return_value=True
        mock_get_platform_json_data.return_value={}
        assert device_info.is_dpu() == False

        # Test case where platform is a smart switch and DPU data is present in platform.json
        mock_get_platform_json_data.return_value={"DPU": {}}
        assert device_info.is_dpu() == True

        # Test case where platform is a smart switch and DPU data is present in platform.json
        mock_get_platform_json_data.return_value={"DPUS": {}}
        assert device_info.is_dpu() == False

    @mock.patch("sonic_py_common.device_info.get_platform_json_data")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_get_dpu_info(self, mock_get_platform, mock_get_platform_json_data):
        # Test case where platform is None
        mock_get_platform.return_value = None
        assert device_info.get_dpu_info() == {}

        # Test case where platform.json data is None
        mock_get_platform.return_value = "x86_64-mlnx_msn2700-r0"
        mock_get_platform_json_data.return_value = None
        assert device_info.get_dpu_info() == {}

        # Test case where platform.json data does not contain "DPUS" or "DPU"
        mock_get_platform_json_data.return_value = {}
        assert device_info.get_dpu_info() == {}

        # Test case where platform.json data contains "DPUS"
        mock_get_platform_json_data.return_value = {"DPUS": {"dpu0": {}, "dpu1": {}}}
        assert device_info.get_dpu_info() == {"dpu0": {}, "dpu1": {}}

        # Test case where platform.json data contains "DPU"
        mock_get_platform_json_data.return_value = {"DPU": {"dpu0": {}}}
        assert device_info.get_dpu_info() == {"dpu0": {}}

        # Test case where platform.json data does not contain "DPU" or "DPUS"
        mock_get_platform_json_data.return_value = {"chassis": {}}
        assert device_info.get_dpu_info() == {}

    @mock.patch("sonic_py_common.device_info.get_platform_json_data")
    @mock.patch("sonic_py_common.device_info.is_dpu")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_get_num_dpus(self, mock_get_platform, mock_is_dpu, mock_get_platform_json_data):
        # Test case where platform is None
        mock_get_platform.return_value = None
        assert device_info.get_num_dpus() == 0

        # Test case where platform is a DPU
        mock_get_platform.return_value = "x86_64-mlnx_msn2700-r0"
        mock_is_dpu.return_value = True
        assert device_info.get_num_dpus() == 0

        # Test case where platform.json data is None
        mock_is_dpu.return_value = False
        mock_get_platform_json_data.return_value = None
        assert device_info.get_num_dpus() == 0

        # Test case where platform.json data does not contain DPUs
        mock_get_platform_json_data.return_value = {}
        assert device_info.get_num_dpus() == 0

        # Test case where platform.json data contains DPUs
        mock_get_platform_json_data.return_value = {"DPUS": {"dpu0": {}, "dpu1": {}}}
        assert device_info.get_num_dpus() == 2

    @mock.patch("sonic_py_common.device_info.get_platform_json_data")
    @mock.patch("sonic_py_common.device_info.is_dpu")
    @mock.patch("sonic_py_common.device_info.get_platform")
    def test_get_dpu_list(self, mock_get_platform, mock_is_dpu, mock_get_platform_json_data):
        # Test case where platform is None
        mock_get_platform.return_value = None
        assert device_info.get_dpu_list() == []

        # Test case where platform is a DPU
        mock_get_platform.return_value = "x86_64-mlnx_msn2700-r0"
        mock_is_dpu.return_value = True
        assert device_info.get_dpu_list() == []

        # Test case where platform.json data is None
        mock_is_dpu.return_value = False
        mock_get_platform_json_data.return_value = None
        assert device_info.get_dpu_list() == []

        # Test case where platform.json data does not contain DPUs
        mock_get_platform_json_data.return_value = {}
        assert device_info.get_dpu_list() == []

        # Test case where platform.json data contains DPUs
        mock_get_platform_json_data.return_value = {"DPUS": {"dpu0": {}, "dpu1": {}}}
        assert device_info.get_dpu_list() == ["dpu0", "dpu1"]

    @mock.patch("os.path.isfile")
    def test_get_chassis_db_address(self, mock_isfile):
        # File does not exist — should return None
        mock_isfile.return_value = False
        assert device_info.get_chassis_db_address() is None

        # File exists with a valid chassis_db_address entry
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="chassis_db_address=10.1.0.1\n")
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            assert device_info.get_chassis_db_address() == "10.1.0.1"

        # File exists but contains no chassis_db_address key
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="some_other_key=value\n")
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            assert device_info.get_chassis_db_address() is None

        # Key is present but value should be stripped of whitespace
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="chassis_db_address=10.1.0.2  \n")
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            assert device_info.get_chassis_db_address() == "10.1.0.2"

    @mock.patch("os.path.isfile")
    def test_get_smartswitch_midplane_ip(self, mock_isfile):
        # File does not exist — should return None
        mock_isfile.return_value = False
        assert device_info.get_smartswitch_midplane_ip() is None

        # File exists with a valid Address entry
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="[Network]\nAddress=169.254.200.254/24\n")
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            assert device_info.get_smartswitch_midplane_ip() == "169.254.200.254"

        # File exists but contains no Address key
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="[Network]\nLinkLocalAddressing=no\n")
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            assert device_info.get_smartswitch_midplane_ip() is None

        # Address entry without prefix length
        mock_isfile.return_value = True
        open_mocked = mock.mock_open(read_data="[Network]\nAddress=169.254.200.254\n")
        with mock.patch("{}.open".format(BUILTINS), open_mocked):
            assert device_info.get_smartswitch_midplane_ip() == "169.254.200.254"

    # ------------------------------------------------------------------
    # Tests for BMC platform detection APIs
    # ------------------------------------------------------------------

    PLATFORM_ENV_BMC_CONTENTS = """\
switch_bmc=1
liquid_cooled=true
"""

    PLATFORM_ENV_HOST_CONTENTS = """\
switch_host=1
liquid_cooled=true
"""

    @mock.patch("sonic_py_common.device_info.get_platform_env_conf_file_path")
    def test_is_switch_bmc(self, mock_get_env_path):
        # platform_env.conf not found
        mock_get_env_path.return_value = None
        assert device_info.is_switch_bmc() is False

        open_bmc = mock.mock_open(read_data=self.PLATFORM_ENV_BMC_CONTENTS)
        with mock.patch("{}.open".format(BUILTINS), open_bmc):
            mock_get_env_path.return_value = "/usr/share/sonic/platform/platform_env.conf"
            assert device_info.is_switch_bmc() is True

        open_host = mock.mock_open(read_data=self.PLATFORM_ENV_HOST_CONTENTS)
        with mock.patch("{}.open".format(BUILTINS), open_host):
            assert device_info.is_switch_bmc() is False

    @mock.patch("sonic_py_common.device_info.get_platform_env_conf_file_path")
    def test_is_switch_host(self, mock_get_env_path):
        # platform_env.conf not found
        mock_get_env_path.return_value = None
        assert device_info.is_switch_host() is False

        open_host = mock.mock_open(read_data=self.PLATFORM_ENV_HOST_CONTENTS)
        with mock.patch("{}.open".format(BUILTINS), open_host):
            mock_get_env_path.return_value = "/usr/share/sonic/platform/platform_env.conf"
            assert device_info.is_switch_host() is True

        open_bmc = mock.mock_open(read_data=self.PLATFORM_ENV_BMC_CONTENTS)
        with mock.patch("{}.open".format(BUILTINS), open_bmc):
            assert device_info.is_switch_host() is False

    @mock.patch("os.path.exists")
    def test_get_bmc_data(self, mock_exists):
        BMC_GLOBAL = '{"bmc_if_name": "bmc0", "bmc_if_addr": "169.254.100.2", ' \
                     '"bmc_addr": "169.254.100.1", "bmc_net_mask": "255.255.255.252"}'

        # /etc/sonic/bmc.json present – data is returned
        mock_exists.side_effect = lambda path: path == device_info.GLOBAL_BMC_DATA_FILE
        with mock.patch("{}.open".format(BUILTINS),
                        mock.mock_open(read_data=BMC_GLOBAL)):
            result = device_info.get_bmc_data()
        assert result is not None
        assert result["bmc_addr"] == "169.254.100.1"
        assert result["bmc_if_name"] == "bmc0"

        # /etc/sonic/bmc.json absent – None is returned
        mock_exists.side_effect = lambda p: False
        result = device_info.get_bmc_data()
        assert result is None

    @mock.patch("sonic_py_common.device_info.get_bmc_data")
    def test_get_bmc_address(self, mock_bmc_data):
        BMC_DATA = {
            "bmc_if_name": "bmc0",
            "bmc_if_addr": "169.254.100.2",
            "bmc_addr": "169.254.100.1",
            "bmc_net_mask": "255.255.255.252"
        }

        mock_bmc_data.return_value = None
        assert device_info.get_bmc_address() is None

        mock_bmc_data.return_value = BMC_DATA
        assert device_info.get_bmc_address() == "169.254.100.1"

    @mock.patch("sonic_py_common.device_info.get_bmc_data")
    def test_get_switch_host_address(self, mock_bmc_data):
        BMC_DATA = {
            "bmc_if_name": "bmc0",
            "bmc_if_addr": "169.254.100.2",
            "bmc_addr": "169.254.100.1",
            "bmc_net_mask": "255.255.255.252"
        }

        mock_bmc_data.return_value = None
        assert device_info.get_switch_host_address() is None

        mock_bmc_data.return_value = BMC_DATA
        assert device_info.get_switch_host_address() == "169.254.100.2"

    @mock.patch("sonic_py_common.device_info.get_expected_asic_list_file_path")
    def test_get_expected_asic_list_no_file(self, mock_path):
        # No file path resolved -> early return [] (does not import/parse yaml).
        mock_path.return_value = None
        assert device_info.get_expected_asic_list() == []

    @mock.patch("os.path.exists")
    @mock.patch("sonic_py_common.device_info.get_expected_asic_list_file_path")
    def test_get_expected_asic_list_missing_file(self, mock_path, mock_exists):
        # Path resolved but file absent -> early return [].
        mock_path.return_value = "/x/expected_asic_list"
        mock_exists.return_value = False
        assert device_info.get_expected_asic_list() == []

    @mock.patch("{}.open".format(BUILTINS), new_callable=mock.mock_open, read_data="[0, 1, 4, 5]")
    @mock.patch("os.path.exists")
    @mock.patch("sonic_py_common.device_info.get_expected_asic_list_file_path")
    def test_get_expected_asic_list_valid(self, mock_path, mock_exists, mock_open):
        # A valid YAML list is returned as-is.
        mock_path.return_value = "/x/expected_asic_list"
        mock_exists.return_value = True
        assert device_info.get_expected_asic_list() == [0, 1, 4, 5]
        mock_open.assert_called_once_with("/x/expected_asic_list")

    @mock.patch("{}.open".format(BUILTINS), new_callable=mock.mock_open, read_data="")
    @mock.patch("os.path.exists")
    @mock.patch("sonic_py_common.device_info.get_expected_asic_list_file_path")
    def test_get_expected_asic_list_empty_file(self, mock_path, mock_exists, mock_open):
        # Empty file -> yaml.safe_load returns None -> normalized to [].
        mock_path.return_value = "/x/expected_asic_list"
        mock_exists.return_value = True
        assert device_info.get_expected_asic_list() == []
        mock_open.assert_called_once_with("/x/expected_asic_list")

    @mock.patch("{}.open".format(BUILTINS), new_callable=mock.mock_open, read_data="not_a_list: true")
    @mock.patch("os.path.exists")
    @mock.patch("sonic_py_common.device_info.get_expected_asic_list_file_path")
    def test_get_expected_asic_list_non_list(self, mock_path, mock_exists, mock_open):
        # Non-list YAML content -> normalized to [].
        mock_path.return_value = "/x/expected_asic_list"
        mock_exists.return_value = True
        assert device_info.get_expected_asic_list() == []
        mock_open.assert_called_once_with("/x/expected_asic_list")

    @mock.patch("sonic_py_common.device_info.get_path_to_hwsku_dir")
    def test_get_bmc_os(self, mock_get_hwsku_dir, tmp_path):
        mock_get_hwsku_dir.return_value = str(tmp_path)
        bmc_os_file = tmp_path / device_info.BMC_OS_FILE

        # File does not exist
        assert device_info.get_bmc_os() == device_info.BMC_OS_DEFAULT

        bmc_os_file.write_text(json.dumps({'os': device_info.BMC_OS_SONIC}))
        assert device_info.get_bmc_os() == device_info.BMC_OS_SONIC

        bmc_os_file.write_text(json.dumps({'os': device_info.BMC_OS_OPENBMC}))
        assert device_info.get_bmc_os() == device_info.BMC_OS_OPENBMC

        bmc_os_file.write_text(json.dumps({'os': 'linux'}))
        assert device_info.get_bmc_os() == device_info.BMC_OS_DEFAULT

        bmc_os_file.write_text(json.dumps({}))
        assert device_info.get_bmc_os() == device_info.BMC_OS_DEFAULT

        bmc_os_file.write_text("invalid json")
        assert device_info.get_bmc_os() == device_info.BMC_OS_DEFAULT

        mock_get_hwsku_dir.side_effect = OSError("Failed to locate platform directory")
        assert device_info.get_bmc_os() == device_info.BMC_OS_DEFAULT

    @classmethod
    def teardown_class(cls):
        print("TEARDOWN")


def test_runtime_metadata_uses_supplied_hwsku(monkeypatch, tmp_path):
    monkeypatch.setattr(device_info, "is_chassis", lambda: False)
    monkeypatch.setattr(device_info, "is_multi_npu", lambda: False)
    monkeypatch.setattr(device_info, "is_macsec_supported", lambda: 0)
    monkeypatch.setattr(device_info, "get_platform", lambda *, use_tcp=True: "test-platform")
    monkeypatch.setattr(device_info, "get_path_to_platform_dir", lambda *, use_tcp=True: str(tmp_path))
    sku_path = tmp_path / "test-sku"
    sku_path.mkdir()
    (sku_path / "port_config.ini").touch()

    with mock.patch.object(device_info, "get_hwsku", side_effect=AssertionError("Unexpected CONFIG_DB read")):
        metadata = device_info.get_device_runtime_metadata(hwsku="test-sku")

    assert metadata["DEVICE_RUNTIME_METADATA"]["ETHERNET_PORTS_PRESENT"] is True
