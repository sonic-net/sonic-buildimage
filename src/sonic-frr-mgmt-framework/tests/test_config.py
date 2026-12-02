import copy
import re
import shlex
from unittest.mock import MagicMock, NonCallableMagicMock, call, patch

import pytest

def mock_is_vrf_name_valid(name):
    return (isinstance(name, str) and name not in ('.', '..') and
            re.fullmatch(r'[A-Za-z0-9_.][A-Za-z0-9_.-]{0,14}', name) is not None)

def mock_is_interface_name_valid(name):
    return isinstance(name, str) and 0 < len(name) < 16

swsscommon_module_mock = MagicMock(
    ConfigDBConnector=NonCallableMagicMock,
    isInterfaceNameValid=mock_is_interface_name_valid,
    isVrfNameValid=mock_is_vrf_name_valid)
# because can’t use dotted names directly in a call, have to create a dictionary and unpack it using **:
mockmapping = {'swsscommon.swsscommon': swsscommon_module_mock}

@patch.dict('sys.modules', **mockmapping)
def test_contructor():
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.start()
    for table, hdlr in daemon.table_handler_list:
        daemon.config_db.subscribe.assert_any_call(table, hdlr)
    daemon.config_db.pubsub.psubscribe.assert_called_once()
    assert(daemon.config_db.sub_thread.is_alive() == True)
    daemon.stop()
    daemon.config_db.pubsub.punsubscribe.assert_called_once()
    assert(daemon.config_db.sub_thread.is_alive() == False)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_key_and_asn_validation(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    normalize_key = daemon._BGPConfigDaemon__normalize_bgp_table_key
    asn_is_valid = daemon._BGPConfigDaemon__bgp_asn_is_valid
    validate_input = daemon._BGPConfigDaemon__validate_bgp_table_input

    assert normalize_key('BGP_NEIGHBOR', 'default|FC00:10::1') == 'default|fc00:10::1'
    assert normalize_key('BGP_NEIGHBOR', 'default|1234') == 'default|1234'
    assert normalize_key('BGP_NEIGHBOR', 'default|Ethernet0') == 'default|Ethernet0'
    assert normalize_key('BGP_PEER_GROUP', 'Vrf-RED_1|PG_V4-1') == 'Vrf-RED_1|PG_V4-1'
    assert normalize_key('BGP_NEIGHBOR_AF', 'default|10.0.0.1|ipv4_unicast') == \
        'default|10.0.0.1|ipv4_unicast'
    assert normalize_key('BGP_GLOBALS_AF', 'default|l2vpn_evpn') == \
        'default|l2vpn_evpn'
    assert normalize_key('ROUTE_REDISTRIBUTE', 'default|static|bgp|ipv6') == \
        'default|static|bgp|ipv6'

    for table, key in (
            ('BGP_NEIGHBOR', None),
            ('BGP_NEIGHBOR', 'vrf name|10.0.0.1'),
            ('BGP_NEIGHBOR', 'default|peer name'),
            ('BGP_PEER_GROUP', 'default|peer' + chr(39) + 'name'),
            ('BGP_NEIGHBOR_AF', 'default|10.0.0.1'),
            ('BGP_GLOBALS', 'default|extra'),
            ('BGP_GLOBALS_AF', 'default|ipv4_unicast' + chr(39) + '-c-bad'),
            ('BGP_NEIGHBOR_AF', 'default|10.0.0.1|ipv4_multicast'),
            ('ROUTE_REDISTRIBUTE', 'default|static|bgp|l2vpn')):
        assert normalize_key(table, key) is None

    for value in (1, '4294967295'):
        assert asn_is_valid(value)
    for value in (True, 0, '4294967296', '65000x', '9' * 5000):
        assert not asn_is_valid(value)

    assert validate_input('BGP_NEIGHBOR', 'default|10.0.0.1',
                          {'name': 'Edge peer "A"',
                           'shutdown_message': 'planned maintenance'}) == \
        'default|10.0.0.1'

    daemon.metadata_asn = '65000'
    daemon.metadata_handler('DEVICE_METADATA', 'localhost',
                            {'bgp_asn': "65000' -c 'bad"})
    assert daemon.metadata_asn == '65000'

    daemon.bgp_global_handler('BGP_GLOBALS', 'vrf name', {'local_asn': '65000'})
    daemon.bgp_global_handler('BGP_GLOBALS', 'default', {'local_asn': '0'})
    daemon.bgp_global_handler('BGP_GLOBALS', 'default', {'confed_id': '0'})
    daemon.bgp_global_handler('BGP_GLOBALS', 'default',
                              {'confed_peers': ['65001', "65002' -c 'bad"]})
    daemon.bgp_neighbor_handler('BGP_NEIGHBOR', 'default|peer name', {'asn': '65001'})
    daemon.bgp_neighbor_handler('BGP_NEIGHBOR', 'default|10.0.0.1', {'asn': '65001x'})
    daemon.bgp_neighbor_handler('BGP_PEER_GROUP', 'default|PG1', {'local_asn': '0'})
    daemon.bgp_neighbor_handler('BGP_NEIGHBOR', 'default|10.0.0.1',
                                {'peer_group_name': "PG1' -c 'bad"})
    daemon.bgp_neighbor_handler('BGP_NEIGHBOR', 'default|10.0.0.1',
                                {'name': 'edge peer\nexit'})
    daemon.bgp_neighbor_handler('BGP_PEER_GROUP', 'default|PG1',
                                {'auth_password': 'secret\nexit'})
    daemon.bgp_table_handler_common('BGP_GLOBALS_LISTEN_PREFIX', 'default|10.0.0.0/24',
                                    {'peer_group': 'PG1\nbad'})
    run_cmd.assert_not_called()
    assert daemon.bgp_message.empty()
    assert not daemon.table_data_cache


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_empty_confed_peers_runtime_update_is_normalized(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    update_bgp = MagicMock()
    daemon._BGPConfigDaemon__update_bgp = update_bgp

    daemon.bgp_global_handler(
        'BGP_GLOBALS', 'default',
        {'local_asn': '65000', 'confed_peers': ['']})

    key, del_table, table, data = daemon.bgp_message.get_nowait()
    assert (key, del_table, table) == ('default', False, 'BGP_GLOBALS')
    assert data['local_asn'].data == '65000'
    assert data['confed_peers'].data == []
    update_bgp.assert_called_once()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_unified_replay_validates_bgp_keys_and_asns(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.config_db.serialize_key.side_effect = (
        lambda key: '|'.join(key) if isinstance(key, tuple) else key)
    replay_entry = daemon._BGPConfigDaemon__replay_table_entry

    for table, key, data in (
            ('BGP_NEIGHBOR', ('vrf name', '10.0.0.1'), {'asn': '65001'}),
            ('BGP_NEIGHBOR', ('default', 'peer name'), {'asn': '65001'}),
            ('BGP_NEIGHBOR', ('default', '10.0.0.1'), {'asn': "65001' -c 'bad"}),
            ('BGP_NEIGHBOR', ('default', '10.0.0.1'),
             {'peer_group_name': "PG1' -c 'bad"}),
            ('BGP_NEIGHBOR', ('default', '10.0.0.1'),
             {'name': 'edge peer\nexit'}),
            ('BGP_GLOBALS_LISTEN_PREFIX', ('default', '10.0.0.0/24'),
             {'peer_group': 'PG1\nbad'}),
            ('BGP_GLOBALS', 'default', {'local_asn': '0'})):
        replay_entry(table, key, data)

    run_cmd.assert_not_called()
    assert daemon.bgp_message.empty()
    assert not daemon.table_data_cache

    update_bgp = MagicMock()
    daemon._BGPConfigDaemon__update_bgp = update_bgp
    replay_entry('BGP_NEIGHBOR', ('default', 'FC00:10::1'), {'asn': '65001'})
    key, del_table, table, data = daemon.bgp_message.get_nowait()
    assert (key, del_table, table) == ('default|fc00:10::1', False, 'BGP_NEIGHBOR')
    assert data['asn'].data == '65001'
    assert data['asn'].op == 1
    update_bgp.assert_called_once()

    update_bgp.reset_mock()
    replay_entry('BGP_GLOBALS', 'default',
                 {'local_asn': '65000', 'confed_peers': ['']})
    key, del_table, table, data = daemon.bgp_message.get_nowait()
    assert (key, del_table, table) == ('default', False, 'BGP_GLOBALS')
    assert data['local_asn'].data == '65000'
    assert data['confed_peers'].data == []
    update_bgp.assert_called_once()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_dequeue_revalidates_dependent_bgp_updates(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon, CachedDataWithOp
    daemon = BGPConfigDaemon()
    daemon.config_db.serialize_key.side_effect = (
        lambda key: '|'.join(key) if isinstance(key, tuple) else key)
    daemon.config_db.get_table.return_value = {
        ('default', '10.0.0.0/24\nexit'): {'peer_group': 'PG1'},
    }
    apply_dep = daemon._BGPConfigDaemon__apply_dep_vrf_table
    update_bgp = daemon._BGPConfigDaemon__update_bgp

    apply_dep('default', 'BGP_GLOBALS_LISTEN_PREFIX',
              match=lambda data: data.get('peer_group') == 'PG1')
    changed = []
    update_bgp(changed)
    assert changed == []

    daemon.bgp_message.put((
        'default|10.0.0.1', False, 'BGP_NEIGHBOR',
        {'name': CachedDataWithOp('edge peer\nexit',
                                  CachedDataWithOp.OP_ADD)}))
    update_bgp(changed)
    assert changed == []
    run_cmd.assert_not_called()

class CmdMapTestInfo:
    data_buf = {}
    def __init__(self, table, key, data, exp_cmd, no_del = False, neg_cmd = None,
                 chk_data = None, daemons = None, ignore_tail = False):
        self.table_name = table
        self.key = key
        self.data = data
        self.vtysh_cmd = exp_cmd
        self.no_del = no_del
        self.vtysh_neg_cmd = neg_cmd
        self.chk_data = chk_data
        self.daemons = daemons
        self.ignore_tail = ignore_tail
    @classmethod
    def add_test_data(cls, test):
        assert(isinstance(test.data, dict))
        cls.data_buf.setdefault(
                test.table_name, {}).setdefault(test.key, {}).update(test.data)
    @classmethod
    def del_test_data(cls, test):
        assert(test.table_name in cls.data_buf and
               test.key in cls.data_buf[test.table_name])
        cache_data = cls.data_buf[test.table_name][test.key]
        assert(isinstance(test.data, dict))
        for k, v in test.data.items():
            assert(k in cache_data and cache_data[k] == v)
            del(cache_data[k])
    @classmethod
    def get_test_data(cls, test):
        assert(test.table_name in cls.data_buf and
               test.key in cls.data_buf[test.table_name])
        return copy.deepcopy(cls.data_buf[test.table_name][test.key])
    @staticmethod
    def compose_vtysh_cmd(cmd_list, negtive = False):
        result = ['vtysh']
        for cmd in cmd_list:
            cmd = cmd.format('no ' if negtive else '')
            result += ['-c', cmd]
        return result
    def check_running_cmd(self, mock, is_del):
        if is_del:
            vtysh_cmd = self.vtysh_cmd if self.vtysh_neg_cmd is None else self.vtysh_neg_cmd
        else:
            vtysh_cmd = self.vtysh_cmd
        if callable(vtysh_cmd):
            cmds = []
            for call in mock.call_args_list:
                assert(call[0][0] == self.table_name)
                cmds.append(call[0][1])
            vtysh_cmd(is_del, cmds, self.chk_data)
        else:
            if self.ignore_tail is None:
                mock.assert_called_with(self.table_name, self.compose_vtysh_cmd(vtysh_cmd, is_del),
                                        True, self.daemons)
            else:
                mock.assert_called_with(self.table_name, self.compose_vtysh_cmd(vtysh_cmd, is_del),
                                        True, self.daemons, self.ignore_tail)

def hdl_confed_peers_cmd(is_del, cmd_list, chk_data):
    assert(len(chk_data) >= len(cmd_list))
    if is_del:
        chk_data = list(reversed(chk_data))
    for idx, cmd in enumerate(cmd_list):
        # cmd is a list: ['vtysh', '-c', ..., '-c', last_cmd]
        last_cmd = cmd[-1] if isinstance(cmd, list) else re.findall(r"-c\s+'([^']+)'\s*", cmd)[-1]
        neg_cmd = False
        if last_cmd.startswith('no '):
            neg_cmd = True
            last_cmd = last_cmd[len('no '):]
        assert(last_cmd.startswith('bgp confederation peers '))
        peer_set = set(last_cmd[len('bgp confederation peers '):].split())
        if is_del or (len(chk_data) >= 3 and idx == 0):
            assert(neg_cmd)
        else:
            assert(not neg_cmd)
        assert(peer_set == chk_data[idx])

conf_cmd = 'configure terminal'
conf_bgp_cmd = lambda vrf, asn: [conf_cmd, 'router bgp %d vrf %s' % (asn, vrf)]
conf_no_bgp_cmd = lambda vrf, asn: [conf_cmd, 'no router bgp %d%s' % (asn, '' if vrf == 'default' else ' vrf %s' % vrf)]
conf_bgp_dft_cmd = lambda vrf, asn: conf_bgp_cmd(vrf, asn) + ['no bgp default ipv4-unicast']
conf_bgp_af_cmd = lambda vrf, asn, af: conf_bgp_cmd(vrf, asn) + ['address-family %s %s' % (af, 'evpn' if af == 'l2vpn' else 'unicast')]

bgp_globals_data = [
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'local_asn': 100},
                       conf_bgp_dft_cmd('default', 100), False, conf_no_bgp_cmd('default', 100), None, None, None),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'router_id': '1.1.1.1'},
                       conf_bgp_cmd('default', 100) + ['{}bgp router-id 1.1.1.1']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'load_balance_mp_relax': 'true'},
                       conf_bgp_cmd('default', 100) + ['{}bgp bestpath as-path multipath-relax ']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'as_path_mp_as_set': 'true'},
                       conf_bgp_cmd('default', 100) + ['bgp bestpath as-path multipath-relax as-set'], False,
                       conf_bgp_cmd('default', 100) + ['bgp bestpath as-path multipath-relax ']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'always_compare_med': 'false'},
                       conf_bgp_cmd('default', 100) + ['no bgp always-compare-med']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'external_compare_router_id': 'true'},
                       conf_bgp_cmd('default', 100) + ['{}bgp bestpath compare-routerid']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'ignore_as_path_length': 'true'},
                       conf_bgp_cmd('default', 100) + ['{}bgp bestpath as-path ignore']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'graceful_restart_enable': 'true'},
                       conf_bgp_cmd('default', 100) + ['{}bgp graceful-restart']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'gr_restart_time': '10'},
                       conf_bgp_cmd('default', 100) + ['{}bgp graceful-restart restart-time 10']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'gr_stale_routes_time': '20'},
                       conf_bgp_cmd('default', 100) + ['{}bgp graceful-restart stalepath-time 20']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'gr_preserve_fw_state': 'true'},
                       conf_bgp_cmd('default', 100) + ['{}bgp graceful-restart preserve-fw-state']),
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'gr_disable_end_of_rib_marker': 'true'},
                       conf_bgp_cmd('default', 100) + ['{}bgp graceful-restart disable-eor']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|ipv4_unicast', {'ebgp_route_distance': '100',
                                                                  'ibgp_route_distance': '115',
                                                                  'local_route_distance': '238'},
                       conf_bgp_af_cmd('default', 100, 'ipv4') + ['{}distance bgp 100 115 238']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|ipv6_unicast', {'autort': 'rfc8365-compatible'},
                       conf_bgp_af_cmd('default', 100, 'ipv6') + ['{}autort rfc8365-compatible']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|ipv6_unicast', {'advertise-all-vni': 'true'},
                       conf_bgp_af_cmd('default', 100, 'ipv6') + ['{}advertise-all-vni']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|ipv6_unicast', {'advertise-svi-ip': 'true'},
                       conf_bgp_af_cmd('default', 100, 'ipv6') + ['{}advertise-svi-ip']),
        CmdMapTestInfo('BGP_GLOBALS', 'Vrf_red', {'local_asn': 200},
                       conf_bgp_dft_cmd('Vrf_red', 200), False, conf_no_bgp_cmd('Vrf_red', 200), None, None, None),
        CmdMapTestInfo('BGP_GLOBALS', 'Vrf_red', {'med_confed': 'true'},
                       conf_bgp_cmd('Vrf_red', 200) + ['{}bgp bestpath med confed']),
        CmdMapTestInfo('BGP_GLOBALS', 'Vrf_red', {'confed_peers': ['2', '10', '5']},
                       hdl_confed_peers_cmd, True, None, [{'2', '10', '5'}]),
        CmdMapTestInfo('BGP_GLOBALS', 'Vrf_red', {'confed_peers': ['10', '8']},
                       hdl_confed_peers_cmd, False, None, [{'2', '5'}, {'8'}, {'10', '8'}]),
        CmdMapTestInfo('BGP_GLOBALS', 'Vrf_red', {'keepalive': '300', 'holdtime': '900'},
                       conf_bgp_cmd('Vrf_red', 200) + ['{}timers bgp 300 900']),
        CmdMapTestInfo('BGP_GLOBALS', 'Vrf_red', {'max_med_admin': 'true', 'max_med_admin_val': '20'},
                       conf_bgp_cmd('Vrf_red', 200) + ['{}bgp max-med administrative 20']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'Vrf_red|ipv4_unicast', {'import_vrf': 'Vrf_test'},
                       conf_bgp_af_cmd('Vrf_red', 200, 'ipv4') + ['{}import vrf Vrf_test']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'Vrf_red|ipv6_unicast', {'import_vrf_route_map': 'test_map'},
                       conf_bgp_af_cmd('Vrf_red', 200, 'ipv6') + ['{}import vrf route-map test_map']),
]

