import io
import json
import sys
from sonic_py_common.sonic_db_dump_load import sonic_db_dump_load
from swsscommon.swsscommon import SonicDBKey
from unittest.mock import Mock, patch
import pytest
import redisdl

@patch("redisdl.dump")
@patch("swsscommon.swsscommon.SonicDBConfig.getDbHostname", return_value="127.0.0.1")
@patch("swsscommon.swsscommon.SonicDBConfig.getDbPort", return_value=6379)
@patch("swsscommon.swsscommon.SonicDBConfig.getDbId", return_value=0)
@patch("sys.argv", ["sonic-db-dump", "-n", "APPL_DB"])
def test_sonic_db_dump(mock_getDbHostname, mock_getDbPort, mock_getDbId, mock_dump):
    sonic_db_dump_load()
    mock_dump.assert_called_once_with(sys.stdout, **
        {
            "host": "127.0.0.1",
            "port": 6379,
            "unix_socket_path": None,
            "db": 0,
            "encoding": "utf-8",
        }
    )
    mock_getDbHostname.assert_called_once_with("APPL_DB", SonicDBKey())


@patch("redisdl.dump")
@patch("sonic_py_common.multi_asic.is_multi_asic", return_value=True)
@patch("swsscommon.swsscommon.SonicDBConfig.getDbHostname", return_value="127.0.0.1")
@patch("swsscommon.swsscommon.SonicDBConfig.getDbPort", return_value=6379)
@patch("swsscommon.swsscommon.SonicDBConfig.getDbId", return_value=0)
@patch("sys.argv", ["sonic-db-dump", "--netns", "asic0", "-n", "APPL_DB"])
def test_sonic_db_dump_multi_asic(mock_getDbHostname, mock_getDbPort, mock_getDbId, mock_is_multi_asic, mock_dump):
    sonic_db_dump_load()
    mock_dump.assert_called_once_with(sys.stdout, **
        {
            "host": "127.0.0.1",
            "port": 6379,
            "unix_socket_path": None,
            "db": 0,
            "encoding": "utf-8",
        }
    )
    mock_getDbHostname.assert_called_once_with("APPL_DB", SonicDBKey("asic0"))


@patch("redisdl.load")
@patch("swsscommon.swsscommon.SonicDBConfig.getDbHostname", return_value="127.0.0.1")
@patch("swsscommon.swsscommon.SonicDBConfig.getDbPort", return_value=6379)
@patch("swsscommon.swsscommon.SonicDBConfig.getDbId", return_value=0)
@patch("sys.argv", ["sonic-db-load", "-n", "APPL_DB"])
def test_sonic_db_load(mock_getDbHostname, mock_getDbPort, mock_getDbId, mock_load):
    sonic_db_dump_load()
    mock_load.assert_called_once_with(sys.stdin, **
        {
            "host": "127.0.0.1",
            "port": 6379,
            "unix_socket_path": None,
            "db": 0,
            "encoding": "utf-8",
        }
    )
    args, kwargs = mock_getDbHostname.call_args
    assert args[0] == "APPL_DB"
    assert args[1].netns == ""


@patch("redisdl.load")
@patch("sonic_py_common.multi_asic.is_multi_asic", return_value=True)
@patch("swsscommon.swsscommon.SonicDBConfig.getDbHostname", return_value="127.0.0.1")
@patch("swsscommon.swsscommon.SonicDBConfig.getDbPort", return_value=6379)
@patch("swsscommon.swsscommon.SonicDBConfig.getDbId", return_value=0)
@patch("sys.argv", ["sonic-db-load", "--netns", "asic0", "-n", "APPL_DB"])
def test_sonic_db_load_multi_asic(mock_getDbHostname, mock_getDbPort, mock_getDbId, mock_is_multi_asic, mock_load):
    sonic_db_dump_load()
    mock_load.assert_called_once_with(sys.stdin, **
        {
            "host": "127.0.0.1",
            "port": 6379,
            "unix_socket_path": None,
            "db": 0,
            "encoding": "utf-8",
        }
    )
    mock_getDbHostname.assert_called_once_with("APPL_DB", SonicDBKey("asic0"))


@pytest.fixture
def endpoint():
    with patch('swsscommon.swsscommon.SonicDBConfig') as config, \
            patch('sonic_py_common.multi_asic.is_multi_asic', return_value=False), \
            patch('swsscommon.redis.connection_pool') as pool:
        config.getDbId.return_value = 6
        config.getDbSock.return_value = '/run/redis/state.sock'
        config.getDbHostname.return_value = '192.0.2.10'
        config.getDbPort.return_value = 6381
        yield config, pool


