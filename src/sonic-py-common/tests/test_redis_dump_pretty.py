"""Exercise pretty file dumps against a Redis server with TCP disabled."""

import io
import json
import subprocess
import time

import pytest
import redis
import redisdl


@pytest.fixture
def unix_only_redis(tmp_path):
    socket_path = str(tmp_path / 'redis.sock')
    server = subprocess.Popen(
        ['redis-server', '--port', '0', '--unixsocket', socket_path,
         '--save', '', '--appendonly', 'no'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        with redis.Redis(unix_socket_path=socket_path) as client:
            for _ in range(200):
                try:
                    client.ping()
                    break
                except redis.ConnectionError:
                    if server.poll() is not None:
                        pytest.fail('Redis exited before opening its Unix socket')
                    time.sleep(0.01)
            else:
                pytest.fail('Redis did not open its Unix socket')

            assert client.info('server')['tcp_port'] == 0
            yield socket_path, client
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


def test_pretty_dump_to_file_uses_unix_socket(unix_only_redis, monkeypatch):
    socket_path, client = unix_only_redis

    # Older redis-dump-load wheels use charset, which redis-py 6 removed.
    # Translate the keyword while leaving the actual connection to RedisWrapper.
    wrapper_init = redisdl.RedisWrapper.__init__

    def init_with_encoding(self, *, charset=None, **kwargs):
        if charset is not None:
            kwargs['encoding'] = charset
        wrapper_init(self, **kwargs)

    monkeypatch.setattr(redisdl.RedisWrapper, '__init__', init_with_encoding)

    client.set('k', 'v')
    output = io.StringIO()
    redisdl.dump(output, host='127.0.0.1', port=0, unix_socket_path=socket_path, pretty=True)
    assert json.loads(output.getvalue())['k']['value'] == 'v'
