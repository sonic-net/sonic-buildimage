import os
import runpy
import sys

import pytest
from sonic_py_common import device_info
from swsscommon import swsscommon

try:
    from unittest.mock import Mock
except ImportError:
    from mock import Mock


@pytest.mark.parametrize(
    "args, use_unix_socket",
    [(["-d"], False), (["-d", "--redis-unix-socket"], True)],
    ids=["default-tcp", "explicit-unix-socket"],
)
def test_from_db_selects_transport_for_non_root(monkeypatch, args, use_unix_socket):
    cfggen = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sonic-cfggen")
    connector = Mock()
    connector.return_value.get_config.return_value = {}
    monkeypatch.setattr(swsscommon, "ConfigDBPipeConnector", connector)
    monkeypatch.setattr(device_info, "get_platform", lambda config_db=None: "test-platform")
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    monkeypatch.setattr(sys, "argv", [cfggen] + args)

    runpy.run_path(cfggen, run_name="__main__")

    connector.assert_called_once_with(use_unix_socket_path=use_unix_socket)
    connector.return_value.connect.assert_called_once_with()