def test_unix_load_authenticates_without_forwarding_loader_options(endpoint):
    _, pool = endpoint
    argv = ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB', '-E', 'latin-1', '-e', '-A', '-B', 'ijson']
    original_client = redisdl.client
    with patch.object(sys, 'argv', argv), patch('sys.stdin', io.StringIO('{}')), \
            patch('redisdl.RedisWrapper') as wrapper, \
            patch('redisdl.load', side_effect=lambda stream, **options: redisdl.client(**options)) as load:
        sonic_db_dump_load()
    assert redisdl.client is original_client
    pool.assert_called_once_with(
        unix_socket_path='/run/redis/state.sock', db=6,
        encoding='latin-1', password=None, authenticate=True)
    wrapper.assert_called_once_with(connection_pool=pool.return_value)
    options = load.call_args.kwargs
    assert 'connection_pool' not in options
    assert options['empty'] and options['use_expireat']
    assert options['streaming_backend'] == 'ijson'


@pytest.mark.parametrize('dbname, message', [
    pytest.param([], 'Unix restore requires --dbname', id='no-db'),
    pytest.param(['-n', 'CONFIG_DB'], 'The requested database has no configured Unix socket', id='no-socket'),
])
def test_unix_load_requires_an_explicit_socket_endpoint(endpoint, dbname, message, capsys):
    config, pool = endpoint
    config.getDbSock.return_value = ''
    argv = ['sonic-db-load', '-t', 'unix_socket'] + dbname
    with patch.object(sys, 'argv', argv), patch('redisdl.load') as load:
        with pytest.raises(SystemExit) as error:
            sonic_db_dump_load()
    assert error.value.code == 2
    stderr = capsys.readouterr().err
    assert stderr.startswith('Usage: sonic-db-load')
    assert stderr.endswith(f'sonic-db-load: error: {message}\n')
    pool.assert_not_called()
    load.assert_not_called()


@pytest.mark.parametrize('policy_socket', ['/run/redis/state.sock', '/run/redis/other.sock', None],
                         ids=['protected', 'other-socket', 'legacy'])
def test_unix_load_only_accepts_password_for_legacy_endpoint(endpoint, policy_socket, capsys, tmp_path):
    _, pool = endpoint
    argv = ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB', '-w', 'legacy-password']
    path = tmp_path / 'local.json'
    if policy_socket:
        policy = {
            'unix_socket': policy_socket, 'username': 'sonic-trusted-writer',
            'tcp_host': '127.0.0.1', 'tcp_port': 0, 'server_uid': 400,
        }
        path.write_text(json.dumps(policy if policy_socket == '/run/redis/state.sock' else [policy]))
    with patch.object(sys, 'argv', argv), \
            patch('sonic_py_common.sonic_db_dump_load._REDIS_WRITER_POLICY', path), \
            patch('redisdl.load') as load:
        if policy_socket == '/run/redis/state.sock':
            with pytest.raises(SystemExit) as error:
                sonic_db_dump_load()
            assert error.value.code == 2
            assert '--password is only supported for legacy Unix restores' in capsys.readouterr().err
            pool.assert_not_called()
            load.assert_not_called()
        else:
            sonic_db_dump_load()
            pool.assert_called_once_with(unix_socket_path='/run/redis/state.sock', db=6,
                                         encoding='utf-8', password='legacy-password', authenticate=True)
            load.assert_called_once()


@pytest.mark.parametrize('contents', [
    pytest.param(b'{', id='invalid-json'),
    pytest.param(b'{"username": "sonic-trusted-writer"}', id='missing-socket'),
    pytest.param(b'{"unix_socket": null}', id='invalid-socket'),
    pytest.param(b'""', id='invalid-policy-type'),
    pytest.param(b'[' * 1500 + b']' * 1500, id='nested-json'),
    pytest.param(b' ' * 4097, id='oversized-policy'),
    pytest.param(None, id='unreadable-policy'),
])
def test_unix_load_rejects_password_when_policy_cannot_be_checked(endpoint, contents, capsys, tmp_path):
    _, pool = endpoint
    if contents is None:
        path = Mock()
        path.open.side_effect = PermissionError
    else:
        path = tmp_path / 'local.json'
        path.write_bytes(contents)

    argv = ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB', '-w', 'legacy-password']
    with patch.object(sys, 'argv', argv), \
            patch('sonic_py_common.sonic_db_dump_load._REDIS_WRITER_POLICY', path), \
            patch('redisdl.load') as load:
        with pytest.raises(SystemExit) as error:
            sonic_db_dump_load()

    assert error.value.code == 2
    stderr = capsys.readouterr().err
    assert stderr.startswith('Usage: sonic-db-load')
    assert stderr.endswith('error: Cannot use --password with an invalid or unreadable Redis writer policy\n')
    pool.assert_not_called()
    load.assert_not_called()


def test_tcp_load_keeps_its_endpoint_without_native_auth(endpoint):
    _, pool = endpoint
    with patch.object(sys, 'argv', ['sonic-db-load', '-n', 'CHASSIS_STATE_DB']), \
            patch('redisdl.load') as load:
        sonic_db_dump_load()
    assert load.call_args.kwargs == {
        'host': '192.0.2.10', 'port': 6381, 'db': 6,
        'unix_socket_path': None, 'encoding': 'utf-8'}
    pool.assert_not_called()
