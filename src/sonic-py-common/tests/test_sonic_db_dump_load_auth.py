"""Exercise native writer login through the Unix restore CLI."""

import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import pytest
import redis
import redisdl

from swsscommon.redis import connection_pool
from sonic_py_common.sonic_db_dump_load import sonic_db_dump_load


@pytest.fixture
def protected_redis(monkeypatch):
    if os.environ.get('SWSS_AUTH_TEST_CONTAINER') != '1':
        pytest.skip('requires an explicitly selected disposable container')
    assert os.geteuid() == 0 and Path('/.dockerenv').exists()
    policy_root = Path('/run/redis-auth')
    assert not policy_root.exists(), 'refusing to replace an installed policy'
    policy_root.mkdir(mode=0o755)
    (policy_root / 'local-system').mkdir(mode=0o755)
    with tempfile.TemporaryDirectory(prefix='sonic-dump-native-', dir='/var/tmp') as temporary:
        root = Path(temporary)
        root.chmod(0o755)
        socket = str(root / 'redis.sock')
        password = os.urandom(24).hex()
        (policy_root / 'local-system/writer.secret').write_text(password)
        (policy_root / 'local-system/writer.secret').chmod(0o400)
        (policy_root / 'local.json').write_text(json.dumps({
            'username': 'sonic-trusted-writer', 'unix_socket': socket,
            'tcp_host': '127.0.0.1', 'tcp_port': 0, 'server_uid': os.geteuid()}))
        acl = root / 'users.acl'
        acl.write_text('user default on nopass ~* &* -@all +@read +@transaction +select +ping +info\n'
                       'user sonic-trusted-writer on >' + password + ' ~* &* +@all\n')
        acl.chmod(0o600)
        log = (root / 'redis.log').open('w')
        server = subprocess.Popen(['redis-server', '--port', '0', '--unixsocket', socket,
                                   '--unixsocketperm', '666', '--save', '', '--appendonly', 'no',
                                   '--aclfile', str(acl)], stdout=log, stderr=subprocess.STDOUT)
        writer = None
        try:
            writer = redis.Redis(connection_pool=connection_pool(unix_socket_path=socket, authenticate=True))
            for attempt in range(200):
                try:
                    writer.ping()
                    break
                except (RuntimeError, redis.ConnectionError):
                    if server.poll() is not None:
                        pytest.fail('fixture Redis stopped: ' + (root / 'redis.log').read_text())
                    time.sleep(0.01)
            else:
                pytest.fail('fixture Redis did not start')
            with patch('swsscommon.swsscommon.SonicDBConfig.getDbSock', return_value=socket), \
                    patch('swsscommon.swsscommon.SonicDBConfig.getDbPort', return_value=0), \
                    patch('swsscommon.swsscommon.SonicDBConfig.getDbId', return_value=0), \
                    patch('sonic_py_common.multi_asic.is_multi_asic', return_value=False):
                yield policy_root, socket, writer
        finally:
            if writer is not None:
                writer.close()
            server.terminate()
            server.wait(timeout=10)
            log.close()
            (policy_root / 'local.json').unlink()
            (policy_root / 'local-system/writer.secret').unlink()
            (policy_root / 'local-system').rmdir()
            policy_root.rmdir()


def test_explicit_password_is_rejected_for_protected_unix_restore(protected_redis, capsys):
    _, _, writer = protected_redis
    writer.set('existing', 'kept')
    argv = ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB', '-w', 'legacy-password']
    with patch.object(sys, 'argv', argv), \
            patch.object(sys, 'stdin', io.StringIO('{"existing":{"type":"string","value":"changed"}}')), \
            pytest.raises(SystemExit) as error:
        sonic_db_dump_load()
    assert error.value.code == 2
    assert '--password is only supported for legacy Unix restores' in capsys.readouterr().err
    assert writer.get('existing') == b'kept'


@pytest.mark.parametrize('restore_flags', [[], ['-A']], ids=['ttl', 'expireat'])
@pytest.mark.parametrize('streaming', [False, True], ids=['lump', 'streaming'])
def test_real_named_writer_restore(protected_redis, monkeypatch, restore_flags, streaming):
    _, _, writer = protected_redis
    saved = io.StringIO(json.dumps({
        'binary': {'type': 'string', 'value': '\x00\xff',
                   'ttl': 60, 'expireat': time.time() + 60},
    }))
    monkeypatch.setattr(redisdl, 'have_streaming_load', streaming)
    argv = ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB', '-E', 'latin-1'] + restore_flags
    with patch('sys.argv', argv), patch('sys.stdin', saved):
        sonic_db_dump_load()
    assert writer.get('binary') == b'\x00\xff'
    assert 0 < writer.ttl('binary') <= 60


