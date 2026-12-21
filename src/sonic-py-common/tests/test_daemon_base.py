import sys

if sys.version_info.major == 3:
    from unittest import mock
else:
    import mock

import pytest

from sonic_py_common import daemon_base


class TestDaemonBase:

    def _make_swss_mock(self):
        mock_swsscommon_inner = mock.MagicMock()
        mock_swsscommon_outer = mock.MagicMock()
        mock_swsscommon_outer.swsscommon = mock_swsscommon_inner
        return mock_swsscommon_outer, mock_swsscommon_inner

    @pytest.mark.parametrize("authenticate", [False, True])
    @pytest.mark.parametrize("use_tcp", [None, True, False])
    @pytest.mark.parametrize("db_name,namespace", [
        ("CONFIG_DB", daemon_base.EMPTY_NAMESPACE),
        ("APPL_DB", "asic0"),
        ("STATE_DB", "asic1"),
    ])
    def test_db_connect(self, use_tcp, db_name, namespace, authenticate):
        outer, inner = self._make_swss_mock()
        kwargs = {"namespace": namespace} if namespace else {}
        if use_tcp is not None:
            kwargs["use_tcp"] = use_tcp
        kwargs["authenticate"] = authenticate
        with mock.patch.dict("sys.modules",
                             {"swsscommon": outer,
                              "swsscommon.swsscommon": inner}):
            connector = daemon_base.db_connect(db_name, **kwargs)
        inner.DBConnector.assert_called_once_with(
            db_name, daemon_base.REDIS_TIMEOUT_MSECS,
            True if use_tcp is None else use_tcp, namespace,
            *([True] if authenticate else []))
        inner.SonicDBConfig.getDbPort.assert_not_called()
        assert connector is inner.DBConnector.return_value

    def test_db_connect_positional_namespace(self):
        outer, inner = self._make_swss_mock()
        with mock.patch.dict("sys.modules",
                             {"swsscommon": outer,
                              "swsscommon.swsscommon": inner}):
            daemon_base.db_connect("STATE_DB", "asic0", use_tcp=False)
        inner.DBConnector.assert_called_once_with(
            "STATE_DB", daemon_base.REDIS_TIMEOUT_MSECS, False, "asic0")
        inner.SonicDBConfig.getDbPort.assert_not_called()

    def test_db_connect_authenticated_unix(self):
        outer, inner = self._make_swss_mock()
        with mock.patch.dict("sys.modules",
                             {"swsscommon": outer,
                              "swsscommon.swsscommon": inner}):
            connector = daemon_base.db_connect("STATE_DB", "asic0", use_tcp=False, authenticate=True)
        inner.DBConnector.assert_called_once_with("STATE_DB", daemon_base.REDIS_TIMEOUT_MSECS, False, "asic0", True)
        assert connector is inner.DBConnector.return_value

    @pytest.mark.parametrize("kwargs,expected_transport", [({}, True), ({"use_tcp": False}, False)])
    def test_load_platform_util_transport(self, tmp_path, kwargs, expected_transport):
        plugin_dir = tmp_path / "plugins"
        plugin_dir.mkdir()
        (plugin_dir / "test_platform_util.py").write_text("class PlatformUtil:\n    pass\n")

        with mock.patch.object(daemon_base.device_info, "get_paths_to_platform_and_hwsku_dirs",
                               return_value=(str(tmp_path), str(tmp_path / "sku"))) as get_paths:
            platform_util = daemon_base.DaemonBase("test").load_platform_util(
                "test_platform_util", "PlatformUtil", **kwargs)

        get_paths.assert_called_once_with(use_tcp=expected_transport)
        assert type(platform_util).__name__ == "PlatformUtil"

    def test_db_connect_remote(self):
        """db_connect_remote uses DBConnector(db_id, host, port, timeout)."""
        outer, inner = self._make_swss_mock()
        with mock.patch.dict("sys.modules",
                             {"swsscommon": outer,
                              "swsscommon.swsscommon": inner}):
            daemon_base.db_connect_remote(6, "redis_bmc", 6379)
        inner.DBConnector.assert_called_once_with(
            6, "redis_bmc", 6379, daemon_base.REDIS_TIMEOUT_MSECS)
        inner.SonicDBConfig.getDbPort.assert_not_called()

    def test_db_connect_remote_default_port(self):
        """db_connect_remote defaults to port 6379."""
        outer, inner = self._make_swss_mock()
        with mock.patch.dict("sys.modules",
                             {"swsscommon": outer,
                              "swsscommon.swsscommon": inner}):
            daemon_base.db_connect_remote(4, "redis_switch_host")
        inner.DBConnector.assert_called_once_with(
            4, "redis_switch_host", 6379, daemon_base.REDIS_TIMEOUT_MSECS)
        inner.SonicDBConfig.getDbPort.assert_not_called()