# Add admin status test cases for BGP_NEIGHBOR_AF and BGP_PEER_GROUP_AF
address_families = ['ipv4', 'ipv6', 'l2vpn']
admin_states = [
    ('true', '{}neighbor {} activate'),
    ('false', '{}no neighbor {} activate'),
    ('up', '{}neighbor {} activate'),
    ('down', '{}no neighbor {} activate')
]

def create_af_test_data(table_name):
    # Start with BGP globals setup
    test_data = [
        CmdMapTestInfo('BGP_GLOBALS', 'default',
                      {'local_asn': '100'},
                      conf_bgp_dft_cmd('default', 100),
                      ignore_tail=None)
    ]
    for af in address_families:
        af_key = f"{af}_{'evpn' if af == 'l2vpn' else 'unicast'}"
        if af == 'ipv4':
            entries = [('PG_IPV4_1', 'default')] if table_name == 'BGP_PEER_GROUP_AF' else \
                      [('10.0.0.1', 'default')]
        elif af == 'ipv6':
            entries = [('PG_IPV6_1', 'default')] if table_name == 'BGP_PEER_GROUP_AF' else \
                      [('2001:db8::1', 'default')]
        else:  # l2vpn case
            entries = [('PG_EVPN_1', 'default')] if table_name == 'BGP_PEER_GROUP_AF' else \
                      [('10.0.0.1', 'default')]

        for entry, vrf in entries:
            for status, cmd_template in admin_states:
                test_data.append(
                    CmdMapTestInfo(
                        table_name,
                        f'{vrf}|{entry}|{af_key}',
                        {'admin_status': status},
                        conf_bgp_af_cmd(vrf, 100, af) + [cmd_template.format('', entry)]
                    )
                )
    return test_data

# Create test data for both neighbor and peer group AF
neighbor_af_data = create_af_test_data('BGP_NEIGHBOR_AF')
peer_group_af_data = create_af_test_data('BGP_PEER_GROUP_AF')

# Create test data for neighbor shutdown
neighbor_shutdown_data = [
    # Set up BGP globals first
    CmdMapTestInfo('BGP_GLOBALS', 'default',
                  {'local_asn': '100'},
                  conf_bgp_dft_cmd('default', 100),
                  ignore_tail=None),
    # Then add neighbor shutdown configuration
    CmdMapTestInfo('BGP_NEIGHBOR', 'default|10.1.1.1',
                  {'admin_status': 'down', 'shutdown_message': 'maintenance'},
                  conf_bgp_cmd('default', 100) + ['{}neighbor 10.1.1.1 shutdown message maintenance']),
    CmdMapTestInfo('BGP_NEIGHBOR', 'default|10.1.1.2',
                  {'admin_status': 'false', 'shutdown_message': 'planned outage'},
                  conf_bgp_cmd('default', 100) + ['{}neighbor 10.1.1.2 shutdown message planned outage']),
    CmdMapTestInfo('BGP_NEIGHBOR', 'default|10.1.1.4',
                  {'admin_status': 'up'},
                  conf_bgp_cmd('default', 100) + ['{}no neighbor 10.1.1.4 shutdown']),
    CmdMapTestInfo('BGP_NEIGHBOR', 'default|10.1.1.5',
                  {'admin_status': 'true'},
                  conf_bgp_cmd('default', 100) + ['{}no neighbor 10.1.1.5 shutdown'])
]

# Create test data for neighbor / peer-group tcp-mss
tcp_mss_data = [
    # Set up BGP globals first
    CmdMapTestInfo('BGP_GLOBALS', 'default',
                  {'local_asn': '100'},
                  conf_bgp_dft_cmd('default', 100),
                  ignore_tail=None),
    # tcp-mss on a neighbor
    CmdMapTestInfo('BGP_NEIGHBOR', 'default|10.3.3.1',
                  {'tcp_mss': '1360'},
                  conf_bgp_cmd('default', 100) + ['{}neighbor 10.3.3.1 tcp-mss 1360']),
    # tcp-mss on a peer-group
    CmdMapTestInfo('BGP_PEER_GROUP', 'default|PG1',
                  {'tcp_mss': '1360'},
                  conf_bgp_cmd('default', 100) + ['{}neighbor PG1 tcp-mss 1360'])
]

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def data_set_del_test(test_data, run_cmd, skip_del=False):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    CmdMapTestInfo.data_buf.clear()
    daemon = BGPConfigDaemon()
    data_buf = {}
    # add data in list
    for test in test_data:
        run_cmd.reset_mock()
        hdlr = [h for t, h in daemon.table_handler_list if t == test.table_name]
        assert(len(hdlr) == 1)
        CmdMapTestInfo.add_test_data(test)
        hdlr[0](test.table_name, test.key, CmdMapTestInfo.get_test_data(test))
        test.check_running_cmd(run_cmd, False)

    if skip_del:
        return

    # delete data in reverse direction
    for test in reversed(test_data):
        if test.no_del:
            continue
        run_cmd.reset_mock()
        hdlr = [h for t, h in daemon.table_handler_list if t == test.table_name]
        assert(len(hdlr) == 1)
        CmdMapTestInfo.del_test_data(test)
        hdlr[0](test.table_name, test.key, CmdMapTestInfo.get_test_data(test))
        test.check_running_cmd(run_cmd, True)