def test_real_large_load_crosses_pipeline_batch(protected_redis):
    _, _, writer = protected_redis
    document = {str(index): {'type': 'string', 'value': str(index)} for index in range(10001)}
    with patch('sys.argv', ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB']), patch('sys.stdin', io.StringIO(json.dumps(document))):
        sonic_db_dump_load()
    assert writer.dbsize() == 10001
    assert writer.get('10000') == b'10000'


@pytest.mark.parametrize('missing', [False, True])
def test_native_credential_failure_never_retries_anonymous(protected_redis, missing):
    policy_root, _, writer = protected_redis
    writer.set('original', 'value')
    secret = policy_root / 'local-system/writer.secret'
    original = secret.read_bytes()
    original_client = redisdl.client
    try:
        if missing:
            secret.unlink()
        else:
            secret.write_text('incorrect-password')
        with patch('sys.argv', ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB']), \
                patch('sys.stdin', io.StringIO('{"unexpected":{"type":"string","value":"bad"}}')):
            with pytest.raises(redis.AuthenticationError, match='authentication|credential'):
                sonic_db_dump_load()
        assert redisdl.client is original_client
        assert writer.get('original') == b'value'
        assert writer.get('unexpected') is None
    finally:
        secret.write_bytes(original)
        secret.chmod(0o400)


@pytest.fixture
def legacy_redis(tmp_path):
    import redis

    path = str(tmp_path / 'redis.sock')
    server = subprocess.Popen([
        'redis-server', '--port', '0', '--unixsocket', path,
        '--save', '', '--appendonly', 'no'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    client = redis.Redis(unix_socket_path=path)
    try:
        for _ in range(200):
            try:
                client.ping()
                break
            except redis.ConnectionError:
                if server.poll() is not None:
                    pytest.fail('fixture Redis exited')
                time.sleep(0.01)
        else:
            pytest.fail('fixture Redis did not start')
        yield path, client
    finally:
        client.close()
        server.terminate()
        server.wait(timeout=10)


@pytest.mark.parametrize('streaming', [False, True], ids=['lump', 'streaming'])
def test_load_uses_supplied_pool_database(legacy_redis, monkeypatch, streaming):
    path, default_db = legacy_redis
    pool = redis.ConnectionPool(
        connection_class=redis.UnixDomainSocketConnection, path=path, db=1)
    pool_db = redis.Redis(connection_pool=pool)
    saved = io.StringIO(json.dumps({'only-in-pool-db': {'type': 'string', 'value': 'restored'}}))
    monkeypatch.setattr(redisdl, 'have_streaming_load', streaming)
    try:
        with patch('swsscommon.swsscommon.SonicDBConfig.getDbSock', return_value=path), \
                patch('swsscommon.swsscommon.SonicDBConfig.getDbId', return_value=0), \
                patch('sonic_py_common.multi_asic.is_multi_asic', return_value=False), \
                patch('swsscommon.redis.connection_pool', return_value=pool), \
                patch('sys.argv', ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB']), \
                patch('sys.stdin', saved):
            sonic_db_dump_load()
        assert pool_db.get('only-in-pool-db') == b'restored'
        assert default_db.get('only-in-pool-db') is None
    finally:
        pool.disconnect()



def test_real_ordinary_user_cannot_restore_to_protected_redis(protected_redis):
    _, socket, writer = protected_redis
    writer.set('existing', 'kept')
    code = '''
import io
import sys
from unittest.mock import patch
import redis
from sonic_py_common.sonic_db_dump_load import sonic_db_dump_load

with patch('swsscommon.swsscommon.SonicDBConfig.getDbSock', return_value=sys.argv[1]), \\
     patch('swsscommon.swsscommon.SonicDBConfig.getDbId', return_value=0), \\
     patch('sonic_py_common.multi_asic.is_multi_asic', return_value=False), \\
     patch('sys.argv', ['sonic-db-load', '-t', 'unix_socket', '-n', 'CONFIG_DB']), \\
     patch('sys.stdin', io.StringIO('{"existing":{"type":"string","value":"changed"}}')):
    try:
        sonic_db_dump_load()
    except redis.ResponseError as error:
        assert 'permission' in str(error).lower()
    else:
        raise AssertionError('ordinary load wrote to Redis')
'''
    completed = subprocess.run(
        [sys.executable, '-c', code, socket], user=65534, group=65534,
        extra_groups=[], capture_output=True, text=True, timeout=15)
    assert completed.returncode == 0, completed.stderr
    assert writer.get('existing') == b'kept'
