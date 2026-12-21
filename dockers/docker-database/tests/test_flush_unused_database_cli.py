"""Check readiness arguments and unused database cleanup."""
import json
import os
from pathlib import Path
import runpy
import sys
import types
from unittest.mock import Mock

import pytest
import redis


@pytest.mark.parametrize(("database_type", "expected"), [
    ("", ["-s", "PING"]),
    ("dpudb", ["PING"]),
])
def test_readiness_selects_transport_for_database_type(tmp_path, monkeypatch, database_type, expected):
    record = tmp_path / 'argv.json'
    executable = tmp_path / 'sonic-db-cli'
    executable.write_text(
        '#!/usr/bin/env python3\n'
        'import json, os, sys\n'
        'from pathlib import Path\n'
        'Path(os.environ["CLI_ARG_RECORD"]).write_text(json.dumps(sys.argv[1:]))\n'
        'print("PONG")\n')
    executable.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    monkeypatch.setenv('CLI_ARG_RECORD', str(record))
    monkeypatch.setenv('DATABASE_TYPE', database_type)
    package = types.ModuleType('swsscommon')
    package.swsscommon = types.SimpleNamespace(
        SonicDBConfig=types.SimpleNamespace(getInstanceList=lambda: {}))
    monkeypatch.setitem(sys.modules, 'swsscommon', package)
    monkeypatch.setitem(sys.modules, 'swsscommon.redis', types.SimpleNamespace(connection_pool=lambda **kwargs: None))
    script = Path(__file__).resolve().parents[1] / 'flush_unused_database'
    runpy.run_path(str(script), run_name='__main__')
    assert json.loads(record.read_text()) == expected



@pytest.mark.parametrize("flush_error", [None, redis.ResponseError("NOPERM")], ids=["success", "redis-error"])
def test_flushes_only_unused_local_database_with_authentication(monkeypatch, flush_error):
    instances = {
        'redis': types.SimpleNamespace(unixSocketPath='/tmp/redis socket.sock', hostname='localhost'),
        'remote_redis': types.SimpleNamespace(unixSocketPath='', hostname='169.254.200.254'),
    }
    config = types.SimpleNamespace(
        getInstanceList=lambda: instances,
        getDbList=lambda: ['CONFIG_DB', 'DPU_APPL_DB'],
        getDbId={'CONFIG_DB': 4, 'DPU_APPL_DB': 18}.__getitem__,
        getDbInst={'CONFIG_DB': 'redis', 'DPU_APPL_DB': 'remote_redis'}.__getitem__,
    )
    package = types.ModuleType('swsscommon')
    package.swsscommon = types.SimpleNamespace(SonicDBConfig=config, DBConnector=Mock())
    connection_pool = Mock()
    monkeypatch.setitem(sys.modules, 'swsscommon', package)
    monkeypatch.setitem(sys.modules, 'swsscommon.redis',
                        types.SimpleNamespace(connection_pool=connection_pool))
    connector = Mock()
    connector.return_value.flushdb.side_effect = flush_error
    monkeypatch.setattr(redis, 'Redis', connector)
    log = Mock()
    monkeypatch.setattr('syslog.syslog', log)
    monkeypatch.setattr('subprocess.Popen', Mock(return_value=types.SimpleNamespace(
        communicate=lambda: ('PONG\n', None))))
    monkeypatch.setenv('DATABASE_TYPE', 'dpudb')

    script = Path(__file__).resolve().parents[1] / 'flush_unused_database'
    runpy.run_path(str(script), run_name='__main__')

    connection_pool.assert_called_once_with(
        unix_socket_path='/tmp/redis socket.sock', db=18, authenticate=True)
    connector.assert_called_once_with(connection_pool=connection_pool.return_value)
    connector.return_value.flushdb.assert_called_once_with()
    package.swsscommon.DBConnector.assert_not_called()
    if flush_error:
        assert 'DPU_APPL_DB' in log.call_args.args[1]
    else:
        log.assert_not_called()
