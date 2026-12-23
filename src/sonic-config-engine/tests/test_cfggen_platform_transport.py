import os
from pathlib import Path
import runpy
import sys
from unittest.mock import Mock

import pytest

from sonic_py_common import device_info


@pytest.mark.parametrize("local_platform", [None, "machine-platform"])
def test_unix_minigraph_uses_one_host_platform(tmp_path, monkeypatch, local_platform):
    script = Path(__file__).resolve().parents[1] / "sonic-cfggen"
    main = runpy.run_path(str(script))["main"]
    machine_conf = tmp_path / "machine.conf"
    if local_platform:
        machine_conf.write_text(f"onie_platform={local_platform}\n")
    monkeypatch.setattr(device_info, "MACHINE_CONF_PATH", str(machine_conf))
    monkeypatch.delenv("PLATFORM", raising=False)
    monkeypatch.setattr(sys, "argv", [str(script), "--redis-unix-socket", "-m", "minigraph.xml"])

    host_config_db = Mock()
    host_config_db.get_table.return_value = {"localhost": {"platform": "database-platform"}}
    connect_host_socket = Mock(return_value=host_config_db)
    unexpected_connector = Mock(side_effect=AssertionError("Unexpected metadata connector"))
    monkeypatch.setattr(device_info, "ConfigDBConnector", unexpected_connector)
    monkeypatch.setitem(main.__globals__, "db_connect_configdb", connect_host_socket)
    monkeypatch.setitem(main.__globals__, "load_namespace_config", lambda: None)

    expected_platform = local_platform or "database-platform"

    def parse_minigraph(_filename, platform, **_kwargs):
        assert platform == expected_platform
        assert device_info.get_platform() == expected_platform
        return {}

    monkeypatch.setitem(main.__globals__, "parse_xml", parse_minigraph)
    try:
        main()
    finally:
        os.environ.pop("PLATFORM", None)

    unexpected_connector.assert_not_called()
    if local_platform:
        connect_host_socket.assert_not_called()
    else:
        connect_host_socket.assert_called_once_with()
        host_config_db.get_table.assert_called_once_with("DEVICE_METADATA")