def test_bgp_globals():
    data_set_del_test(bgp_globals_data)

def test_bgp_neighbor_af():
    # The neighbor AF test cases explicitly verify delete behavior, so skip the delete
    # verification data_set_del_test (else it would try the del of 'no ' commands as well and fail)
    data_set_del_test(neighbor_af_data, skip_del=True)

def test_bgp_peer_group_af():
    # The peer group AF test cases explicitly verify delete behavior, so skip the delete
    # verification data_set_del_test (else it would try the del of 'no ' commands as well and fail)
    data_set_del_test(peer_group_af_data, skip_del=True)

def test_bgp_neighbor_shutdown():
    # The neighbor shutdown msg test cases explicitly verify delete behavior, so skip the delete
    # verification data_set_del_test (else it would try the del of 'no ' commands as well and fail)
    data_set_del_test(neighbor_shutdown_data, skip_del=True)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_neighbor_description_injection(run_cmd):
    """Regression test: shell metacharacters in BGP_NEIGHBOR description must be
    passed as a literal vtysh argument, not interpreted by a shell."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()

    # Seed BGP_GLOBALS to set local ASN (reuse existing test data)
    globals_seed = bgp_globals_data[0]  # local_asn = 100
    CmdMapTestInfo.add_test_data(globals_seed)
    bgp_globals_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_GLOBALS'][0]
    bgp_globals_hdlr('BGP_GLOBALS', globals_seed.key, CmdMapTestInfo.get_test_data(globals_seed))

    # Now test BGP_NEIGHBOR description with injection payload
    injection_payload = "'; id #"
    run_cmd.reset_mock()
    nbr_test = CmdMapTestInfo(
        'BGP_NEIGHBOR', 'default|10.0.0.1',
        {'name': injection_payload},
        conf_bgp_cmd('default', 100) + [
            'neighbor 10.0.0.1 description {}'.format(injection_payload)
        ]
    )
    CmdMapTestInfo.add_test_data(nbr_test)
    nbr_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_NEIGHBOR'][0]
    nbr_hdlr('BGP_NEIGHBOR', nbr_test.key, CmdMapTestInfo.get_test_data(nbr_test))

    # Verify g_run_command was called with a list (shell=False path)
    assert run_cmd.called, "g_run_command was not called for BGP_NEIGHBOR description"
    for call in run_cmd.call_args_list:
        cmd = call[0][1]
        assert isinstance(cmd, list), \
            "command must be a list (shell=False), got string: {}".format(cmd)
        if any('description' in arg for arg in cmd):
            assert any(injection_payload in arg for arg in cmd), \
                "injection payload not found as literal arg: {}".format(cmd)

def test_bgp_tcp_mss():
    # Verify tcp-mss command generation for both BGP_NEIGHBOR and BGP_PEER_GROUP
    data_set_del_test(tcp_mss_data, skip_del=True)

bfd_strict_mode_data = [
    CmdMapTestInfo('BGP_GLOBALS', 'default',
                  {'local_asn': '100'},
                  conf_bgp_dft_cmd('default', 100),
                  ignore_tail=None),
    CmdMapTestInfo('BGP_NEIGHBOR', 'default|10.0.0.1',
                  {'bfd': 'true', 'bfd_strict_mode': 'true'},
                  conf_bgp_cmd('default', 100) + ['{}neighbor 10.0.0.1 bfd strict']),
    # Use a distinct peer-group name; PG1 may still be in CmdMapTestInfo.data_buf
    # from test_bgp_tcp_mss (skip_del=True) and would inherit stale tcp_mss.
    CmdMapTestInfo('BGP_PEER_GROUP', 'default|PG_STRICT',
                  {'bfd': 'true', 'bfd_strict_mode': 'false'},
                  conf_bgp_cmd('default', 100) + ['{}no neighbor PG_STRICT bfd strict']),
]

evpn_mh_global_data = [
    CmdMapTestInfo('EVPN_MH_GLOBAL', 'default',
                  {'redirect_off': 'true'},
                  ['configure terminal', '{}evpn mh redirect-off'],
                  ignore_tail=None),
]

evpn_mh_interface_data = [
    CmdMapTestInfo('EVPN_MH_INTERFACE', 'Ethernet120',
                  {'mh_uplink': 'true'},
                  ['configure terminal', 'interface Ethernet120', '{}evpn mh uplink'],
                  ignore_tail=None),
    CmdMapTestInfo('EVPN_MH_INTERFACE', 'PortChannel1',
                  {'bypass': 'true'},
                  ['configure terminal', 'interface PortChannel1', '{}evpn mh bypass'],
                  ignore_tail=None),
]

evpn_ethernet_segment_data = [
    CmdMapTestInfo('EVPN_ETHERNET_SEGMENT', 'Ethernet4',
                  {'esi': '00:11:22:33:44:55:66:77:88:99', 'type': 'TYPE_0_OPERATOR_CONFIGURED'},
                  ['configure terminal', 'interface Ethernet4',
                   '{}evpn mh es-id 00:11:22:33:44:55:66:77:88:99'],
                  ignore_tail=None),
    CmdMapTestInfo('EVPN_ETHERNET_SEGMENT', 'Ethernet10',
                  {'type': 'TYPE_3_MAC_BASED'},
                  ['configure terminal', 'interface Ethernet10',
                   '{}evpn mh es-id 10', 'no evpn mh es-sys-mac'],
                  ignore_tail=None),
    CmdMapTestInfo('EVPN_ETHERNET_SEGMENT', 'Ethernet120',
                  {'df_pref': '100'},
                  ['configure terminal', 'interface Ethernet120',
                   '{}evpn mh es-df-pref 100'],
                  ignore_tail=None),
]

def test_bgp_bfd_strict_mode():
    data_set_del_test(bfd_strict_mode_data, skip_del=True)

def test_evpn_mh_global_redirect_off():
    data_set_del_test(evpn_mh_global_data)

def test_evpn_mh_interface():
    data_set_del_test(evpn_mh_interface_data)

def test_evpn_ethernet_segment():
    data_set_del_test(evpn_ethernet_segment_data, skip_del=True)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_mh_interface_row_delete_preserves_failed_attrs(run_cmd):
    """Row delete must keep programmed attrs when vtysh removal fails."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = False
    daemon = BGPConfigDaemon()
    daemon.evpn_mh_intf_map = {'Ethernet120': {'mh_uplink': True, 'bypass': True}}
    mh_hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_MH_INTERFACE'][0]

    mh_hdlr('EVPN_MH_INTERFACE', 'Ethernet120', None)

    assert daemon.evpn_mh_intf_map == {'Ethernet120': {'mh_uplink': True, 'bypass': True}}
    assert run_cmd.call_count == 2


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_mh_interface_row_delete_clears_untracked_attrs(run_cmd):
    """Row delete must remove boot-programmed attrs not tracked in evpn_mh_intf_map."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    mh_hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_MH_INTERFACE'][0]

    mh_hdlr('EVPN_MH_INTERFACE', 'Ethernet220', None)

    assert run_cmd.call_count == 2
    cmds = _get_vtysh_commands(run_cmd)
    assert any('no evpn mh uplink' in c for c in cmds)
    assert any('no evpn mh bypass' in c for c in cmds)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_mh_global_redirect_off_hdel_from_cache(run_cmd):
    """HDEL redirect_off must clear FRR when cache had it but the flag was not set."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.evpn_mh_redirect_off = False
    table_key = ExtConfigDBConnector.get_table_key('EVPN_MH_GLOBAL', 'default')
    daemon.table_data_cache[table_key] = {'redirect_off': 'true'}
    mh_hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_MH_GLOBAL'][0]

    mh_hdlr('EVPN_MH_GLOBAL', 'default', {})

    run_cmd.assert_called_with(
        'EVPN_MH_GLOBAL',
        CmdMapTestInfo.compose_vtysh_cmd(['configure terminal', 'no evpn mh redirect-off']),
        True, None)
    assert daemon.evpn_mh_redirect_off is False


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_unified_mode_evpn_mh_global_timer_cache_reset_enables_replay(run_cmd):
    """Unified-mode replay: EVPN_MH_GLOBAL table_data_cache must be evicted.

    __init__ pre-populates table_data_cache from CONFIG_DB, so replay would
    otherwise mark timer fields as OP_NONE and skip pushing into empty mgmtd.
    """
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    mh_hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_MH_GLOBAL'][0]
    table_key = ExtConfigDBConnector.get_table_key('EVPN_MH_GLOBAL', 'default')
    timer_data = {'startup_delay': '120'}

    daemon.table_data_cache[table_key] = dict(timer_data)
    run_cmd.reset_mock()
    mh_hdlr('EVPN_MH_GLOBAL', 'default', timer_data)
    assert not run_cmd.called, \
        "With pre-populated table_data_cache, timer replay should be skipped (OP_NONE)"

    del daemon.table_data_cache[table_key]
    run_cmd.reset_mock()
    mh_hdlr('EVPN_MH_GLOBAL', 'default', timer_data)
    cmds = _get_vtysh_commands(run_cmd)
    assert any('evpn mh startup-delay 120' in c for c in cmds), \
        "After cache eviction, timer must be pushed to FRR; cmds={}".format(cmds)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_es_port_id_matches_cfggen(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    assert daemon._evpn_es_port_id('Ethernet0') == '0'
    assert daemon._evpn_es_port_id('Ethernet4') == '4'
    assert daemon._evpn_es_port_id('PortChannel10') == '10'
    a = daemon._evpn_es_port_id('Loopback0')
    b = daemon._evpn_es_port_id('Loopback0')
    assert a == b and a != daemon._evpn_es_port_id('Loopback1')


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_es_port_id_crc32_fallback(run_cmd):
    """Names with no trailing numeric suffix must fall back to the stable
    zlib.crc32 hash, staying deterministic and non-zero."""
    import zlib
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()

    for ifname in ('', None, 'eth-mgmt', 'Bridge'):
        port_id = daemon._evpn_es_port_id(ifname)
        expected = str((zlib.crc32((ifname or '').encode()) & 0xFFFFFF) or 1)
        assert port_id == expected
        assert port_id.isdigit() and int(port_id) != 0

    a = daemon._evpn_es_port_id('eth-mgmt')
    b = daemon._evpn_es_port_id('eth-mgmt')
    assert a == b
    assert a != daemon._evpn_es_port_id('Bridge')


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_es_system_mac_val(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    assert daemon._evpn_es_system_mac_val('00:11:22:33:44:55') == '00:11:22:33:44:55'
    assert daemon._evpn_es_system_mac_val('') is None
    assert daemon._evpn_es_system_mac_val(None) is None
    assert daemon._evpn_es_system_mac_val(0) is None


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_es_df_pref_hdel(run_cmd):
    """HDEL df_pref must clear FRR when programmed, even if boot cache still has it."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    table_key = ExtConfigDBConnector.get_table_key('EVPN_ETHERNET_SEGMENT', 'Ethernet120')
    daemon.table_data_cache[table_key] = {'df_pref': '100'}
    daemon.evpn_es_map['Ethernet120'] = {'df_pref': '100'}
    es_hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]

    es_hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet120', {
        'esi': '00:11:22:33:44:55:66:77:88:99',
        'type': 'TYPE_0_OPERATOR_CONFIGURED',
    })

    run_cmd.assert_called_with(
        'EVPN_ETHERNET_SEGMENT',
        CmdMapTestInfo.compose_vtysh_cmd(['configure terminal', 'interface Ethernet120', 'no evpn mh es-df-pref']),
        True, None)
    assert 'df_pref' not in daemon.evpn_es_map.get('Ethernet120', {})


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_es_row_delete_preserves_failed_config(run_cmd):
    """Row delete must keep programmed ES when vtysh removal fails."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = False
    daemon = BGPConfigDaemon()
    sig = ('type-0', '00:11:22:33:44:55:66:77:88:99')
    daemon.evpn_es_map['Ethernet4'] = {'es_sig': sig, 'df_pref': '100'}
    es_hdlr = [h for t, h in daemon.table_handler_list if t == 'EVPN_ETHERNET_SEGMENT'][0]

    es_hdlr('EVPN_ETHERNET_SEGMENT', 'Ethernet4', None)

    assert daemon.evpn_es_map['Ethernet4']['es_sig'] == sig
    assert daemon.evpn_es_map['Ethernet4']['df_pref'] == '100'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_es_type3_resync_on_portchannel_system_mac(run_cmd):
    """PORTCHANNEL system_mac changes must re-program TYPE_3 es-sys-mac."""
    from frrcfgd.frrcfgd import BGPConfigDaemon, ExtConfigDBConnector
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    pc_hdlr = [h for t, h in daemon.table_handler_list if t == 'PORTCHANNEL'][0]
    ifname = 'PortChannel10'
    daemon.evpn_es_map[ifname] = {'es_sig': ('type-3', '10', None)}

    def fake_get_entry(table, key):
        if table == 'EVPN_ETHERNET_SEGMENT' and key == ifname:
            return {'type': 'TYPE_3_MAC_BASED'}
        if table == 'PORTCHANNEL' and key == ifname:
            return {'system_mac': '00:11:22:33:44:55'}
        return {}

    with patch.object(daemon.config_db, 'get_entry', side_effect=fake_get_entry):
        pc_hdlr('PORTCHANNEL', ifname, {'system_mac': '00:11:22:33:44:55'})

    cmds = ' '.join(_get_vtysh_commands(run_cmd))
    assert 'evpn mh es-sys-mac 00:11:22:33:44:55' in cmds
    assert daemon.evpn_es_map[ifname]['es_sig'] == ('type-3', '10', '00:11:22:33:44:55')

    run_cmd.reset_mock()
    table_key = ExtConfigDBConnector.get_table_key('PORTCHANNEL', ifname)
    daemon.table_data_cache[table_key] = {'system_mac': '00:11:22:33:44:55'}

    def fake_get_entry_no_mac(table, key):
        if table == 'EVPN_ETHERNET_SEGMENT' and key == ifname:
            return {'type': 'TYPE_3_MAC_BASED'}
        return {}

    with patch.object(daemon.config_db, 'get_entry', side_effect=fake_get_entry_no_mac):
        pc_hdlr('PORTCHANNEL', ifname, {})

    cmds = ' '.join(_get_vtysh_commands(run_cmd))
    assert 'no evpn mh es-sys-mac' in cmds
    assert daemon.evpn_es_map[ifname]['es_sig'] == ('type-3', '10', None)


# ---------------------------------------------------------------------------
# Tests for the peer-group ordering fix (auto-create + unified-mode cache reset)
# ---------------------------------------------------------------------------

def _get_vtysh_commands(run_cmd_mock):
    """Return searchable vtysh config strings from all g_run_command calls."""
    out = []
    for call in run_cmd_mock.call_args_list:
        cmd = call[0][1]
        if isinstance(cmd, list):
            parts = []
            i = 1
            while i < len(cmd):
                if cmd[i] == '-c' and i + 1 < len(cmd):
                    parts.append(cmd[i + 1])
                    i += 2
                else:
                    i += 1
            out.append(' '.join(parts))
        else:
            out.append(cmd)
    return out


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_pg_auto_create_when_neighbor_before_pg(run_cmd):
    """BGP_NEIGHBOR arrives before BGP_PEER_GROUP (natsorted replay order).

    frrcfgd must auto-create the peer-group in FRR before assigning the
    neighbor to it, so that 'neighbor X peer-group PG' never references an
    unknown peer-group.
    """
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()

    # local_asn is needed for vtysh commands to be built correctly
    daemon.bgp_asn['default'] = 100
    # PEER_V4 exists in CONFIG_DB but has NOT been sent to FRR yet
    daemon.config_db.get_keys.return_value = [('default', 'PEER_V4')]

    nbr_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_NEIGHBOR'][0]
    run_cmd.reset_mock()

    # Simulate: BGP_NEIGHBOR event arrives while bgp_peer_group cache is empty
    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', {'peer_group_name': 'PEER_V4'})

    cmds = _get_vtysh_commands(run_cmd)

    # Auto-create command must have been sent
    pg_create_idx = next((i for i, c in enumerate(cmds) if 'neighbor PEER_V4 peer-group' in c
                          and 'peer-group PEER_V4' not in c.split('neighbor PEER_V4 peer-group')[0]), None)
    pg_assign_idx = next((i for i, c in enumerate(cmds) if "peer-group PEER_V4" in c
                          and '10.0.0.1' in c), None)

    assert pg_create_idx is not None, \
        "peer-group auto-create 'neighbor PEER_V4 peer-group' was not sent to FRR; cmds={}".format(cmds)
    assert pg_assign_idx is not None, \
        "neighbor-to-peer-group assignment 'neighbor 10.0.0.1 peer-group PEER_V4' not sent; cmds={}".format(cmds)
    assert pg_create_idx < pg_assign_idx, \
        "peer-group must be created before neighbor is assigned; cmds={}".format(cmds)

    # Cache must be updated so subsequent events don't double-create
    assert 'PEER_V4' in daemon.bgp_peer_group.get('default', {}), \
        "PEER_V4 should be tracked in bgp_peer_group cache after auto-create"


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_pg_auto_create_skipped_for_nonexistent_pg(run_cmd):
    """BGP_NEIGHBOR references a peer-group that does not exist in CONFIG_DB.

    The auto-create guard must NOT create a ghost peer-group in FRR.
    frrcfgd still forwards the 'neighbor X peer-group PG' attribute command
    to FRR (which real FRR rejects, since PG was never defined), but the key
    protection is that the 'neighbor PG peer-group' definition command is
    never sent, so FRR stays clean.
    """
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()

    daemon.bgp_asn['default'] = 100
    # GHOST_PG is not present in CONFIG_DB at all
    daemon.config_db.get_keys.return_value = []

    nbr_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_NEIGHBOR'][0]
    run_cmd.reset_mock()

    nbr_hdlr('BGP_NEIGHBOR', 'default|10.0.0.1', {'peer_group_name': 'GHOST_PG'})

    cmds = _get_vtysh_commands(run_cmd)

    # The peer-group definition ('neighbor GHOST_PG peer-group') must NOT be sent.
    # This is the critical guard: without it frrcfgd would silently create a
    # peer-group in FRR with no attributes (no remote-as, etc.) so sessions
    # could never establish.
    assert not any(c.endswith("'neighbor GHOST_PG peer-group'") for c in cmds), \
        "ghost peer-group definition must NOT be sent to FRR; cmds={}".format(cmds)

    # The peer-group must not be tracked in the cache either
    assert 'GHOST_PG' not in daemon.bgp_peer_group.get('default', {}), \
        "GHOST_PG must not appear in bgp_peer_group cache"


def _vrf_vni_vtysh_cmd(vrf, vni=None, remove_vni=None):
  cmds = ['configure terminal', 'vrf {}'.format(vrf)]
  if remove_vni is not None:
    cmds.append('no vni {}'.format(remove_vni))
  if vni is not None:
    cmds.append('vni {}'.format(vni))
  cmds.append('exit-vrf')
  return CmdMapTestInfo.compose_vtysh_cmd(cmds)


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_add(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})

    run_cmd.assert_called_once_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', vni='5200'), True, None)
    assert daemon.vrf_vni_map['Vrf200'] == '5200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_replace(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {'Vrf200': '200'}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    vrf_hdlr('VRF', 'Vrf200', {'vni': '100'})

    # Replace is issued as two separately-tracked commands so a partial failure
    # cannot desync FRR from the cache.
    assert run_cmd.call_args_list == [
        call('VRF', _vrf_vni_vtysh_cmd('Vrf200', remove_vni='200'), True, None),
        call('VRF', _vrf_vni_vtysh_cmd('Vrf200', vni='100'), True, None),
    ]
    assert daemon.vrf_vni_map['Vrf200'] == '100'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_replace_add_fails_clears_cache(run_cmd):
    """Replace where the remove succeeds but the add fails must not leave the
    cache on the old VNI (FRR has already removed it); the entry is cleared so a
    later revert to the old VNI is retried as a fresh add instead of skipped."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {'Vrf200': '200'}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    # remove old succeeds, add new fails
    run_cmd.side_effect = [True, False]
    vrf_hdlr('VRF', 'Vrf200', {'vni': '100'})
    assert 'Vrf200' not in daemon.vrf_vni_map

    # revert CONFIG_DB to old VNI: cache is empty so it is retried as a fresh add
    run_cmd.reset_mock(side_effect=True)
    run_cmd.return_value = True
    vrf_hdlr('VRF', 'Vrf200', {'vni': '200'})
    run_cmd.assert_called_once_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', vni='200'), True, None)
    assert daemon.vrf_vni_map['Vrf200'] == '200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_zero_hdel_and_delete(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    daemon.vrf_vni_map = {'Vrf200': '5200'}
    vrf_hdlr('VRF', 'Vrf200', {'vni': '0'})
    run_cmd.assert_called_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', remove_vni='5200'), True, None)
    assert 'Vrf200' not in daemon.vrf_vni_map

    run_cmd.reset_mock()
    daemon.vrf_vni_map = {'Vrf200': '5200'}
    vrf_hdlr('VRF', 'Vrf200', {})
    run_cmd.assert_called_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', remove_vni='5200'), True, None)
    assert 'Vrf200' not in daemon.vrf_vni_map

    run_cmd.reset_mock()
    daemon.vrf_vni_map = {'Vrf200': '5200'}
    vrf_hdlr('VRF', 'Vrf200', None)
    run_cmd.assert_called_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', remove_vni='5200'), True, None)
    assert 'Vrf200' not in daemon.vrf_vni_map


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_zero_to_active_skips_invalid_remove(run_cmd):
    """vni=0 in cache must not emit 'no vni 0' when transitioning to a real VNI."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {'Vrf200': '0'}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})

    run_cmd.assert_called_once_with(
        'VRF', _vrf_vni_vtysh_cmd('Vrf200', vni='5200'), True, None)
    assert daemon.vrf_vni_map['Vrf200'] == '5200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_idempotent_when_unchanged(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {'Vrf200': '5200'}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})

    run_cmd.assert_not_called()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_failed_add_not_cached_and_retried(run_cmd):
    """A failed add must not be cached, so a same-VNI retry re-issues the command."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    run_cmd.return_value = False
    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})
    assert 'Vrf200' not in daemon.vrf_vni_map

    run_cmd.reset_mock()
    run_cmd.return_value = True
    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})
    run_cmd.assert_called_once_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', vni='5200'), True, None)
    assert daemon.vrf_vni_map['Vrf200'] == '5200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_failed_replace_keeps_old(run_cmd):
    """A failed replace must keep the old VNI cached for retry."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {'Vrf200': '200'}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    run_cmd.return_value = False
    vrf_hdlr('VRF', 'Vrf200', {'vni': '100'})
    assert daemon.vrf_vni_map['Vrf200'] == '200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_vrf_vni_failed_delete_keeps_vni(run_cmd):
    """A failed delete must keep the VNI cached since FRR still has it programmed."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.vrf_vni_map = {'Vrf200': '5200'}
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    run_cmd.return_value = False
    vrf_hdlr('VRF', 'Vrf200', None)
    assert daemon.vrf_vni_map['Vrf200'] == '5200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_unified_mode_vrf_vni_cache_reset_enables_replay(run_cmd):
    """Unified-mode replay: vrf_vni_map must be reset before VRF replay.

    __init__ pre-populates vrf_vni_map from CONFIG_DB, so replay would otherwise
    treat every VNI as already programmed and skip pushing to mgmtd.
    """
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    vrf_hdlr = [h for t, h in daemon.table_handler_list if t == 'VRF'][0]

    daemon.vrf_vni_map = {'Vrf200': '5200'}
    run_cmd.reset_mock()
    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})
    assert not run_cmd.called, \
        "With pre-populated cache (no reset), replay should skip unchanged VNI"

    daemon.vrf_vni_map = {}
    run_cmd.reset_mock()
    vrf_hdlr('VRF', 'Vrf200', {'vni': '5200'})
    run_cmd.assert_called_once_with('VRF', _vrf_vni_vtysh_cmd('Vrf200', vni='5200'), True, None)
    assert daemon.vrf_vni_map['Vrf200'] == '5200'


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_unified_mode_cache_reset_enables_pg_creation(run_cmd):
    """Unified-mode replay: bgp_peer_group cache must be reset before replay.

    In unified mode bgpd starts empty, but __init__ pre-populates
    bgp_peer_group from CONFIG_DB for ref_nbrs tracking.  Without the reset
    the BGP_PEER_GROUP creation guard (line ~2898) sees the peer-group as
    already present and skips sending 'neighbor PG peer-group' to vtysh,
    leaving FRR with no peer-group config.

    This test verifies the two states explicitly:
      A) cache pre-populated  → creation skipped  (bug scenario)
      B) cache cleared        → creation issued   (fixed scenario)
    """
    from frrcfgd.frrcfgd import BGPConfigDaemon, BGPPeerGroup
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()

    daemon.bgp_asn['default'] = 100
    pg_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_PEER_GROUP'][0]

    # --- Part A: bug scenario (cache pre-populated, no reset) ---
    # Simulate __init__ pre-populating bgp_peer_group from CONFIG_DB
    daemon.bgp_peer_group.setdefault('default', {})['PEER_V4'] = BGPPeerGroup('default')

    run_cmd.reset_mock()
    pg_hdlr('BGP_PEER_GROUP', 'default|PEER_V4', {})
    cmds_with_prepopulated_cache = _get_vtysh_commands(run_cmd)

    assert not any('neighbor PEER_V4 peer-group' in c for c in cmds_with_prepopulated_cache), \
        ("With pre-populated cache (no reset), creation should be skipped "
         "(demonstrates the bug); cmds={}".format(cmds_with_prepopulated_cache))

    # --- Part B: fixed scenario (cache reset, as done in unified-mode __init__) ---
    daemon.bgp_peer_group = {}   # this is the fix at line 2445

    run_cmd.reset_mock()
    pg_hdlr('BGP_PEER_GROUP', 'default|PEER_V4', {})
    cmds_after_reset = _get_vtysh_commands(run_cmd)

    assert any('neighbor PEER_V4 peer-group' in c for c in cmds_after_reset), \
        ("After cache reset, 'neighbor PEER_V4 peer-group' must be sent to FRR; "
         "cmds={}".format(cmds_after_reset))
    assert 'PEER_V4' in daemon.bgp_peer_group.get('default', {}), \
        "PEER_V4 must be tracked in bgp_peer_group cache after creation"


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_route_map_set_src(run_cmd):
    """ROUTE_MAP set_src is applied as 'set src <ip>' under the route-map.

    'set src' is northbound-owned in FRR, so only mgmtd accepts it.
    """
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()

    rmap_hdlr = [h for t, h in daemon.table_handler_list if t == 'ROUTE_MAP'][0]

    for seq, addr in (('10', '7.7.7.7'), ('20', '2004::7')):
        key = 'RM_SET_SRC|' + seq
        run_cmd.reset_mock()
        rmap_hdlr('ROUTE_MAP', key, {'route_operation': 'permit', 'set_src': addr})

        set_src_calls = []
        for c in run_cmd.call_args_list:
            cmd = c[0][1]
            text = ' '.join(cmd) if isinstance(cmd, list) else cmd
            if 'set src {}'.format(addr) in text:
                set_src_calls.append(c)
        assert len(set_src_calls) == 1, \
            "expected a single 'set src {}' command; cmds={}".format(
                    addr, _get_vtysh_commands(run_cmd))
        cmd, daemons = set_src_calls[0][0][1], set_src_calls[0][0][3]
        text = ' '.join(cmd) if isinstance(cmd, list) else cmd
        assert 'route-map RM_SET_SRC permit {}'.format(seq) in text, \
            "'set src' must be applied under the route-map sequence; cmd={}".format(text)
        assert daemons == ['mgmtd'], \
            "'set src' must be sent to mgmtd only, got {}".format(daemons)

        run_cmd.reset_mock()
        rmap_hdlr('ROUTE_MAP', key, {'route_operation': 'permit'})
        assert any('no set src {}'.format(addr) in (
                    ' '.join(c[0][1]) if isinstance(c[0][1], list) else c[0][1])
                   for c in run_cmd.call_args_list), \
            "expected 'no set src {}' when field is removed; cmds={}".format(
                    addr, _get_vtysh_commands(run_cmd))


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_route_map_set_src_row_delete(run_cmd):
    """Whole-sequence ROUTE_MAP delete must also target mgmtd when set_src is present."""
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    rmap_hdlr = [h for t, h in daemon.table_handler_list if t == 'ROUTE_MAP'][0]

    key = 'RM_SET_SRC|10'
    rmap_hdlr('ROUTE_MAP', key, {'route_operation': 'permit', 'set_src': '7.7.7.7'})
    run_cmd.reset_mock()

    rmap_hdlr('ROUTE_MAP', key, None)

    delete_calls = []
    for c in run_cmd.call_args_list:
        cmd = c[0][1]
        text = ' '.join(cmd) if isinstance(cmd, list) else cmd
        if 'no route-map RM_SET_SRC permit 10' in text:
            delete_calls.append(c)
    assert len(delete_calls) == 2, \
        "expected delete to default daemons and mgmtd; cmds={}".format(
                _get_vtysh_commands(run_cmd))
    default_daemons = delete_calls[0][0][3]
    assert default_daemons is None or default_daemons == ['zebra', 'bgpd', 'ospfd'], \
        "first delete must use ROUTE_MAP default daemons, got {}".format(default_daemons)
    assert delete_calls[1][0][3] == ['mgmtd'], \
        "second delete must target mgmtd when set_src is present, got {}".format(
                delete_calls[1][0][3])

# Regression tests for BGP peer-group handling in `config load` event order

class PeerGroupHarness:
    """BGPConfigDaemon wired to a dict-backed CONFIG_DB and to a fake bgpd.

    get_table(), get_entry() and serialize_key() stand in for the CONFIG_DB reads
    frrcfgd does when it re-applies dependent rows. run_command() stands in for
    g_run_command(): it records every vtysh command and, like bgpd's "% Configure
    the peer-group first", rejects any command that refers to peer-group PG while
    PG does not exist. The tests use no other peer-group name."""

    def __init__(self, run_cmd):
        from frrcfgd.frrcfgd import BGPConfigDaemon

        self.rows = {}  # CONFIG_DB content: {table: {key: data}}
        self.sent = []  # last '-c' argument of every vtysh call
        self.failed = []  # the rejected ones among them
        self.peer_group_exists = False

        self.daemon = BGPConfigDaemon()
        self.daemon.config_db.serialize_key = self.serialize_key
        self.daemon.config_db.get_table = self.get_table
        self.daemon.config_db.get_entry = self.get_entry
        self.handlers = dict(self.daemon.table_handler_list)
        run_cmd.side_effect = self.run_command

        self.load([('BGP_GLOBALS', 'default', {'local_asn': '100'})])  # neighbor commands need this

    @staticmethod
    def serialize_key(key):
        if isinstance(key, tuple):
            key = '|'.join(key)
        return key

    def get_table(self, table):
        return {
            tuple(key.split('|')): copy.deepcopy(data)
            for key, data in self.rows.get(table, {}).items()
        }

    def get_entry(self, table, key):
        # a missing row is None, like ExtConfigDBConnector.raw_to_typed()
        return copy.deepcopy(self.rows.get(table, {}).get(self.serialize_key(key)))

    def run_command(self, _table, command, *_args):
        success = True
        match cmd := command[-1]:
            case 'neighbor PG peer-group':
                self.peer_group_exists = True
            case 'no neighbor PG':
                self.peer_group_exists = False
            case _ if 'PG' in cmd.split():
                success = self.peer_group_exists

        self.sent.append(cmd)
        if not success:
            self.failed.append(cmd)
        return success

    def load(self, rows):
        """Like `config load`: write all rows first, then deliver the events in
        table/key order. A row with data None is a delete."""
        for table, key, data in rows:
            if data is None:
                self.rows.get(table, {}).pop(key, None)
            else:
                self.rows.setdefault(table, {})[key] = data
        for table, key, data in sorted(rows, key=lambda row: row[:2]):
            data = copy.deepcopy(data)
            self.handlers[table](table, key, data)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_peer_group_delete_and_readd(run_cmd):
    """Regression test: deleting a peer-group must evict its BGP_PEER_GROUP and
    BGP_PEER_GROUP_AF rows from the cache, so that re-adding the same rows sends
    `remote-as` and the address-family config to bgpd again."""

    peer_group_rows = [
        ('BGP_PEER_GROUP', 'default|PG', {'peer_type': 'external'}),
        ('BGP_PEER_GROUP_AF', 'default|PG|ipv4_unicast', {'admin_status': 'true'}),
        ('BGP_PEER_GROUP_AF', 'default|PG|ipv6_unicast', {'admin_status': 'true'}),
    ]

    harness = PeerGroupHarness(run_cmd)
    harness.load(peer_group_rows)
    assert 'neighbor PG remote-as external' in harness.sent
    assert harness.sent.count('neighbor PG activate') == 2

    # the AF rows leave the cache together with the group, so their delete events
    # send no `no neighbor PG activate` to a group that is already gone
    harness.sent.clear()
    harness.load([(table, key, None) for table, key, _ in peer_group_rows])
    assert harness.sent == ['no neighbor PG']

    harness.sent.clear()
    harness.load(peer_group_rows)
    assert 'neighbor PG remote-as external' in harness.sent
    assert harness.sent.count('neighbor PG activate') == 2
    assert harness.failed == []

@pytest.mark.parametrize('peer', ['Ethernet0', '10.0.0.1'])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_bgp_neighbor_before_peer_group(run_cmd, peer):
    """Regression test: a neighbor processed before its peer-group exists is rejected
    by bgpd and must be re-applied when the BGP_PEER_GROUP row arrives, also for a
    peer-group defined by `peer_type` instead of `asn`."""

    harness = PeerGroupHarness(run_cmd)
    bind_cmd = f'neighbor {peer} peer-group PG'
    harness.load([('BGP_NEIGHBOR', 'default|' + peer, {'peer_group_name': 'PG'})])
    assert harness.failed == [bind_cmd]

    harness.sent.clear()
    harness.failed.clear()
    harness.load([('BGP_PEER_GROUP', 'default|PG', {'peer_type': 'external'})])
    assert bind_cmd in harness.sent
    assert harness.failed == []


def test_bgp_confederation_template():
    """Verify bgpd.conf.db.j2 renders 'bgp confederation identifier/peers'
    from BGP_GLOBALS, and emits nothing when confed is not configured."""
    from jinja2 import Environment, FileSystemLoader
    import os

    template_dir = os.path.join(os.path.dirname(__file__), '..', 'templates', 'bgpd')
    env = Environment(loader=FileSystemLoader(template_dir))
    env.filters['ipv4'] = lambda v: False
    env.filters['ipv6'] = lambda v: False

    template = env.get_template('bgpd.conf.db.j2')

    # Confederation in the default VRF and a non-default VRF. confed is a
    # per-instance knob (FRR installs it under BGP_NODE, which is shared by
    # 'router bgp <asn>' and 'router bgp <asn> vrf <vrf>'), and frrcfgd applies
    # it per VRF, so the template must render it for non-default VRFs too.
    result = template.render(
        BGP_GLOBALS={'default': {'local_asn': '65100',
                                 'confed_id': '100',
                                 'confed_peers': ['65101', '65102']},
                     'Vrf_red': {'local_asn': '65200',
                                 'confed_id': '200',
                                 'confed_peers': ['65201']}}
    )
    assert 'router bgp 65100' in result
    assert 'bgp confederation identifier 100' in result
    assert 'bgp confederation peers 65101 65102' in result
    # The non-default VRF confed lines are emitted under its own instance.
    vrf_section = result[result.index('router bgp 65200 vrf Vrf_red'):]
    assert 'bgp confederation identifier 200' in vrf_section
    assert 'bgp confederation peers 65201' in vrf_section

    # confed_id only, no peers -> identifier renders, no stray peers line.
    result = template.render(
        BGP_GLOBALS={'default': {'local_asn': '65100', 'confed_id': '100'}}
    )
    assert 'bgp confederation identifier 100' in result
    assert 'bgp confederation peers' not in result

    # Empty confed_peers list -> the |length > 0 guard suppresses the line.
    result = template.render(
        BGP_GLOBALS={'default': {'local_asn': '65100', 'confed_peers': []}}
    )
    assert 'bgp confederation peers' not in result

    # No confederation config -> no confederation lines emitted.
    result = template.render(
        BGP_GLOBALS={'default': {'local_asn': '65100'}}
    )
    assert 'bgp confederation' not in result


@patch.dict('sys.modules', **mockmapping)
def test_static_route_bfd_per_nexthop():
    import socket
    from frrcfgd.frrcfgd import IpNextHopSet
    nh_list = ['10.0.0.1', '10.0.0.2']

    def nh_bfd(bfd_list):
        nh_set = IpNextHopSet(socket.AF_INET, None, nh_list, None, None, None, None, None, bfd_list)
        return sorted((nh.ip, nh.bfd) for nh in nh_set)

    assert nh_bfd(['true']) == [('10.0.0.1', 'true'), ('10.0.0.2', 'true')]
    assert nh_bfd(['true', 'false']) == [('10.0.0.1', 'true'), ('10.0.0.2', 'false')]
    assert nh_bfd(None) == [('10.0.0.1', 'false'), ('10.0.0.2', 'false')]
    assert nh_bfd(['true', 'false', 'true']) == []


@patch.dict('sys.modules', **mockmapping)
def test_g_run_command_uses_argv_without_shell():
    from frrcfgd.frrcfgd import g_run_command

    with patch('frrcfgd.frrcfgd.subprocess.Popen') as popen:
        popen.return_value.communicate.return_value = (b'', None)
        popen.return_value.returncode = 0

        assert g_run_command('TEST', ['true'], False, None)

    args, kwargs = popen.call_args
    assert args[0] == ['true']
    assert kwargs['shell'] is False


@patch.dict('sys.modules', **mockmapping)
def test_g_run_command_rejects_string_commands():
    from frrcfgd.frrcfgd import g_run_command

    with patch('frrcfgd.frrcfgd.subprocess.Popen') as popen:
        assert not g_run_command('TEST', 'true', False, None)
        assert not g_run_command('TEST', [], False, None)

    popen.assert_not_called()


@patch.dict('sys.modules', **mockmapping)
def test_vtysh_command_preserves_argument_boundaries():
    from frrcfgd.frrcfgd import BgpdClientMgr

    manager = object.__new__(BgpdClientMgr)
    manager.lock = MagicMock()
    manager._BgpdClientMgr__proc_command = MagicMock(return_value=(True, ''))
    description = "Branch office's -c 'annotation'"
    command = ['vtysh', '-c', 'configure terminal',
               '-c', 'ip prefix-list PL_EDGE description {}'.format(description)]

    assert manager.run_vtysh_command('PREFIX_SET', command, ['bgpd'])
    assert manager._BgpdClientMgr__proc_command.call_args_list == [
        call('configure terminal', ['bgpd']),
        call('ip prefix-list PL_EDGE description {}'.format(description), ['bgpd']),
        call('end', ['bgpd']),
    ]


@patch.dict('sys.modules', **mockmapping)
def test_vtysh_command_rejects_multiline_argument():
    from frrcfgd.frrcfgd import BgpdClientMgr

    manager = object.__new__(BgpdClientMgr)
    manager.lock = MagicMock()
    manager._BgpdClientMgr__proc_command = MagicMock(return_value=(True, ''))
    command = ['vtysh', '-c', 'configure terminal',
               '-c', 'ip prefix-list PL_EDGE description line one\nline two']

    assert not manager.run_vtysh_command('PREFIX_SET', command, ['bgpd'])
    manager._BgpdClientMgr__proc_command.assert_not_called()


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_rt_type_change_removes_old_direction(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    run_cmd.return_value = True
    daemon = BGPConfigDaemon()
    daemon.bgp_global_handler('BGP_GLOBALS', 'default', {'local_asn': '65000'})
    rt_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_GLOBALS_EVPN_RT'][0]
    vni_rt_hdlr = [h for t, h in daemon.table_handler_list if t == 'BGP_GLOBALS_EVPN_VNI_RT'][0]

    rt_hdlr('BGP_GLOBALS_EVPN_RT', 'default|l2vpn_evpn|65000:100',
            {'route-target-type': 'both'})
    run_cmd.reset_mock()
    rt_hdlr('BGP_GLOBALS_EVPN_RT', 'default|l2vpn_evpn|65000:100',
            {'route-target-type': 'import'})
    run_cmd.assert_called_once_with(
        'BGP_GLOBALS_EVPN_RT',
        CmdMapTestInfo.compose_vtysh_cmd(['configure terminal', 'router bgp 65000 vrf default',
                                          'address-family l2vpn evpn',
                                          'route-target import 65000:100',
                                          'no route-target export 65000:100']),
        True, None)

    vni_rt_hdlr('BGP_GLOBALS_EVPN_VNI_RT', 'default|l2vpn_evpn|100|65000:200',
                {'route-target-type': 'both'})
    run_cmd.reset_mock()
    vni_rt_hdlr('BGP_GLOBALS_EVPN_VNI_RT', 'default|l2vpn_evpn|100|65000:200',
                {'route-target-type': 'export'})
    run_cmd.assert_called_once_with(
        'BGP_GLOBALS_EVPN_VNI_RT',
        CmdMapTestInfo.compose_vtysh_cmd(['configure terminal', 'router bgp 65000 vrf default',
                                          'address-family l2vpn evpn', 'vni 100',
                                          'route-target export 65000:200',
                                          'no route-target import 65000:200']),
        True, None)

conf_rmap_cmd = lambda name, op, seq: [conf_cmd, 'route-map %s %s %s' % (name, op, seq)]

evpn_af_data = [
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'local_asn': 100},
                       conf_bgp_dft_cmd('default', 100), False, conf_no_bgp_cmd('default', 100), None, None, None),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|l2vpn_evpn', {'use_es_l3nhg': 'false'},
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['no use-es-l3nhg'],
                       False,
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['use-es-l3nhg']),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|l2vpn_evpn', {'evpn_rd': '10.0.0.1:101'},
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['{}rd 10.0.0.1:101']),
]

evpn_route_map_data = [
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'local_asn': 100},
                       conf_bgp_dft_cmd('default', 100), True, None, None, None, None),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|10', {'route_operation': 'permit'},
                       [conf_cmd, '{}route-map RT_TEST permit 10'], True, None, None, None, None),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|10', {'match_evpn_route_type': 'prefix'},
                       conf_rmap_cmd('RT_TEST', 'permit', '10') + ['{}match evpn route-type prefix'],
                       False, None, None, ['bgpd']),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|10', {'set_evpn_rmac': 'local'},
                       conf_rmap_cmd('RT_TEST', 'permit', '10') + ['{}set evpn rmac local'],
                       False, None, None, ['bgpd']),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|20', {'route_operation': 'permit'},
                       [conf_cmd, '{}route-map RT_TEST permit 20'], True, None, None, None, None),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|20', {'set_next_hop_unchanged': 'true'},
                       conf_rmap_cmd('RT_TEST', 'permit', '20') + ['{}set ip next-hop unchanged'],
                       False, None, None, ['bgpd']),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|30', {'route_operation': 'permit'},
                       [conf_cmd, '{}route-map RT_TEST permit 30'], True, None, None, None, None),
        CmdMapTestInfo('ROUTE_MAP', 'RT_TEST|30', {'set_src': '7.7.7.7'},
                       conf_rmap_cmd('RT_TEST', 'permit', '30') + ['{}set src 7.7.7.7'],
                       False, None, None, ['mgmtd']),
]

def test_evpn_af():
    data_set_del_test(evpn_af_data)

evpn_use_es_l3nhg_true_data = [
        CmdMapTestInfo('BGP_GLOBALS', 'default', {'local_asn': 100},
                       conf_bgp_dft_cmd('default', 100), False, conf_no_bgp_cmd('default', 100), None, None, None),
        CmdMapTestInfo('BGP_GLOBALS_AF', 'default|l2vpn_evpn', {'use_es_l3nhg': 'true'},
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['use-es-l3nhg'],
                       False,
                       conf_bgp_af_cmd('default', 100, 'l2vpn') + ['use-es-l3nhg']),
]

def test_evpn_use_es_l3nhg_true():
    data_set_del_test(evpn_use_es_l3nhg_true_data)

def test_evpn_route_map():
    data_set_del_test(evpn_route_map_data, skip_del=True)

@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.syslog.syslog')
@patch('frrcfgd.frrcfgd.g_run_command')
def test_evpn_rd_and_route_distinguisher_conflict_warning(run_cmd, mock_syslog):
    """When both 'route-distinguisher' and 'evpn_rd' are set on the same
    BGP_GLOBALS_AF row, frrcfgd must log a LOG_WARNING and 'evpn_rd' value
    must be the one retained by the shared RD handler."""
    import syslog as _syslog
    from frrcfgd.frrcfgd import BGPConfigDaemon

    daemon = BGPConfigDaemon()
    bgp_globals_hdlr = [h for t, h in daemon.table_handler_list
                        if t == 'BGP_GLOBALS'][0]
    bgp_globals_hdlr('BGP_GLOBALS', 'default', {'local_asn': 100})

    af_hdlr = [h for t, h in daemon.table_handler_list
               if t == 'BGP_GLOBALS_AF'][0]
    run_cmd.reset_mock()
    af_hdlr('BGP_GLOBALS_AF', 'default|l2vpn_evpn',
            {'route-distinguisher': '10.0.0.1:101',
             'evpn_rd': '10.0.0.2:202'})

    warn_calls = [c for c in mock_syslog.call_args_list
                  if c[0] and c[0][0] == _syslog.LOG_WARNING
                  and 'evpn_rd' in c[0][1]
                  and 'route-distinguisher' in c[0][1]]
    assert len(warn_calls) == 1, (
        "expected exactly one LOG_WARNING about the dual-RD conflict, "
        "got: {}".format(mock_syslog.call_args_list))

    issued = [str(call[0][1]) for call in run_cmd.call_args_list]
    rd_cmds = [c for c in issued if 'rd ' in c]
    assert any('10.0.0.2:202' in c for c in rd_cmds), (
        "expected FRR 'rd 10.0.0.2:202' (evpn_rd wins) in: {}".format(rd_cmds))
    rd_positions = {val: max(i for i, c in enumerate(issued) if val in c)
                    for val in ('10.0.0.1:101', '10.0.0.2:202')
                    if any(val in c for c in issued)}
    if '10.0.0.1:101' in rd_positions and '10.0.0.2:202' in rd_positions:
        assert rd_positions['10.0.0.2:202'] > rd_positions['10.0.0.1:101'], (
            "evpn_rd must be applied after route-distinguisher; ordering: {}"
            .format(rd_positions))


def _policy_test_commands(run_cmd):
    commands = []
    for invocation in run_cmd.call_args_list:
        command = invocation[0][1]
        if isinstance(command, str):
            command = shlex.split(command)
        commands.append((command[-1], invocation[0][3]))
    return commands


@pytest.mark.parametrize('initial,replacement,expected', [
    ({'set_next_hop_unchanged': 'true'}, {'set_next_hop': '192.0.2.1'},
     [('no set ip next-hop unchanged', ['bgpd']),
      ('set ip next-hop 192.0.2.1', None)]),
    ({'set_next_hop': '192.0.2.1'}, {'set_next_hop_unchanged': 'true'},
     [('no set ip next-hop 192.0.2.1', None),
      ('set ip next-hop unchanged', ['bgpd'])]),
    ({'set_next_hop': '192.0.2.1', 'set_next_hop_unchanged': 'true'},
     {'set_next_hop': '192.0.2.1'},
     [('no set ip next-hop unchanged', ['bgpd']),
      ('set ip next-hop 192.0.2.1', None)]),
    ({'set_next_hop': '192.0.2.1', 'set_next_hop_unchanged': 'true'},
     {'set_next_hop_unchanged': 'true'},
     [('no set ip next-hop 192.0.2.1', None),
      ('set ip next-hop unchanged', ['bgpd'])]),
    ({'set_next_hop': '192.0.2.1', 'set_next_hop_unchanged': 'true'},
     {'set_next_hop': '192.0.2.2', 'set_next_hop_unchanged': 'true'},
     [('set ip next-hop 192.0.2.2', None),
      ('set ip next-hop unchanged', ['bgpd'])]),
    ({'set_next_hop': '192.0.2.1', 'set_next_hop_unchanged': 'true'},
     {'set_next_hop': '192.0.2.1', 'set_next_hop_unchanged': 'false'},
     [('no set ip next-hop unchanged', ['bgpd']),
      ('set ip next-hop 192.0.2.1', None)]),
    ({'set_next_hop_unchanged': 'true'}, {'set_next_hop_unchanged': 'false'},
     [('no set ip next-hop unchanged', ['bgpd'])]),
    ({'set_next_hop_unchanged': 'false'}, {}, []),
    ({'set_next_hop': '192.0.2.1'}, {'set_next_hop': '192.0.2.2'},
     [('set ip next-hop 192.0.2.2', None)]),
    ({'set_next_hop': '192.0.2.1', 'set_next_hop_unchanged': 'true'}, {},
     [('no set ip next-hop 192.0.2.1', None),
      ('no set ip next-hop unchanged', ['bgpd'])]),
])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_route_map_next_hop_transition(run_cmd, initial, replacement, expected):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handler = dict(daemon.table_handler_list)['ROUTE_MAP']
    handler('ROUTE_MAP', 'TRANSITION|10', dict(initial, route_operation='permit'))
    run_cmd.reset_mock()
    handler('ROUTE_MAP', 'TRANSITION|10', dict(replacement, route_operation='permit'))
    assert _policy_test_commands(run_cmd) == expected
    assert daemon.table_data_cache['ROUTE_MAP&&TRANSITION|10'] == dict(
        replacement, route_operation='permit')


@pytest.mark.parametrize('fail_at', [0, 1])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_route_map_next_hop_transition_retries_failure(run_cmd, fail_at):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handler = dict(daemon.table_handler_list)['ROUTE_MAP']
    initial = {'route_operation': 'permit', 'set_next_hop_unchanged': 'true'}
    replacement = {'route_operation': 'permit', 'set_next_hop': '192.0.2.1'}
    handler('ROUTE_MAP', 'TRANSITION|10', initial.copy())
    run_cmd.reset_mock()
    run_cmd.side_effect = [True] * fail_at + [False]
    handler('ROUTE_MAP', 'TRANSITION|10', replacement.copy())
    expected = [('no set ip next-hop unchanged', ['bgpd']),
                ('set ip next-hop 192.0.2.1', None)]
    assert _policy_test_commands(run_cmd) == expected[:fail_at + 1]
    assert daemon.table_data_cache['ROUTE_MAP&&TRANSITION|10'] == initial

    run_cmd.reset_mock()
    run_cmd.side_effect = None
    handler('ROUTE_MAP', 'TRANSITION|10', replacement.copy())
    assert _policy_test_commands(run_cmd) == expected
    assert daemon.table_data_cache['ROUTE_MAP&&TRANSITION|10'] == replacement


@pytest.mark.parametrize('initial,replacement,expected', [
    ({'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'},
     {'route-distinguisher': '10.0.0.3:303', 'evpn_rd': '10.0.0.2:202'}, []),
    ({'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'},
     {'evpn_rd': '10.0.0.2:202'}, []),
    ({'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'},
     {'route-distinguisher': '10.0.0.1:101'}, ['rd 10.0.0.1:101']),
    ({'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'},
     {'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.3:303'},
     ['rd 10.0.0.3:303']),
    ({'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'}, {},
     ['no rd 10.0.0.2:202']),
    ({'route-distinguisher': '10.0.0.1:101'}, {'evpn_rd': '10.0.0.2:202'},
     ['rd 10.0.0.2:202']),
    ({'evpn_rd': '10.0.0.2:202'}, {'route-distinguisher': '10.0.0.1:101'},
     ['rd 10.0.0.1:101']),
])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_evpn_rd_alias_transition(run_cmd, initial, replacement, expected):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handlers = dict(daemon.table_handler_list)
    handlers['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': 100})
    handler = handlers['BGP_GLOBALS_AF']
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn', initial.copy())
    run_cmd.reset_mock()
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn', replacement.copy())
    assert [command for command, _ in _policy_test_commands(run_cmd)] == expected
    assert daemon.table_data_cache.get('BGP_GLOBALS_AF&&default|l2vpn_evpn', {}) == replacement


@pytest.mark.parametrize('replacement', [{'route-distinguisher': '10.0.0.1:101'}, {}])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_evpn_rd_alias_transition_retries_failure(run_cmd, replacement):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handlers = dict(daemon.table_handler_list)
    handlers['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': 100})
    handler = handlers['BGP_GLOBALS_AF']
    initial = {'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'}
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn', initial.copy())
    run_cmd.reset_mock()
    run_cmd.return_value = False
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn', replacement.copy())
    expected = ['rd 10.0.0.1:101'] if replacement else ['no rd 10.0.0.2:202']
    assert [command for command, _ in _policy_test_commands(run_cmd)] == expected
    assert daemon.table_data_cache['BGP_GLOBALS_AF&&default|l2vpn_evpn'] == initial

    run_cmd.reset_mock()
    run_cmd.return_value = True
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn', replacement.copy())
    assert [command for command, _ in _policy_test_commands(run_cmd)] == expected
    assert daemon.table_data_cache.get('BGP_GLOBALS_AF&&default|l2vpn_evpn', {}) == replacement


@pytest.mark.parametrize('replacement', [
    {'evpn_rd': '10.0.0.3:303'},
    {'route-distinguisher': '10.0.0.3:303'},
])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_evpn_rd_mixed_alias_update(run_cmd, replacement):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handlers = dict(daemon.table_handler_list)
    handlers['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': 100})
    handler = handlers['BGP_GLOBALS_AF']
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn',
            {'route-distinguisher': '10.0.0.1:101', 'evpn_rd': '10.0.0.2:202'})
    run_cmd.reset_mock()
    handler('BGP_GLOBALS_AF', 'default|l2vpn_evpn', replacement.copy())
    assert _policy_test_commands(run_cmd) == [('rd 10.0.0.3:303', None)]
    assert daemon.table_data_cache['BGP_GLOBALS_AF&&default|l2vpn_evpn'] == replacement


@pytest.mark.parametrize('final', [
    {'set_next_hop_unchanged': 'true'},
    {},
    {'set_next_hop': '192.0.2.2'},
])
@pytest.mark.parametrize('fail_at', [0, 1])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_route_map_failed_update_then_new_desired_state(run_cmd, final, fail_at):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handler = dict(daemon.table_handler_list)['ROUTE_MAP']
    handler('ROUTE_MAP', 'RECOVERY|10',
            {'route_operation': 'permit', 'set_next_hop_unchanged': 'true'})
    state = {'bgpd': 'unchanged', 'zebra': None, 'ospfd': None}
    count = [0]

    def apply(table, command, client, daemons, ignore_fail=False):
        if isinstance(command, str):
            command = shlex.split(command)
        action = command[-1]
        targets = daemons or ['zebra', 'bgpd', 'ospfd']
        # A failed default-daemon call may already have changed zebra.
        failing = count[0] == fail_at
        if failing:
            targets = targets[:1]
        for target in targets:
            state[target] = None if action.startswith('no ') else action.split()[-1]
        count[0] += 1
        return not failing

    run_cmd.side_effect = apply
    handler('ROUTE_MAP', 'RECOVERY|10',
            {'route_operation': 'permit', 'set_next_hop': '192.0.2.1'})
    # Further commands succeed, even if the row reverts to cached values.
    count[0] = fail_at + 1
    handler('ROUTE_MAP', 'RECOVERY|10', dict(final, route_operation='permit'))
    address = final.get('set_next_hop')
    assert state == {'bgpd': 'unchanged' if final.get('set_next_hop_unchanged') == 'true' else address,
                     'zebra': address, 'ospfd': address}
    assert daemon.table_data_cache['ROUTE_MAP&&RECOVERY|10'] == dict(final, route_operation='permit')
    assert not daemon.pending_next_hop


@pytest.mark.parametrize('table,row_key,initial,replacement,group_command,delete_command', [
    ('ROUTE_MAP', 'DELETE_RETRY|10',
     {'route_operation': 'permit', 'set_next_hop': '192.0.2.1', 'match_community': 'COMMUNITY'},
     {'route_operation': 'permit', 'set_next_hop': '192.0.2.2'},
     'set ip next-hop 192.0.2.2', 'no match community COMMUNITY'),
    ('ROUTE_MAP', 'DELETE_RETRY|10',
     {'route_operation': 'permit', 'set_next_hop': '192.0.2.1', 'match_community': 'COMMUNITY'},
     {'route_operation': 'permit'},
     'no set ip next-hop 192.0.2.1', 'no match community COMMUNITY'),
    ('BGP_GLOBALS_AF', 'default|l2vpn_evpn',
     {'evpn_rd': '10.0.0.1:101', 'advertise-all-vni': 'true'},
     {'evpn_rd': '10.0.0.2:202'},
     'rd 10.0.0.2:202', 'no advertise-all-vni'),
    ('BGP_GLOBALS_AF', 'default|l2vpn_evpn',
     {'evpn_rd': '10.0.0.1:101', 'advertise-all-vni': 'true'},
     {}, 'no rd 10.0.0.1:101', 'no advertise-all-vni'),
])
@pytest.mark.parametrize('failure', ['reconciliation', 'deletion'])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_policy_action_retains_failed_or_skipped_deletions(
        run_cmd, table, row_key, initial, replacement, group_command, delete_command, failure):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handlers = dict(daemon.table_handler_list)
    if table == 'BGP_GLOBALS_AF':
        handlers['BGP_GLOBALS']('BGP_GLOBALS', 'default', {'local_asn': 100})
    handler = handlers[table]
    handler(table, row_key, initial.copy())
    run_cmd.reset_mock()
    blocked = group_command if failure == 'reconciliation' else delete_command

    def fail_command(table, command, client, daemons, ignore_fail=False):
        if isinstance(command, str):
            command = shlex.split(command)
        return command[-1] != blocked

    run_cmd.side_effect = fail_command
    handler(table, row_key, replacement.copy())
    commands = [command for command, _ in _policy_test_commands(run_cmd)]
    assert group_command in commands
    assert (delete_command in commands) == (failure == 'deletion')
    removed_field = 'match_community' if table == 'ROUTE_MAP' else 'advertise-all-vni'
    cache_key = '{}&&{}'.format(table, row_key)
    assert daemon.table_data_cache[cache_key][removed_field] == initial[removed_field]
    if failure == 'reconciliation':
        assert daemon.table_data_cache[cache_key] == initial

    run_cmd.reset_mock()
    run_cmd.side_effect = None
    handler(table, row_key, replacement.copy())
    commands = [command for command, _ in _policy_test_commands(run_cmd)]
    assert delete_command in commands
    assert daemon.table_data_cache.get(cache_key, {}) == replacement
    run_cmd.reset_mock()
    handler(table, row_key, replacement.copy())
    assert _policy_test_commands(run_cmd) == []


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_route_map_delete_clears_retained_deletions(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handler = dict(daemon.table_handler_list)['ROUTE_MAP']
    initial = {'route_operation': 'permit', 'set_next_hop': '192.0.2.1',
               'match_community': 'COMMUNITY'}
    handler('ROUTE_MAP', 'DELETE_RETRY|10', initial.copy())
    run_cmd.return_value = False
    handler('ROUTE_MAP', 'DELETE_RETRY|10',
            {'route_operation': 'permit', 'set_next_hop': '192.0.2.2'})
    assert daemon.table_data_cache['ROUTE_MAP&&DELETE_RETRY|10'] == initial
    run_cmd.reset_mock()
    run_cmd.return_value = True
    handler('ROUTE_MAP', 'DELETE_RETRY|10', None)
    assert ('no route-map DELETE_RETRY permit 10', None) in _policy_test_commands(run_cmd)
    assert 'ROUTE_MAP&&DELETE_RETRY|10' not in daemon.table_data_cache
    assert not daemon.pending_next_hop


@pytest.mark.parametrize('table', ['ROUTE_MAP', 'BGP_GLOBALS_AF', 'BGP_NEIGHBOR'])
@pytest.mark.parametrize('succeeded', [False, True])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_policy_delete_cache_retention_scope(run_cmd, table, succeeded):
    from frrcfgd.frrcfgd import BGPConfigDaemon, CachedDataWithOp
    daemon = BGPConfigDaemon()
    cache_key = '{}&&CACHE_SCOPE'.format(table)
    daemon.table_data_cache[cache_key] = {'field': 'old'}
    deleted = CachedDataWithOp('old', CachedDataWithOp.OP_DELETE)
    deleted.status = CachedDataWithOp.STAT_SUCC if succeeded else CachedDataWithOp.STAT_FAIL
    daemon._BGPConfigDaemon__update_cache_data(cache_key, {'field': deleted})
    if not succeeded and table in ('ROUTE_MAP', 'BGP_GLOBALS_AF'):
        assert daemon.table_data_cache[cache_key] == {'field': 'old'}
    else:
        assert cache_key not in daemon.table_data_cache


@pytest.mark.parametrize('vrf', ['Vrf1', 'default'])
@pytest.mark.parametrize('af_delete', ['after_parent', 'before_parent', 'no_event'])
@pytest.mark.parametrize('remove_asn_only', [False, True])
@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_bgp_parent_removal_reapplies_af(run_cmd, vrf, af_delete, remove_asn_only):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    daemon.metadata_asn = None
    handlers = dict(daemon.table_handler_list)
    parent = handlers['BGP_GLOBALS']
    af = handlers['BGP_GLOBALS_AF']
    parent('BGP_GLOBALS', vrf, {'local_asn': '65001'})
    af_config = {
        'l2vpn_evpn': {'evpn_rd': '10.0.0.1:101', 'advertise-all-vni': 'true'},
        'ipv4_unicast': {'redistribute_connected': 'true'},
        'ipv6_unicast': {'redistribute_connected': 'true'},
    }
    for family, config in af_config.items():
        af('BGP_GLOBALS_AF', '{}|{}'.format(vrf, family), config.copy())
    # A neighboring VRF name must not match the removed VRF's cache prefix.
    other_prefix = 'BGP_GLOBALS_AF&&{}2|'.format(vrf)
    other_key = other_prefix + 'l2vpn_evpn'
    daemon.table_data_cache[other_key] = {'evpn_rd': '10.0.0.2:202'}
    # Global route-map cache entries are independent of BGP instance lifetime.
    daemon.table_data_cache['ROUTE_MAP&&PARENT_TEST|10'] = {'route_operation': 'permit'}
    if af_delete == 'before_parent':
        for family in af_config:
            af('BGP_GLOBALS_AF', '{}|{}'.format(vrf, family), None)
    parent('BGP_GLOBALS', vrf, {} if remove_asn_only else None)
    prefix = 'BGP_GLOBALS_AF&&{}|'.format(vrf)
    assert not any(key.startswith(prefix) for key in daemon.table_data_cache)
    assert daemon.table_data_cache[other_key] == {'evpn_rd': '10.0.0.2:202'}
    assert daemon.table_data_cache['ROUTE_MAP&&PARENT_TEST|10'] == {'route_operation': 'permit'}
    if af_delete == 'after_parent':
        run_cmd.reset_mock()
        for family in af_config:
            af('BGP_GLOBALS_AF', '{}|{}'.format(vrf, family), None)
        assert _policy_test_commands(run_cmd) == []
        assert not any(key.startswith(prefix) for key in daemon.table_data_cache)
    parent('BGP_GLOBALS', vrf, {'local_asn': '65001'})
    for family, config in af_config.items():
        run_cmd.reset_mock()
        af('BGP_GLOBALS_AF', '{}|{}'.format(vrf, family), config.copy())
        commands = [command for command, _ in _policy_test_commands(run_cmd)]
        expected = (['rd 10.0.0.1:101', 'advertise-all-vni'] if family == 'l2vpn_evpn'
                    else ['redistribute connected'])
        assert commands == expected
        assert daemon.table_data_cache[prefix + family] == config


@patch.dict('sys.modules', **mockmapping)
@patch('frrcfgd.frrcfgd.g_run_command', return_value=True)
def test_failed_bgp_parent_delete_preserves_af_cache(run_cmd):
    from frrcfgd.frrcfgd import BGPConfigDaemon
    daemon = BGPConfigDaemon()
    handlers = dict(daemon.table_handler_list)
    parent = handlers['BGP_GLOBALS']
    af = handlers['BGP_GLOBALS_AF']
    parent('BGP_GLOBALS', 'Vrf1', {'local_asn': '65001'})
    row_key = 'Vrf1|l2vpn_evpn'
    config = {'evpn_rd': '10.0.0.1:101', 'advertise-all-vni': 'true'}
    af('BGP_GLOBALS_AF', row_key, config.copy())
    run_cmd.return_value = False
    parent('BGP_GLOBALS', 'Vrf1', None)
    assert daemon.bgp_asn['Vrf1'] == '65001'
    assert daemon.table_data_cache['BGP_GLOBALS_AF&&' + row_key] == config
    # The instance still exists. Failed AF deletion must retain retry state.
    af('BGP_GLOBALS_AF', row_key, None)
    assert daemon.table_data_cache['BGP_GLOBALS_AF&&' + row_key] == config
    run_cmd.return_value = True
    parent('BGP_GLOBALS', 'Vrf1', None)
    assert 'BGP_GLOBALS_AF&&' + row_key not in daemon.table_data_cache
