from unittest.mock import Mock, call

from sonic_platform import db_table_helper


def test_platform_readers_use_cached_unauthenticated_sockets(monkeypatch):
    namespace = db_table_helper.multi_asic.DEFAULT_NAMESPACE
    monkeypatch.setattr(db_table_helper.multi_asic, 'get_front_end_namespaces', lambda: [namespace])
    state_db, appl_db = Mock(), Mock()
    connector = Mock(side_effect=[state_db, appl_db])
    table = Mock()
    monkeypatch.setattr(db_table_helper, 'DBConnector', connector)
    monkeypatch.setattr(db_table_helper, 'Table', table)
    helper = db_table_helper.DbTableHelper()

    assert helper.get_appl_db(namespace) is appl_db
    assert helper.get_state_db(namespace) is state_db
    assert helper.get_temperature_info_table() is table.return_value
    assert helper.get_appl_db(namespace) is appl_db
    assert connector.call_args_list == [
        call('STATE_DB', 0, False, namespace),
        call('APPL_DB', 0, False, namespace),
    ]
    assert table.call_args_list == [
        call(state_db, 'TRANSCEIVER_DOM_TEMPERATURE'),
        call(state_db, 'TRANSCEIVER_DOM_THRESHOLD'),
        call(state_db, 'TRANSCEIVER_INFO'),
        call(state_db, 'TEMPERATURE_INFO'),
    ]
