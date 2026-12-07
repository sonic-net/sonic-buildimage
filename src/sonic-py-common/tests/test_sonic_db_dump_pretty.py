import io
from unittest.mock import patch

from sonic_py_common.sonic_db_dump_load import sonic_db_dump_load


def test_pretty_unix_dump_keeps_socket_and_key_filter():
    output = io.StringIO()
    argv = ['sonic-db-dump', '-t', 'unix_socket', '-n', 'CONFIG_DB', '-k', 'DNS_NAMESERVER*', '-y']
    with patch('sys.argv', argv), patch('sys.stdout', output), \
            patch('sonic_py_common.multi_asic.is_multi_asic', return_value=False), \
            patch('swsscommon.swsscommon.SonicDBConfig.getDbId', return_value=4), \
            patch('swsscommon.swsscommon.SonicDBConfig.getDbSock', return_value='/run/redis/redis.sock'), \
            patch('redisdl.dumps', return_value='{"DNS_NAMESERVER|example": {}}') as dumps:
        sonic_db_dump_load()
    dumps.assert_called_once_with(
        host=None, port=None, db=4, unix_socket_path='/run/redis/redis.sock',
        encoding='utf-8', keys='DNS_NAMESERVER*', pretty=True)
    assert output.getvalue() == '{"DNS_NAMESERVER|example": {}}'
